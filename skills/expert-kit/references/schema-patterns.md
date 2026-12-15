# 数据库 Schema 模板库（按业务形态）

按 `software-studio/references/00` 判定的业务形态，定位到对应段落复制骨架，再按真实需求改字段。所有模板遵循：单一事实源、状态用英文码、金额存最小单位整数、版本化迁移、空值安全。

## 通用底座（所有形态都要）

```sql
-- 用户与角色
CREATE TABLE users (
  id INTEGER PRIMARY KEY,
  username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,      -- scrypt/argon2 + salt，禁止明文
  salt TEXT NOT NULL,
  role TEXT NOT NULL,               -- 见各形态的角色枚举
  tenant_id INTEGER,                -- 多租户必填，单租户可省
  created_at TEXT NOT NULL
);
-- 事件流：单一事实源，任何状态变化都留痕
CREATE TABLE events (
  id INTEGER PRIMARY KEY,
  object_type TEXT NOT NULL,        -- order/project/ticket/...
  object_id  INTEGER NOT NULL,
  type TEXT NOT NULL,               -- 英文事件码
  payload TEXT,                     -- JSON
  actor_id INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_events_obj ON events(object_type, object_id, id);
-- 待办：下一环节自动派发
CREATE TABLE todos (
  id INTEGER PRIMARY KEY,
  object_type TEXT NOT NULL,
  object_id  INTEGER NOT NULL,
  assignee_role TEXT NOT NULL,      -- 指派给哪个角色
  status TEXT NOT NULL DEFAULT 'pending',  -- pending/done/canceled
  from_event INTEGER,
  created_at TEXT NOT NULL
);
-- 版本化迁移（每次结构变更 +1，幂等）
-- PRAGMA user_version = N
```

## 交易履约型（电商/下单/支付）

```sql
CREATE TABLE orders (
  id INTEGER PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,        -- 业务单号
  buyer_id INTEGER NOT NULL,
  status TEXT NOT NULL,             -- created/paid/shipped/received/closed/canceled
  total_fen INTEGER NOT NULL,       -- 金额分，整数
  paid_fen INTEGER DEFAULT 0,
  tenant_id INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE order_items (
  id INTEGER PRIMARY KEY,
  order_id INTEGER NOT NULL,
  sku TEXT NOT NULL,
  qty INTEGER NOT NULL,
  price_fen INTEGER NOT NULL
);
-- 支付回调幂等：同一外部流水只记一次
CREATE TABLE payment_callbacks (
  external_id TEXT UNIQUE NOT NULL,
  order_id INTEGER NOT NULL,
  status TEXT NOT NULL,             -- received/processed：仅 processed 代表副作用已落盘
  created_at TEXT NOT NULL
);
-- 判重必须看 status='processed'（副作用完成），不能只看记录是否存在：
-- 否则"插了记录但副作用前崩溃"会被误判为重复，导致重投漏账。见 state-machine-kit.md 第 4 节。
-- 库存：扣减用条件更新防超卖
-- UPDATE stock SET qty=qty-? WHERE sku=? AND qty>=?
```

关键点：支付回调必须幂等（UNIQUE external_id）；库存扣减用 `WHERE qty>=?` 条件更新；金额全用分。

## 工单服务型（客服/维修/IT 支持）

```sql
CREATE TABLE tickets (
  id INTEGER PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,
  title TEXT NOT NULL,
  status TEXT NOT NULL,             -- new/assigned/processing/resolved/closed/reopened
  priority TEXT NOT NULL,           -- low/normal/high/urgent
  creator_id INTEGER NOT NULL,
  assignee_id INTEGER,
  tenant_id INTEGER,
  created_at TEXT NOT NULL,
  sla_due_at TEXT                   -- SLA 时限
);
CREATE TABLE ticket_replies (
  id INTEGER PRIMARY KEY,
  ticket_id INTEGER NOT NULL,
  author_id INTEGER NOT NULL,
  content TEXT NOT NULL,
  is_internal INTEGER DEFAULT 0,    -- 内部备注不对客户可见
  created_at TEXT NOT NULL
);
```

关键点：内部备注 `is_internal` 字段必须在公开接口过滤；reopened 是合法流转，不能一刀切禁止回退。

## 审批流型（请假/报销/用印）

```sql
CREATE TABLE approvals (
  id INTEGER PRIMARY KEY,
  type TEXT NOT NULL,               -- leave/expense/seal
  applicant_id INTEGER NOT NULL,
  status TEXT NOT NULL,             -- draft/submitted/approving/approved/rejected/withdrawn
  current_node INTEGER NOT NULL,    -- 当前审批节点序号
  tenant_id INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE approval_steps (
  id INTEGER PRIMARY KEY,
  approval_id INTEGER NOT NULL,
  node_index INTEGER NOT NULL,
  approver_id INTEGER NOT NULL,
  status TEXT NOT NULL,             -- pending/approved/rejected/skipped
  comment TEXT,
  acted_at TEXT
);
```

关键点：审批链用 `approval_steps` 显式存每一节点，不要靠解析状态字符串；当前节点用 `current_node` 单一字段。

