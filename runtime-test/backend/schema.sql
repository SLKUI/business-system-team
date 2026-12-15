-- Gate 2 冻结的建表 SQL（可直接执行，唯一改动：无）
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
