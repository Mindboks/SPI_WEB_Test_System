# -*- coding: utf-8 -*-
"""ローカル確認用のデモデータを作る（本番DBでは絶対に実行しないこと）。

  APP_ENV=development DATABASE_URL=postgresql://.../spi_demo python scripts/seed_demo.py

既存テーブルを削除して作り直す。
"""
import datetime
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.csv_import import grade  # noqa: E402
from core.db import apply_schema, db_cursor  # noqa: E402
from core.security import hash_password  # noqa: E402

if os.environ.get('APP_ENV') != 'development':
    sys.exit('安全のため APP_ENV=development のときだけ実行できます。')

PW = 'demo1234'
QUESTIONS = [
    ('語句の意味', '「几帳面」の意味として最も適切なものはどれですか。', ['おおざっぱなこと', '細かいところまできちんとしていること', '気が短いこと', '物静かなこと'], 2),
    ('語句の意味', '「謙虚」の意味として最も適切なものはどれですか。', ['ひかえめで素直なこと', '自信に満ちていること', '口数が多いこと', 'おこりっぽいこと'], 1),
    ('計算', '120円のペンを3本と80円のノートを2冊買いました。合計はいくらですか。', ['480円', '500円', '520円', '540円'], 3),
    ('計算', '定価2,000円の品物を2割引で買いました。支払った金額はいくらですか。', ['1,400円', '1,600円', '1,800円', '1,900円'], 2),
    ('計算', '時速60kmで2時間30分走ると、何km進みますか。', ['120km', '135km', '150km', '180km'], 3),
    ('推論', 'AはBより背が高く、CはAより背が高い。いちばん背が低いのは誰ですか。', ['A', 'B', 'C', 'わからない'], 2),
    ('推論', '月曜日の3日後は何曜日ですか。', ['水曜日', '木曜日', '金曜日', '土曜日'], 2),
    ('文章理解', '「本日は雨のため、体育祭を延期します」という連絡の内容として正しいものはどれですか。', ['体育祭は中止になった', '体育祭は別の日に行う', '体育祭は雨でも行う', '体育祭は室内で行う'], 2),
    ('文章理解', '「〆切は金曜17時厳守」の意味として正しいものはどれですか。', ['金曜17時までに必ず提出する', '金曜17時から受付を始める', '金曜17時以降でもよい', '金曜は提出できない'], 1),
    ('表とグラフ', 'ある店の売上は4月100万円、5月120万円でした。5月は4月の何%増ですか。', ['10%', '15%', '20%', '25%'], 3),
]
STUDENTS = [('26401', '山田 太郎', '1A'), ('26402', '佐藤 花子', '1A'), ('26403', 'グエン ヴァン アン', '1A'),
            ('26404', '鈴木 一郎', '1A'), ('26405', 'リ ミン', '1A'), ('26411', '高橋 さくら', '1B'),
            ('26412', 'チャン ティ ラン', '1B'), ('26413', '伊藤 健', '1B')]


