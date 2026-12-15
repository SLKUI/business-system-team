# Gate 2 · 架构设计（高见远，已 CP2 确认）

## ADR
FastAPI + uvicorn（sync 端点）+ stdlib sqlite3（WAL，写操作 BEGIN IMMEDIATE）+ hashlib.scrypt 密码 + 不透明 token sessions（可吊销）。分层：routes（校验/拦截/白名单序列化）→ services（状态机/事务/口径唯一函数）→ db.py（连接/迁移/事务上下文）。

## 建表 SQL（可直接执行）
PRAGMA journal_mode=WAL;
CREATE TABLE users (id INTEGER PRIMARY KEY, phone TEXT UNIQUE NOT NULL, name TEXT NOT NULL, password_hash TEXT NOT NULL, salt TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN('member','coach','owner')), created_at TEXT NOT NULL);
CREATE TABLE sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires_at TEXT NOT NULL);
CREATE TABLE slots (id INTEGER PRIMARY KEY, coach_id INTEGER NOT NULL REFERENCES users(id), start_at TEXT NOT NULL, end_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open' CHECK(status IN('open','occupied')), UNIQUE(coach_id, start_at, end_at));
CREATE TABLE bookings (id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, member_id INTEGER NOT NULL, coach_id INTEGER NOT NULL, slot_id INTEGER NOT NULL REFERENCES slots(id), status TEXT NOT NULL CHECK(status IN('booked','confirmed','completed','rejected','cancelled')), reject_reason TEXT, version INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE UNIQUE INDEX uq_active_booking ON bookings(slot_id) WHERE status IN ('booked','confirmed');
CREATE TABLE wallets (member_id INTEGER PRIMARY KEY REFERENCES users(id), balance INTEGER NOT NULL DEFAULT 0 CHECK(balance>=0));
CREATE TABLE wallet_entries (id INTEGER PRIMARY KEY, member_id INTEGER NOT NULL REFERENCES users(id), type TEXT NOT NULL CHECK(type IN('topup','consume','refund')), delta INTEGER NOT NULL, ref_id INTEGER, created_at TEXT NOT NULL, UNIQUE(member_id, type, ref_id));
CREATE TABLE events (id INTEGER PRIMARY KEY, object_type TEXT NOT NULL, object_id INTEGER NOT NULL, type TEXT NOT NULL, payload TEXT, actor_id INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX idx_events_obj ON events(object_type, object_id, id);
CREATE TABLE todos (id INTEGER PRIMARY KEY, object_type TEXT NOT NULL, object_id INTEGER NOT NULL, assignee_id INTEGER NOT NULL REFERENCES users(id), status TEXT NOT NULL DEFAULT 'pending', from_event INTEGER, created_at TEXT NOT NULL);
PRAGMA user_version = 1;

## 状态机（services 常量）
booked→[confirmed,rejected,cancelled]；confirmed→[completed,rejected,cancelled]；其余终态。守卫更新：UPDATE bookings SET status=?,version=version+1,updated_at=? WHERE id=? AND status=? AND version=?（changes≠1→409）。
F05 幂等：status 已 completed 不在可达表→409 不进扣费分支；wallet_entries UNIQUE(member_id,'consume',booking_id) 兜底防二扣。
约课事务（单 BEGIN IMMEDIATE）：①条件扣余额（balance>=1，changes=0→409 NO_BALANCE）②INSERT booking(booked) ③slot→occupied（status='open' 条件）④写 events ⑤派教练 todo；任一步失败整笔回滚。取消/拒绝同事务 slot 回 'open'。

## API 契约（前缀 /api，M=会员 C=教练 O=店长）
| 方法 路径 | 角色 | 入参 | 出参 | 错误 |
|---|---|---|---|---|
| POST /login | 公开 | phone,password | token,role,name | 401 |
| GET /slots?coach_id&date | M/C | — | 仅 open 且 start_at>now | 401 |
| POST /bookings | M | slot_id | booking(201) | 409 SLOT_TAKEN/NO_BALANCE, 404 |
| POST /bookings/{id}/confirm | C本人 | — | booking | 409 |
| POST /bookings/{id}/reject | C本人 | reason必填 | booking | 400/409 |
| POST /bookings/{id}/complete | C本人 | — | booking,balance | 409 |
| POST /bookings/{id}/cancel | M本人 | — | booking | 403(<2h)/409 |
| GET /bookings?status | M本人/C本人 | — | 列表 | 401 |
| GET /dashboard | O | status?,coach_id?,date? | 预约+余额+教练统计 | 401/403 |
| POST /members/{id}/topup | O | sessions(+N>0) | 新余额,流水号 | 400/404 |
| POST /slots | C本人/O | coach_id,start_at,end_at | slot(201) | 409重叠 |
| DELETE /slots/{id} | C本人/O | — | 204 | 409占用 |
| GET /todos | 全部 | — | 本人待办 | 401 |
F07 同口径：看板/统计/余额全部调 services 唯一函数 compute_stats()。

## 鉴权
Bearer token（secrets.token_urlsafe(32)，TTL 7 天）；need(role) 装饰器→403；行级校验（本人预约/本人时段）→403；未登录→401。409 仅状态冲突。密码 scrypt。手机号脱敏 138****。时间全 UTC ISO8601，课时纯整数。

## 成员自评（主理人复核记录）
高见远 84/100 置信度中（未实机建表，按锚点不标高）DoD 8/9；沈视界 82/100 置信度中 DoD 7/8（无可点原型，文字版替代合理）。CP2 模拟通过，放行 Gate 3。遗留：reschedule 与 todos 简化为 Should，2h 边界由 QA 实测。
