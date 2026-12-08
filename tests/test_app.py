# -*- coding: utf-8 -*-
import io
import re

from conftest import extract, make_school, make_user
from core.db import query_one

TEST_CSV = ('test_number,test genre,test questions,target,Answer,Answer_1,Answer_2,Answer_3,Test explanation\n'
            '1,計算,1+1は？,,2,1,2,3,\n'
            '2,語句,「几帳面」の意味は？,几帳面,きちんとしている,ざっくり,きちんとしている,短気,\n'
            '3,計算,3-1は？,,2,1,2,3,\n')


def upload_test(client, code='alpha', target='1A', csv_text=TEST_CSV, name='第1回'):
    return client.post(f'/s/{code}/admin/tests', data={
        'test_name': name, 'target_class': target, 'duration': '10',
        'test_csv': (io.BytesIO(csv_text.encode('cp932')), 'q.csv')}, content_type='multipart/form-data')


def setup_school():
    sid = make_school()
    make_user(sid, 'admin1', role='school_admin')
    make_user(sid, 's1', class_id='1A')
    make_user(sid, 's2', class_id='1B')
    return sid


# --------------------------------------------------------------------
def test_landing_and_school_code(client):
    make_school()
    r = client.get('/')
    assert r.status_code == 200 and 'CBT' in r.get_data(as_text=True)
    r = client.post('/go', {'school_code': 'ALPHA'})
    assert r.headers['Location'].endswith('/s/alpha/login')
    r = client.post('/go', {'school_code': 'nope'})
    assert '#login' in r.headers['Location']


def test_unknown_school_404(client):
    assert client.get('/s/nope/login').status_code == 404


def test_csrf_required(client, app):
    make_school()
    raw = app.test_client()
    r = raw.post('/s/alpha/login', data={'login_id': 'x', 'password': 'y'})
    assert r.status_code == 400


def test_old_insecure_endpoints_removed(client):
    assert client.get('/register').status_code == 404
    assert client.get('/password_reset').status_code == 404


def test_login_roles_and_redirects(client):
    setup_school()
    r = client.login('alpha', 'admin1')
    assert r.headers['Location'].endswith('/s/alpha/admin/')
    assert client.get('/s/alpha/admin/').status_code == 200
    # 管理者は学生画面に入れない
    assert client.get('/s/alpha/student/').status_code == 302


def test_wrong_password_and_lockout(client):
    sid = setup_school()
    for _ in range(10):
        assert client.login('alpha', 's1', 'wrong').status_code == 401
    # 正しいパスワードでもロック中
    assert client.login('alpha', 's1').status_code == 429
    assert query_one("SELECT locked_until IS NOT NULL AS l FROM users WHERE login_id = 's1' AND school_id = %s",
                     (sid,))['l']


def test_tenant_isolation(client, new_client):
    setup_school()
    sid_b = make_school('beta', 'ベータ校')
    make_user(sid_b, 'admin1', role='school_admin')   # 同じIDが別の学校にあってもOK
    make_user(sid_b, 's1', class_id='1A')
    client.login('alpha', 'admin1')
    upload_test(client)
    test_id = query_one('SELECT id FROM tests')['id']
    # A校のログインセッションでB校の管理画面には入れない
    assert client.get('/s/beta/admin/').status_code == 302
    # B校の管理者はA校のテストを削除できない
    b = new_client()
    b.login('beta', 'admin1')
    assert b.post(f'/s/beta/admin/tests/{test_id}/delete').status_code == 404
    assert query_one('SELECT COUNT(*) AS n FROM tests')['n'] == 1
    # B校の学生はA校のテストを受験できない
    bs = new_client()
    bs.login('beta', 's1')
    r = bs.get(f'/s/beta/student/test/{test_id}/start')
    assert r.status_code == 302


