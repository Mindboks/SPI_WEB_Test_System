# -*- coding: utf-8 -*-
"""先生・学校管理者向け管理画面（/s/<code>/admin/...）。

権限:
  teacher      … テスト登録/削除、結果閲覧、学生の登録・パスワード再発行・削除
  school_admin … 上記 ＋ 先生/管理者アカウント管理、学校設定
"""
import csv
import io
import json
import re

from flask import Response, abort, flash, g, redirect, render_template, request, url_for

from core import plans
from core.csv_import import EMAIL_RE, LOGIN_ID_RE, decode_csv_bytes, parse_students_csv, parse_test_csv
from core.db import db_cursor, query_all, query_one
from core.timeutil import to_jst
from core.security import (STAFF_ROLES, generate_initial_password, hash_password,
                           roles_required)
from views.school import bp
from views.student import _load_result, render_result

ROLE_LABELS = {'student': '学生', 'teacher': '先生', 'school_admin': '学校管理者'}
LOGO_TYPES = {'image/png', 'image/jpeg', 'image/webp'}  # SVGはスクリプトを含められるため不可
MAX_LOGO_BYTES = 300 * 1024

staff_required = roles_required(*STAFF_ROLES)
admin_required = roles_required('school_admin')


def _classes():
    rows = query_all("SELECT class_id, COUNT(*) AS n FROM users WHERE school_id = %s AND role = 'student' "
                     "AND class_id IS NOT NULL AND class_id <> '' GROUP BY class_id ORDER BY class_id",
                     (g.school['id'],))
    return rows


def _expired_redirect():
    """利用期間外なら、登録系の操作を止めてプラン案内へ。"""
    if g.sub['active']:
        return None
    flash('利用期間が終了しているため、この操作はできません。結果の閲覧とCSV出力は引き続き可能です。'
          + ('「プラン・お支払い」から有料プランをお申し込みください。' if g.user['role'] == 'school_admin'
             else '学校管理者に有料プランの申し込みを依頼してください。'), 'warning')
    return redirect(url_for('school.billing') if g.user['role'] == 'school_admin' else url_for('school.admin_dashboard'))


def _student_room(cur):
    """あと何名学生を登録できるか（上限なしは None）。"""
    limit = g.school['max_students']
    if limit is None:
        return None
    cur.execute("SELECT COUNT(*) AS n FROM users WHERE school_id = %s AND role = 'student'", (g.school['id'],))
    return max(0, limit - cur.fetchone()['n'])


def _read_upload(field):
    f = request.files.get(field)
    if not f or not f.filename:
        return None
    return decode_csv_bytes(f.read())


# ---------------------------------------------------------------------
# ダッシュボード（テスト・結果）
# ---------------------------------------------------------------------
@bp.route('/admin/')
@staff_required
def admin_dashboard():
    test_filter = request.args.get('test', type=int)
    class_filter = request.args.get('class') or None
    tests = query_all(
        "SELECT t.*, (SELECT COUNT(*) FROM questions q WHERE q.test_id = t.id) AS q_count, "
        "(SELECT COUNT(*) FROM attempts a WHERE a.test_id = t.id AND a.status <> 'in_progress') AS done_count, "
        "(SELECT COUNT(*) FROM attempts a WHERE a.test_id = t.id AND a.status = 'in_progress' "
        "   AND a.deadline_at > NOW()) AS live_count "
        "FROM tests t WHERE t.school_id = %s ORDER BY t.id DESC", (g.school['id'],))
    sql = ("SELECT a.id, a.score, a.status, a.submitted_at, a.cheat_reason, t.name AS test_name, "
           "u.login_id AS student_id, u.name AS student_name, u.class_id, "
           "EXTRACT(EPOCH FROM (a.submitted_at - a.started_at))::int AS elapsed_seconds "
           "FROM attempts a JOIN tests t ON t.id = a.test_id JOIN users u ON u.id = a.user_id "
           "WHERE a.school_id = %s AND a.status <> 'in_progress'")
    params = [g.school['id']]
    if test_filter:
        sql += ' AND a.test_id = %s'
        params.append(test_filter)
    if class_filter:
        sql += ' AND u.class_id = %s'
        params.append(class_filter)
    sql += ' ORDER BY a.submitted_at DESC LIMIT 1000'
    results = query_all(sql, params)
    return render_template('admin.html', tests=tests, results=results, classes=_classes(),
                           test_filter=test_filter, class_filter=class_filter)


