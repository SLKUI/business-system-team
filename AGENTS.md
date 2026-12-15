# 业务系统构建专家团 · Codex 适配说明

本仓库是一个组织化的 AI 专家团：9 位常驻角色 + 11 张按需角色卡，把一句需求打磨成能上线的业务系统。
元数据与角色定义是**单一事实源**，各平台适配文件都由它生成或派生，不要手改生成物。

## 目录约定

| 路径 | 作用 | 备注 |
|------|------|------|
| `agents/*.md` | 角色定义（YAML frontmatter + 正文） | 单一事实源，改这里 |
| `.codebuddy-plugin/plugin.json` | WorkBuddy / CodeBuddy 清单 | 平台要求 `agents[]` 严格等于 1 队长 + 8 成员 |
| `.claude-plugin/plugin.json` | Claude Code 清单 | 与上面同源，字段更少 |
| `.codex/agents/*.toml` | Codex 子代理定义 | 由 `scripts/sync-adapters.py` 生成 |
| `.agents/skills/` | Codex / 通用技能发现路径 | 软链到 `skills/`，Windows 需改为复制 |
| `skills/software-studio/` | 方法论：主线模式库、九条质量红线、QA 与交付规范 | 技能 |
| `skills/expert-kit/` | 私有工具箱：门禁模板、行业案例、技术决策、反模式、组织手册、成长引擎 | 技能 |
| `skills/expert-kit/pool/*.md` | 11 张按需角色卡 | **不是子代理**，命中时读取并注入 |

## 在 Codex 里怎么用

1. 队长是 `business-system-team-team-lead`（TOML 定义在 `.codex/agents/`）。接到"搭一个系统"这类任务时，先派给它，由它做服务半径判定（Gate 0.5）和形态确认（Gate 0）。
2. 队长按 SOP 分派 `requirements-analyst` → `ux-designer` → `system-architect` → `flow-engineer` / `client-implementation-engineer` → `code-reviewer` → `qa-delivery-officer` → `release-engineer`。
3. 命中按需场景时，队长读 `skills/expert-kit/pool/<id>.md`，把该卡的检查清单注入给对应常驻成员执行，**不要假装它是独立代理**。
4. 单一专业小问题走 Workflow D：主理人直答或只调一个成员，不建团。

## 不可协商的纪律

- **不猜需求**：需求未冻结不进执行；每个 Gate 未通过不进下一阶段。
- **不代写**：队长只做编排、门禁、汇总，成员产出由成员自己交。
- **不虚报**：没有运行环境就降级为"设计 + 骨架"，禁止编造测试输出；成员自评分数与置信度必须写。
- **交付完整**：可运行产物 + 源码 + 文档 + 报告，逐项打勾才算完成。

## 修改角色定义后

```bash
python3 scripts/sync-adapters.py          # 重新生成 .codex/agents/*.toml
python3 scripts/sync-adapters.py --check  # 校验是否同步（CI 会跑）
```

改 `agents/*.md` 记得同步检查 `.codebuddy-plugin/plugin.json` 的 `agents[]`，CI 的"包结构校验"会比对两者是否一一对应。