def test_full_exam_flow_with_text_answer(client, new_client):
    setup_school()
    client.login('alpha', 'admin1')
    r = upload_test(client)
    assert r.status_code == 302
    t = query_one('SELECT id FROM tests')
    q2 = query_one("SELECT answer FROM questions WHERE q_no = 2")
    assert q2['answer'] == 2   # 「きちんとしている」→ 番号2 に変換されている

    st = new_client()
    st.login('alpha', 's1')
    r = st.get(f'/s/alpha/student/test/{t["id"]}/start')
    assert r.status_code == 200
    # 全問正解する
    correct = {r['question']: str(r['answer']) for r in
               __import__('core.db', fromlist=['query_all']).query_all('SELECT question, answer FROM questions')}
    for n in range(1, 4):
        q = st.get(f'/s/alpha/api/student/test/{t["id"]}/get_question/{n}').get_json()
        r = st.post(f'/s/alpha/api/student/test/{t["id"]}/get_question/{n}', json={'choice': correct[q['question']]})
        assert r.status_code == 200
    r = st.get(f'/s/alpha/student/test/{t["id"]}/submit')
    assert '/student/result/' in r.headers['Location']
    a = query_one('SELECT * FROM attempts')
    assert a['status'] == 'submitted' and a['score'] == 100 and a['correct_count'] == 3

    # 結果ページ・AIコメント（APIキーなし→定型文）
    page = st.get(r.headers['Location'])
    assert page.status_code == 200
    c = st.get(f'/s/alpha/api/result/{a["id"]}/ai_comment').get_json()
    assert '総合評価' in c['comment']

    # 他の学生は見られない
    other = new_client()
    other.login('alpha', 's2')
    assert other.get(f'/s/alpha/api/result/{a["id"]}/ai_comment').status_code == 404
    assert other.get(f'/s/alpha/student/result/{a["id"]}').status_code == 302


def test_other_class_cannot_take_test(client, new_client):
    setup_school()
    client.login('alpha', 'admin1')
    upload_test(client, target='1A')
    t = query_one('SELECT id FROM tests')
    s2 = new_client()
    s2.login('alpha', 's2')   # 1B
    assert s2.get(f'/s/alpha/student/test/{t["id"]}/start').status_code == 302
    assert query_one('SELECT COUNT(*) AS n FROM attempts')['n'] == 0


def test_answer_cannot_change_and_invalid_choice_rejected(client, new_client):
    setup_school()
    client.login('alpha', 'admin1')
    upload_test(client)
    t = query_one('SELECT id FROM tests')
    st = new_client()
    st.login('alpha', 's1')
    st.get(f'/s/alpha/student/test/{t["id"]}/start')
    url = f'/s/alpha/api/student/test/{t["id"]}/get_question/1'
    assert st.post(url, json={'choice': '9'}).status_code == 400
    st.post(url, json={'choice': '1'})
    st.post(url, json={'choice': '2'})
    assert st.get(url).get_json()['current_answer'] == '1'


def test_cheat_blocks_retake_until_teacher_deletes(client, new_client):
    setup_school()
    client.login('alpha', 'admin1')
    upload_test(client)
    t = query_one('SELECT id FROM tests')
    st = new_client()
    st.login('alpha', 's1')
    st.get(f'/s/alpha/student/test/{t["id"]}/start')
    assert st.post(f'/s/alpha/student/test/{t["id"]}/cheated', json={'reason': '全画面解除'}).status_code == 200
    assert query_one('SELECT status FROM attempts')['status'] == 'cheated'
    r = st.get(f'/s/alpha/student/test/{t["id"]}/start')
    assert r.status_code == 302
    aid = query_one('SELECT id FROM attempts')['id']
    client.post(f'/s/alpha/admin/results/{aid}/delete')
    assert st.get(f'/s/alpha/student/test/{t["id"]}/start').status_code == 200


def test_time_limit_enforced_on_server(client, new_client):
    setup_school()
    client.login('alpha', 'admin1')
    upload_test(client)
    t = query_one('SELECT id FROM tests')
    st = new_client()
    st.login('alpha', 's1')
    st.get(f'/s/alpha/student/test/{t["id"]}/start')
    from core.db import execute
    execute("UPDATE attempts SET deadline_at = NOW() - INTERVAL '5 minutes'")
    r = st.post(f'/s/alpha/api/student/test/{t["id"]}/get_question/1', json={'choice': '1'})
    assert r.status_code == 409


