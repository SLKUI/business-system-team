"""test_qa_independent.py — 独立 QA 验收（严过关）。

专打 test_e2e.py 未覆盖/未充分覆盖的边界与错误路径，不复用其断言、不动 gym.db。
独立库：qa_independent.db（主）/ qa_independent_cold.db（冷启动）；端口 8797。
纯标准库：ThreadingHTTPServer 起真服务 + urllib 发真请求 + 直读 SQLite 断言 + 静态 SQL 审计。
运行：python3 test_qa_independent.py    退出码 0=全绿，1=有失败。
"""
import json
import os
import re
import socket
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import app as appmod          # noqa: E402
import db as dbmod            # noqa: E402
from seed import CREDENTIALS, seed as seed_db  # noqa: E402

QA_DB = os.path.join(BASE, "qa_independent.db")
COLD_DB = os.path.join(BASE, "qa_independent_cold.db")
PORT = 8797

RESULTS = []


def check(name, cond, detail=""):
    ok = bool(cond)
    RESULTS.append((ok, name, detail))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else f"  :: {detail}"), flush=True)
    return ok


def rm_db(path):
    for suffix in ("", "-wal", "-shm"):
        p = path + suffix
        if os.path.exists(p):
            os.remove(p)


def iso(hours, minutes=0):
    return (datetime.now(timezone.utc) + timedelta(hours=hours, minutes=minutes)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


class Client:
    def __init__(self, port):
        self.base = f"http://127.0.0.1:{port}"

    def req(self, method, path, body=None, token=None, raw_body=None):
        data = (raw_body if raw_body is not None
                else (json.dumps(body).encode() if body is not None else None))
        r = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            r.add_header("Content-Type", "application/json")
        if token:
            r.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, (json.loads(raw) if raw else {})
            except ValueError:
                return e.code, {"error": "BAD_BODY"}


def start_server(db_file, port=PORT):
    srv = appmod.make_server(db_file, port=port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, Client(port)


def conn(path=QA_DB):
    c = sqlite3.connect(path, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def q1(sql, params=(), path=QA_DB):
    c = conn(path)
    try:
        r = c.execute(sql, params).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


def dexec(sql, params=(), path=QA_DB):
    c = conn(path)
    try:
        c.execute(sql, params)
        c.commit()
    finally:
        c.close()


def seed_clean(path):
    seed_db(path)              # 进程内 seed 会遗留已关闭的线程内连接
    dbmod.close_conn(path)     # 必须清缓存，否则后续 get_conn 拿到 closed conn


def ev_count(bid):
    return q1("SELECT COUNT(*) c FROM events WHERE object_type='booking' AND object_id=?",
              (bid,))["c"]


def slot_status(sid):
    return q1("SELECT status FROM slots WHERE id=?", (sid,))["status"]


def bal(mid):
    return q1("SELECT balance FROM wallets WHERE member_id=?", (mid,))["balance"]


def login(cli, key):
    return cli.req("POST", "/api/login",
                   {"phone": CREDENTIALS[key][0], "password": CREDENTIALS[key][1]})


def raw_oversized_body(port=PORT, length=1_100_000):
    """服务端在读取 socket body 前先按 Content-Length 拒收，故只发头、观察真实 400 响应，
    避免 urllib 持续 sendall 触发本机 BrokenPipe（属测试客户端问题，非产品缺陷）。"""
    s = socket.create_connection(("127.0.0.1", port), timeout=20)
    req = (f"POST /api/login HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
           f"Content-Type: application/json\r\nContent-Length: {length}\r\n"
           f"Connection: close\r\n\r\n")
    s.sendall(req.encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = s.recv(4096)
        if not chunk:
            break
        buf += chunk
    idx = buf.find(b"\r\n\r\n")
    head = buf[:idx].decode(errors="replace")
    body = buf[idx + 4:].decode(errors="replace")
    while True:                      # 读到服务端主动关闭，拿到完整错误体
        chunk = s.recv(4096)
        if not chunk:
            break
        body += chunk.decode(errors="replace")
    s.close()
    status = int(head.split(" ")[1])
    return status, head, body


def audit_sql():
    """静态审计：用户值必须走 ? 占位符；动态 SQL 仅允许拼接固定谓词片段。"""
    findings = []
    for fn in ("app.py", "services.py", "db.py"):
        text = open(os.path.join(BASE, fn), encoding="utf-8").read()
        for m in re.finditer(r'f"""(.*?)"""', text, re.S):
            for expr in re.findall(r'\{([^{}]+)\}', m.group(1)):
                if expr.strip() != "' AND '.join(where)":
                    findings.append(f"{fn}: f-string SQL 插值={expr.strip()!r}")
        if re.search(r'\.execute\([^\n]*?%', text):
            findings.append(f"{fn}: execute 出现 %-格式化拼接")
        if re.search(r'\.execute\([^\n]*?\.format\(', text):
            findings.append(f"{fn}: execute 出现 .format() 拼接")
        for m in re.finditer(r'where\.append\(\s*["\']([^"\']*)["\']\s*\)', text):
            if "?" not in m.group(1):
                findings.append(f"{fn}: where 片段缺占位符 {m.group(1)!r}")
    return findings


def test_cold_start():
    """D 类：真正空库 + 首次初始化，均不崩。"""
    rm_db(COLD_DB)
    srv, cli = start_server(COLD_DB)
    try:
        st, b = cli.req("POST", "/api/login", {"phone": "13800000001", "password": "x"})
        check("T0-1 冷启动空库:首次登录(无账号)401非500",
              st == 401 and b.get("error") == "INVALID_CREDENTIALS", (st, b))
        st, b = cli.req("POST", "/api/bookings", {"slot_id": 1})
        check("T0-2 冷启动空库:未登录创建预约401非500", st == 401, (st, b))
        c = sqlite3.connect(COLD_DB)
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        c.close()
        need = {"users", "sessions", "slots", "bookings", "wallets",
                "wallet_entries", "events", "todos"}
        check("T0-3 冷启动空库:schema建表完整(8表)", need <= tables, sorted(tables))
    finally:
        srv.shutdown()
        srv.server_close()
        dbmod.close_conn(COLD_DB)

    rm_db(COLD_DB)
    seed_clean(COLD_DB)
    srv, cli = start_server(COLD_DB)
    try:
        st, b = login(cli, "coach1")
        check("T0-4 冷启动初始化:教练首次登录200", st == 200 and b.get("role") == "coach", (st, b))
        st, b = cli.req("POST", "/api/slots",
                        {"start_at": iso(30), "end_at": iso(31)}, token=b.get("token"))
        check("T0-5 冷启动初始化:首次创建时段201不崩",
              st == 201 and b.get("slot", {}).get("status") == "open", (st, b))
    finally:
        srv.shutdown()
        srv.server_close()
        dbmod.close_conn(COLD_DB)
    rm_db(COLD_DB)


def main():
    print("环境: Python", sys.version.split()[0], "| DB=", QA_DB,
          "| COLD=", COLD_DB, "| PORT=", PORT, flush=True)
    test_cold_start()

    rm_db(QA_DB)
    seed_clean(QA_DB)
    srv, cli = start_server(QA_DB)
    try:
        toks = {}
        for k in CREDENTIALS:
            st, b = login(cli, k)
            check(f"S1 登录 {k} 200", st == 200 and bool(b.get("token")), (st, b))
            toks[k] = b["token"]
        u = {k: q1("SELECT id FROM users WHERE phone=?", (CREDENTIALS[k][0],))["id"]
             for k in CREDENTIALS}
        uA, uB, uC1, uC2 = u["memberA"], u["memberB"], u["coach1"], u["coach2"]
        tA, tB, tC1, tC2, tO = (toks["memberA"], toks["memberB"], toks["coach1"],
                               toks["coach2"], toks["owner"])

        # ---------- T1 错误凭证不区分 + token ----------
        st1, b1 = cli.req("POST", "/api/login", {"phone": "13999999999", "password": "x"})
        st2, b2 = cli.req("POST", "/api/login",
                          {"phone": CREDENTIALS["memberA"][0], "password": "wrong"})
        check("T1-1 F01 错账号/错密码均401且同错误码(不区分)",
              st1 == 401 and st2 == 401
              and b1.get("error") == b2.get("error") == "INVALID_CREDENTIALS", (st1, b1, st2, b2))
        _, bok = login(cli, "memberA")
        check("T1-2 登录响应无敏感字段",
              not ({"password_hash", "salt", "password"} & set(bok)), bok)
        dexec("INSERT INTO sessions(token,user_id,expires_at) VALUES(?,?,?)",
              ("qa_expired_token", uA, "2000-01-01T00:00:00Z"))
        st, b = cli.req("GET", "/api/slots", token="qa_expired_token")
        check("T1-3 过期token 401 UNAUTHORIZED", st == 401 and b.get("error") == "UNAUTHORIZED", (st, b))
        st, b = cli.req("GET", "/api/slots", token="qa_forged_token_zzz")
        check("T1-4 伪造token 401 UNAUTHORIZED", st == 401 and b.get("error") == "UNAUTHORIZED", (st, b))

        # ---------- T2 越权 ----------
        st, b = cli.req("POST", "/api/bookings", {"slot_id": 1})
        check("T2-1 未登录创建预约 401", st == 401 and b.get("error") == "UNAUTHORIZED", (st, b))
        st, b = cli.req("GET", "/api/dashboard", token=tA)
        check("T2-2 会员访问 /dashboard 403", st == 403 and b.get("error") == "FORBIDDEN", (st, b))
        st, b = cli.req("POST", "/api/slots",
                        {"start_at": iso(21), "end_at": iso(22)}, token=tC1)
        s_admin = b["slot"]["id"]
        _, b = cli.req("POST", "/api/bookings", {"slot_id": s_admin}, token=tA)
        b_admin = b["booking"]["id"]
        for act in ("confirm", "reject", "complete"):
            st, b = cli.req("POST", f"/api/bookings/{b_admin}/{act}",
                            {"reason": "x"} if act == "reject" else None, token=tC2)
            check(f"T2-3 教练2操作教练1的预约({act}) 403 FORBIDDEN",
                  st == 403 and b.get("error") == "FORBIDDEN", (st, b))

        # ---------- T3 输入边界 ----------
        st, b = cli.req("POST", f"/api/members/{uB}/topup", {"sessions": -5}, token=tO)
        check("T3-1 负数充值 400 INVALID_AMOUNT", st == 400 and b.get("error") == "INVALID_AMOUNT", (st, b))
        st, b = cli.req("POST", f"/api/members/{uB}/topup", {"sessions": "abc"}, token=tO)
        check("T3-2 非数字充值 400 INVALID_AMOUNT", st == 400 and b.get("error") == "INVALID_AMOUNT", (st, b))
        for bad in ("abc", True, 1.5):
            st, b = cli.req("POST", "/api/bookings", {"slot_id": bad}, token=tA)
            check(f"T3-3 非数字slot_id({bad!r}) 400非500",
                  st == 400 and b.get("error") == "INVALID_PARAM", (st, b))
        st, b = cli.req("POST", "/api/login", {"phone": "1" * 100000, "password": "x"})
        check("T3-4 超长字段登录 401非500", st == 401, (st, b))
        st, head, body = raw_oversized_body()
        check("T3-5 超大body 400 BODY_TOO_LARGE非500",
              st == 400 and "BODY_TOO_LARGE" in body, (st, head, body))
        st, b = cli.req("POST", "/api/login", {"phone": "' OR '1'='1", "password": "' OR '1'='1"})
        check("T3-6 SQLi登录 401非500且未绕过",
              st == 401 and b.get("error") == "INVALID_CREDENTIALS", (st, b))
        st, b = cli.req("GET", "/api/dashboard?status=%27%20OR%20%271%27%3D%271", token=tO)
        check("T3-7 SQLi status参数 200空结果非500", st == 200 and b.get("bookings") == [], (st, b))
        st, b = cli.req("GET", "/api/dashboard?coach_id=1%20OR%201%3D1", token=tO)
        check("T3-8 SQLi coach_id参数 400非500",
              st == 400 and b.get("error") == "INVALID_PARAM", (st, b))
        st, b = cli.req("GET", "/api/slots?date=%27%20OR%20%271%27%3D%271", token=tA)
        check("T3-9 SQLi date参数 200非500", st == 200, (st, b))
        st, b = cli.req("POST", "/api/slots",
                        {"start_at": iso(22), "end_at": iso(23)}, token=tC2)
        s_inj = b["slot"]["id"]
        _, b = cli.req("POST", "/api/bookings", {"slot_id": s_inj}, token=tA)
        b_inj = b["booking"]["id"]
        inj = "'; DROP TABLE slots;--"
        st, b = cli.req("POST", f"/api/bookings/{b_inj}/reject", {"reason": inj}, token=tC2)
        c = sqlite3.connect(QA_DB)
        tbl = c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='slots'").fetchone()[0]
        stored = c.execute("SELECT reject_reason FROM bookings WHERE id=?", (b_inj,)).fetchone()[0]
        c.close()
        check("T3-10 SQLi reason字面存储且表未被删 非500",
              st == 200 and tbl == 1 and stored == inj, (st, b, tbl, stored))

        # ---------- T4 恰2h边界 ±1分钟 ----------
        st, b = cli.req("POST", "/api/slots",
                        {"start_at": iso(2, 1), "end_at": iso(2, 31)}, token=tC1)
        s_plus = b["slot"]["id"]
        _, b = cli.req("POST", "/api/bookings", {"slot_id": s_plus}, token=tA)
        b_plus = b["booking"]["id"]
        st, b = cli.req("POST", f"/api/bookings/{b_plus}/cancel", token=tA)
        check("T4-1 恰2h+1min取消成功200 cancelled",
              st == 200 and b["booking"]["status"] == "cancelled", (st, b))
        st, b = cli.req("POST", "/api/slots",
                        {"start_at": iso(2, -1), "end_at": iso(2, 29)}, token=tC2)
        s_minus = b["slot"]["id"]
        _, b = cli.req("POST", "/api/bookings", {"slot_id": s_minus}, token=tA)
        b_minus = b["booking"]["id"]
        st, b = cli.req("POST", f"/api/bookings/{b_minus}/cancel", token=tA)
        check("T4-2 恰2h-1min取消403 CANCEL_TOO_LATE",
              st == 403 and b.get("error") == "CANCEL_TOO_LATE", (st, b))

        # ---------- T5 取消/拒绝释放后他人重约 ----------
        dexec("UPDATE wallets SET balance=10 WHERE member_id=?", (uB,))
        st, b = cli.req("POST", "/api/slots",
                        {"start_at": iso(5), "end_at": iso(6)}, token=tC1)
        s_cancel = b["slot"]["id"]
        _, b = cli.req("POST", "/api/bookings", {"slot_id": s_cancel}, token=tA)
        st, b = cli.req("POST", f"/api/bookings/{b['booking']['id']}/cancel", token=tA)
        check("T5-1 取消成功", st == 200, (st, b))
        check("T5-2 取消后slot真实回open", slot_status(s_cancel) == "open", slot_status(s_cancel))
        st, b = cli.req("POST", "/api/bookings", {"slot_id": s_cancel}, token=tB)
        check("T5-3 取消后会员B可重新预约201",
              st == 201 and b["booking"]["member_id"] == uB, (st, b))
        check("T5-4 重约后slot重新occupied", slot_status(s_cancel) == "occupied", slot_status(s_cancel))

        st, b = cli.req("POST", "/api/slots",
                        {"start_at": iso(7), "end_at": iso(8)}, token=tC2)
        s_rej = b["slot"]["id"]
        _, b = cli.req("POST", "/api/bookings", {"slot_id": s_rej}, token=tA)
        st, b = cli.req("POST", f"/api/bookings/{b['booking']['id']}/reject",
                        {"reason": "教练临时有事"}, token=tC2)
        check("T5-5 拒绝成功", st == 200 and b["booking"]["status"] == "rejected", (st, b))
        check("T5-6 拒绝后slot真实回open", slot_status(s_rej) == "open", slot_status(s_rej))
        st, b = cli.req("POST", "/api/bookings", {"slot_id": s_rej}, token=tB)
        check("T5-7 拒绝后会员B可重新预约201",
              st == 201 and b["booking"]["member_id"] == uB, (st, b))

        # ---------- T6 余额并发扣减 ----------
        # 前置修正（仅测试夹具，不动任何断言）：B1-2 修复后活跃预约按单占用可用额度，
        # 前序用例遗留的 booked/confirmed 单会使“余额=1”不再等于“可用额度=1”。
        # 先释放这些遗留单与对应时段，保持 T6“两会员各剩1课时并发约不同时段”原意。
        dexec("UPDATE bookings SET status='cancelled' WHERE member_id IN (?,?)"
              " AND status IN ('booked','confirmed')", (uA, uB))
        dexec("UPDATE slots SET status='open' WHERE status='occupied' AND id NOT IN"
              " (SELECT slot_id FROM bookings WHERE status IN ('booked','confirmed'))")
        dexec("UPDATE wallets SET balance=1 WHERE member_id=?", (uA,))
        dexec("UPDATE wallets SET balance=1 WHERE member_id=?", (uB,))
        st, b = cli.req("POST", "/api/slots", {"start_at": iso(10), "end_at": iso(11)}, token=tC1)
        s_a = b["slot"]["id"]
        st, b = cli.req("POST", "/api/slots", {"start_at": iso(11), "end_at": iso(12)}, token=tC2)
        s_b = b["slot"]["id"]
        outs, bar = [], threading.Barrier(2)

        def bookcb(tok, sid):
            bar.wait()
            outs.append(cli.req("POST", "/api/bookings", {"slot_id": sid}, token=tok))

        ths = [threading.Thread(target=bookcb, args=(t, s)) for t, s in ((tA, s_a), (tB, s_b))]
        [t.start() for t in ths]
        [t.join() for t in ths]
        check("T6-1 两会员各剩1课时并发约不同时段均201",
              sorted(x[0] for x in outs) == [201, 201], outs)
        check("T6-2 并发约课后两人余额非负(约课不扣,仍=1)",
              bal(uA) == 1 and bal(uB) == 1, (bal(uA), bal(uB)))
        bA = next(x[1]["booking"]["id"] for x in outs if x[1]["booking"]["member_id"] == uA)
        bB = next(x[1]["booking"]["id"] for x in outs if x[1]["booking"]["member_id"] == uB)
        cli.req("POST", f"/api/bookings/{bA}/confirm", token=tC1)
        cli.req("POST", f"/api/bookings/{bB}/confirm", token=tC2)
        outs2, bar2 = [], threading.Barrier(2)

        def cmplcb(tok, bid):
            bar2.wait()
            outs2.append(cli.req("POST", f"/api/bookings/{bid}/complete", token=tok))

        ths = [threading.Thread(target=cmplcb, args=(t, bid)) for t, bid in ((tC1, bA), (tC2, bB))]
        [t.start() for t in ths]
        [t.join() for t in ths]
        check("T6-3 并发完成均200且completed",
              sorted(x[0] for x in outs2) == [200, 200]
              and all(x[1]["booking"]["status"] == "completed" for x in outs2), outs2)
        check("T6-4 并发扣减后两人余额=0且非负", bal(uA) == 0 and bal(uB) == 0, (bal(uA), bal(uB)))
        ca = q1("SELECT COUNT(*) c FROM wallet_entries WHERE type='consume' AND member_id=?", (uA,))["c"]
        cb = q1("SELECT COUNT(*) c FROM wallet_entries WHERE type='consume' AND member_id=?", (uB,))["c"]
        check("T6-5 每人仅1条consume流水(无重复扣)", ca == 1 and cb == 1, (ca, cb))

        # ---------- T7 顶层审计：事件 +1 / SQL 无裸拼接 / 脱敏 ----------
        dexec("UPDATE wallets SET balance=5 WHERE member_id=?", (uA,))
        st, b = cli.req("POST", "/api/slots", {"start_at": iso(15), "end_at": iso(16)}, token=tC1)
        _, b = cli.req("POST", "/api/bookings", {"slot_id": b["slot"]["id"]}, token=tA)
        bid = b["booking"]["id"]
        check("T7-1 每次流转events+1(created=1)", ev_count(bid) == 1, ev_count(bid))
        cli.req("POST", f"/api/bookings/{bid}/confirm", token=tC1)
        check("T7-2 confirmed后events=2", ev_count(bid) == 2, ev_count(bid))
        cli.req("POST", f"/api/bookings/{bid}/complete", token=tC1)
        check("T7-3 completed后events=3", ev_count(bid) == 3, ev_count(bid))

        st, b = cli.req("POST", "/api/slots", {"start_at": iso(17), "end_at": iso(18)}, token=tC1)
        _, b = cli.req("POST", "/api/bookings", {"slot_id": b["slot"]["id"]}, token=tA)
        bid2 = b["booking"]["id"]
        cli.req("POST", f"/api/bookings/{bid2}/reject", {"reason": "x"}, token=tC1)
        check("T7-4 rejected后events=2", ev_count(bid2) == 2, ev_count(bid2))

        st, b = cli.req("POST", "/api/slots", {"start_at": iso(19), "end_at": iso(20)}, token=tC1)
        _, b = cli.req("POST", "/api/bookings", {"slot_id": b["slot"]["id"]}, token=tA)
        bid3 = b["booking"]["id"]
        cli.req("POST", f"/api/bookings/{bid3}/cancel", token=tA)
        check("T7-5 cancelled后events=2", ev_count(bid3) == 2, ev_count(bid3))

        findings = audit_sql()
        check("T7-6 SQL无裸字符串拼接(用户值均?参数化)", not findings, findings)
        st, b = cli.req("GET", "/api/bookings", token=tA)
        bad = [k for bk in b.get("bookings", []) for k in bk if k in ("password_hash", "salt", "password")]
        masked = all("****" in bk.get("member_phone", "") for bk in b.get("bookings", []))
        check("T7-7 列表无敏感字段且手机号脱敏", st == 200 and not bad and masked, (bad, b.get("bookings")))
    finally:
        srv.shutdown()
        srv.server_close()

    passed = sum(1 for ok, _, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\n===== QA INDEPENDENT RESULT: {passed}/{total} passed, {total - passed} failed =====",
          flush=True)
    if passed != total:
        for ok, name, detail in RESULTS:
            if not ok:
                print("  FAILED:", name, "::", detail)
        sys.exit(1)


if __name__ == "__main__":
    main()
