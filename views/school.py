# -*- coding: utf-8 -*-
"""学校ごとのページ（/s/<school_code>/...）の共通処理とログイン。"""
from urllib.parse import urlparse

from flask import (Blueprint, Response, abort, flash, g, redirect, render_template,
                   request, session, url_for)

from core import plans
from core.db import db_cursor, query_one
from core.security import (hash_password, password_problem, roles_required,
                           verify_password)

bp = Blueprint('school', __name__, url_prefix='/s/<school_code>')

MAX_FAILED_LOGINS = 10
LOCK_MINUTES = 15


@bp.url_value_preprocessor
def _load_school(endpoint, values):
    code = (values.pop('school_code', '') or '').lower()
    school = query_one('SELECT id, code, name, theme_color, login_message, ai_comment_enabled, '
                       'motivation_enabled, is_active, (logo IS NOT NULL) AS has_logo, '
                       'plan, expires_at, max_students, ai_monthly_limit '
                       'FROM schools WHERE code = %s', (code,))
    if not school or not school['is_active']:
        abort(404)
    g.school = school
    g.sub = plans.status(school)
    g.user = None
    if session.get('sid') == school['id'] and session.get('uid'):
        g.user = query_one('SELECT id, login_id, name, role, class_id, must_change_password '
                           'FROM users WHERE id = %s AND school_id = %s AND is_active',
                           (session['uid'], school['id']))
        if g.user is None:
            session.clear()


@bp.url_defaults
def _add_school(endpoint, values):
    if 'school_code' not in values and getattr(g, 'school', None):
        values['school_code'] = g.school['code']


def home_url_for(role):
    return url_for('school.student_dashboard') if role == 'student' else url_for('school.admin_dashboard')


def _safe_next(target):
    if not target:
        return None
    p = urlparse(target)
    if p.scheme or p.netloc or not target.startswith(f'/s/{g.school["code"]}/'):
        return None
    return target


@bp.route('/')
def home():
    if g.user:
        return redirect(home_url_for(g.user['role']))
    return redirect(url_for('school.login'))


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'GET':
        if g.user:
            return redirect(home_url_for(g.user['role']))
        return render_template('login.html')

    login_id = (request.form.get('login_id') or '').strip()
    password = request.form.get('password') or ''
    with db_cursor() as cur:
        cur.execute('SELECT id, password_hash, role, is_active, failed_logins, '
                    '(locked_until IS NOT NULL AND locked_until > NOW()) AS locked '
                    'FROM users WHERE school_id = %s AND login_id = %s FOR UPDATE',
                    (g.school['id'], login_id))
        u = cur.fetchone()
        if u and u['locked']:
            flash(f'ログインに続けて失敗したため、一時的にロックされています。{LOCK_MINUTES}分後にお試しください。', 'danger')
            return render_template('login.html', login_id=login_id), 429
        ok, needs_rehash = verify_password(u['password_hash'] if u else None, password)
        if not u or not ok or not u['is_active']:
            if u:
                fails = u['failed_logins'] + 1
                if fails >= MAX_FAILED_LOGINS:
                    cur.execute("UPDATE users SET failed_logins = 0, locked_until = NOW() + %s * INTERVAL '1 minute' "
                                'WHERE id = %s', (LOCK_MINUTES, u['id']))
                else:
                    cur.execute('UPDATE users SET failed_logins = %s WHERE id = %s', (fails, u['id']))
            flash('ログインIDまたはパスワードが正しくありません。', 'danger')
            return render_template('login.html', login_id=login_id), 401
        if needs_rehash:
            cur.execute('UPDATE users SET password_hash = %s WHERE id = %s', (hash_password(password), u['id']))
        cur.execute('UPDATE users SET failed_logins = 0, locked_until = NULL, last_login_at = NOW() WHERE id = %s',
                    (u['id'],))

    session.clear()
    session.update({'uid': u['id'], 'sid': g.school['id'], 'role': u['role']})
    return redirect(_safe_next(request.args.get('next')) or home_url_for(u['role']))


@bp.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('school.login'))


@bp.route('/password', methods=['GET', 'POST'])
@roles_required('student', 'teacher', 'school_admin')
def change_password():
    if request.method == 'POST':
        current = request.form.get('current_password') or ''
        new = request.form.get('new_password') or ''
        confirm = request.form.get('confirm_password') or ''
        row = query_one('SELECT password_hash FROM users WHERE id = %s', (g.user['id'],))
        ok, _ = verify_password(row['password_hash'], current)
        problem = None
        if not ok:
            problem = '現在のパスワードが正しくありません。'
        elif new != confirm:
            problem = '新しいパスワード（確認）が一致しません。'
        elif new == current:
            problem = '現在と同じパスワードは使えません。'
        else:
            problem = password_problem(new, g.user['login_id'])
        if problem:
            flash(problem, 'danger')
        else:
            with db_cursor() as cur:
                cur.execute('UPDATE users SET password_hash = %s, must_change_password = FALSE WHERE id = %s',
                            (hash_password(new), g.user['id']))
            flash('パスワードを変更しました。', 'success')
            return redirect(home_url_for(g.user['role']))
    return render_template('change_password.html')


@bp.route('/logo')
def logo():
    row = query_one('SELECT logo, logo_mime FROM schools WHERE id = %s', (g.school['id'],))
    if not row or not row['logo']:
        abort(404)
    resp = Response(bytes(row['logo']), mimetype=row['logo_mime'] or 'image/png')
    resp.headers['Cache-Control'] = 'public, max-age=300'
    return resp


@bp.route('/api/ping')
def ping():
    if not g.user:
        return {'valid': False}, 401
    return {'valid': True}
