# -*- coding: utf-8 -*-
"""DB接続プール。

接続は必ず `with db_cursor() as cur:` で使う。
ブロックを抜けると commit（例外時は rollback）し、必ずプールへ返却する。
（旧コードの「接続の返し忘れ・二重返却」を構造的に防ぐ）
"""
import os
import threading
from contextlib import contextmanager

from psycopg2 import pool
from psycopg2.extras import RealDictCursor

_pool = None
_lock = threading.Lock()


def _dsn():
    url = os.environ.get('DATABASE_URL')
    if not url:
        raise RuntimeError('環境変数 DATABASE_URL が設定されていません')
    return url


def get_pool():
    global _pool
    if _pool is None:
        with _lock:
            if _pool is None:
                maxconn = int(os.environ.get('DB_POOL_MAX', '10'))
                _pool = pool.ThreadedConnectionPool(1, maxconn, dsn=_dsn())
    return _pool


@contextmanager
def db_cursor(dict_rows=True):
    p = get_pool()
    conn = p.getconn()
    broken = False
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor if dict_rows else None)
        try:
            yield cur
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                broken = True
            raise
        finally:
            try:
                cur.close()
            except Exception:
                broken = True
    finally:
        p.putconn(conn, close=broken or conn.closed != 0)


def query_one(sql, params=()):
    with db_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def query_all(sql, params=()):
    with db_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def execute(sql, params=()):
    with db_cursor() as cur:
        cur.execute(sql, params)
        return cur.rowcount


def apply_schema():
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'schema.sql')
    with open(path, encoding='utf-8') as f:
        sql = f.read()
    with db_cursor() as cur:
        cur.execute(sql)
