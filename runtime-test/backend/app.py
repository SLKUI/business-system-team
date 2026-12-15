"""app.py — 纯标准库 HTTP 路由层（http.server.ThreadingHTTPServer）
分层：routes(校验/鉴权/白名单序列化) → services(状态机/事务/口径) → db(连接/事务)。
鉴权：Bearer 不透明 token（sessions 表可吊销）；need(role) → 403；行级校验 → 403；
未登录 → 401；409 仅状态冲突；错误体一律 {"error": "CODE"}。"""
import json
import os
import re
import secrets
import sqlite3
import sys
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import db
import services
from services import ApiError

# ---------------- 序列化白名单（手机号脱敏） ----------------

def mask_phone(phone):
    p = str(phone or "")
    return p[:3] + "****" + p[-4:] if len(p) >= 8 else p


# ---------------- Handlers: (handler, conn, user, match, body, query) ----------------

def h_login(conn, user, match, body, query):
    phone = str(body.get("phone") or "").strip()
    password = str(body.get("password") or "")
    u = conn.execute("SELECT * FROM users WHERE phone=?", (phone,)).fetchone()
    if not u or not services.verify_password(password, u["salt"], u["password_hash"]):
        raise ApiError(401, "INVALID_CREDENTIALS")  # F01 不区分账号/密码错
    token = secrets.token_urlsafe(32)
    expires = services.fmt(services.now_dt() + timedelta(days=7))
    conn.execute("INSERT INTO sessions(token,user_id,expires_at) VALUES(?,?,?)",
                 (token, u["id"], expires))
    return 200, {"token": token, "role": u["role"], "name": u["name"],
                 "user_id": u["id"], "phone": mask_phone(u["phone"])}


def h_slots(conn, user, match, body, query):
    sql = ("SELECT s.*, u.name AS coach_name FROM slots s JOIN users u ON u.id=s.coach_id"
           " WHERE s.status='open' AND s.start_at>?")  # F02 仅未开始且未占用
    params = [services.now_str()]
    if query.get("coach_id"):
        sql += " AND s.coach_id=?"
        params.append(int(query["coach_id"]))
    if query.get("date"):
        sql += " AND s.start_at LIKE ?"
        params.append(str(query["date"]) + "%")
    sql += " ORDER BY s.start_at"
    rows = conn.execute(sql, params).fetchall()
    return 200, {"slots": [dict(id=r["id"], coach_id=r["coach_id"], coach_name=r["coach_name"],
                                start_at=r["start_at"], end_at=r["end_at"], status=r["status"])
                           for r in rows]}


def h_book(conn, user, match, body, query):
    slot_id = body.get("slot_id")
    if not isinstance(slot_id, int) or isinstance(slot_id, bool):
        raise ApiError(400, "INVALID_PARAM")
    return 201, {"booking": services.create_booking(conn, user["id"], slot_id)}


def h_confirm(conn, user, match, body, query):
    return 200, {"booking": services.confirm_booking(conn, int(match.group(1)), user["id"])}


def h_reject(conn, user, match, body, query):
    return 200, {"booking": services.reject_booking(conn, int(match.group(1)), user["id"],
                                                    body.get("reason"))}


def h_complete(conn, user, match, body, query):
    booking, balance = services.complete_booking(conn, int(match.group(1)), user["id"])
    return 200, {"booking": booking, "balance": balance}


def h_cancel(conn, user, match, body, query):
    return 200, {"booking": services.cancel_booking(conn, int(match.group(1)), user["id"])}


def h_list_bookings(conn, user, match, body, query):
    where, params = ["1=1"], []
    if user["role"] == "member":  # 行级：本人预约
        where.append("b.member_id=?")
        params.append(user["id"])
    elif user["role"] == "coach":  # 行级：本人时段
        where.append("b.coach_id=?")
        params.append(user["id"])
    if query.get("status"):
        where.append("b.status=?")
        params.append(str(query["status"]))
    rows = conn.execute(
        f"""SELECT b.*, s.start_at AS slot_start, s.end_at AS slot_end,
            m.name AS member_name, m.phone AS member_phone, c.name AS coach_name
            FROM bookings b JOIN slots s ON s.id=b.slot_id
            JOIN users m ON m.id=b.member_id JOIN users c ON c.id=b.coach_id
            WHERE {' AND '.join(where)} ORDER BY s.start_at DESC""", params).fetchall()
    out = []
    for r in rows:
        d = services.serialize_booking(r)
        d["member_phone"] = mask_phone(r["member_phone"])
        out.append(d)
    return 200, {"bookings": out}


def h_dashboard(conn, user, match, body, query):
    coach_id = None
    if query.get("coach_id"):
        try:
            coach_id = int(query["coach_id"])
        except ValueError:
            raise ApiError(400, "INVALID_PARAM")
    stats = services.compute_stats(conn, status=query.get("status") or None,
                                   coach_id=coach_id, date=query.get("date") or None)
    return 200, stats


def h_topup(conn, user, match, body, query):
    balance, entry_id = services.topup_member(conn, int(match.group(1)),
                                             body.get("sessions"), user["id"])
    return 200, {"balance": balance, "entry_id": entry_id}


def h_create_slot(conn, user, match, body, query):
    if user["role"] == "coach":
        coach_id = user["id"]
        if body.get("coach_id") not in (None, user["id"]):
            raise ApiError(403, "FORBIDDEN")
    else:
        coach_id = body.get("coach_id")
        if not isinstance(coach_id, int) or isinstance(coach_id, bool):
            raise ApiError(400, "INVALID_PARAM")
    return 201, {"slot": services.create_slot(conn, coach_id, body.get("start_at"),
                                             body.get("end_at"), user["id"])}