@bp.route('/admin/tests', methods=['POST'])
@staff_required
def upload_test():
    if (r := _expired_redirect()):
        return r
    name = (request.form.get('test_name') or '').strip()[:200]
    target_class = (request.form.get('target_class') or '').strip()[:50]
    try:
        duration = int(request.form.get('duration', 30))
    except ValueError:
        duration = 0
    if not name or not target_class:
        flash('試験名と対象クラスは必須です。', 'danger')
        return redirect(url_for('school.admin_dashboard'))
    if not 1 <= duration <= 600:
        flash('制限時間は1〜600分で入力してください。', 'danger')
        return redirect(url_for('school.admin_dashboard'))
    try:
        text = _read_upload('test_csv')
    except ValueError as e:
        flash(str(e), 'danger')
        return redirect(url_for('school.admin_dashboard'))
    if text is None:
        flash('CSVファイルを選択してください。', 'danger')
        return redirect(url_for('school.admin_dashboard'))

    questions, errors, warnings = parse_test_csv(text)
    if errors:
        shown = errors[:15]
        more = f'（ほか {len(errors) - 15} 件）' if len(errors) > 15 else ''
        flash('CSVにエラーがあるため登録しませんでした。\n' + '\n'.join(shown) + more, 'danger')
        return redirect(url_for('school.admin_dashboard'))

    with db_cursor() as cur:
        cur.execute('INSERT INTO tests (school_id, name, target_class, duration_min, created_by) '
                    'VALUES (%s, %s, %s, %s, %s) RETURNING id',
                    (g.school['id'], name, target_class, duration, g.user['id']))
        test_id = cur.fetchone()['id']
        for q in questions:
            cur.execute('INSERT INTO questions (test_id, q_no, category, question, target, choices, answer, explanation) '
                        'VALUES (%s, %s, %s, %s, %s, %s, %s, %s)',
                        (test_id, q['q_no'], q['category'], q['question'], q['target'],
                         json.dumps(q['choices'], ensure_ascii=False), q['answer'], q['explanation']))
    msg = f'「{name}」を登録しました（{len(questions)}問）。'
    if warnings:
        msg += '\n※確認してください:\n' + '\n'.join(warnings[:10])
    flash(msg, 'warning' if warnings else 'success')
    return redirect(url_for('school.admin_dashboard'))


def _own_test(test_id):
    t = query_one('SELECT * FROM tests WHERE id = %s AND school_id = %s', (test_id, g.school['id']))
    if not t:
        abort(404)
    return t


@bp.route('/admin/tests/<int:test_id>/delete', methods=['POST'])
@staff_required
def delete_test(test_id):
    t = _own_test(test_id)
    with db_cursor() as cur:
        cur.execute('DELETE FROM tests WHERE id = %s AND school_id = %s', (test_id, g.school['id']))
    flash(f'「{t["name"]}」と、その問題・受験結果をすべて削除しました。', 'success')
    return redirect(url_for('school.admin_dashboard'))


@bp.route('/admin/tests/<int:test_id>/publish', methods=['POST'])
@staff_required
def toggle_publish(test_id):
    t = _own_test(test_id)
    with db_cursor() as cur:
        cur.execute('UPDATE tests SET is_published = NOT is_published WHERE id = %s', (test_id,))
    flash(f'「{t["name"]}」を{"非公開" if t["is_published"] else "公開"}にしました。', 'success')
    return redirect(url_for('school.admin_dashboard'))


@bp.route('/admin/results/<int:attempt_id>')
@staff_required
def teacher_view_result(attempt_id):
    res = _load_result(attempt_id)
    if not res:
        abort(404)
    return render_result(res)