def main():
    with db_cursor() as cur:
        cur.execute('DROP TABLE IF EXISTS ai_usage, billing_requests, attempts, questions, tests, users, schools CASCADE')
    apply_schema()
    rnd = random.Random(7)
    h = hash_password(PW)
    with db_cursor() as cur:
        cur.execute("INSERT INTO users (login_id, name, role, password_hash, must_change_password) "
                    "VALUES ('owner', '運営者', 'superadmin', %s, FALSE)", (h,))
        cur.execute("INSERT INTO schools (code, name, theme_color, login_message, plan) VALUES "
                    "('h111310700041', '浦和専門学校', '#0d6efd', 'ログインIDは学籍番号です。初期パスワードは担任の先生から配布されます。', "
                    "'unlimited') RETURNING id")
        sid = cur.fetchone()['id']
        cur.execute("INSERT INTO schools (code, name, theme_color, plan, expires_at, max_students, ai_monthly_limit, "
                    "contact_name, contact_email) VALUES ('sample-high', 'サンプル高等学校', '#16a34a', 'trial', "
                    "NOW() + INTERVAL '12 days', 30, 100, '見本 次郎', 'sample@example.com') RETURNING id")
        sample_id = cur.fetchone()['id']
        cur.execute("INSERT INTO users (school_id, login_id, name, role, password_hash, must_change_password) "
                    "VALUES (%s, 'admin', '見本 次郎', 'school_admin', %s, FALSE)", (sample_id, h))
        cur.execute("INSERT INTO billing_requests (school_id, plan_key, months, amount, billing_name) "
                    "VALUES (%s, '12m', 12, 98000, 'サンプル高等学校 御中')", (sample_id,))
        cur.execute("INSERT INTO users (school_id, login_id, name, role, password_hash, must_change_password) VALUES "
                    "(%s, 'admin', '管理 太郎', 'school_admin', %s, FALSE), (%s, 'teacher01', '先生 花子', 'teacher', %s, FALSE)",
                    (sid, h, sid, h))
        cur.execute("SELECT id FROM users WHERE login_id = 'admin'")
        admin_id = cur.fetchone()['id']
        uids = {}
        for login_id, name, cls in STUDENTS:
            cur.execute("INSERT INTO users (school_id, login_id, name, role, class_id, password_hash, must_change_password) "
                        "VALUES (%s, %s, %s, 'student', %s, %s, FALSE) RETURNING id", (sid, login_id, name, cls, h))
            uids[login_id] = (cur.fetchone()['id'], cls)

        for tname, target in [('第1回 基礎力テスト', '*'), ('第2回 基礎力テスト（1Aのみ）', '1A')]:
            cur.execute("INSERT INTO tests (school_id, name, target_class, duration_min, created_by) "
                        "VALUES (%s, %s, %s, 15, %s) RETURNING id", (sid, tname, target, admin_id))
            tid = cur.fetchone()['id']
            qrows = []
            for n, (cat, q, ch, ans) in enumerate(QUESTIONS, start=1):
                cur.execute("INSERT INTO questions (test_id, q_no, category, question, choices, answer) "
                            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id, category, answer",
                            (tid, n, cat, q, json.dumps(ch, ensure_ascii=False), ans))
                qrows.append(cur.fetchone())
            if target != '*':
                continue
            # 第1回は一部の学生が受験済み（26401 は未受験のまま。実際に受験を試せるように）
            for login_id, (uid, _) in list(uids.items())[1:6]:
                answers = {str(q['id']): str(q['answer'] if rnd.random() < 0.7 else rnd.randint(1, 4)) for q in qrows}
                r = grade(qrows, answers)
                done = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=rnd.randint(0, 5), minutes=rnd.randint(0, 600))
                took = datetime.timedelta(seconds=rnd.randint(300, 840))
                cur.execute("INSERT INTO attempts (school_id, user_id, test_id, status, question_order, answers, started_at, "
                            "deadline_at, submitted_at, score, correct_count, total_count, details) "
                            "VALUES (%s, %s, %s, 'submitted', %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                            (sid, uid, tid, json.dumps([q['id'] for q in qrows]), json.dumps(answers), done - took,
                             done - took + datetime.timedelta(minutes=15), done, r['score'], r['correct'], r['total'],
                             json.dumps(r['details'], ensure_ascii=False)))
            uid, _ = uids['26413']
            cur.execute("INSERT INTO attempts (school_id, user_id, test_id, status, started_at, deadline_at, submitted_at, "
                        "score, correct_count, total_count, details, cheat_reason) VALUES "
                        "(%s, %s, %s, 'cheated', NOW() - INTERVAL '1 day', NOW(), NOW() - INTERVAL '1 day', 0, 0, 10, %s, "
                        "'全画面が解除されました')", (sid, uid, tid, json.dumps({'labels': [], 'scores': []})))
    print('デモデータを作成しました（パスワードは全員 demo1234）')


if __name__ == '__main__':
    main()
