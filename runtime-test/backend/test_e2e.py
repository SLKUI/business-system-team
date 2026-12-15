"""test_e2e.py — E2E 实测（纯标准库）：threading 内起真实服务，urllib 发真实请求。
覆盖：①并发抢同一时段仅1成功 ②F05重复complete幂等只扣1课时 ③F06 2h规则
④会员操作他人预约403 ⑤余额不足409 NO_BALANCE ⑥非法流转409 ⑦空库冷启动不崩
⑧店长统计口径=completed 数。（先 python3 seed.py）"""
import json
import os
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import db       # noqa: E402
import app as appmod  # noqa: E402
from seed import CREDENTIALS  # noqa: E402

DB_MAIN = os.path.join(BASE, "gym.db")
DB_COLD = os.path.join(BASE, "gym_cold.db")

RESULTS = []


def check(name, cond, detail=""):
    ok = bool(cond)
    RESULTS.append((ok, name))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else f"  :: {detail}"))


def rm_db(path):
    for suffix in ("", "-wal", "-shm"):
        p = path + suffix
        if os.path.exists(p):
            os.remove(p)


def slot_iso(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Client:
    def __init__(self, base):
        self.base = base

    def req(self, method, path, body=None, token=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            r.add_header("Content-Type", "application/json")
        if token:
            r.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(r, timeout=15) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, (json.loads(raw) if raw else {})
            except ValueError:
                return e.code, {"error": "BAD_BODY"}


def start_server(db_file):
    srv = appmod.make_server(db_file)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    return srv, Client(f"http://127.0.0.1:{port}")


def q(sql, params=()):
    """直读主库断言（WAL 下并发读安全）"""
    conn = sqlite3.connect(DB_MAIN)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(sql, params).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def uid(key):
    return q("SELECT id FROM users WHERE phone=?", (CREDENTIALS[key][0],))["id"]


def balance_of(member_id):
    return q("SELECT balance FROM wallets WHERE member_id=?", (member_id,))["balance"]


def consume_count(booking_id):
    conn = sqlite3.connect(DB_MAIN)
    try:
        return conn.execute("SELECT COUNT(*) FROM wallet_entries WHERE type='consume' AND ref_id=?",
                            (booking_id,)).fetchone()[0]
    finally:
        conn.close()


def main():
    # ========== T1 空库冷启动（⑦）：不存在的新库文件，起服不崩、能正常鉴权应答 ==========
    rm_db(DB_COLD)
    srv_cold, cli_cold = start_server(DB_COLD)
    st, body = cli_cold.req("POST", "/api/login", {"phone": "13800000001", "password": "x"})
    check("T1-1 ⑦空库冷启动:错误凭证登录 401", st == 401 and body.get("error") == "INVALID_CREDENTIALS", (st, body))
    st, body = cli_cold.req("GET", "/api/slots")
    check("T1-2 ⑦空库冷启动:未登录 401", st == 401 and body.get("error") == "UNAUTHORIZED", (st, body))
    st, body = cli_cold.req("POST", "/api/login", {"phone": CREDENTIALS["memberA"][0],
                                                   "password": CREDENTIALS["memberA"][1]})
    check("T1-3 ⑦空库冷启动:登录不存在账号 401(不崩)", st == 401 and body.get("error") == "INVALID_CREDENTIALS", (st, body))
    srv_cold.shutdown()
    srv_cold.server_close()
    rm_db(DB_COLD)

    # ========== 主库（已 seed）起服 ==========
    srv, cli = start_server(DB_MAIN)
    try:
        # ---- T2 登录（F01） ----
        tokens = {}
        for key, (phone, password, role, _name) in CREDENTIALS.items():
            st, body = cli.req("POST", "/api/login", {"phone": phone, "password": password})
            check(f"T2-1 登录成功 {key} 角色={role}", st == 200 and body.get("role") == role, (st, body))
            tokens[key] = body.get("token")
        st, body = cli.req("POST", "/api/login", {"phone": CREDENTIALS["memberA"][0], "password": "wrong"})
        check("T2-2 F01 错误密码 401 且提示不区分账号/密码错",
              st == 401 and body.get("error") == "INVALID_CREDENTIALS", (st, body))
        st, body = cli.req("POST", "/api/login", {"phone": CREDENTIALS["memberA"][0],
                                                   "password": CREDENTIALS["memberA"][1]})
        check("T2-3 成功登录手机号脱敏 138****", body.get("phone") == "138****0004", body)

        tokO, tokC1, tokC2 = tokens["owner"], tokens["coach1"], tokens["coach2"]
        tokA, tokB = tokens["memberA"], tokens["memberB"]
        uA, uB, uC1, uC2 = uid("memberA"), uid("memberB"), uid("coach1"), uid("coach2")

        # ---- T3 F02 可约时段 ----
        st, body = cli.req("GET", "/api/slots", token=tokA)
        slots = body.get("slots", [])
        check("T3-1 F02 仅显示未开始且未占用时段", st == 200 and len(slots) == 2
              and all(s["status"] == "open" and s["start_at"] > datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")
                      for s in slots), (st, body))
        s_c2_seed = next(s["id"] for s in slots if s["coach_id"] == uC2)

        # ---- T4 余额不足（F03/⑤） ----
        st, body = cli.req("POST", "/api/bookings", {"slot_id": s_c2_seed}, token=tokB)
        check("T4-1 ⑤余额不足约课 409 NO_BALANCE", st == 409 and body.get("error") == "NO_BALANCE", (st, body))

        # ---- T5 充值（F08） ----
        st, body = cli.req("POST", f"/api/members/{uB}/topup", {"sessions": 5}, token=tokO)
        check("T5-1 F08 充值+5 返回新余额5", st == 200 and body.get("balance") == 5, (st, body))
        st, body = cli.req("POST", f"/api/members/{uB}/topup", {"sessions": 0}, token=tokO)
        check("T5-2 充值数量非法 400", st == 400 and body.get("error") == "INVALID_AMOUNT", (st, body))
        st, body = cli.req("POST", "/api/members/9999/topup", {"sessions": 3}, token=tokO)
        check("T5-3 充值会员不存在 404", st == 404, (st, body))
        st, body = cli.req("POST", f"/api/members/{uB}/topup", {"sessions": 3}, token=tokA)
        check("T5-4 会员越权充值 403", st == 403 and body.get("error") == "FORBIDDEN", (st, body))

        # ---- T6 并发抢同一时段（F03/①） ----
        st, body = cli.req("POST", "/api/slots", {"start_at": slot_iso(30), "end_at": slot_iso(31)}, token=tokC1)
        check("T6-1 教练建时段 201", st == 201, (st, body))
        sid_race = body["slot"]["id"]
        res, bar = [], threading.Barrier(2)

        def racer(tok):
            bar.wait()
            res.append(cli.req("POST", "/api/bookings", {"slot_id": sid_race}, token=tok))

        ts = [threading.Thread(target=racer, args=(t,)) for t in (tokA, tokB)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        codes = sorted(r[0] for r in res)
        win_body = next((r[1] for r in res if r[0] == 201), None)
        lose_body = next((r[1] for r in res if r[0] == 409), None)
        check("T6-2 ①并发两会员抢同一时段仅1成功(另一409)",
              codes == [201, 409] and lose_body.get("error") == "SLOT_TAKEN", res)
        b_race = win_body["booking"]["id"]
        win_is_A = win_body["booking"]["member_id"] == uA
        uWin, tokWin = (uA, tokA) if win_is_A else (uB, tokB)
        check("T6-3 ①并发后库中该时段仅1条有效预约",
              q("SELECT COUNT(*) AS c FROM bookings WHERE slot_id=? AND status IN ('booked','confirmed')",
                (sid_race,))["c"] == 1, sid_race)
        check("T6-4 F03 约课未扣课时(余额闸不扣减)", balance_of(uWin) == (10 if win_is_A else 5))

        # ---- T7 非法流转与越权（⑥前置+④） ----
        st, body = cli.req("POST", f"/api/bookings/{b_race}/complete", token=tokC1)
        check("T7-1 ⑥booked 直接 complete 409 INVALID_TRANSITION",
              st == 409 and body.get("error") == "INVALID_TRANSITION", (st, body))
        st, body = cli.req("POST", f"/api/bookings/{b_race}/confirm", token=tokA)
        check("T7-2 ④会员执行教练动作(confirm) 403", st == 403 and body.get("error") == "FORBIDDEN", (st, body))
        st, body = cli.req("POST", f"/api/bookings/{b_race}/confirm", token=tokC1)
        check("T7-3 教练确认 booked→confirmed", st == 200 and body["booking"]["status"] == "confirmed", (st, body))

        # ---- T8 完成扣课时幂等（F05/②） ----
        before = balance_of(uWin)
        st, body = cli.req("POST", f"/api/bookings/{b_race}/complete", token=tokC1)
        check("T8-1 F05 完成扣1课时(原子-1)",
              st == 200 and body["booking"]["status"] == "completed" and body["balance"] == before - 1,
              (st, body))
        st, body = cli.req("POST", f"/api/bookings/{b_race}/complete", token=tokC1)
        check("T8-2 F05 重复complete 409(状态机第一道保险)", st == 409, (st, body))
        check("T8-3 ②重复complete后余额仍=before-1(只扣1课时)", balance_of(uWin) == before - 1)
        check("T8-4 ②wallet_entries 唯一键:consume流水仅1条", consume_count(b_race) == 1, consume_count(b_race))

        # ---- T9 取消 2h 规则（F06/③） ----
        st, body = cli.req("POST", "/api/slots", {"start_at": slot_iso(1), "end_at": slot_iso(2)}, token=tokC2)
        s_late = body["slot"]["id"]
        st, body = cli.req("POST", "/api/bookings", {"slot_id": s_late}, token=tokA)
        b_late = body["booking"]["id"]
        bal_before_late = balance_of(uA)
        st, body = cli.req("POST", f"/api/bookings/{b_late}/cancel", token=tokA)
        check("T9-1 F06 距开始<2h 取消 403", st == 403 and body.get("error") == "CANCEL_TOO_LATE", (st, body))
        st, body = cli.req("POST", "/api/slots", {"start_at": slot_iso(26), "end_at": slot_iso(27)}, token=tokC2)
        s_ok = body["slot"]["id"]
        st, body = cli.req("POST", "/api/bookings", {"slot_id": s_ok}, token=tokA)
        b_ok = body["booking"]["id"]
        st, body = cli.req("POST", f"/api/bookings/{b_ok}/cancel", token=tokA)
        check("T9-2 F06 距开始≥2h 取消成功", st == 200 and body["booking"]["status"] == "cancelled", (st, body))
        st, body = cli.req("GET", "/api/slots", token=tokA)
        check("T9-3 F06 取消后时段释放重新可约",
              any(s["id"] == s_ok for s in body.get("slots", [])), (s_ok, body))
        check("T9-4 F06 ≥2h取消不扣课时", balance_of(uA) == bal_before_late)

        # ---- T10 行级越权（④） ----
        st, body = cli.req("POST", f"/api/bookings/{b_late}/cancel", token=tokB)
        check("T10-1 ④会员B取消会员A的预约 403 FORBIDDEN",
              st == 403 and body.get("error") == "FORBIDDEN", (st, body))
        st, body = cli.req("POST", "/api/slots", {"start_at": slot_iso(27), "end_at": slot_iso(28)}, token=tokC1)
        s_c1b = body["slot"]["id"]
        st, body = cli.req("POST", "/api/bookings", {"slot_id": s_c1b}, token=tokA)
        b_c1 = body["booking"]["id"]
        st, body = cli.req("POST", f"/api/bookings/{b_c1}/confirm", token=tokC2)
        check("T10-2 ④教练2操作教练1的预约 403 FORBIDDEN",
              st == 403 and body.get("error") == "FORBIDDEN", (st, body))
        st, body = cli.req("POST", f"/api/bookings/{b_c1}/cancel", token=tokC1)
        check("T10-3 ④教练执行会员动作(cancel) 403", st == 403, (st, body))

        # ---- T11 拒绝（F04） ----
        st, body = cli.req("POST", f"/api/bookings/{b_c1}/reject", token=tokC1)
        check("T11-1 F04 拒绝缺原因 400 REASON_REQUIRED",
              st == 400 and body.get("error") == "REASON_REQUIRED", (st, body))
        st, body = cli.req("POST", f"/api/bookings/{b_c1}/reject", {"reason": "临时有事"}, token=tokC1)
        check("T11-2 F04 拒绝成功且留原因",
              st == 200 and body["booking"]["status"] == "rejected"
              and body["booking"]["reject_reason"] == "临时有事", (st, body))
        st, body = cli.req("GET", "/api/slots", token=tokA)
        check("T11-3 F04 拒绝后时段释放", any(s["id"] == s_c1b for s in body.get("slots", [])), (s_c1b, body))

        # ---- T12 终态不可再流转（⑥） ----
        st, body = cli.req("POST", f"/api/bookings/{b_c1}/complete", token=tokC1)
        check("T12-1 ⑥rejected→complete 409", st == 409, (st, body))
        st, body = cli.req("POST", f"/api/bookings/{b_c1}/reject", {"reason": "x"}, token=tokC1)
        check("T12-2 ⑥终态再拒绝 409", st == 409, (st, body))
        st, body = cli.req("POST", f"/api/bookings/{b_race}/cancel", token=tokWin)
        check("T12-3 ⑥completed→cancel 409(本人操作,行级校验后状态机拒绝)",
              st == 409, (st, body))

        # ---- T13 排班维护（S01） ----
        st, body = cli.req("DELETE", f"/api/slots/{s_late}", token=tokC2)
        check("T13-1 S01 占用中删时段 409 SLOT_OCCUPIED",
              st == 409 and body.get("error") == "SLOT_OCCUPIED", (st, body))
        st, body = cli.req("POST", "/api/slots", {"start_at": slot_iso(40), "end_at": slot_iso(41)}, token=tokC1)
        s_free = body["slot"]["id"]
        st, body = cli.req("DELETE", f"/api/slots/{s_free}", token=tokC2)
        check("T13-2 ④教练2删教练1的时段 403", st == 403, (st, body))
        st, body = cli.req("DELETE", f"/api/slots/{s_free}", token=tokC1)
        check("T13-3 S01 空闲时段删除 204", st == 204, (st, body))

        # ---- T14 待办（S02） ----
        st, body = cli.req("GET", "/api/todos", token=tokC2)
        check("T14-1 S02 教练收到新预约待办", st == 200 and len(body.get("todos", [])) >= 1, (st, body))
        st, body = cli.req("GET", "/api/todos", token=tokWin)
        check("T14-2 S02 会员收到确认/完成通知待办", st == 200 and len(body.get("todos", [])) >= 1, (st, body))

        # ---- T15 看板与统计口径（F07/⑧） ----
        st, body = cli.req("GET", "/api/dashboard", token=tokO)
        comp = [b for b in body.get("bookings", []) if b["status"] == "completed"]
        # 独立 SQL 期望值：不再用响应自身 bookings 互证 coach_stats（同源恒真），
        # 直接以库中 completed 预约数为唯一基准；如有 coach/date 过滤需在此同步加条件。
        completed_in_db = q("SELECT COUNT(*) AS c FROM bookings WHERE status='completed'")["c"]
        check("T15-1 F07 店长看板 200", st == 200 and "bookings" in body, (st, body))
        check("T15-2 ⑧教练统计口径=库中completed数(独立SQL)",
              st == 200 and len(comp) == completed_in_db
              and sum(body.get("coach_stats", {}).values()) == completed_in_db
              and completed_in_db >= 1,
              (body.get("coach_stats"), completed_in_db, comp))
        st, body = cli.req("GET", "/api/dashboard?status=completed", token=tokO)
        check("T15-3 F07 状态筛选生效且口径一致(独立SQL)",
              st == 200 and len(body["bookings"]) == completed_in_db
              and sum(body["coach_stats"].values()) == completed_in_db,
              (st, body, completed_in_db))
        st, body = cli.req("GET", "/api/dashboard", token=tokA)
        check("T15-4 会员访问看板 403", st == 403 and body.get("error") == "FORBIDDEN", (st, body))

        # ---- T16 预约列表可见性（行级） ----
        st, body = cli.req("GET", "/api/bookings", token=tokA)
        check("T16-1 会员只见本人预约", st == 200 and all(b["member_id"] == uA for b in body["bookings"]), (st, body))
        st, body = cli.req("GET", "/api/bookings", token=tokC1)
        check("T16-2 教练只见本人时段预约", st == 200 and all(b["coach_id"] == uC1 for b in body["bookings"]), (st, body))
        st, body = cli.req("GET", "/api/bookings?status=cancelled", token=tokA)
        check("T16-3 列表状态筛选生效", st == 200 and body["bookings"]
              and all(b["status"] == "cancelled" for b in body["bookings"]), (st, body))

        # ---- T17 回归：同一会员超订 / 额度释放 / 500 不泄露（B1-1、B1-2） ----
        # 受控前置：会员B余额置1，并确认名下无活跃预约（历史单均已 completed/cancelled/rejected）
        cw = sqlite3.connect(DB_MAIN)
        cw.execute("UPDATE wallets SET balance=1 WHERE member_id=?", (uB,))
        cw.commit()
        cw.close()
        active_uB = ("SELECT COUNT(*) AS c FROM bookings WHERE member_id=?"
                     " AND status IN ('booked','confirmed')")
        check("T17-0 前置:会员B余额=1且无活跃预约",
              balance_of(uB) == 1 and q(active_uB, (uB,))["c"] == 0,
              (balance_of(uB), q(active_uB, (uB,))))

        # 两个不同时段（>2h，便于后续取消验证额度释放）
        st, body = cli.req("POST", "/api/slots",
                           {"start_at": slot_iso(32), "end_at": slot_iso(33)}, token=tokC1)
        s_reg1 = body["slot"]["id"]
        st, body = cli.req("POST", "/api/slots",
                           {"start_at": slot_iso(33), "end_at": slot_iso(34)}, token=tokC1)
        s_reg2 = body["slot"]["id"]

        st, b1 = cli.req("POST", "/api/bookings", {"slot_id": s_reg1}, token=tokB)
        check("T17-1 余额1会员约第1个不同时段 201", st == 201, (st, b1))
        st, b2 = cli.req("POST", "/api/bookings", {"slot_id": s_reg2}, token=tokB)
        check("T17-2 同一会员再约第2个不同时段 409 NO_BALANCE",
              st == 409 and b2.get("error") == "NO_BALANCE", (st, b2))
        check("T17-3 库中该会员仍仅1条活跃预约且余额未被扣",
              q(active_uB, (uB,))["c"] == 1 and balance_of(uB) == 1,
              (q(active_uB, (uB,)), balance_of(uB)))

        # 取消第1单 → 额度释放 → 第2单可约
        st, body = cli.req("POST", f"/api/bookings/{b1['booking']['id']}/cancel", token=tokB)
        check("T17-4 取消第1单成功(≥2h)释放额度",
              st == 200 and body["booking"]["status"] == "cancelled", (st, body))
        st, body = cli.req("POST", "/api/bookings", {"slot_id": s_reg2}, token=tokB)
        check("T17-5 额度释放后同一会员可再约第2单 201", st == 201, (st, body))
        check("T17-6 重约后活跃预约数回到1且余额仍=1",
              q(active_uB, (uB,))["c"] == 1 and balance_of(uB) == 1,
              (q(active_uB, (uB,)), balance_of(uB)))

        # ---- T17-7 500 异常路径不向客户端泄露 detail/SQL/表名（B1-1） ----
        import services as services_mod
        orig_verify = services_mod.verify_password

        def _boom(*a, **k):
            raise RuntimeError("LEAK_SECRET_wallets_balance_SQL_DETAIL")

        services_mod.verify_password = _boom
        try:
            st, body = cli.req("POST", "/api/login",
                               {"phone": CREDENTIALS["memberA"][0], "password": "x"})
        finally:
            services_mod.verify_password = orig_verify
        body_str = json.dumps(body, ensure_ascii=False)
        check("T17-7 500响应仅含error码不含detail/SQL/表名",
              st == 500 and body.get("error") == "INTERNAL" and "detail" not in body
              and "LEAK_SECRET" not in body_str and "wallets" not in body_str,
              (st, body))
    finally:
        srv.shutdown()
        srv.server_close()

    passed = sum(1 for ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\n===== E2E RESULT: {passed}/{total} passed, {total - passed} failed =====")
    if passed != total:
        for ok, name in RESULTS:
            if not ok:
                print("  FAILED:", name)
        sys.exit(1)


if __name__ == "__main__":
    main()
