# -*- coding: utf-8 -*-
"""学生向け：ダッシュボード・受験・結果・就職サポート。

受験中の解答はブラウザ(Cookie)ではなく attempts テーブルに保存する。
制限時間もサーバー側（deadline_at）で管理する。
"""
import json
import random

from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for

from core import ai
from core.csv_import import grade
from core.db import db_cursor, query_all, query_one
from core.security import roles_required
from views.school import bp

GRACE_SECONDS = 60          # 通信遅延を考慮した締切後の猶予
ALLOW_ANSWER_CHANGE = False  # 旧仕様: 一度選んだ解答は変更不可（True にすると変更可）


def consume_ai():
    """今月のAI利用回数を1増やす。上限に達していれば False（定型文に切り替える）。"""
    if not ai.available():
        return False
    limit = g.school['ai_monthly_limit']
    with db_cursor() as cur:
        cur.execute("INSERT INTO ai_usage (school_id, month, count) "
                    "VALUES (%(s)s, date_trunc('month', NOW() AT TIME ZONE 'Asia/Tokyo')::date, 1) "
                    "ON CONFLICT (school_id, month) DO UPDATE SET count = ai_usage.count + 1 "
                    "WHERE %(lim)s::int IS NULL OR ai_usage.count < %(lim)s::int RETURNING count",
                    {'s': g.school['id'], 'lim': limit})
        return cur.fetchone() is not None


def _test_for_student(cur, test_id):
    cur.execute('SELECT * FROM tests WHERE id = %s AND school_id = %s AND is_published '
                "AND (target_class = %s OR target_class = '*')",
                (test_id, g.school['id'], g.user['class_id'] or ''))
    return cur.fetchone()


def _finalize(cur, attempt):
    """in_progress の受験を採点して submitted にする。"""
    cur.execute('SELECT id, category, answer FROM questions WHERE test_id = %s', (attempt['test_id'],))
    result = grade(cur.fetchall(), attempt['answers'] or {})
    cur.execute("UPDATE attempts SET status = 'submitted', "
                'submitted_at = LEAST(NOW(), deadline_at + %s * INTERVAL \'1 second\'), '
                'score = %s, correct_count = %s, total_count = %s, details = %s '
                "WHERE id = %s AND status = 'in_progress'",
                (GRACE_SECONDS, result['score'], result['correct'], result['total'],
                 json.dumps(result['details'], ensure_ascii=False), attempt['id']))
    return result


def _active_attempt(cur, test_id, lock=False):
    cur.execute("SELECT *, EXTRACT(EPOCH FROM (deadline_at - NOW()))::int AS remaining "
                "FROM attempts WHERE user_id = %s AND test_id = %s AND status = 'in_progress' "
                'ORDER BY id DESC LIMIT 1' + (' FOR UPDATE' if lock else ''),
                (g.user['id'], test_id))
    return cur.fetchone()


@bp.route('/student/')
@roles_required('student')
def student_dashboard():
    tests = query_all(
        "SELECT t.id, t.name, t.duration_min, "
        "  EXISTS(SELECT 1 FROM attempts a WHERE a.test_id = t.id AND a.user_id = %(u)s AND a.status = 'cheated') AS blocked, "
        "  EXISTS(SELECT 1 FROM attempts a WHERE a.test_id = t.id AND a.user_id = %(u)s AND a.status = 'in_progress' "
        "         AND a.deadline_at > NOW()) AS in_progress, "
        "  (SELECT COUNT(*) FROM attempts a WHERE a.test_id = t.id AND a.user_id = %(u)s AND a.status <> 'in_progress') AS taken "
        "FROM tests t WHERE t.school_id = %(s)s AND t.is_published "
        "AND (t.target_class = %(c)s OR t.target_class = '*') ORDER BY t.id DESC",
        {'u': g.user['id'], 's': g.school['id'], 'c': g.user['class_id'] or ''})
    my_results = query_all(
        "SELECT a.id, t.name AS test_name, a.score, a.status, a.submitted_at "
        "FROM attempts a JOIN tests t ON t.id = a.test_id "
        "WHERE a.user_id = %s AND a.status <> 'in_progress' ORDER BY a.submitted_at DESC",
        (g.user['id'],))
    return render_template('student_dashboard.html', tests=tests, my_results=my_results)