def h_delete_slot(conn, user, match, body, query):
    services.delete_slot(conn, int(match.group(1)), user)
    return 204, None


def h_todos(conn, user, match, body, query):
    rows = conn.execute(
        """SELECT t.id, t.object_type, t.object_id, t.status, t.created_at,
                  b.code AS booking_code, b.status AS booking_status, s.start_at AS slot_start
           FROM todos t
           LEFT JOIN bookings b ON b.id=t.object_id AND t.object_type='booking'
           LEFT JOIN slots s ON s.id=b.slot_id
           WHERE t.assignee_id=? AND t.status='pending' ORDER BY t.id DESC""",
        (user["id"],)).fetchall()
    return 200, {"todos": [dict(r) for r in rows]}


# ---------------- 路由表（roles: None=公开；set()=任意登录；非空=need(role)） ----------------

PUBLIC = None
ANY = frozenset()

ROUTES = [
    ("POST",   re.compile(r"^/api/login$"),                      PUBLIC, h_login),
    ("GET",    re.compile(r"^/api/slots$"),                       ANY,    h_slots),
    ("POST",   re.compile(r"^/api/bookings$"),                    {"member"}, h_book),
    ("POST",   re.compile(r"^/api/bookings/(\d+)/confirm$"),      {"coach"},  h_confirm),
    ("POST",   re.compile(r"^/api/bookings/(\d+)/reject$"),       {"coach"},  h_reject),
    ("POST",   re.compile(r"^/api/bookings/(\d+)/complete$"),     {"coach"},  h_complete),
    ("POST",   re.compile(r"^/api/bookings/(\d+)/cancel$"),       {"member"}, h_cancel),
    ("GET",    re.compile(r"^/api/bookings$"),                    ANY,    h_list_bookings),
    ("GET",    re.compile(r"^/api/dashboard$"),                   {"owner"}, h_dashboard),
    ("POST",   re.compile(r"^/api/members/(\d+)/topup$"),         {"owner"}, h_topup),
    ("POST",   re.compile(r"^/api/slots$"),                       {"coach", "owner"}, h_create_slot),
    ("DELETE", re.compile(r"^/api/slots/(\d+)$"),                 {"coach", "owner"}, h_delete_slot),
    ("GET",    re.compile(r"^/api/todos$"),                       ANY,    h_todos),
]


class Handler(BaseHTTPRequestHandler):
    server_version = "GymServer/1.0"

    def log_message(self, *args):
        pass

    # ---- 基础设施 ----
    def _send(self, status, payload):
        if status == 204:
            self.send_response(204)
            self.end_headers()
            return
        body = json.dumps(payload if payload is not None else {},
                          ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1_000_000:
            raise ApiError(400, "BODY_TOO_LARGE")
        return self.rfile.read(n) if n > 0 else b""

    def _authenticate(self, conn):
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            raise ApiError(401, "UNAUTHORIZED")
        token = header[7:].strip()
        row = conn.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id"
            " WHERE s.token=? AND s.expires_at>?",
            (token, services.now_str())).fetchone()
        if not row:
            raise ApiError(401, "UNAUTHORIZED")
        return row

    # ---- 分发 ----
    def _route(self, method):
        parsed = urlparse(self.path)
        path, query = parsed.path, {k: v[0] for k, v in parse_qs(parsed.query).items()}
        conn = db.get_conn(self.server.db_path)
        try:
            body = {}
            if method == "POST":
                raw = self._read_body()
                try:
                    body = json.loads(raw) if raw else {}
                except ValueError:
                    raise ApiError(400, "BAD_JSON")
                if not isinstance(body, dict):
                    raise ApiError(400, "BAD_JSON")
            for m, rx, roles, fn in ROUTES:
                if m != method:
                    continue
                match = rx.match(path)
                if not match:
                    continue
                user = None
                if roles is not PUBLIC:
                    user = self._authenticate(conn)
                    if roles and user["role"] not in roles:  # need(role) 拦截
                        raise ApiError(403, "FORBIDDEN")
                status, payload = fn(conn, user, match, body, query)
                self._send(status, payload)
                return
            raise ApiError(404, "NOT_FOUND")
        except ApiError as e:
            self._send(e.status, {"error": e.code})
        except sqlite3.Error as e:
            # 只回错误码，不回 detail；异常详情写服务端 stderr 供排查，避免泄露 SQL/表结构
            print(f"[SERVER_ERROR] {type(e).__name__}: {e}", file=sys.stderr)
            self._send(500, {"error": "DB_ERROR"})
        except Exception as e:  # 未知异常归一化：仅回码，详情落服务端 stderr，不向客户端泄露
            print(f"[SERVER_ERROR] {type(e).__name__}: {e}", file=sys.stderr)
            self._send(500, {"error": "INTERNAL"})
        finally:
            db.close_conn(self.server.db_path)

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_DELETE(self):
        self._route("DELETE")


# ---------------- 服务器工厂 / CLI 入口 ----------------

def make_server(db_file, host="127.0.0.1", port=0):
    db.migrate(db_file)  # 空库冷启动：先迁移建表
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.db_path = db_file
    return srv


def main():
    port = int(os.environ.get("GYM_PORT", "8000"))
    srv = make_server(db.db_path(), port=port)
    print(f"gym server listening http://127.0.0.1:{port} db={srv.db_path}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
