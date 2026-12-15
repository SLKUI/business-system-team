"""db.py — 连接 / WAL / 迁移 / 事务上下文管理器（纯标准库 sqlite3）"""
import os
import sqlite3
import threading
from contextlib import contextmanager

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "gym.db")

_local = threading.local()


def db_path(explicit=None):
    return explicit or os.environ.get("GYM_DB", DEFAULT_DB)


def get_conn(path=None):
    """每线程每库一条连接（ThreadingHTTPServer 每请求一线程，请求结束由调用方 close）"""
    path = db_path(path)
    conns = getattr(_local, "conns", None)
    if conns is None:
        conns = {}
        _local.conns = conns
    conn = conns.get(path)
    if conn is None:
        conn = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        conns[path] = conn
    return conn


def close_conn(path=None):
    path = db_path(path)
    conns = getattr(_local, "conns", {})
    conn = conns.pop(path, None)
    if conn is not None:
        conn.close()


@contextmanager
def tx(conn=None, immediate=True):
    """单事务边界：BEGIN IMMEDIATE 串行化写者；任一步异常整笔回滚"""
    conn = conn if conn is not None else get_conn()
    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield conn
    except BaseException:
        # 回滚只做尽力而为：若事务已结束（如 'no transaction'），回滚自身抛错不能掩盖业务原异常
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise  # 原样上抛，保留原始 traceback
    conn.execute("COMMIT")  # 与回滚路径分离：commit 自身异常不被二次 ROLLBACK 覆盖


def migrate(path=None):
    """按 schema.sql 建库；user_version 幂等防重复迁移（空库冷启动即调本函数）"""
    conn = get_conn(path)
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= 1:
        return
    with open(os.path.join(BASE_DIR, "schema.sql"), encoding="utf-8") as f:
        conn.executescript(f.read())