@bp.route('/student/test/<int:test_id>/start')
@roles_required('student')
def take_test(test_id):
    if not g.sub['active']:
        flash('学校の利用期間が終了しているため、現在テストを受験できません。先生にお問い合わせください。', 'warning')
        return redirect(url_for('school.student_dashboard'))
    with db_cursor() as cur:
        test = _test_for_student(cur, test_id)
        if not test:
            flash('このテストは受験できません。', 'warning')
            return redirect(url_for('school.student_dashboard'))
        cur.execute("SELECT 1 FROM attempts WHERE user_id = %s AND test_id = %s AND status = 'cheated'",
                    (g.user['id'], test_id))
        if cur.fetchone():
            flash('このテストは不正検知により失格となっているため、再受験できません。先生に連絡してください。', 'danger')
            return redirect(url_for('school.student_dashboard'))

        attempt = _active_attempt(cur, test_id, lock=True)
        if attempt and attempt['remaining'] <= -GRACE_SECONDS:
            _finalize(cur, attempt)   # 時間切れのまま放置された受験は採点して締める
            attempt = None
        if not attempt:
            cur.execute('SELECT id FROM questions WHERE test_id = %s ORDER BY q_no', (test_id,))
            order = [r['id'] for r in cur.fetchall()]
            if not order:
                flash('このテストには問題が登録されていません。', 'warning')
                return redirect(url_for('school.student_dashboard'))
            random.shuffle(order)
            cur.execute("INSERT INTO attempts (school_id, user_id, test_id, question_order, deadline_at) "
                        "VALUES (%s, %s, %s, %s, NOW() + %s * INTERVAL '1 minute') "
                        "RETURNING *, EXTRACT(EPOCH FROM (deadline_at - NOW()))::int AS remaining",
                        (g.school['id'], g.user['id'], test_id, json.dumps(order), test['duration_min']))
            attempt = cur.fetchone()

    return render_template('test_page.html', test=test, total_q=len(attempt['question_order']),
                           remaining_seconds=max(0, attempt['remaining']))


@bp.route('/api/student/test/<int:test_id>/get_question/<int:q_no>', methods=['GET', 'POST'])
@roles_required('student')
def api_get_question(test_id, q_no):
    with db_cursor() as cur:
        attempt = _active_attempt(cur, test_id, lock=request.method == 'POST')
        if not attempt:
            return jsonify({'error': '受験中のテストがありません。'}), 409
        order = attempt['question_order']
        if not 1 <= q_no <= len(order):
            return jsonify({'error': 'Question not found'}), 404
        qid = order[q_no - 1]
        cur.execute('SELECT * FROM questions WHERE id = %s AND test_id = %s', (qid, test_id))
        q = cur.fetchone()
        if not q:
            return jsonify({'error': 'Question not found'}), 404

        answers = attempt['answers'] or {}
        if request.method == 'POST':
            if attempt['remaining'] < -GRACE_SECONDS:
                return jsonify({'error': '制限時間を過ぎています。'}), 409
            data = request.get_json(silent=True) or {}
            key = str(qid)
            if ALLOW_ANSWER_CHANGE or not answers.get(key):
                if data.get('skip'):
                    answers.setdefault(key, '')
                else:
                    choice = str(data.get('choice', '')).strip()
                    valid = {str(i) for i, c in enumerate(q['choices'], start=1) if c}
                    if choice not in valid:
                        return jsonify({'error': '選択肢が正しくありません。'}), 400
                    answers[key] = choice
                cur.execute('UPDATE attempts SET answers = %s WHERE id = %s',
                            (json.dumps(answers), attempt['id']))

    status_list = [{'q_no': i, 'is_answered': bool(answers.get(str(x)))}
                   for i, x in enumerate(order, start=1)]
    return jsonify({
        'q_no': q_no,
        'category': q['category'],
        'question': q['question'],
        'target': q['target'],
        'choices': {f'a{i}': c for i, c in enumerate(q['choices'], start=1) if c},
        'current_answer': answers.get(str(qid), ''),
        'status_list': status_list,
    })


