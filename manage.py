# -*- coding: utf-8 -*-
"""管理コマンド

  python manage.py init-db                 … テーブル作成（何度実行しても安全）
  python manage.py create-superadmin <ID>  … 運営者アカウント作成（パスワードは対話入力）
  python manage.py create-school <code> <学校名> <管理者ID> <管理者名>
"""
import getpass
import sys

from core.db import apply_schema, db_cursor
from core.security import generate_initial_password, hash_password, password_problem


def init_db():
    apply_schema()
    print('テーブルを作成しました（既存のテーブルはそのままです）。')


def create_superadmin(login_id):
    pw = getpass.getpass('パスワード: ')
    if pw != getpass.getpass('パスワード（確認）: '):
        sys.exit('パスワードが一致しません。')
    problem = password_problem(pw, login_id)
    if problem or len(pw) < 12:
        sys.exit(problem or '運営者のパスワードは12文字以上にしてください。')
    with db_cursor() as cur:
        cur.execute("INSERT INTO users (school_id, login_id, name, role, password_hash, must_change_password) "
                    "VALUES (NULL, %s, %s, 'superadmin', %s, FALSE) "
                    "ON CONFLICT (login_id) WHERE school_id IS NULL DO UPDATE SET password_hash = EXCLUDED.password_hash",
                    (login_id, login_id, hash_password(pw)))
    print(f'運営者「{login_id}」を登録しました。 /platform/login からログインできます。')


def create_school(code, name, admin_id, admin_name):
    pw = generate_initial_password()
    with db_cursor() as cur:
        # 運営者がコマンドで作る学校は無期限（無料体験にする場合は運営者画面から作成）
        cur.execute("INSERT INTO schools (code, name, plan) VALUES (%s, %s, 'unlimited') RETURNING id",
                    (code.lower(), name))
        sid = cur.fetchone()['id']
        cur.execute("INSERT INTO users (school_id, login_id, name, role, password_hash, must_change_password) "
                    "VALUES (%s, %s, %s, 'school_admin', %s, TRUE)", (sid, admin_id, admin_name, hash_password(pw)))
    print(f'学校「{name}」を作成しました。 URL: /s/{code.lower()}/login')
    print(f'  学校管理者ID: {admin_id}  初期パスワード: {pw}  （初回ログイン時に変更が必要です）')


if __name__ == '__main__':
    args = sys.argv[1:]
    if args[:1] == ['init-db']:
        init_db()
    elif args[:1] == ['create-superadmin'] and len(args) == 2:
        create_superadmin(args[1])
    elif args[:1] == ['create-school'] and len(args) == 5:
        create_school(*args[1:])
    else:
        print(__doc__)
        sys.exit(1)
