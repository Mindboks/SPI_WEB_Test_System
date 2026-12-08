# -*- coding: utf-8 -*-
"""トップページ（サービス紹介）と学校コード入力。"""
import os
import time
import unicodedata

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from core import plans
from core.csv_import import EMAIL_RE, LOGIN_ID_RE
from core.db import db_cursor, query_one
from core.security import hash_password, password_problem
from views.platform import CODE_RE, RESERVED_CODES

bp = Blueprint('public', __name__)


@bp.route('/')
def index():
    return render_template('landing.html', **_plan_ctx())


@bp.route('/go', methods=['POST'])
def go_school():
    # 大文字・全角・前後の空白を吸収（例: Ｈ１１１３… → h1113…）
    code = unicodedata.normalize('NFKC', request.form.get('school_code') or '').strip().lower()
    if code and query_one('SELECT 1 FROM schools WHERE code = %s AND is_active', (code,)):
        return redirect(url_for('school.login', school_code=code))
    flash('学校コードが見つかりません。学校から配布された案内をご確認ください。', 'danger')
    return redirect(url_for('public.index') + '#login')


@bp.route('/login')
def legacy_login():
    """旧URL（/login）のブックマーク対策。DEFAULT_SCHOOL_CODE があればその学校へ。"""
    code = os.environ.get('DEFAULT_SCHOOL_CODE')
    if code:
        return redirect(url_for('school.login', school_code=code))
    return redirect(url_for('public.index') + '#login')


@bp.route('/healthz')
def healthz():
    query_one('SELECT 1 AS ok')
    return {'status': 'ok'}


# ---------------------------------------------------------------------
# 料金・申し込み・規約
# ---------------------------------------------------------------------
@bp.route('/pricing')
def pricing():
    return render_template('pricing.html', **_plan_ctx())


def _plan_ctx():
    return dict(plans=plans.PLANS, trial_days=plans.TRIAL_DAYS, trial_students=plans.TRIAL_MAX_STUDENTS,
                trial_ai=plans.TRIAL_AI_LIMIT, paid_students=plans.PAID_MAX_STUDENTS,
                paid_ai=plans.PAID_AI_LIMIT, tax=plans.TAX_NOTE)


@bp.route('/terms')
def terms():
    return render_template('legal_terms.html')


@bp.route('/privacy')
def privacy():
    return render_template('legal_privacy.html')


@bp.route('/legal')
def legal():
    return render_template('legal_tokushoho.html', **_plan_ctx())


SIGNUP_MAX_PER_IP_PER_DAY = 3


@bp.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'GET':
        session['signup_ts'] = time.time()
        return render_template('signup.html', form={}, **_plan_ctx())

    f = {k: (request.form.get(k) or '').strip() for k in
         ('school_name', 'code', 'contact_name', 'contact_email', 'contact_phone', 'admin_login_id')}
    f['code'] = unicodedata.normalize('NFKC', f['code']).lower()
    password = request.form.get('password') or ''
    errors = []
    # 機械的な大量登録の防止（見えない入力欄・入力時間・同一IPの件数）
    if request.form.get('website') or time.time() - session.get('signup_ts', 0) < 3:
        errors.append('送信に失敗しました。もう一度お試しください。')
    ip = request.remote_addr or ''
    if query_one("SELECT COUNT(*) AS n FROM schools WHERE signup_ip = %s AND created_at > NOW() - INTERVAL '1 day'",
                 (ip,))['n'] >= SIGNUP_MAX_PER_IP_PER_DAY:
        errors.append('本日のお申し込み数の上限に達しました。お問い合わせください。')
    if not f['school_name'] or len(f['school_name']) > 100:
        errors.append('学校名を入力してください。')
    if not CODE_RE.match(f['code']) or f['code'] in RESERVED_CODES:
        errors.append('学校コードは半角英数字とハイフンで2〜32文字にしてください。')
    elif query_one('SELECT 1 FROM schools WHERE code = %s', (f['code'],)):
        errors.append(f'学校コード「{f["code"]}」はすでに使われています。')
    if not f['contact_name'] or len(f['contact_name']) > 100:
        errors.append('ご担当者名を入力してください。')
    if not EMAIL_RE.match(f['contact_email']) or len(f['contact_email']) > 254:
        errors.append('メールアドレスを正しく入力してください。')
    if not LOGIN_ID_RE.match(f['admin_login_id']):
        errors.append('管理者のログインIDは半角英数字で入力してください。')
    if password != (request.form.get('password_confirm') or ''):
        errors.append('パスワード（確認）が一致しません。')
    elif (p := password_problem(password, f['admin_login_id'])):
        errors.append(p)
    if not request.form.get('agree'):
        errors.append('利用規約とプライバシーポリシーへの同意が必要です。')
    if errors:
        for e in errors:
            flash(e, 'danger')
        session['signup_ts'] = time.time() - 3
        return render_template('signup.html', form=f, **_plan_ctx()), 400

    with db_cursor() as cur:
        cur.execute("INSERT INTO schools (code, name, plan, expires_at, max_students, ai_monthly_limit, "
                    "contact_name, contact_email, contact_phone, signup_ip) "
                    "VALUES (%s, %s, 'trial', NOW() + %s * INTERVAL '1 day', %s, %s, %s, %s, %s, %s) RETURNING id",
                    (f['code'], f['school_name'], plans.TRIAL_DAYS, plans.TRIAL_MAX_STUDENTS, plans.TRIAL_AI_LIMIT,
                     f['contact_name'], f['contact_email'], f['contact_phone'][:30], ip))
        sid = cur.fetchone()['id']
        cur.execute("INSERT INTO users (school_id, login_id, name, role, password_hash, must_change_password, last_login_at) "
                    "VALUES (%s, %s, %s, 'school_admin', %s, FALSE, NOW()) RETURNING id",
                    (sid, f['admin_login_id'], f['contact_name'], hash_password(password)))
        uid = cur.fetchone()['id']
    session.clear()
    session.update({'uid': uid, 'sid': sid, 'role': 'school_admin'})
    flash(f'ようこそ！「{f["school_name"]}」の専用ページができました。{plans.TRIAL_DAYS}日間、無料でお使いいただけます。\n'
          'まずは「学生・アカウント」から学生名簿CSVを登録し、次に問題CSVを登録してみましょう。', 'success')
    return redirect(url_for('school.admin_dashboard', school_code=f['code']))
