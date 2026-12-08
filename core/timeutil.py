# -*- coding: utf-8 -*-
"""日時表示（日本時間）。"""
import datetime

import pytz

JST = pytz.timezone('Asia/Tokyo')


def to_jst(value, fmt='%Y-%m-%d %H:%M'):
    if not value:
        return ''
    if isinstance(value, str):
        try:
            value = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return value
    if value.tzinfo is None:
        value = pytz.UTC.localize(value)
    return value.astimezone(JST).strftime(fmt)


def duration_text(seconds):
    if seconds is None:
        return '-'
    seconds = max(0, int(seconds))
    return f'{seconds // 60:02d}分{seconds % 60:02d}秒'
