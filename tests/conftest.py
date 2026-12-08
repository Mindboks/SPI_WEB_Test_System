# -*- coding: utf-8 -*-
"""テスト用設定。TEST_DATABASE_URL のDBを毎回作り直して使う（本番DBには絶対に向けないこと）。"""
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

TEST_DB = os.environ.get('TEST_DATABASE_URL')
if not TEST_DB:
    pytest.skip('TEST_DATABASE_URL が未設定のためスキップ', allow_module_level=True)
os.environ['DATABASE_URL'] = TEST_DB
os.environ['APP_ENV'] = 'development'
os.environ.pop('GEMINI_API_KEY', None)
os.environ.pop('GOOGLE_API_KEY', None)

from app import app as flask_app  # noqa: E402
from core.db import apply_schema, db_cursor  # noqa: E402
from core.security import hash_password  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    with db_cursor() as cur:
        cur.execute('DROP TABLE IF EXISTS ai_usage, billing_requests, attempts, questions, tests, users, schools CASCADE')
    apply_schema()
    yield


@pytest.fixture
def app():
    flask_app.config['TESTING'] = True
    return flask_app


def make_school(code='alpha', name='アルファ学校', plan='unlimited'):
    with db_cursor() as cur:
        cur.execute("INSERT INTO schools (code, name, plan, expires_at) VALUES (%s, %s, %s, "
                    "CASE WHEN %s = 'unlimited' THEN NULL ELSE NOW() + INTERVAL '30 days' END) RETURNING id",
                    (code, name, plan, plan))
        return cur.fetchone()['id']


def make_user(school_id, login_id, role='student', class_id='1A', password='Password123', must_change=False):
    with db_cursor() as cur:
        cur.execute('INSERT INTO users (school_id, login_id, name, role, class_id, password_hash, must_change_password) '
                    'VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id',
                    (school_id, login_id, f'{login_id}さん', role, class_id if role == 'student' else None,
                     hash_password(password), must_change))
        return cur.fetchone()['id']


class Client:
    """CSRFトークンを自動で付けるテスト用クライアント。"""

    def __init__(self, app):
        self.c = app.test_client()

    def token(self):
        with self.c.session_transaction() as s:
            if '_csrf' not in s:
                s['_csrf'] = 'test-token'
            return s['_csrf']

    def get(self, *a, **k):
        return self.c.get(*a, **k)

    def post(self, url, data=None, json=None, **k):
        tok = self.token()
        if json is not None:
            return self.c.post(url, json=json, headers={'X-CSRF-Token': tok}, **k)
        data = dict(data or {})
        data.setdefault('csrf_token', tok)
        return self.c.post(url, data=data, **k)

    def login(self, code, login_id, password='Password123'):
        return self.post(f'/s/{code}/login', {'login_id': login_id, 'password': password})


@pytest.fixture
def client(app):
    return Client(app)


@pytest.fixture
def new_client(app):
    return lambda: Client(app)


def extract(pattern, html):
    m = re.search(pattern, html)
    return m.group(1) if m else None
