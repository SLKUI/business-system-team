---
name: expert-kit
description: 业务系统构建专家团专属硬知识工具箱与知识库。含门禁模板、schema/状态机/评审/QA/交付等可复制素材，13 个行业案例库、技术决策库、反模式库、术语字典、六大部门组织手册、OPC 一人公司作战手册、团队成长引擎，以及自评与反馈蒸馏元认知模块。经一次完整真实运行验证（E2E 60/60 + 独立 QA 52/52），并从中蒸馏出额度占用与异常路径审查两条实测经验。仅由专家团角色调用，提供 software-studio 方法论之外"查了就能抄、查了就少踩坑"的落地素材与可查证的深度知识。
---

# Expert Kit · 专家团专属工具箱与知识库

这是业务系统构建专家团的私有资产库。`software-studio` 规定"怎么做"（原则、红线、验收），本工具箱提供"照着填就行"的模板 + "查了就有据"的知识。**两者配合，才让专家团产出比单独加载 skill 更快、更具体、更少出错、更能进化。**

分三大区：`references/`（流程模板）、`knowledge/`（可查证知识）、元认知模块（自评与进化）。

## 一、流程模板（references/，按交付阶段）

| 阶段 | 文件 | 给谁 | 用途 |
|------|------|------|------|
| Gate 0.5 | `knowledge/service-boundary.md` | 主理人 | 服务半径硬门禁：强/中/边界外裁决、拒单与替代路径 |
| Gate 0 | `form-factor-checklist.md` | 主理人 | 形态必答清单、用途/平台/技术栈确认 |
| Gate 1 | `requirement-clarifier.md` | 需求分析师 | 按形态的澄清问题库、隐含需求、数据边界 |
| Gate 1 | `requirement-freeze.md` | 需求分析师+主理人 | 需求基线、验收标准、MoSCoW、冻结签署 |
| 全程 | `change-impact.md` | 主理人 | 需求变更影响评估、防范围蔓延 |
| 全程 | `risk-register.md` | 主理人 | 滚动风险登记册 |
| Gate 2 | `prototype-spec.md` | 交互设计师 | 信息架构、流程图、线框、角色可见性 |
| Gate 2 | `schema-patterns.md` | 架构设计师 | 9 类业务 schema、RBAC、迁移骨架 |
| Gate 3 | `state-machine-kit.md` | 主线工程师 | 状态机、事务、幂等、事件流骨架 |
| Gate 3 | `code-review-checklist.md` | 代码评审官 | 逐行 review、bug/安全/性能清单 |
| Gate 3 | `qa-test-matrix.md` | 质量交付官 | 七类测试用例矩阵、curl 断言 |
| Gate 4 | `fullcheck-checklist.md` | 评审官+主理人 | 交付前整项目全盘检查 |
| Gate 5 | `delivery-manifest.md` | 交付打包官 | 交付物清单、跨平台打包、文档骨架 |
| 元认知 | `self-audit.md` | 全员 | 交付前自评（质量分+置信度+薄弱项） |
| 元认知 | `knowledge-distillation.md` | 主理人 | 反馈蒸馏成知识更新建议 |

## 二、知识库（knowledge/，按需查阅）

| 文件 | 给谁 | 内容 |
|------|------|------|
| `cases/README.md` + `cases/01~13` | 全员 | 13 个行业完整案例（主线/角色/指标/踩坑/口径） |
| `tech-decisions/stack-matrix.md` | 架构师 | 技术选型五维矩阵、推荐基线、授权合规速查 |
| `tech-decisions/performance-budget.md` | 架构师/性能工程师/QA | 性能预算、容量估算、性能反模式 |
| `tech-decisions/consistency-patterns.md` | 主线/后端/DBA | 乐观锁、事务原子性、幂等、防超卖、最终一致 |
| `design-principles.md` | 交互/前端/无障碍 | 信息架构、尼尔森原则、五态、WCAG、图表选型 |
| `platform-matrix.md` | 交付打包官/前端 | 各平台构建命令与坑 |
| `anti-patterns/README.md` | 全员 | 跨阶段通用失败模式库 |
| `anti-patterns/security/README.md` | 安全专家/评审官 | 安全反模式子库（STRIDE/越权/注入/合规） |
| `glossary.md` | 全员 | 术语与指标口径字典 |
| `org-playbook.md` | 主理人/全员 | 六大部门编制对照、协作接口、RACI 速查、大厂节奏原则 |
| `opc-playbook.md` | 主理人/需求分析师 | OPC 一人公司手册：零技术用户引导、阶段白话对照、常用话术 |
| `growth-engine.md` | 主理人/全员 | 成长引擎：Retro 复盘清单、蒸馏产物分类、沉淀与复用机制 |
| `service-boundary.md` | 主理人 | 服务半径执行标准：Gate 0.5 硬门禁判定表、拒单话术、与 README 声明同口径 |

## 三、使用规则

1. **角色各取所需**：只加载自己专属的模板与相关知识，不把整个工具箱塞进上下文。
2. **先判形态再选模板**：用 `software-studio/references/00` 判定的形态定位对应段落/案例，再裁剪。
3. **模板是起点不是终点**：复制后必须按真实需求改字段/状态/角色，禁止原样照搬当交付（红线 9）。
4. **诚实标注**：用了哪份模板/知识、改了哪些地方，写在产出里，供评审、QA 与用户核对。
5. **回归项必测**：`qa-test-matrix.md` 的事务原子性、幂等漏账两条是历史 bug 回归项，禁止删除。
6. **自评必做**：每个成员回传前按 `self-audit.md` 打分与置信度，主理人汇总质量看板。
7. **案例是参照**：`cases/` 用于理解原则如何落地，禁止跨行业生搬硬套。

## 四、维护与进化

这是专家团的差异化资产，通过 `knowledge-distillation.md` 持续进化：每次交付遇到新场景/新反模式/模板缺陷，蒸馏成建议，经确认后补充到对应文件。遵循"不自动改库、标注来源、脱敏、不索取用户信息"四条护栏。
