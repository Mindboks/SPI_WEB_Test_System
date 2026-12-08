# -*- coding: utf-8 -*-
"""パスワード・CSRF・権限チェック。"""
import hashlib
import hmac
import secrets
from functools import wraps

from flask import abort, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

LEGACY_PREFIX = 'sha256$'   # 旧システム（ソルトなしSHA-256）から移行したハッシュ
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128

# 紛らわしい文字（0/O, 1/l/I）を除いた初期パスワード用文字
_PW_ALPHABET = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'


def hash_password(password):
    return generate_password_hash(password)


def verify_password(stored, password):
    """(一致したか, 再ハッシュが必要か) を返す。"""
    if not stored or password is None:
        return False, False
    if stored.startswith(LEGACY_PREFIX):
        legacy = hashlib.sha256(password.encode('utf-8')).hexdigest()
        return hmac.compare_digest(stored[len(LEGACY_PREFIX):], legacy), True
    try:
        return check_password_hash(stored, password), False
    except ValueError:
        return False, False


def generate_initial_password(length=10):
    return ''.join(secrets.choice(_PW_ALPHABET) for _ in range(length))


def password_problem(password, login_id=None):
    """新しいパスワードの問題点を返す（問題なければ None）。"""
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        return f'パスワードは{MIN_PASSWORD_LENGTH}文字以上にしてください。'
    if len(password) > MAX_PASSWORD_LENGTH:
        return 'パスワードが長すぎます。'
    if login_id and password == login_id:
        return 'ログインIDと同じパスワードは使えません。'
    return None


# ---------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------
def csrf_token():
    tok = session.get('_csrf')
    if not tok:
        tok = secrets.token_urlsafe(32)
        session['_csrf'] = tok
    return tok


def csrf_protect():
    """POST等で CSRFトークン（フォーム or X-CSRF-Token ヘッダー）を検証。"""
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return
    sent = request.form.get('csrf_token') or request.headers.get('X-CSRF-Token')
    expected = session.get('_csrf')
    if not sent or not expected or not hmac.compare_digest(sent, expected):
        abort(400, description='CSRF token invalid')


# ---------------------------------------------------------------------
# 権限
# ---------------------------------------------------------------------
STAFF_ROLES = ('school_admin', 'teacher')


def roles_required(*roles):
    """学校配下の画面用。g.user が指定ロールでなければログインへ。"""
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = getattr(g, 'user', None)
            if user is None:
                if request.path.startswith(f'/s/{g.school["code"]}/api/') or request.is_json:
                    return {'error': 'Unauthorized'}, 401
                return redirect(url_for('school.login', next=request.path))
            if user['role'] not in roles:
                if request.path.startswith(f'/s/{g.school["code"]}/api/'):
                    return {'error': 'Forbidden'}, 403
                return redirect(url_for('school.home'))
            if user['must_change_password'] and request.endpoint not in ('school.change_password', 'school.logout'):
                return redirect(url_for('school.change_password'))
            return fn(*args, **kwargs)
        return wrapper
    return deco


def superadmin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = getattr(g, 'platform_user', None)
        if user is None:
            return redirect(url_for('platform.login'))
        return fn(*args, **kwargs)
    return wrapper
