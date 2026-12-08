# -*- coding: utf-8 -*-
"""SPI WEB Test System / MI RAI  —  複数校対応版 (v3)

起動: gunicorn app:app
必要な環境変数: DATABASE_URL, SECRET_KEY  （その他は README / .env.example 参照）
"""
import datetime
import os
import secrets

from flask import Flask, g, render_template, request, session
from werkzeug.middleware.proxy_fix import ProxyFix

from core.security import csrf_protect, csrf_token
from core.timeutil import duration_text, to_jst

APP_VERSION = 'v3.1.0'
SERVICE_NAME = os.environ.get('SERVICE_NAME', 'MI RAI')
IS_DEV = os.environ.get('APP_ENV', 'production') == 'development'

# 規約・特商法ページに表示する運営者情報（.env で設定。未設定は【 】の空欄表示）
OPERATOR = {
    'name': os.environ.get('OPERATOR_NAME') or 'MIRAI',
    'rep': os.environ.get('OPERATOR_REP') or '【運営責任者名】',
    'address': os.environ.get('OPERATOR_ADDRESS') or '埼玉県さいたま市浦和区常盤1丁目',
    'phone': os.environ.get('OPERATOR_PHONE') or '【電話番号】',
    'email': os.environ.get('CONTACT_EMAIL') or '【メールアドレス】',
    'ready': os.environ.get('LEGAL_READY') == '1',
}

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

_secret = os.environ.get('SECRET_KEY')
if not _secret:
    if not IS_DEV:
        raise RuntimeError('環境変数 SECRET_KEY が設定されていません（本番では必須）')
    _secret = secrets.token_hex(32)
app.secret_key = _secret

app.config.update(
    SESSION_COOKIE_SECURE=not IS_DEV,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=3),
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,   # アップロード上限 5MB
)

app.add_template_filter(to_jst, 'to_jst')
app.add_template_filter(duration_text, 'duration')


@app.context_processor
def inject_globals():
    return dict(app_version=APP_VERSION, service_name=SERVICE_NAME, csrf_token=csrf_token,
                contact_email=os.environ.get('CONTACT_EMAIL', ''),
                school=getattr(g, 'school', None), user=getattr(g, 'user', None),
                sub=getattr(g, 'sub', None), operator=OPERATOR)


@app.before_request
def _before():
    session.permanent = True
    csrf_protect()


@app.after_request
def _security_headers(resp):
    resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
    resp.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    resp.headers.setdefault('Referrer-Policy', 'same-origin')
    if not IS_DEV:
        resp.headers.setdefault('Strict-Transport-Security', 'max-age=31536000')
    return resp


@app.errorhandler(400)
def _bad_request(e):
    msg = 'ページの有効期限が切れました。前の画面に戻って、もう一度お試しください。' \
        if 'CSRF' in str(getattr(e, 'description', '')) else '不正なリクエストです。'
    return render_template('error.html', code=400, message=msg), 400


@app.errorhandler(404)
def _not_found(e):
    if request.path.startswith('/s/') and '/api/' in request.path:
        return {'error': 'Not found'}, 404
    return render_template('error.html', code=404, message='ページが見つかりません。URLをご確認ください。'), 404


@app.errorhandler(413)
def _too_large(e):
    return render_template('error.html', code=413, message='ファイルが大きすぎます（上限 5MB）。'), 413


@app.errorhandler(500)
def _server_error(e):
    return render_template('error.html', code=500, message='システムエラーが発生しました。時間をおいて再度お試しください。'), 500


# ルート登録（import で各モジュールのルートが bp に追加される）
from views import public, platform, school, student, staff  # noqa: E402,F401

app.register_blueprint(public.bp)
app.register_blueprint(platform.bp)
app.register_blueprint(school.bp)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 10000)), debug=IS_DEV)
