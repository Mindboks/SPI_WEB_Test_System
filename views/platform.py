# -*- coding: utf-8 -*-
"""運営者（superadmin）画面: 学校の追加・停止。 /platform/..."""
import re

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for

from core import plans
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
        "(SELECT COUNT(*) FROM attempts a WHERE a.school_id = s.id AND a.status <> 'in_progress') AS attempts, "
        "(SELECT COALESCE(SUM(count), 0) FROM ai_usage u WHERE u.school_id = s.id "
        " AND u.month = date_trunc('month', NOW() AT TIME ZONE 'Asia/Tokyo')::date) AS ai_used "
        "FROM schools s ORDER BY s.id DESC")
    for s in schools:
        s['sub'] = plans.status(s)
    pending = query_all("SELECT b.*, s.name AS school_name, s.code, s.contact_name, s.contact_email "
                        "FROM billing_requests b JOIN schools s ON s.id = b.school_id "
                        "WHERE b.status = 'pending' ORDER BY b.id")
    paid_total = query_one("SELECT COALESCE(SUM(amount), 0) AS total FROM billing_requests WHERE status = 'paid' "
                           "AND paid_at >= date_trunc('month', NOW() AT TIME ZONE 'Asia/Tokyo')")['total']
    return render_template('platform.html', schools=schools, pending=pending, paid_total=paid_total,
                           plans=plans.PLANS, plan_names=plans.PLAN_NAMES)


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
    unlimited = request.form.get('plan') == 'unlimited'
    with db_cursor() as cur:
        if unlimited:
            cur.execute("INSERT INTO schools (code, name, plan) VALUES (%s, %s, 'unlimited') RETURNING id", (code, name))
        else:
            cur.execute("INSERT INTO schools (code, name, plan, expires_at, max_students, ai_monthly_limit) "
                        "VALUES (%s, %s, 'trial', NOW() + %s * INTERVAL '1 day', %s, %s) RETURNING id",
                        (code, name, plans.TRIAL_DAYS, plans.TRIAL_MAX_STUDENTS, plans.TRIAL_AI_LIMIT))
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


def _activate(cur, school_id, months):
    """有料プランを months ヶ月延長（期限が残っていればその先に足す）。"""
    cur.execute("UPDATE schools SET plan = CASE WHEN plan = 'unlimited' THEN plan ELSE 'paid' END, "
                "expires_at = CASE WHEN plan = 'unlimited' THEN expires_at "
                "  ELSE GREATEST(COALESCE(expires_at, NOW()), NOW()) + %s * INTERVAL '1 month' END, "
                "max_students = CASE WHEN plan = 'unlimited' THEN max_students ELSE GREATEST(COALESCE(max_students, 0), %s) END, "
                "ai_monthly_limit = CASE WHEN plan = 'unlimited' THEN ai_monthly_limit "
                "  ELSE GREATEST(COALESCE(ai_monthly_limit, 0), %s) END "
                "WHERE id = %s RETURNING name, expires_at",
                (months, plans.PAID_MAX_STUDENTS, plans.PAID_AI_LIMIT, school_id))
    return cur.fetchone()


@bp.route('/billing/<int:req_id>/<action>', methods=['POST'])
@superadmin_required
def billing_action(req_id, action):
    if action not in ('paid', 'cancel'):
        return redirect(url_for('platform.dashboard'))
    with db_cursor() as cur:
        cur.execute("SELECT * FROM billing_requests WHERE id = %s AND status = 'pending' FOR UPDATE", (req_id,))
        req = cur.fetchone()
        if not req:
            flash('対象のお申し込みが見つかりません。', 'warning')
            return redirect(url_for('platform.dashboard'))
        if action == 'cancel':
            cur.execute("UPDATE billing_requests SET status = 'cancelled' WHERE id = %s", (req_id,))
            flash('お申し込みを取り消しました。', 'success')
        else:
            cur.execute("UPDATE billing_requests SET status = 'paid', paid_at = NOW() WHERE id = %s", (req_id,))
            row = _activate(cur, req['school_id'], req['months'])
            flash(f'入金を確認し「{row["name"]}」を有効化しました。', 'success')
    return redirect(url_for('platform.dashboard'))


@bp.route('/schools/<int:school_id>/plan', methods=['POST'])
@superadmin_required
def set_plan(school_id):
    action = request.form.get('action')
    with db_cursor() as cur:
        if action == 'unlimited':
            cur.execute("UPDATE schools SET plan = 'unlimited', expires_at = NULL, max_students = NULL, "
                        "ai_monthly_limit = NULL WHERE id = %s", (school_id,))
            flash('無期限・上限なしに設定しました。', 'success')
        elif action == 'extend':
            months = request.form.get('months', type=int) or 0
            if months not in (1, 3, 6, 12):
                flash('延長する月数を選んでください。', 'danger')
            else:
                _activate(cur, school_id, months)
                flash(f'{months}ヶ月延長しました。', 'success')
        elif action == 'trial_extend':
            cur.execute("UPDATE schools SET expires_at = GREATEST(COALESCE(expires_at, NOW()), NOW()) + INTERVAL '14 days' "
                        "WHERE id = %s AND plan = 'trial'", (school_id,))
            flash('無料体験を14日延長しました。', 'success')
    return redirect(url_for('platform.dashboard'))
