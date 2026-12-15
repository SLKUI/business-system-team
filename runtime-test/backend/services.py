"""services.py — 状态机守卫 / 五步事务 / 幂等双保险 / 唯一口径指标（业务核心层）"""
import hashlib
import hmac
import json
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

import db

# ---------------- 时间（全 UTC ISO8601，秒级，统一 Z 后缀保证文本可比） ----------------

def now_dt():
    return datetime.now(timezone.utc)


def fmt(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def now_str():
    return fmt(now_dt())


def parse_iso(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        raise ApiError(400, "INVALID_TIME")


# ---------------- 状态机（单一事实源，英文枚举；中文仅展示层） ----------------

TRANSITIONS = {
    "booked": ["confirmed", "rejected", "cancelled"],
    "confirmed": ["completed", "rejected", "cancelled"],
    "completed": [],
    "rejected": [],
    "cancelled": [],
}

STATUS_LABEL = {  # 仅展示层使用，禁止用中文判断流转
    "booked": "待确认", "confirmed": "已确认", "completed": "已完成",
    "rejected": "已拒绝", "cancelled": "已取消",
}

LEGACY_STATUS = {  # 历史脏数据集中归一化（唯一入口）
    "待确认": "booked", "已预约": "booked", "已确认": "confirmed",
    "已完成": "completed", "完成": "completed", "已拒绝": "rejected",
    "已取消": "cancelled",
}


def normalize_status(raw):
    """脏状态归一化：合法英文码原样返回；历史中文集中映射；未知一律拒绝（安全侧）"""
    s = str(raw or "").strip()
    if s in TRANSITIONS:
        return s
    if s in LEGACY_STATUS:
        return LEGACY_STATUS[s]
    raise ApiError(409, "INVALID_STATUS")


class ApiError(Exception):
    """业务错误：status=HTTP 状态码，code=错误码（JSON 错误体 {"error": code}）"""

    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


# ---------------- 密码（scrypt + 常量时间比较） ----------------

def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(str(password).encode(), salt=salt.encode(),
                            n=16384, r=8, p=1, dklen=32).hex()
    return salt, digest


def verify_password(password, salt, expected):
    _, digest = hash_password(password, salt)
    return hmac.compare_digest(digest, expected)


# ---------------- 通用查询/序列化 ----------------

_BOOKING_SQL = """SELECT b.*, s.start_at AS slot_start, s.end_at AS slot_end,
    m.name AS member_name, m.phone AS member_phone, c.name AS coach_name
    FROM bookings b JOIN slots s ON s.id=b.slot_id
    JOIN users m ON m.id=b.member_id JOIN users c ON c.id=b.coach_id
    WHERE b.id=?"""


def _booking_row(conn, booking_id):
    row = conn.execute(_BOOKING_SQL, (booking_id,)).fetchone()
    if not row:
        raise ApiError(404, "BOOKING_NOT_FOUND")
    return row


def serialize_booking(row):
    return {
        "id": row["id"], "code": row["code"], "status": row["status"],
        "member_id": row["member_id"], "member_name": row["member_name"],
        "coach_id": row["coach_id"], "coach_name": row["coach_name"],
        "slot_id": row["slot_id"], "start_at": row["slot_start"],
        "end_at": row["slot_end"], "reject_reason": row["reject_reason"],
        "version": row["version"], "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


# ---------------- 事件与待办（同事务写入） ----------------

def _add_event(conn, obj_type, obj_id, ev_type, payload, actor_id):
    cur = conn.execute(
        "INSERT INTO events(object_type,object_id,type,payload,actor_id,created_at)"
        " VALUES(?,?,?,?,?,?)",
        (obj_type, obj_id, ev_type, json.dumps(payload, ensure_ascii=False), actor_id, now_str()))
    return cur.lastrowid


def _add_todo(conn, obj_type, obj_id, assignee_id, from_event=None):
    conn.execute(
        "INSERT INTO todos(object_type,object_id,assignee_id,status,from_event,created_at)"
        " VALUES(?,?,?,'pending',?,?)",
        (obj_type, obj_id, assignee_id, from_event, now_str()))


def _close_todos(conn, obj_type, obj_id, assignee_id=None):
    if assignee_id is None:
        conn.execute("UPDATE todos SET status='done' WHERE object_type=? AND object_id=?"
                     " AND status='pending'", (obj_type, obj_id))
    else:
        conn.execute("UPDATE todos SET status='done' WHERE object_type=? AND object_id=?"
                     " AND assignee_id=? AND status='pending'",
                     (obj_type, obj_id, assignee_id))


# ---------------- 流转守卫（乐观锁：WHERE status=from AND version） ----------------

def _guard_transition(conn, booking_id, frm, to, version):
    if to not in TRANSITIONS.get(frm, []):
        raise ApiError(409, "INVALID_TRANSITION")
    cur = conn.execute(
        "UPDATE bookings SET status=?, version=version+1, updated_at=?"
        " WHERE id=? AND status=? AND version=?",
        (to, now_str(), booking_id, frm, version))
    if cur.rowcount != 1:
        raise ApiError(409, "STATE_CONFLICT")


def _own_booking(row, actor_id, field):
    if row[field] != actor_id:
        raise ApiError(403, "FORBIDDEN")


# ---------------- 约课五步事务（F03 并发安全：整笔 BEGIN IMMEDIATE） ----------------

def create_booking(conn, member_id, slot_id):
    """五步：①条件余额闸 ②插 booking ③条件占 slot ④写事件 ⑤派教练待办。
    任一步失败整笔回滚——不留余额扣减/占位/事件/待办的撕裂状态。
    并发双闸：uq_active_booking 部分唯一索引 + slot 条件更新(changes≠1)。"""
    now = now_str()
    with db.tx(conn):
        slot = conn.execute("SELECT * FROM slots WHERE id=?", (slot_id,)).fetchone()
        if not slot:
            raise ApiError(404, "SLOT_NOT_FOUND")
        # ① 条件可用额度闸：可用额度 = balance - 活跃预约数（booked/confirmed）。
        #    额度按活跃单占用、课时在完成时实扣（Gate1 冻结口径不变，约课阶段不扣减）：
        #    completed 已在完成时扣过、cancelled/rejected 已释放时段与占用，均不计入。
        #    本查询与②插 booking 同处 BEGIN IMMEDIATE 事务，串行化写者；
        #    与 uq_active_booking（按 slot 唯一）+ slot 条件更新共同防同一会员超订。
        row = conn.execute(
            "SELECT balance - (SELECT COUNT(*) FROM bookings"
            " WHERE member_id=? AND status IN ('booked','confirmed')) AS available"
            " FROM wallets WHERE member_id=?", (member_id, member_id)).fetchone()
        if not row or row["available"] < 1:
            raise ApiError(409, "NO_BALANCE")
        # ② 插 booking（撞 uq_active_booking → SLOT_TAKEN）
        code = "BK-" + secrets.token_hex(5).upper()
        try:
            cur = conn.execute(
                "INSERT INTO bookings(code,member_id,coach_id,slot_id,status,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (code, member_id, slot["coach_id"], slot_id, "booked", now, now))
        except sqlite3.IntegrityError:
            raise ApiError(409, "SLOT_TAKEN")
        booking_id = cur.lastrowid
        # ③ 条件占 slot（乐观锁：status='open'）
        cur = conn.execute("UPDATE slots SET status='occupied' WHERE id=? AND status='open'",
                           (slot_id,))
        if cur.rowcount != 1:
            raise ApiError(409, "SLOT_TAKEN")
        # ④ 事件留痕 ⑤ 派教练待办（与①②③同事务，原子）
        ev = _add_event(conn, "booking", booking_id, "booking:created",
                        {"code": code, "slot_id": slot_id, "start_at": slot["start_at"]}, member_id)
        _add_todo(conn, "booking", booking_id, slot["coach_id"], ev)
    return serialize_booking(_booking_row(conn, booking_id))


# ---------------- 教练：确认 / 拒绝 / 完成（F04/F05） ----------------

def confirm_booking(conn, booking_id, coach_id):
    with db.tx(conn):
        row = conn.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if not row:
            raise ApiError(404, "BOOKING_NOT_FOUND")
        _own_booking(row, coach_id, "coach_id")
        _guard_transition(conn, booking_id, normalize_status(row["status"]),
                         "confirmed", row["version"])
        _close_todos(conn, "booking", booking_id, coach_id)
        ev = _add_event(conn, "booking", booking_id, "booking:confirmed", {}, coach_id)
        _add_todo(conn, "booking", booking_id, row["member_id"], ev)
    return serialize_booking(_booking_row(conn, booking_id))


def reject_booking(conn, booking_id, coach_id, reason):
    reason = str(reason or "").strip()
    if not reason:
        raise ApiError(400, "REASON_REQUIRED")
    with db.tx(conn):
        row = conn.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if not row:
            raise ApiError(404, "BOOKING_NOT_FOUND")
        _own_booking(row, coach_id, "coach_id")
        _guard_transition(conn, booking_id, normalize_status(row["status"]),
                          "rejected", row["version"])
        conn.execute("UPDATE bookings SET reject_reason=? WHERE id=?", (reason, booking_id))
        conn.execute("UPDATE slots SET status='open' WHERE id=?", (row["slot_id"],))  # 释放时段
        _close_todos(conn, "booking", booking_id)
        ev = _add_event(conn, "booking", booking_id, "booking:rejected",
                        {"reason": reason}, coach_id)
        _add_todo(conn, "booking", booking_id, row["member_id"], ev)
    return serialize_booking(_booking_row(conn, booking_id))


def complete_booking(conn, booking_id, coach_id):
    """F05 完成扣课时，幂等双保险：
    ①状态机：completed 为终态不可达 → 409 不进扣费分支；
    ②wallet_entries UNIQUE(member_id,'consume',booking_id) 兜底防二扣（IntegrityError→409）。
    Gate1 冻结口径：扣课时发生在标记完成时（约课阶段只做余额闸不做扣减）。"""
    with db.tx(conn):
        row = conn.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if not row:
            raise ApiError(404, "BOOKING_NOT_FOUND")
        _own_booking(row, coach_id, "coach_id")
        _guard_transition(conn, booking_id, normalize_status(row["status"]),
                          "completed", row["version"])
        cur = conn.execute("UPDATE wallets SET balance=balance-1 WHERE member_id=? AND balance>=1",
                           (row["member_id"],))
        if cur.rowcount != 1:
            raise ApiError(409, "NO_BALANCE")
        try:
            conn.execute(
                "INSERT INTO wallet_entries(member_id,type,delta,ref_id,created_at)"
                " VALUES(?,'consume',-1,?,?)", (row["member_id"], booking_id, now_str()))
        except sqlite3.IntegrityError:
            raise ApiError(409, "ALREADY_COMPLETED")  # 幂等第二道保险
        _close_todos(conn, "booking", booking_id, coach_id)
        ev = _add_event(conn, "booking", booking_id, "booking:completed", {}, coach_id)
        _add_todo(conn, "booking", booking_id, row["member_id"], ev)
        balance = conn.execute("SELECT balance FROM wallets WHERE member_id=?",
                               (row["member_id"],)).fetchone()[0]
    return serialize_booking(_booking_row(conn, booking_id)), balance


# ---------------- 会员：取消（F06 2h 规则） ----------------

def cancel_booking(conn, booking_id, member_id):
    with db.tx(conn):
        row = conn.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if not row:
            raise ApiError(404, "BOOKING_NOT_FOUND")
        _own_booking(row, member_id, "member_id")  # 行级校验：本人预约
        start = conn.execute("SELECT start_at FROM slots WHERE id=?",
                              (row["slot_id"],)).fetchone()["start_at"]
        if parse_iso(start) - now_dt() < timedelta(hours=2):
            raise ApiError(403, "CANCEL_TOO_LATE")  # 距开始<2h：403
        _guard_transition(conn, booking_id, normalize_status(row["status"]),
                          "cancelled", row["version"])
        conn.execute("UPDATE slots SET status='open' WHERE id=?", (row["slot_id"],))  # 释放时段
        _close_todos(conn, "booking", booking_id)
        _add_event(conn, "booking", booking_id, "booking:cancelled", {}, member_id)
    return serialize_booking(_booking_row(conn, booking_id))


# ---------------- 钱包充值（F08） ----------------

def topup_member(conn, member_id, sessions, actor_id):
    if not isinstance(sessions, int) or isinstance(sessions, bool) or sessions <= 0:
        raise ApiError(400, "INVALID_AMOUNT")
    with db.tx(conn):
        member = conn.execute("SELECT * FROM users WHERE id=? AND role='member'",
                              (member_id,)).fetchone()
        if not member:
            raise ApiError(404, "MEMBER_NOT_FOUND")
        conn.execute("INSERT INTO wallets(member_id,balance) VALUES(?,0)"
                     " ON CONFLICT(member_id) DO NOTHING", (member_id,))
        conn.execute("UPDATE wallets SET balance=balance+? WHERE member_id=?",
                     (sessions, member_id))
        cur = conn.execute(
            "INSERT INTO wallet_entries(member_id,type,delta,ref_id,created_at)"
            " VALUES(?,'topup',?,NULL,?)", (member_id, sessions, now_str()))
        entry_id = cur.lastrowid
        _add_event(conn, "wallet", member_id, "wallet:topup",
                   {"sessions": sessions, "operator_id": actor_id}, actor_id)
        balance = conn.execute("SELECT balance FROM wallets WHERE member_id=?",
                               (member_id,)).fetchone()[0]
    return balance, entry_id


# ---------------- 排班维护（S01） ----------------

def create_slot(conn, coach_id, start_at, end_at, actor_id):
    s, e = parse_iso(start_at), parse_iso(end_at)
    if s >= e or s <= now_dt():
        raise ApiError(400, "INVALID_TIME")
    s_str, e_str = fmt(s), fmt(e)
    with db.tx(conn):
        coach = conn.execute("SELECT * FROM users WHERE id=? AND role='coach'",
                             (coach_id,)).fetchone()
        if not coach:
            raise ApiError(404, "COACH_NOT_FOUND")
        overlap = conn.execute(
            "SELECT COUNT(*) FROM slots WHERE coach_id=? AND NOT (end_at<=? OR start_at>=?)",
            (coach_id, s_str, e_str)).fetchone()[0]
        if overlap:
            raise ApiError(409, "SLOT_OVERLAP")
        cur = conn.execute("INSERT INTO slots(coach_id,start_at,end_at,status)"
                            " VALUES(?,?,?,'open')", (coach_id, s_str, e_str))
        slot_id = cur.lastrowid
        _add_event(conn, "slot", slot_id, "slot:created",
                   {"coach_id": coach_id, "start_at": s_str}, actor_id)
    row = conn.execute("SELECT * FROM slots WHERE id=?", (slot_id,)).fetchone()
    return {"id": row["id"], "coach_id": row["coach_id"], "start_at": row["start_at"],
            "end_at": row["end_at"], "status": row["status"]}


def delete_slot(conn, slot_id, user):
    with db.tx(conn):
        slot = conn.execute("SELECT * FROM slots WHERE id=?", (slot_id,)).fetchone()
        if not slot:
            raise ApiError(404, "SLOT_NOT_FOUND")
        if user["role"] == "coach" and slot["coach_id"] != user["id"]:
            raise ApiError(403, "FORBIDDEN")
        if slot["status"] != "open":
            raise ApiError(409, "SLOT_OCCUPIED")  # S01 占用中不可删
        used = conn.execute("SELECT COUNT(*) FROM bookings WHERE slot_id=?",
                            (slot_id,)).fetchone()[0]
        if used:
            raise ApiError(409, "SLOT_IN_USE")
        conn.execute("DELETE FROM slots WHERE id=?", (slot_id,))
        _add_event(conn, "slot", slot_id, "slot:deleted", {}, user["id"])


# ---------------- F07 唯一口径指标函数（看板/统计/余额全走这里） ----------------

def compute_stats(conn, status=None, coach_id=None, date=None):
    where, params = ["1=1"], []
    if status:
        where.append("b.status=?")
        params.append(status)
    if coach_id:
        where.append("b.coach_id=?")
        params.append(coach_id)
    if date:
        where.append("s.start_at LIKE ?")
        params.append(str(date) + "%")
    rows = conn.execute(
        f"""SELECT b.*, s.start_at AS slot_start, s.end_at AS slot_end,
            m.name AS member_name, m.phone AS member_phone, c.name AS coach_name
            FROM bookings b JOIN slots s ON s.id=b.slot_id
            JOIN users m ON m.id=b.member_id JOIN users c ON c.id=b.coach_id
            WHERE {' AND '.join(where)} ORDER BY s.start_at""",
        params).fetchall()
    coach_stats = {}
    for r in rows:  # 口径：统计数 == 列表中 completed 预约数（同一结果集，天然同口径）
        if r["status"] == "completed":
            coach_stats[str(r["coach_id"])] = coach_stats.get(str(r["coach_id"]), 0) + 1
    wallets = [dict(r) for r in conn.execute(
        "SELECT w.member_id, w.balance, u.name AS member_name FROM wallets w"
        " JOIN users u ON u.id=w.member_id ORDER BY w.member_id").fetchall()]
    return {"bookings": [serialize_booking(r) for r in rows],
            "coach_stats": coach_stats, "wallets": wallets}
