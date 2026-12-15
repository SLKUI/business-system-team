# 并发与数据一致性模式（consistency patterns）

给主线工程师、后端专家、DBA 用。0→1 业务系统的正确性底线：并发不撕裂、重复不重复、失败可回滚。

## 1. 乐观锁（防并发覆盖）

```
UPDATE orders SET status = :to, updated_at = :now
WHERE id = :id AND status = :from;
-- changes === 1 才成功，否则说明被别人改过 → 返回 409
```
- 适用：状态流转、库存扣减等"读-改-写"场景。
- 必须配合显式流转表，禁止无条件 UPDATE。

## 2. 事务原子性（防撕裂状态）

一次流转的多步写入（改状态 + 写事件 + 派待办）必须在同一事务：
```
BEGIN;
  guardedUpdate(...);   -- 失败抛错
  INSERT INTO events(...);
  INSERT INTO todos(...);
COMMIT;               -- 任一步失败 → ROLLBACK 整笔
```
- 血泪教训：分三步无事务会出现"状态改了、事件没写、待办没派"，破坏单一事实源。**这是历史 bug 回归项**。

## 3. 幂等（防重复副作用）

**正确做法**：以"业务副作用已完成"为判重标志，查重 + 副作用 + 标记在同一事务。
```
BEGIN;
  row = SELECT status FROM callbacks WHERE external_id = :ext;
  if row?.status === 'processed': ROLLBACK; return duplicate;
  UPDATE orders SET paid_fen = paid_fen + :fen, credited = 1 WHERE id = :oid;
  INSERT/UPDATE callbacks SET status = 'processed' WHERE external_id = :ext;
COMMIT;
```
- **错误做法**：先插一条"received"记录再执行副作用。若进程在插记录后、副作用前崩溃，重投会被误判为重复 → **漏账**。**这是历史 bug 回归项**。

## 4. 库存防超卖

- 下单锁库存 / 支付后真实扣减 / 超时释放，三阶段清晰。
- 扣减用条件更新 `WHERE stock >= :n`，防负数。

## 5. 最终一致（仅复杂场景）

- 0→1 默认强一致（事务内完成），不引入消息队列。
- 确实需要异步（跨系统、耗时任务）时：用事件表 + 定时补偿（outbox 模式），保证至少一次投递 + 消费端幂等。

## 6. 脏状态归一化

历史中文状态/异常值用集中函数处理：
```
normalizeStatus(s) → 英文枚举 | unknown
```
禁止在各处散落 if-else 判断中文文案。

## 一致性选择速查

| 场景 | 方案 |
|------|------|
| 单库状态流转 | 事务 + 乐观锁 + 显式流转表 |
| 支付回调 | 唯一键 + 副作用完成判重 + 同事务 |
| 库存扣减 | 条件更新 + 三阶段 |
| 跨系统异步 | outbox + 幂等消费 |
| 历史脏数据 | 归一化函数 + 迁移修复 |
