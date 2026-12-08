# -*- coding: utf-8 -*-
"""旧システム（Render の PostgreSQL）から新DBへデータを移行する。

  python scripts/migrate_from_render.py \
      --old "postgresql://...render.com/..." \
      --new "postgresql://.../spi" \
      --school-code urawa --school-name "〇〇学校" [--dry-run]

・旧DBは「読み取り専用」で接続するので、旧DBのデータは一切変更しない。
・新DBへの書き込みは1トランザクション。途中で失敗したら何も書き込まれない。
・旧 users.role='teacher' → 新 'school_admin'（旧システムでは先生が全権限を持っていたため）
・旧パスワード（SHA-256）はそのまま引き継ぐ。初回ログイン時に安全な方式へ自動で置き換わり、
  旧ルール（urawa+生年月日）は推測されやすいため、全員に初回ログイン時のパスワード変更を求める。
・旧 questions.answer が「選択肢の文字」でも番号に変換する（旧システムで採点されなかった問題も直る）。
"""
import argparse
import json
import os
import re
import sys

import psycopg2
from psycopg2.extras import RealDictCursor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.csv_import import normalize_answer  # noqa: E402

HEX64 = re.compile(r'^[0-9a-f]{64}$')


def columns(cur, table):
    cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s",
                (table,))
    return {r['column_name'] for r in cur.fetchall()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--old', required=True, help='旧DB（Render）の接続URL')
    ap.add_argument('--new', default=os.environ.get('DATABASE_URL'), help='新DBの接続URL（省略時は環境変数 DATABASE_URL）')
    ap.add_argument('--school-code', required=True)
    ap.add_argument('--school-name', required=True)
    ap.add_argument('--dry-run', action='store_true', help='最後に ROLLBACK して何も書き込まない')
    a = ap.parse_args()
    if not a.new:
        sys.exit('--new か 環境変数 DATABASE_URL で新DBを指定してください。')

    old = psycopg2.connect(a.old, cursor_factory=RealDictCursor)
    old.set_session(readonly=True)
    new = psycopg2.connect(a.new, cursor_factory=RealDictCursor)
    oc, nc = old.cursor(), new.cursor()
    report = {}

    # ---------------- 学校 ----------------
    nc.execute('SELECT 1 FROM schools WHERE code = %s', (a.school_code,))
    if nc.fetchone():
        sys.exit(f'学校コード「{a.school_code}」は新DBにすでに存在します。中止しました。')
    # 自校（移行元）は無期限・上限なし
    nc.execute("INSERT INTO schools (code, name, plan) VALUES (%s, %s, 'unlimited') RETURNING id",
               (a.school_code, a.school_name))
    sid = nc.fetchone()['id']

    # ---------------- ユーザー ----------------
    oc.execute('SELECT * FROM users')
    user_map, no_pw, roles = {}, [], {}
    for u in oc.fetchall():
        old_role = (u.get('role') or 'student').strip()
        role = 'school_admin' if old_role == 'teacher' else 'student'
        roles[role] = roles.get(role, 0) + 1
        pw = (u.get('password') or '').strip().lower()
        pw_hash = f'sha256${pw}' if HEX64.match(pw) else None
        if not pw_hash:
            no_pw.append(str(u['id']))
        class_id = (u.get('class_id') or '').strip() or None
        if role != 'student':
            class_id = None
        nc.execute('INSERT INTO users (school_id, login_id, name, role, class_id, password_hash, must_change_password) '
                   'VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id',
                   (sid, str(u['id']).strip(), (u.get('name') or '').strip(), role, class_id, pw_hash, True))
        user_map[str(u['id'])] = nc.fetchone()['id']
    report['ユーザー'] = roles
    report['パスワード未設定（要再発行）'] = no_pw

    # ---------------- テスト ----------------
    tcols = columns(oc, 'tests')
    oc.execute('SELECT * FROM tests ORDER BY id')
    test_map = {}
    for t in oc.fetchall():
        dur = int(t.get('duration') or 30)
        created = t.get('created_at') if 'created_at' in tcols else None
        nc.execute('INSERT INTO tests (school_id, name, target_class, duration_min, created_at) '
                   'VALUES (%s, %s, %s, %s, COALESCE(%s, NOW())) RETURNING id',
                   (sid, t['name'], (t.get('target_class') or '*').strip(), max(1, min(dur, 600)), created))
        test_map[t['id']] = nc.fetchone()['id']
    report['テスト'] = len(test_map)

    # ---------------- 問題 ----------------
    oc.execute('SELECT * FROM questions ORDER BY test_id, q_no')
    q_count, fixed, broken, dup = 0, 0, [], 0
    qid_map = {}
    seen = set()
    for q in oc.fetchall():
        if q['test_id'] not in test_map:
            continue
        key = (q['test_id'], q['q_no'])
        if key in seen:
            dup += 1
            continue
        seen.add(key)
        choices = [(q.get(f'a{i}') or '').strip() for i in range(1, 11)]
        while choices and not choices[-1]:
            choices.pop()
        raw = (q.get('answer') or '').strip()
        ans = normalize_answer(raw, choices)
        if ans is not None and not raw.isdigit():
            fixed += 1
        if ans is None:
            broken.append(f'テストID{q["test_id"]} 問{q["q_no"]}（正解欄: {raw!r}）')
        nc.execute('INSERT INTO questions (test_id, q_no, category, question, target, choices, answer, explanation) '
                   'VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id',
                   (test_map[q['test_id']], q['q_no'], (q.get('category') or '')[:100], q.get('question') or '',
                    q.get('target') or '', json.dumps(choices, ensure_ascii=False), ans, q.get('explanation') or ''))
        qid_map[key] = nc.fetchone()['id']
        q_count += 1
    report['問題'] = q_count
    report['正解欄を文字→番号に変換（旧システムで採点されていなかった問題）'] = fixed
    report['正解が特定できない問題（要確認・採点対象外）'] = broken
    if dup:
        report['重複した問題番号（スキップ）'] = dup

    # ---------------- 結果 ----------------
    rcols = columns(oc, 'results')
    oc.execute('SELECT * FROM results ORDER BY id')
    r_count, orphan = 0, 0
    for r in oc.fetchall():
        uid, tid = user_map.get(str(r['user_id'])), test_map.get(r['test_id'])
        if not uid or not tid:
            orphan += 1
            continue
        try:
            details = json.loads(r['details']) if isinstance(r.get('details'), str) else (r.get('details') or {})
        except ValueError:
            details = {}
        labels = details.get('labels') or []
        score = r.get('score') or 0
        status = 'cheated' if score == 0 and not labels else 'submitted'
        ts = r.get('timestamp')
        elapsed = r.get('elapsed_time') if 'elapsed_time' in rcols else None
        nc.execute("INSERT INTO attempts (school_id, user_id, test_id, status, started_at, deadline_at, submitted_at, "
                   "score, details, comment, cheat_reason) "
                   "VALUES (%s, %s, %s, %s, COALESCE(%s::timestamptz - %s * INTERVAL '1 second', NOW()), "
                   "COALESCE(%s, NOW()), COALESCE(%s, NOW()), %s, %s, %s, %s)",
                   (sid, uid, tid, status, ts, elapsed or 0, ts, ts, score,
                    json.dumps({'labels': labels, 'scores': details.get('scores') or []}, ensure_ascii=False),
                    r.get('comment'), '旧システムで失格' if status == 'cheated' else None))
        r_count += 1
    report['受験結果'] = r_count
    if orphan:
        report['テストまたは学生が削除済みの結果（移行対象外）'] = orphan

    print('=' * 60)
    for k, v in report.items():
        if isinstance(v, list):
            print(f'{k}: {len(v)} 件')
            for x in v[:30]:
                print(f'    - {x}')
            if len(v) > 30:
                print(f'    …ほか {len(v) - 30} 件')
        else:
            print(f'{k}: {v}')
    print('=' * 60)
    if a.dry_run:
        new.rollback()
        print('【dry-run】新DBには何も書き込んでいません。')
    else:
        new.commit()
        print(f'移行完了。ログインURL: /s/{a.school_code}/login')
    old.close()
    new.close()


if __name__ == '__main__':
    main()
