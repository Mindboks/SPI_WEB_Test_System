# -*- coding: utf-8 -*-
import io
import time

from conftest import make_school, make_user
from core import ai, plans
from core.db import execute, query_one
from core.security import hash_password

SIGNUP = {'school_name': 'テスト高校', 'code': 'Test-High', 'contact_name': '山田 先生',
          'contact_email': 'yamada@example.com', 'contact_phone': '', 'admin_login_id': 'admin',
          'password': 'SecurePass2026', 'password_confirm': 'SecurePass2026', 'agree': '1'}


def do_signup(client, **over):
    client.get('/signup')
    with client.c.session_transaction() as s:
        s['signup_ts'] = time.time() - 10
    return client.post('/signup', {**SIGNUP, **over})


def test_public_pages_render(client):
    for url in ['/', '/pricing', '/signup', '/terms', '/privacy', '/legal']:
        r = client.get(url)
        assert r.status_code == 200, url
    html = client.get('/pricing').get_data(as_text=True)
    assert '98,000' in html and '9,800' in html


def test_signup_creates_trial_school_and_logs_in(client):
    r = do_signup(client)
    assert r.status_code == 302 and r.headers['Location'].endswith('/s/test-high/admin/')
    s = query_one("SELECT * FROM schools WHERE code = 'test-high'")
    assert s['plan'] == 'trial' and s['max_students'] == plans.TRIAL_MAX_STUDENTS
    assert s['contact_email'] == 'yamada@example.com'
    page = client.get('/s/test-high/admin/').get_data(as_text=True)
    assert '無料体験中' in page


def test_signup_validation_and_bot_protection(client):
    assert do_signup(client, agree='').status_code == 400
    assert do_signup(client, password_confirm='x').status_code == 400
    assert do_signup(client, website='http://spam').status_code == 400
    # 入力時間が短すぎる（ボット）
    client.get('/signup')
    assert client.post('/signup', SIGNUP).status_code == 400
    assert query_one('SELECT COUNT(*) AS n FROM schools')['n'] == 0
    # 学校コード重複
    make_school('test-high')
    assert do_signup(client).status_code == 400


def test_signup_ip_limit(client):
    for i in range(3):
        assert do_signup(client, code=f'school-{i}', admin_login_id='a').status_code == 302
    assert do_signup(client, code='school-x').status_code == 400


def test_expired_school_blocks_exam_and_uploads(client, new_client):
    sid = make_school('old', plan='trial')
    make_user(sid, 'admin1', role='school_admin')
    make_user(sid, 's1')
    client.login('old', 'admin1')
    with __import__('core.db', fromlist=['db_cursor']).db_cursor() as cur:
        cur.execute("INSERT INTO tests (school_id, name, target_class) VALUES (%s, 't', '*') RETURNING id", (sid,))
        tid = cur.fetchone()['id']
        cur.execute("INSERT INTO questions (test_id, q_no, choices, answer) VALUES (%s, 1, '[\"a\",\"b\"]', 1)", (tid,))
    execute("UPDATE schools SET expires_at = NOW() - INTERVAL '1 day' WHERE id = %s", (sid,))
    st = new_client()
    st.login('old', 's1')
    r = st.get(f'/s/old/student/test/{tid}/start')
    assert r.status_code == 302
    assert query_one('SELECT COUNT(*) AS n FROM attempts')['n'] == 0
    r = client.post('/s/old/admin/tests', data={'test_name': 'x', 'target_class': '*', 'duration': '10',
                                                'test_csv': (io.BytesIO(b'a'), 'q.csv')}, content_type='multipart/form-data')
    assert r.headers['Location'].endswith('/s/old/admin/billing')
    # 結果の閲覧・CSV出力はできる
    assert client.get('/s/old/admin/').status_code == 200
    assert client.get('/s/old/admin/results.csv').status_code == 200


def test_student_limit(client):
    sid = make_school('cap', plan='trial')
    execute('UPDATE schools SET max_students = 2 WHERE id = %s', (sid,))
    make_user(sid, 'admin1', role='school_admin')
    make_user(sid, 's1')
    client.login('cap', 'admin1')
    csv_text = '学籍番号,氏名,クラス\ns1,既存,1A\nn1,新1,1A\nn2,新2,1A\n'
    client.post('/s/cap/admin/users/import', data={'students_csv': (io.BytesIO(csv_text.encode()), 's.csv')},
                content_type='multipart/form-data')
    assert query_one("SELECT COUNT(*) AS n FROM users WHERE role = 'student'")['n'] == 1
    csv_text = '学籍番号,氏名,クラス\ns1,既存,1A\nn1,新1,1A\n'
    client.post('/s/cap/admin/users/import', data={'students_csv': (io.BytesIO(csv_text.encode()), 's.csv')},
                content_type='multipart/form-data')
    assert query_one("SELECT COUNT(*) AS n FROM users WHERE role = 'student'")['n'] == 2


def test_billing_request_and_platform_approval(client, new_client):
    do_signup(client)
    assert client.get('/s/test-high/admin/billing').status_code == 200
    r = client.post('/s/test-high/admin/billing/request', {'plan_key': '6m', 'billing_name': 'テスト高校 御中',
                                                          'contact_name': '山田', 'contact_email': 'y@example.com'})
    assert r.status_code == 302
    req = query_one('SELECT * FROM billing_requests')
    assert req['amount'] == 52_800 and req['status'] == 'pending'
    # 二重申し込みは不可
    client.post('/s/test-high/admin/billing/request', {'plan_key': '1m', 'billing_name': 'x',
                                                      'contact_name': 'x', 'contact_email': 'y@example.com'})
    assert query_one('SELECT COUNT(*) AS n FROM billing_requests')['n'] == 1

    execute("INSERT INTO users (login_id, name, role, password_hash, must_change_password) "
            "VALUES ('owner', 'owner', 'superadmin', %s, FALSE)", (hash_password('OwnerPass12345'),))
    op = new_client()
    op.post('/platform/login', {'login_id': 'owner', 'password': 'OwnerPass12345'})
    assert '入金待ち' in op.get('/platform/').get_data(as_text=True)
    op.post(f'/platform/billing/{req["id"]}/paid')
    s = query_one("SELECT *, expires_at > NOW() + INTERVAL '6 months' AS long FROM schools WHERE code = 'test-high'")
    assert s['plan'] == 'paid' and s['long'] and s['max_students'] == plans.PAID_MAX_STUDENTS
    assert query_one('SELECT status FROM billing_requests')['status'] == 'paid'


def test_teacher_cannot_open_billing(client):
    sid = make_school()
    make_user(sid, 't1', role='teacher')
    client.login('alpha', 't1')
    assert client.get('/s/alpha/admin/billing').status_code == 302


def test_ai_monthly_limit(client, monkeypatch, app):
    sid = make_school()
    execute('UPDATE schools SET ai_monthly_limit = 2 WHERE id = %s', (sid,))
    monkeypatch.setattr(ai, 'available', lambda: True)
    from flask import g
    from views.student import consume_ai
    with app.test_request_context():
        g.school = query_one('SELECT * FROM schools WHERE id = %s', (sid,))
        assert [consume_ai() for _ in range(4)] == [True, True, False, False]
    assert query_one('SELECT count FROM ai_usage')['count'] == 2


def test_plan_prices():
    p = plans.PLAN_BY_KEY
    assert p['12m']['saving'] == 9_800 * 12 - 98_000
    assert all(x['per_month'] <= 9_800 for x in plans.PLANS)
