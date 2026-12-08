# -*- coding: utf-8 -*-
"""トップページ（サービス紹介）と学校コード入力。"""
import os

from flask import Blueprint, flash, redirect, render_template, request, url_for

from core.db import query_one

bp = Blueprint('public', __name__)


@bp.route('/')
def index():
    return render_template('landing.html')


@bp.route('/go', methods=['POST'])
def go_school():
    code = (request.form.get('school_code') or '').strip().lower()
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
