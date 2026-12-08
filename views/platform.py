# -*- coding: utf-8 -*-
"""運営者（superadmin）画面: 学校の追加・停止。 /platform/..."""
import re

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for

from core.csv_import import LOGIN_ID_RE
from core.db import db_cursor, query_all, query_one
from core.security import (generate_initial_password, hash_password, superadmin_required,
                           verify_password)

bp = Blueprint('platform', __name__, url_prefix='/platform')

CODE_RE = re.compile(r'^[a-z0-9][a-z0-9-]{1,31}$')
RESERVED_CODES = {'admin', 'api', 'static', 'platform', 'login', 'www'}


@bp.before_request
def _load_platform_user():
    g.platform_user = None
    if session.get('uid') and session.get('sid') is None and session.get('role') == 'superadmin':
        g.platform_user = query_one("SELECT id, login_id, name FROM users WHERE id = %s AND role = 'superadmin' "
                                    'AND is_active', (session['uid'],))


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        login_id = (request.form.get('login_id') or '').strip()
        u = query_one("SELECT id, password_hash, failed_logins, "
                      "(locked_until IS NOT NULL AND locked_until > NOW()) AS locked "
                      "FROM users WHERE school_id IS NULL AND role = 'superadmin' "
                      'AND login_id = %s AND is_active', (login_id,))
        ok, _ = verify_password(u['password_hash'] if u else None, request.form.get('password') or '')
        if u and u['locked']:
            ok = False
        elif u and not ok:
            with db_cursor() as cur:
                if u['failed_logins'] + 1 >= 5:
                    cur.execute("UPDATE users SET failed_logins = 0, locked_until = NOW() + INTERVAL '30 minutes' "
                                'WHERE id = %s', (u['id'],))
                else:
                    cur.execute('UPDATE users SET failed_logins = failed_logins + 1 WHERE id = %s', (u['id'],))
        if ok:
            with db_cursor() as cur:
                cur.execute('UPDATE users SET failed_logins = 0, last_login_at = NOW() WHERE id = %s', (u['id'],))
            session.clear()
            session.update({'uid': u['id'], 'sid': None, 'role': 'superadmin'})
            return redirect(url_for('platform.dashboard'))
        flash('ログインIDまたはパスワードが正しくありません。', 'danger')
    return render_template('platform_login.html')


@bp.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('platform.login'))


@bp.route('/')
@superadmin_required
def dashboard():
    schools = query_all(
        "SELECT s.*, "
        "(SELECT COUNT(*) FROM users u WHERE u.school_id = s.id AND u.role = 'student') AS students, "
        "(SELECT COUNT(*) FROM users u WHERE u.school_id = s.id AND u.role <> 'student') AS staff, "
        "(SELECT COUNT(*) FROM tests t WHERE t.school_id = s.id) AS tests, "
        "(SELECT COUNT(*) FROM attempts a WHERE a.school_id = s.id AND a.status <> 'in_progress') AS attempts "
        "FROM schools s ORDER BY s.id")
    return render_template('platform.html', schools=schools)


@bp.route('/schools', methods=['POST'])
@superadmin_required
def create_school():
    code = (request.form.get('code') or '').strip().lower()
    name = (request.form.get('name') or '').strip()[:100]
    admin_id = (request.form.get('admin_login_id') or '').strip()
    admin_name = (request.form.get('admin_name') or '').strip()[:100]
    if not CODE_RE.match(code) or code in RESERVED_CODES:
        flash('学校コードは英小文字・数字・ハイフンで2〜32文字にしてください。', 'danger')
        return redirect(url_for('platform.dashboard'))
    if not name or not LOGIN_ID_RE.match(admin_id) or not admin_name:
        flash('学校名・管理者ID（半角英数字）・管理者名を入力してください。', 'danger')
        return redirect(url_for('platform.dashboard'))
    if query_one('SELECT 1 FROM schools WHERE code = %s', (code,)):
        flash(f'学校コード「{code}」はすでに使われています。', 'danger')
        return redirect(url_for('platform.dashboard'))
    pw = generate_initial_password()
    with db_cursor() as cur:
        cur.execute('INSERT INTO schools (code, name) VALUES (%s, %s) RETURNING id', (code, name))
        sid = cur.fetchone()['id']
        cur.execute("INSERT INTO users (school_id, login_id, name, role, password_hash, must_change_password) "
                    "VALUES (%s, %s, %s, 'school_admin', %s, TRUE)", (sid, admin_id, admin_name, hash_password(pw)))
    return render_template('platform_created.html', code=code, name=name, admin_id=admin_id, password=pw,
                           login_url=url_for('school.login', school_code=code, _external=True))


@bp.route('/schools/<int:school_id>/toggle', methods=['POST'])
@superadmin_required
def toggle_school(school_id):
    with db_cursor() as cur:
        cur.execute('UPDATE schools SET is_active = NOT is_active WHERE id = %s RETURNING name, is_active',
                    (school_id,))
        row = cur.fetchone()
    if row:
        flash(f'「{row["name"]}」を{"有効" if row["is_active"] else "停止"}にしました。', 'success')
    return redirect(url_for('platform.dashboard'))
