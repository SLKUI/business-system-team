# 状态机代码骨架（可直接改）

配 `software-studio/references/02` 主线模式库使用。02 告诉你"选哪条主线、有哪些状态"，这里给你"怎么把它写成不会出错的代码"。核心纪律：英文状态码、显式流转表、守卫拒绝非法流转、每步留事件、派生待办、幂等。

## 1. 状态与流转表（单一事实源）

```js
// 状态码：只用英文，禁止用中文显示文本判断
const STATUS = {
  CREATED: 'created', PAID: 'paid', SHIPPED: 'shipped',
  RECEIVED: 'received', CANCELED: 'canceled', CLOSED: 'closed'
};
const LABEL = { created: '待付款', paid: '待发货', shipped: '待收货',
  received: '已完成', canceled: '已取消', closed: '已关闭' }; // 仅展示层用

// 显式流转表：合法流转白名单，凡不在表内一律拒绝
const TRANSITIONS = {
  created:  [STATUS.PAID, STATUS.CANCELED],
  paid:     [STATUS.SHIPPED, STATUS.CANCELED],
  shipped:  [STATUS.RECEIVED],
  received: [],
  canceled: [],
  closed:   []
};
```

## 2. 流转守卫（防回退 / 防跳级 / 并发安全）

```js
function assertTransition(db, objId, from, to) {
  if (from === to) return { ok: false, code: 'NOOP', msg: '状态未变化' };
  const allowed = TRANSITIONS[from] || [];
  if (!allowed.includes(to)) {
    return { ok: false, code: 'INVALID_TRANSITION',
             msg: `非法流转 ${from}→${to}`, httpStatus: 409 };
  }
  return { ok: true };
}

// 乐观锁：更新时带期望的当前状态，防止并发下双人同时操作
// UPDATE orders SET status=? WHERE id=? AND status=?  → changes!==1 说明被抢占
function guardedUpdate(db, id, from, to) {
  const r = db.prepare('UPDATE orders SET status=?,updated_at=? WHERE id=? AND status=?')
              .run(to, now(), id, from);
  if (r.changes !== 1) return { ok: false, code: 'CONFLICT', httpStatus: 409,
                                 msg: '状态已被他人变更，请刷新重试' };
  return { ok: true };
}
```

关键点：非法回退返回 **409**，不是 200 也不是静默吞掉；用 `WHERE status=from` 做乐观锁。

## 3. 事件流 + 待办生成（每步可追溯、自动派发）

```js
function transition(db, objId, from, to, actorId, payload = {}) {
  const g = assertTransition(db, objId, from, to);
  if (!g.ok) throw new HttpError(g.httpStatus || 409, g.msg);
  // 关键：状态更新 + 写事件 + 派发待办必须包在同一个事务里，三者要么全成要么全回滚。
  // 若拆开（先改状态、再写事件、再发待办），任一步失败/崩溃就会导致
  // "状态已变但没留痕/没派单"，直接破坏单一事实源和待办闭环。已用真实 DB 复现该缺陷。
  const tx = db.transaction(() => {
    const u = guardedUpdate(db, objId, from, to);
    if (!u.ok) throw new HttpError(409, u.msg);
    // 1) 写事件（单一事实源）
    const ev = db.prepare('INSERT INTO events(object_type,object_id,type,payload,actor_id,created_at) VALUES(?,?,?,?,?,?)')
      .run('order', objId, `status:${to}`, JSON.stringify(payload), actorId, now());
    // 2) 派发下一环节待办（按流转表映射到角色），from_event 指向刚写的事件 id
    const nextRole = NEXT_ASSIGNEE[to];
    if (nextRole) {
      db.prepare('INSERT INTO todos(object_type,object_id,assignee_role,status,from_event,created_at) VALUES(?,?,?,?,?,?)')
        .run('order', objId, nextRole, 'pending', ev.lastInsertRowid, now());
    }
  });
  tx(); // better-sqlite3 的 db.transaction 返回函数，必须调用它才执行
}
const NEXT_ASSIGNEE = { paid: 'warehouse', shipped: 'buyer', created: 'buyer' };
```

## 4. 幂等处理（重复提交/回调不产生重复副作用）