@bp.route('/admin/results/<int:attempt_id>/delete', methods=['POST'])
@staff_required
def delete_result(attempt_id):
    with db_cursor() as cur:
        cur.execute('DELETE FROM attempts WHERE id = %s AND school_id = %s', (attempt_id, g.school['id']))
    flash('受験結果を削除しました（失格の場合は再受験できるようになります）。', 'success')
    return redirect(request.referrer if request.referrer and '/admin' in request.referrer
                    else url_for('school.admin_dashboard'))


def _csv_response(rows, filename):
    buf = io.StringIO()
    buf.write('﻿')  # Excelで文字化けしないようBOM付きUTF-8
    w = csv.writer(buf)
    for r in rows:
        w.writerow(r)
    return Response(buf.getvalue(), mimetype='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f"attachment; filename*=UTF-8''{filename}"})


@bp.route('/admin/results.csv')
@staff_required
def export_results():
    params = [g.school['id']]
    sql = ("SELECT u.login_id, u.name, u.class_id, t.name AS test_name, a.score, a.correct_count, a.total_count, "
           "a.status, a.submitted_at, EXTRACT(EPOCH FROM (a.submitted_at - a.started_at))::int AS sec, a.details "
           "FROM attempts a JOIN tests t ON t.id = a.test_id JOIN users u ON u.id = a.user_id "
           "WHERE a.school_id = %s AND a.status <> 'in_progress'")
    test_id = request.args.get('test', type=int)
    if test_id:
        sql += ' AND a.test_id = %s'
        params.append(test_id)
    sql += ' ORDER BY t.name, u.class_id, u.login_id, a.submitted_at'
    rows = [['学籍番号', '氏名', 'クラス', 'テスト名', '得点', '正解数', '問題数', '状態', '提出日時', '所要時間(秒)', '分野別正答率']]
    for r in query_all(sql, params):
        d = r['details'] or {}
        cats = ' / '.join(f'{l}:{s}%' for l, s in zip(d.get('labels', []), d.get('scores', [])))
        rows.append([r['login_id'], r['name'], r['class_id'], r['test_name'], r['score'], r['correct_count'],
                     r['total_count'], '失格' if r['status'] == 'cheated' else '提出済',
                     to_jst(r['submitted_at']), r['sec'], cats])
    return _csv_response(rows, 'results.csv')


SAMPLES = {
    'test': [
        ['test_number', 'test genre', 'test questions', 'target', 'Answer',
         'Answer_1', 'Answer_2', 'Answer_3', 'Answer_4', 'Answer_5', 'Test explanation'],
        ['1', '語句の意味', '次の言葉の意味として最も適切なものを選びなさい。', '几帳面', '2',
         'おおざっぱなこと', '細かいところまできちんとしていること', '気が短いこと', '物静かなこと', '', '「几帳面」は細部まできちんとしている様子。'],
        ['2', '計算', '120円のペンを3本と80円のノートを2冊買いました。合計はいくらですか。', '', '520円',
         '480円', '500円', '520円', '540円', '', '120×3＋80×2＝520円（正解は番号でも選択肢の文字でも書けます）'],
    ],
    'students': [
        ['学籍番号', '氏名', 'クラス', '初期パスワード'],
        ['26401', '山田 太郎', '1A', ''],
        ['26402', 'グエン ヴァン アン', '1A', 'Start2026'],
    ],
}


@bp.route('/admin/samples/<kind>.csv')
@staff_required
def sample_csv(kind):
    if kind not in SAMPLES:
        abort(404)
    return _csv_response(SAMPLES[kind], f'sample_{kind}.csv')


# ---------------------------------------------------------------------
# アカウント管理
# ---------------------------------------------------------------------
@bp.route('/admin/users')
@staff_required
def users():
    class_filter = request.args.get('class') or None
    sql = ("SELECT id, login_id, name, role, class_id, is_active, must_change_password, last_login_at, "
           "(password_hash IS NULL) AS no_password, (locked_until IS NOT NULL AND locked_until > NOW()) AS locked "
           "FROM users WHERE school_id = %s AND role = 'student'")
    params = [g.school['id']]
    if class_filter:
        sql += ' AND class_id = %s'
        params.append(class_filter)
    students = query_all(sql + ' ORDER BY class_id, login_id', params)
    staff = query_all("SELECT id, login_id, name, role, last_login_at, must_change_password, "
                      "(locked_until IS NOT NULL AND locked_until > NOW()) AS locked "
                      "FROM users WHERE school_id = %s AND role <> 'student' ORDER BY role DESC, login_id",
                      (g.school['id'],))
    return render_template('users.html', students=students, staff=staff, classes=_classes(),
                           class_filter=class_filter, role_labels=ROLE_LABELS)


@bp.route('/admin/users/import', methods=['POST'])
@staff_required
def import_students():
    if (r := _expired_redirect()):
        return r
    try:
        text = _read_upload('students_csv')
    except ValueError as e:
        flash(str(e), 'danger')
        return redirect(url_for('school.users'))
    if text is None:
        flash('CSVファイルを選択してください。', 'danger')
        return redirect(url_for('school.users'))
    students, errors = parse_students_csv(text)
    if errors:
        flash('CSVにエラーがあるため登録しませんでした。\n' + '\n'.join(errors[:15]), 'danger')
        return redirect(url_for('school.users'))

    issued, created, updated, skipped = [], 0, 0, []
    with db_cursor() as cur:
        cur.execute('SELECT login_id FROM users WHERE school_id = %s', (g.school['id'],))
        existing_ids = {r['login_id'] for r in cur.fetchall()}
        new_count = sum(1 for s in students if s['login_id'] not in existing_ids)
        room = _student_room(cur)
        if room is not None and new_count > room:
            flash(f'登録できる学生は、あと {room} 名です（今回の新規 {new_count} 名）。'
                  f'現在のプランの上限は {g.school["max_students"]} 名です。', 'danger')
            return redirect(url_for('school.users'))
        for s in students:
            cur.execute('SELECT id, role FROM users WHERE school_id = %s AND login_id = %s',
                        (g.school['id'], s['login_id']))
            existing = cur.fetchone()
            if existing:
                if existing['role'] != 'student':
                    skipped.append(f'{s["login_id"]}（先生・管理者のIDと重複）')
                    continue
                cur.execute('UPDATE users SET name = %s, class_id = %s WHERE id = %s',
                            (s['name'], s['class_id'], existing['id']))
                updated += 1
                continue
            pw = s['password'] or generate_initial_password()
            cur.execute("INSERT INTO users (school_id, login_id, name, role, class_id, password_hash, must_change_password) "
                        "VALUES (%s, %s, %s, 'student', %s, %s, TRUE)",
                        (g.school['id'], s['login_id'], s['name'], s['class_id'], hash_password(pw)))
            created += 1
            issued.append({**s, 'password': pw})
    return render_template('password_issued.html', issued=issued, created=created, updated=updated,
                           skipped=skipped, title='学生CSVの取り込み結果')


@bp.route('/admin/users/create', methods=['POST'])
@staff_required
def create_user():
    if (r := _expired_redirect()):
        return r
    role = request.form.get('role', 'student')
    if role not in ROLE_LABELS:
        abort(400)
    if role != 'student' and g.user['role'] != 'school_admin':
        abort(403)
    login_id = (request.form.get('login_id') or '').strip()
    name = (request.form.get('name') or '').strip()[:100]
    class_id = (request.form.get('class_id') or '').strip()[:50] if role == 'student' else None
    if not LOGIN_ID_RE.match(login_id) or not name or (role == 'student' and not class_id):
        flash('ログインID（半角英数字）・氏名' + ('・クラス' if role == 'student' else '') + 'を正しく入力してください。', 'danger')
        return redirect(url_for('school.users'))
    if query_one('SELECT 1 FROM users WHERE school_id = %s AND login_id = %s', (g.school['id'], login_id)):
        flash(f'ログインID「{login_id}」はすでに使われています。', 'danger')
        return redirect(url_for('school.users'))
    pw = generate_initial_password()
    with db_cursor() as cur:
        if role == 'student' and _student_room(cur) == 0:
            flash(f'学生数が現在のプランの上限（{g.school["max_students"]}名）に達しています。', 'danger')
            return redirect(url_for('school.users'))
        cur.execute('INSERT INTO users (school_id, login_id, name, role, class_id, password_hash, must_change_password) '
                    'VALUES (%s, %s, %s, %s, %s, %s, TRUE)',
                    (g.school['id'], login_id, name, role, class_id, hash_password(pw)))
    return render_template('password_issued.html', title=f'{ROLE_LABELS[role]}アカウントを作成しました',
                           issued=[{'login_id': login_id, 'name': name, 'class_id': class_id or '', 'password': pw}],
                           created=1, updated=0, skipped=[])


def _target_user(user_id):
    u = query_one('SELECT id, login_id, name, role, class_id FROM users WHERE id = %s AND school_id = %s',
                  (user_id, g.school['id']))
    if not u:
        abort(404)
    # 先生は学生のみ操作可。学校管理者は全員操作可。
    if u['role'] != 'student' and g.user['role'] != 'school_admin':
        abort(403)
    return u


@bp.route('/admin/users/<int:user_id>/reset_password', methods=['POST'])
@staff_required
def reset_password(user_id):
    u = _target_user(user_id)
    pw = generate_initial_password()
    with db_cursor() as cur:
        cur.execute('UPDATE users SET password_hash = %s, must_change_password = TRUE, failed_logins = 0, '
                    'locked_until = NULL WHERE id = %s', (hash_password(pw), u['id']))
    return render_template('password_issued.html', title='パスワードを再発行しました',
                           issued=[{**u, 'class_id': u['class_id'] or '', 'password': pw}],
                           created=0, updated=0, skipped=[])


@bp.route('/admin/users/<int:user_id>/delete', methods=['POST'])
@staff_required
def delete_user(user_id):
    u = _target_user(user_id)
    if u['id'] == g.user['id']:
        flash('自分自身のアカウントは削除できません。', 'danger')
        return redirect(url_for('school.users'))
    with db_cursor() as cur:
        if u['role'] == 'school_admin':
            cur.execute("SELECT COUNT(*) AS n FROM users WHERE school_id = %s AND role = 'school_admin'",
                        (g.school['id'],))
            if cur.fetchone()['n'] <= 1:
                flash('学校管理者が1人もいなくなるため削除できません。', 'danger')
                return redirect(url_for('school.users'))
        cur.execute('DELETE FROM users WHERE id = %s', (u['id'],))
    flash(f'{u["name"]}（{u["login_id"]}）を削除しました。', 'success')
    return redirect(url_for('school.users'))


@bp.route('/admin/users/delete_class', methods=['POST'])
@staff_required
def delete_class():
    class_id = (request.form.get('class_id') or '').strip()
    confirm = (request.form.get('confirm') or '').strip()
    if not class_id or confirm != class_id:
        flash('確認のため、削除するクラス名を正しく入力してください。', 'danger')
        return redirect(url_for('school.users'))
    with db_cursor() as cur:
        cur.execute("DELETE FROM users WHERE school_id = %s AND role = 'student' AND class_id = %s",
                    (g.school['id'], class_id))
        n = cur.rowcount
    flash(f'クラス「{class_id}」の学生 {n} 名と受験結果を削除しました。', 'success')
    return redirect(url_for('school.users'))


# ---------------------------------------------------------------------
# 学校設定（学校管理者のみ）
# ---------------------------------------------------------------------
@bp.route('/admin/settings', methods=['GET', 'POST'])
@admin_required
def settings():
    if request.method == 'POST':
        name = (request.form.get('name') or '').strip()[:100]
        color = (request.form.get('theme_color') or '').strip()
        message = (request.form.get('login_message') or '').strip()[:1000]
        if not name or not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
            flash('学校名とテーマカラーを正しく入力してください。', 'danger')
            return redirect(url_for('school.settings'))
        with db_cursor() as cur:
            cur.execute('UPDATE schools SET name = %s, theme_color = %s, login_message = %s, '
                        'ai_comment_enabled = %s, motivation_enabled = %s WHERE id = %s',
                        (name, color.lower(), message, bool(request.form.get('ai_comment_enabled')),
                         bool(request.form.get('motivation_enabled')), g.school['id']))
            if request.form.get('remove_logo'):
                cur.execute('UPDATE schools SET logo = NULL, logo_mime = NULL WHERE id = %s', (g.school['id'],))
            f = request.files.get('logo')
            if f and f.filename:
                data = f.read()
                if f.mimetype not in LOGO_TYPES or len(data) > MAX_LOGO_BYTES:
                    flash('ロゴは PNG / JPEG / WebP、300KB以下にしてください（その他の設定は保存しました）。', 'warning')
                    return redirect(url_for('school.settings'))
                cur.execute('UPDATE schools SET logo = %s, logo_mime = %s WHERE id = %s',
                            (data, f.mimetype, g.school['id']))
        flash('学校設定を保存しました。', 'success')
        return redirect(url_for('school.settings'))
    return render_template('settings.html')


# ---------------------------------------------------------------------
# プラン・お支払い（学校管理者のみ）
# ---------------------------------------------------------------------
@bp.route('/admin/billing')
@admin_required
def billing():
    usage = query_one("SELECT "
                      "(SELECT COUNT(*) FROM users WHERE school_id = %(s)s AND role = 'student') AS students, "
                      "(SELECT COALESCE(SUM(count), 0) FROM ai_usage WHERE school_id = %(s)s "
                      " AND month = date_trunc('month', NOW() AT TIME ZONE 'Asia/Tokyo')::date) AS ai_used",
                      {'s': g.school['id']})
    requests_ = query_all('SELECT * FROM billing_requests WHERE school_id = %s ORDER BY id DESC LIMIT 20',
                          (g.school['id'],))
    contact = query_one('SELECT contact_name, contact_email, contact_phone FROM schools WHERE id = %s',
                        (g.school['id'],))
    return render_template('billing.html', plans=plans.PLANS, usage=usage, requests=requests_, contact=contact,
                           paid_max=plans.PAID_MAX_STUDENTS, paid_ai=plans.PAID_AI_LIMIT, tax=plans.TAX_NOTE)


@bp.route('/admin/billing/request', methods=['POST'])
@admin_required
def billing_request():
    plan = plans.PLAN_BY_KEY.get(request.form.get('plan_key', ''))
    billing_name = (request.form.get('billing_name') or '').strip()[:200]
    note = (request.form.get('note') or '').strip()[:1000]
    contact_name = (request.form.get('contact_name') or '').strip()[:100]
    contact_email = (request.form.get('contact_email') or '').strip()[:254]
    if not plan or not billing_name or not contact_name or not EMAIL_RE.match(contact_email):
        flash('プラン・請求書の宛名・ご担当者名・メールアドレスを正しく入力してください。', 'danger')
        return redirect(url_for('school.billing'))
    with db_cursor() as cur:
        cur.execute("SELECT 1 FROM billing_requests WHERE school_id = %s AND status = 'pending'", (g.school['id'],))
        if cur.fetchone():
            flash('お手続き中のお申し込みがあります。変更する場合はお問い合わせください。', 'warning')
            return redirect(url_for('school.billing'))
        cur.execute('UPDATE schools SET contact_name = %s, contact_email = %s WHERE id = %s',
                    (contact_name, contact_email, g.school['id']))
        cur.execute('INSERT INTO billing_requests (school_id, plan_key, months, amount, billing_name, note, requested_by) '
                    'VALUES (%s, %s, %s, %s, %s, %s, %s)',
                    (g.school['id'], plan['key'], plan['months'], plan['price'], billing_name, note, g.user['id']))
    flash(f'{plan["label"]}（{plan["price"]:,}円・{plans.TAX_NOTE}）のお申し込みを受け付けました。'
          '請求書をご担当者さまのメールアドレスへお送りします。お振込みの確認後、利用期間が延長されます。', 'success')
    return redirect(url_for('school.billing'))
