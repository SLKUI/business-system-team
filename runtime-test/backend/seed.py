"""seed.py — 初始化演示数据（幂等：先清空旧库再重建）
店长1 / 教练2 / 会员2；排班用相对当前时间的可测时段；
会员甲充值 10 课时、会员乙 0 课时。"""
import os
import sys
from datetime import timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import db      # noqa: E402
import services  # noqa: E402

# key: (phone, password, role, name) — test_e2e.py 依赖此表登录
CREDENTIALS = {
    "owner":   ("13800000001", "owner-pass-1",  "owner",  "王店长"),
    "coach1":  ("13800000002", "coach-pass-1",  "coach",  "李教练"),
    "coach2":  ("13800000003", "coach-pass-2",  "coach",  "张教练"),
    "memberA": ("13800000004", "member-pass-a", "member", "会员甲"),
    "memberB": ("13800000005", "member-pass-b", "member", "会员乙"),
}


def seed(path=None):
    path = path or db.db_path()
    for suffix in ("", "-wal", "-shm"):
        p = path + suffix
        if os.path.exists(p):
            os.remove(p)
    db.migrate(path)  # 空库冷启动：先按 schema.sql 建表
    conn = db.get_conn(path)
    with db.tx(conn):
        ids = {}
        for key, (phone, password, role, name) in CREDENTIALS.items():
            salt, h = services.hash_password(password)
            cur = conn.execute(
                "INSERT INTO users(phone,name,password_hash,salt,role,created_at)"
                " VALUES(?,?,?,?,?,?)",
                (phone, name, h, salt, role, services.now_str()))
            ids[key] = cur.lastrowid
        # 钱包：会员甲 10 课时、会员乙 0 课时；甲留充值流水
        conn.execute("INSERT INTO wallets(member_id,balance) VALUES(?,10)", (ids["memberA"],))
        conn.execute("INSERT INTO wallets(member_id,balance) VALUES(?,0)", (ids["memberB"],))
        conn.execute(
            "INSERT INTO wallet_entries(member_id,type,delta,ref_id,created_at)"
            " VALUES(?,'topup',10,NULL,?)", (ids["memberA"], services.now_str()))
        # 排班：相对当前时间可测——3 小时后开始（教练1）、25 小时后开始（教练2）
        now = services.now_dt()
        conn.execute("INSERT INTO slots(coach_id,start_at,end_at) VALUES(?,?,?)",
                     (ids["coach1"], services.fmt(now + timedelta(hours=3)),
                      services.fmt(now + timedelta(hours=4))))
        conn.execute("INSERT INTO slots(coach_id,start_at,end_at) VALUES(?,?,?)",
                     (ids["coach2"], services.fmt(now + timedelta(hours=25)),
                      services.fmt(now + timedelta(hours=26))))
    conn.close()
    print(f"seeded db={path} users={len(CREDENTIALS)} slots=2 wallets=2")
    return ids


if __name__ == "__main__":
    seed()