```js
// 支付回调、消息重投等：用外部唯一键去重
// 关键：判重必须以"业务副作用是否完成"为准，不能只看"唯一键记录是否存在"。
// 反例（已用真实 DB 复现的漏账 bug）：先插唯一键成功、再执行副作用；
// 若进程恰好在两者之间崩溃，记录已存在会被当成 duplicate 直接跳过，
// 重投时钱收了却永远不入账。正确做法是让"查重 + 副作用 + 标记完成"同处一个事务，
// 崩溃则整笔回滚，重投时因未标记完成而重新执行副作用。
function handleCallback(db, externalId, orderId, amountFen) {
  return db.transaction(() => {
    const done = db.prepare('SELECT status FROM payment_callbacks WHERE external_id=?').get(externalId);
    if (done && done.status === 'processed') return { ok: true, duplicate: true }; // 真正处理完成才跳过
    // 未处理或上次崩在中间 → 执行副作用并标记完成，同一个事务内落盘
    creditOrder(db, orderId, amountFen);
    db.prepare(`INSERT INTO payment_callbacks(external_id,order_id,status,created_at) VALUES(?,?,?,?)
                ON CONFLICT(external_id) DO UPDATE SET status='processed'`)
      .run(externalId, orderId, 'processed', now());
    return { ok: true, duplicate: false };
  })();
}
// 配套：payment_callbacks 需有 status 字段（received/processed），仅 processed 代表"已入账"。
```

**扣减时点对齐规则（v4.1 实测蒸馏新增）**：上游架构文档说"下单时条件扣余额"、冻结需求假设却写"完成时扣课时"——两者若同时执行就是双扣。这是 2026-12-14 健身房约课实测中真实拦下的冲突：主线工程师发现后改为"下单时只做余额闸（`UPDATE ... WHERE balance>=1` 校验不扣）、完成时实扣一次 + 流水唯一键兜底"，E2E 52/52 通过。
纪律：① 需求基线的【假设】清单与 Must 验收标准**同等效力**，下游必须逐条对照；② 额度类业务"下单锁定"与"履约实扣"是两个不同时点，不得合并为一次实扣；③ 发现上游文档与冻结基线矛盾时，以冻结基线为准、记录偏差，禁止默默照抄架构文档。

## 5. 历史异常状态规范化（脏数据兜底）

```js
function normalizeStatus(raw) {
  if (!raw) return STATUS.CREATED;
  const s = String(raw).trim();
  if (Object.values(STATUS).includes(s)) return s;   // 已是合法英文码
  // 旧数据/中文录入的映射，只在此处集中处理
  const legacy = { '待付款': STATUS.CREATED, '已付款': STATUS.PAID,
                   '待发货': STATUS.PAID, '完成': STATUS.RECEIVED };
  return legacy[s] || STATUS.CREATED;               // 未知一律回退到安全态
}
```

## 6. 关键指标单一函数计算（防指标为 0 / 翻倍）

```js
// 所有列表与 KPI 都调这一个函数，禁止各处自己算
function computeMetrics(db, orderId) {
  const row = db.prepare(`
    SELECT COALESCE(SUM(price_fen*qty),0) AS total_fen,
           COUNT(*) AS item_count
    FROM order_items WHERE order_id=?`).get(orderId);
  return {
    totalFen: row.total_fen,          // 分
    totalYuan: row.total_fen / 100,   // 展示层换算
    itemCount: row.item_count
  };
}
```

禁止：列表页自己写 `sum` 又和详情页口径不一致；累计比例重复累加导致 >100%。

## 自检清单（交给 QA 前逐条打勾）

- [ ] 所有状态是英文码，中文只出现在展示层
- [ ] 有显式流转表，非法流转返回 409
- [ ] 状态更新带乐观锁（WHERE status=from）
- [ ] 每次流转写事件、按需生成待办
- [ ] 重复提交/回调有幂等保护（唯一键），且判重看副作用完成标志（status=processed），不看记录是否存在
- [ ] 状态更新+事件+待办在同一事务内，失败整笔回滚（QA 矩阵 F 类回归项）
- [ ] 额度类业务区分"检查"与"预留"：可用额度 = 余额 - 活跃占用数；只检查不预留会让同一主体超额占用（v4.1 实测修复）
- [ ] 500 异常响应只回错误码、不回 str(e)/SQL/表名；异常详情写服务端日志
- [ ] 历史脏状态有集中规范化函数
- [ ] 指标由单一函数计算，聚合处有 COALESCE，且测试用独立 SQL 算期望值（不用实现函数自证）