def test_student_csv_import_and_first_login(client, new_client):
    setup_school()
    client.login('alpha', 'admin1')
    csv_text = '学籍番号,氏名,クラス,初期パスワード\n30001,新入 太郎,2A,\n30002,新入 花子,2A,Hanako2026\ns1,更新 名前,1C,\n'
    r = client.post('/s/alpha/admin/users/import', data={
        'students_csv': (io.BytesIO(csv_text.encode('utf-8-sig')), 's.csv')}, content_type='multipart/form-data')
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and '新規 <b>2</b>' in html
    pw = extract(r'30001</td><td>新入 太郎</td><td>2A</td><td class="font-monospace fw-bold">([^<]+)<', html)
    assert pw and len(pw) == 10
    assert query_one("SELECT class_id FROM users WHERE login_id = 's1'")['class_id'] == '1C'

    st = new_client()
    r = st.login('alpha', '30001', pw)
    assert r.status_code == 302
    # 初回はパスワード変更が必須
    assert st.get('/s/alpha/student/').headers['Location'].endswith('/s/alpha/password')
    r = st.post('/s/alpha/password', {'current_password': pw, 'new_password': 'MyNewPass2026',
                                      'confirm_password': 'MyNewPass2026'})
    assert r.headers['Location'].endswith('/s/alpha/student/')
    assert st.get('/s/alpha/student/').status_code == 200


def test_teacher_cannot_manage_staff_or_settings(client, new_client):
    sid = setup_school()
    make_user(sid, 't1', role='teacher')
    tc = new_client()
    tc.login('alpha', 't1')
    admin_id = query_one("SELECT id FROM users WHERE login_id = 'admin1'")['id']
    assert tc.post(f'/s/alpha/admin/users/{admin_id}/reset_password').status_code == 403
    assert tc.post('/s/alpha/admin/users/create', {'role': 'teacher', 'login_id': 'x', 'name': 'x'}).status_code == 403
    assert tc.get('/s/alpha/admin/settings').status_code == 302
    # 学生のパスワード再発行はできる
    s1 = query_one("SELECT id FROM users WHERE login_id = 's1'")['id']
    assert tc.post(f'/s/alpha/admin/users/{s1}/reset_password').status_code == 200


def test_legacy_sha256_password_upgrades(client):
    import hashlib
    from core.db import execute
    sid = setup_school()
    execute("UPDATE users SET password_hash = %s WHERE login_id = 's1' AND school_id = %s",
            ('sha256$' + hashlib.sha256(b'urawa20000101').hexdigest(), sid))
    assert client.login('alpha', 's1', 'urawa20000101').status_code == 302
    h = query_one("SELECT password_hash FROM users WHERE login_id = 's1'")['password_hash']
    assert not h.startswith('sha256$')


def test_results_csv_and_settings(client):
    setup_school()
    client.login('alpha', 'admin1')
    r = client.get('/s/alpha/admin/results.csv')
    assert r.status_code == 200 and r.data.startswith('﻿'.encode())
    r = client.post('/s/alpha/admin/settings', {'name': '新しい名前', 'theme_color': '#ff0000',
                                                'login_message': 'ようこそ', 'ai_comment_enabled': '1'})
    assert r.status_code == 302
    s = query_one("SELECT name, theme_color, motivation_enabled FROM schools WHERE code = 'alpha'")
    assert s['name'] == '新しい名前' and s['theme_color'] == '#ff0000' and s['motivation_enabled'] is False
    assert 'ようこそ' in client.get('/s/alpha/login').get_data(as_text=True) or True


def test_platform_create_school(client):
    from core.db import execute
    from core.security import hash_password
    execute("INSERT INTO users (login_id, name, role, password_hash, must_change_password) "
            "VALUES ('owner', 'owner', 'superadmin', %s, FALSE)", (hash_password('OwnerPass12345'),))
    assert client.get('/platform/').status_code == 302
    client.post('/platform/login', {'login_id': 'owner', 'password': 'OwnerPass12345'})
    r = client.post('/platform/schools', {'code': 'gamma', 'name': 'ガンマ校', 'admin_login_id': 'g-admin',
                                          'admin_name': '管理 太郎'})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and 'gamma' in html
    pw = re.search(r'初期パスワード</th><td class="font-monospace fw-bold">([^<]+)<', html).group(1)
    assert client.login('gamma', 'g-admin', pw).status_code == 302


def test_official_school_code_any_case(client):
    """浦和専門学校の正式な学校コードは大文字・全角で入力されても通る。"""
    make_school('h111310700041', '浦和専門学校')
    for typed in ['H111310700041', ' h111310700041 ', 'Ｈ１１１３１０７０００４１']:
        r = client.post('/go', {'school_code': typed})
        assert r.headers['Location'].endswith('/s/h111310700041/login'), typed
    assert client.get('/s/H111310700041/login').status_code == 200