@bp.route('/student/test/<int:test_id>/submit', methods=['GET', 'POST'])
@roles_required('student')
def submit_test(test_id):
    with db_cursor() as cur:
        attempt = _active_attempt(cur, test_id, lock=True)
        if attempt:
            result = _finalize(cur, attempt)
            flash(f'試験を提出しました。得点: {result["score"]}点（{result["total"]}問中{result["correct"]}問正解）', 'success')
            attempt_id = attempt['id']
        else:
            cur.execute("SELECT id FROM attempts WHERE user_id = %s AND test_id = %s AND status <> 'in_progress' "
                        'ORDER BY id DESC LIMIT 1', (g.user['id'], test_id))
            row = cur.fetchone()
            if not row:
                return redirect(url_for('school.student_dashboard'))
            attempt_id = row['id']
    return redirect(url_for('school.show_result', attempt_id=attempt_id))


@bp.route('/student/test/<int:test_id>/cheated', methods=['POST'])
@roles_required('student')
def cheated_test(test_id):
    reason = str((request.get_json(silent=True) or {}).get('reason', ''))[:200]
    with db_cursor() as cur:
        attempt = _active_attempt(cur, test_id, lock=True)
        if attempt:
            cur.execute("UPDATE attempts SET status = 'cheated', submitted_at = NOW(), score = 0, "
                        "correct_count = 0, total_count = %s, details = %s, cheat_reason = %s WHERE id = %s",
                        (len(attempt['question_order']), json.dumps({'labels': [], 'scores': []}),
                         reason, attempt['id']))
    return jsonify({'status': 'ok', 'redirect_url': url_for('school.student_dashboard')})


def _load_result(attempt_id):
    return query_one(
        "SELECT a.*, u.name AS student_name, u.login_id AS student_login_id, u.class_id, t.name AS test_name, "
        "EXTRACT(EPOCH FROM (a.submitted_at - a.started_at))::int AS elapsed_seconds "
        "FROM attempts a JOIN users u ON u.id = a.user_id JOIN tests t ON t.id = a.test_id "
        "WHERE a.id = %s AND a.school_id = %s AND a.status <> 'in_progress'",
        (attempt_id, g.school['id']))


def render_result(res):
    details = res['details'] or {'labels': [], 'scores': []}
    return render_template('result_page.html', res=res, details=details)


@bp.route('/student/result/<int:attempt_id>')
@roles_required('student')
def show_result(attempt_id):
    res = _load_result(attempt_id)
    if not res or res['user_id'] != g.user['id']:
        flash('結果が見つかりません。', 'warning')
        return redirect(url_for('school.student_dashboard'))
    return render_result(res)


@bp.route('/api/result/<int:attempt_id>/ai_comment')
@roles_required('student', 'teacher', 'school_admin')
def api_ai_comment(attempt_id):
    res = _load_result(attempt_id)
    if not res or (g.user['role'] == 'student' and res['user_id'] != g.user['id']):
        return jsonify({'error': 'Not found'}), 404
    if res['comment']:
        return jsonify({'comment': res['comment']})
    if res['status'] == 'cheated':
        return jsonify({'comment': '不正検知により試験が終了したため、コメントはありません。'})
    use_ai = g.school['ai_comment_enabled'] and consume_ai()
    comment = ai.result_comment(res['score'] or 0, res['details'] or {}, res['test_name'], use_ai=use_ai)
    with db_cursor() as cur:
        cur.execute('UPDATE attempts SET comment = %s WHERE id = %s AND comment IS NULL', (comment, attempt_id))
    return jsonify({'comment': comment})


# ---------------------------------------------------------------------
# 就職サポート（志望動機作成）
# ---------------------------------------------------------------------
MOTIVATION_REQUIRED = ['company_name', 'desired_position', 'high_school_efforts', 'current_part_time',
                       'part_time_description', 'has_leader_exp', 'part_time_achievement', 'languages',
                       'certifications', 'strengths', 'how_overcome', 'hobbies', 'career_plan']


@bp.route('/student/motivation')
@roles_required('student')
def motivation_form():
    if not g.school['motivation_enabled']:
        abort(404)
    return render_template('motivation_form.html')


@bp.route('/api/generate_motivation', methods=['POST'])
@roles_required('student')
def generate_motivation():
    if not g.school['motivation_enabled']:
        return jsonify({'error': 'この機能は利用できません。'}), 404
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Invalid JSON'}), 400
    missing = [f for f in MOTIVATION_REQUIRED if not data.get(f)]
    if missing:
        return jsonify({'error': f'必須項目が不足しています: {missing}'}), 400
    return jsonify(ai.motivation(data, use_ai=consume_ai()))
