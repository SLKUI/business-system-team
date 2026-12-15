# Gate 3 · 实现 + 自测（程贯通，实测完成）

## 产物
backend/ 共 1118 行：schema.sql(13) / db.py(63) / services.py(381) / app.py(286) / seed.py(61) / test_e2e.py(314)。Python 3.13 纯标准库（http.server + sqlite3），零外部依赖。

## 真实测试输出
`python3 seed.py && python3 test_e2e.py` 独立复跑：**52/52 passed, 0 failed**（实现者 3 轮 + 主理人独立复跑 1 轮）。
覆盖：并发抢时段仅 1 成功（threading.Barrier）| 重复 complete 幂等只扣 1 课时（查流水行数）| 2h 取消边界 403/200 | 越权 403 | 余额不足 409 | 非法流转 409 | 冷启动 | 店长统计口径=completed 数 | F01-F08/S01-S02 全逐条断言。

## 偏差登记（2 条，按冻结基线裁决）
1. FastAPI → ThreadingHTTPServer：本机无框架，主理人裁决诚实降级，API 契约不变。
2. 架构"下单条件扣余额" vs 基线"完成时扣课时"：发现潜在双扣，改为下单余额闸校验（不实扣）、完成时实扣 + 流水唯一键兜底。已蒸馏进 state-machine-kit §4。

## 成员自评（主理人复核）
程贯通：91/100，置信度高（3 轮真实运行 52/52 + 行号级证据指针），DoD 9/9。判定：证据充分，**放行进入独立评审与 QA**。

## 成长引擎蒸馏
已写入 growth-engine.md 第六节 + state-machine-kit.md §4：扣减时点对齐规则（下单锁定≠履约实扣；假设清单与 Must 同等效力；发现上游矛盾以基线为准并记录偏差）。
