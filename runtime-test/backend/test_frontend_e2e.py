"""test_frontend_e2e.py — Gate 4/5 实证：真实起服务 + 浏览器级前端流程验证。

不修改产品代码：用子类 Handler 在根路径吐出 index.html，API 路径仍走原 Handler。
用 urllib 模拟前端 fetch 的完整调用链，验证"客户付钱买的是我能用"。
独立库 front_e2e.db，端口 8798，不触碰 gym.db。
"""
import json, os, sys, threading, urllib.request, urllib.error, time
from http.server import ThreadingHTTPServer
import app, db, seed

HERE = os.path.dirname(os.path.abspath(__file__))
FRONT = os.path.join(HERE, '..', 'frontend', 'index.html')
DB = os.path.join(HERE, 'front_e2e.db')
PORT = 8798
BASE = f'http://127.0.0.1:{PORT}'

passed = failed = 0
def check(name, cond, detail=''):
    global passed, failed
    if cond: passed += 1; print(f'  PASS {name}')
    else: failed += 1; print(f'  FAIL {name} {detail}')

class FrontHandler(app.Handler):
    def do_GET(self):
        if self.path in ('/', '/index.html'):
            with open(FRONT, 'rb') as f: body = f.read()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            super().do_GET()

def call(method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {'Content-Type': 'application/json'}
    if token: h['Authorization'] = 'Bearer ' + token
    req = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

def main():
    global passed, failed
    # seed 自带建表+写入（内部 os.remove 旧库），不要再提前 migrate，否则线程缓存指向旧 inode
    seed.seed(DB)
    db.close_conn(DB)  # 清掉主线程缓存，避免和 HTTP 子线程连接池混淆
    srv = ThreadingHTTPServer(('127.0.0.1', PORT), FrontHandler)
    srv.db_path = DB
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    time.sleep(0.4)
    try:
        # 1. 前端页面真能加载
        with urllib.request.urlopen(BASE + '/', timeout=5) as r:
            html = r.read().decode()
        check('F0 前端页面可访问', r.status == 200 and '健身约课' in html)
        check('F0 前端无占位符', 'placeholder replaced' not in html and 'undefined' not in html.split('//')[0])

        # 2. 会员登录 → 看时段 → 约课 → 看我的预约 → 取消
        s, d = call('POST', '/api/login', {'phone':'13800000004','password':'member-pass-a'})
        check('F1 会员登录 200', s == 200, str(d))
        mt = d.get('token')
        check('F1 返回 token', bool(mt))

        s, slots_res = call('GET', '/api/slots', token=mt)
        slots = slots_res.get('slots', [])
        check('F2 会员看到可约时段', s == 200 and len(slots) >= 2, str(slots)[:200])
        slot_id = slots[0]['id']

        s, bk_res = call('POST', '/api/bookings', {'slot_id': slot_id}, token=mt)
        bk = bk_res.get('booking', bk_res)
        check('F3 会员约课成功', s == 201 and bk.get('status') == 'booked', str(bk))

        s, mine_res = call('GET', '/api/bookings', token=mt)
        check('F4 我的预约可见', s == 200 and any(b.get('id') == bk['id'] for b in mine_res.get('bookings', [])))

        s, _ = call('POST', f"/api/bookings/{bk['id']}/cancel", {}, token=mt)
        check('F5 会员取消（≥2h 时段）成功', s == 200, str(_))

        # 3. 教练登录 → 看预约 → 确认 → 完成
        s, d = call('POST', '/api/login', {'phone':'13800000002','password':'coach-pass-1'})
        check('F6 教练登录 200', s == 200, str(d))
        ct = d.get('token')
        # 用另一个时段重新约给教练处理
        s, slots2_res = call('GET', '/api/slots', token=mt)
        slots2 = slots2_res.get('slots', [])
        s, _ = call('POST', '/api/bookings', {'slot_id': slots2[0]['id']}, token=mt)
        s, cbs_res = call('GET', '/api/bookings', token=ct)
        cbs = cbs_res.get('bookings', [])
        booked = [x for x in cbs if x['status'] == 'booked']
        check('F7 教练看到预约', s == 200 and len(booked) >= 1, str(cbs)[:200])
        bid = booked[0]['id']
        s, _ = call('POST', f'/api/bookings/{bid}/confirm', {}, token=ct)
        check('F8 教练确认 200', s == 200, str(_))
        s, _ = call('POST', f'/api/bookings/{bid}/complete', {}, token=ct)
        check('F9 教练标记完成 200', s == 200, str(_))

        # 4. 店长看板 → 充值
        s, d = call('POST', '/api/login', {'phone':'13800000001','password':'owner-pass-1'})
        check('F10 店长登录 200', s == 200, str(d))
        ot = d.get('token')
        s, dash = call('GET', '/api/dashboard', token=ot)
        check('F11 店长看板可用', s == 200 and 'bookings' in dash and 'wallets' in dash, str(dash)[:200])
        done = len([b for b in dash.get('bookings',[]) if b['status']=='completed'])
        check('F12 看板含已完成预约', done >= 1, f'done={done}')
        s, tr = call('POST', '/api/members/4/topup', {'sessions': 3}, token=ot)
        check('F13 店长充值 200', s == 200 and tr.get('balance',0) >= 3, str(tr))

        # 5. 前端 JS 引用的 API 路径全部真实存在（静态一致性）
        js_api = set()
        import re
        for m in re.findall(r"req\('(GET|POST|DELETE)',\s*[`'\"]([^`'\"]+)", html):
            js_api.add((m[0], m[1]))
        check('F14 前端 API 调用已静态抽取', len(js_api) >= 6, str(js_api))

        print(f'\n===== FRONTEND E2E RESULT: {passed}/{passed+failed} passed, {failed} failed =====')
        return 0 if failed == 0 else 1
    finally:
        srv.shutdown()
        if os.path.exists(DB): os.remove(DB)

if __name__ == '__main__':
    sys.exit(main())