## 内容审核型（UGC/帖子/评论）

```sql
CREATE TABLE contents (
  id INTEGER PRIMARY KEY,
  author_id INTEGER NOT NULL,
  body TEXT NOT NULL,
  status TEXT NOT NULL,             -- draft/pending/published/rejected/offline
  submitted_at TEXT,
  published_at TEXT,
  tenant_id INTEGER
);
CREATE TABLE reviews (
  id INTEGER PRIMARY KEY,
  content_id INTEGER NOT NULL,
  reviewer_id INTEGER NOT NULL,
  result TEXT NOT NULL,             -- pass/reject
  reason TEXT,
  created_at TEXT NOT NULL
);
```

关键点：内容与审核记录分离；发布/下线时间独立字段，便于统计与审计。

## 订阅会员型（SaaS/订阅/续费）

```sql
CREATE TABLE subscriptions (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL,
  plan TEXT NOT NULL,
  status TEXT NOT NULL,             -- trial/active/past_due/canceled/expired
  period_start TEXT NOT NULL,
  period_end TEXT NOT NULL,
  auto_renew INTEGER DEFAULT 1
);
CREATE TABLE invoices (
  id INTEGER PRIMARY KEY,
  subscription_id INTEGER NOT NULL,
  amount_fen INTEGER NOT NULL,
  status TEXT NOT NULL,             -- unpaid/paid/void
  issued_at TEXT NOT NULL
);
```

关键点：周期用起止时间；账单独立表，金额分；`past_due` 是宽限期状态，不要直接 expired。

## 生产制造型（工单派工/批次/质检）

```sql
CREATE TABLE production_orders (
  id INTEGER PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,
  status TEXT NOT NULL,             -- planned/released/in_progress/qc/finished/scrapped
  qty_planned INTEGER NOT NULL,
  qty_done INTEGER DEFAULT 0,
  qty_scrap INTEGER DEFAULT 0
);
CREATE TABLE batches (
  id INTEGER PRIMARY KEY,
  production_order_id INTEGER NOT NULL,
  batch_code TEXT UNIQUE NOT NULL,
  qty INTEGER NOT NULL,
  qc_result TEXT                    -- pass/fail/pending
);
```

关键点：数量口径统一（计划/完成/报废三个独立字段，别混算）；质检结果独立。

## 项目交付型（项目/任务/里程碑）

```sql
CREATE TABLE projects (
  id INTEGER PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,
  status TEXT NOT NULL,             -- planning/active/onhold/done/archived
  manager_id INTEGER NOT NULL,
  start_at TEXT, due_at TEXT
);
CREATE TABLE tasks (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL,
  status TEXT NOT NULL,             -- todo/doing/review/done/blocked
  assignee_id INTEGER,
  depends_on INTEGER,               -- 前置任务 id
  tenant_id INTEGER
);
```

关键点：任务依赖用 `depends_on`；里程碑是 task 的一个标记，不要单独一套状态机。

## 招聘人才型（候选人/面试流程）

```sql
CREATE TABLE candidates (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  status TEXT NOT NULL,             -- applied/screen/interview/offer/hired/rejected
  applied_at TEXT NOT NULL
);
CREATE TABLE interviews (
  id INTEGER PRIMARY KEY,
  candidate_id INTEGER NOT NULL,
  stage TEXT NOT NULL,              -- 一面/二面/HR面
  interviewer_id INTEGER NOT NULL,
  result TEXT,                      -- pass/fail/pending
  scheduled_at TEXT
);
```

关键点：面试轮次用 `stage` 字符串枚举；敏感信息（简历、电话）公开接口脱敏。

## 工具效率型（配置/记录类轻应用）

```sql
CREATE TABLE records (
  id INTEGER PRIMARY KEY,
  owner_id INTEGER NOT NULL,
  data TEXT NOT NULL,               -- JSON，字段随业务浮动
  status TEXT NOT NULL DEFAULT 'active',
  updated_at TEXT NOT NULL
);
```

关键点：字段不固定时用 JSON 列，但仍保留 `owner_id` 做数据边界、保留 `status` 支持软删除。

---

## RBAC 与多端隔离（所有形态叠加）

```sql
CREATE TABLE role_permissions (
  role TEXT NOT NULL,
  permission TEXT NOT NULL,         -- resource:action，如 order:approve
  PRIMARY KEY (role, permission)
);
-- 鉴权中间件伪码：
-- need('order:approve') → 未登录 401 / 越权 403 / 通过则继续
```

- 内部端与客户端的 token 隔离，权限不互通。
- 客户可见接口一律字段白名单，禁止 `SELECT *` 直接返回。
- 多租户：所有查询强制带 `tenant_id`，写操作同样校验归属。

## 迁移脚本骨架

```js
const MIGRATIONS = {
  1: `CREATE TABLE users (...);`,
  2: `ALTER TABLE orders ADD COLUMN paid_fen INTEGER DEFAULT 0;`,
  // 每版一类变更，保留历史，幂等
};
```
