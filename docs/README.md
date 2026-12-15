# syncore-ylx 文档总地图

本文件回答三个问题：信息在哪里、修改代码前读什么、完成修改后更新什么。

## 1. 文档结构

```text
项目入口 README.md
│
├── 当前状态
│   └── status.md                     唯一当前阶段、FUNCTIONAL_HEAD、生产 revision、验证边界和活动工作
│
├── 总体架构与技术治理
│   ├── architecture/overview.md       系统目标、边界、技术选型、待决策事项
│   ├── architecture/toolchain-versioning.md  全工具链版本角色与升级规则
│   ├── architecture/reference-implementations.md 同类 Agent/Harness 机制与兼容约束
│   ├── architecture/local-harness.md         本地 Harness 模块、执行作用域、沙箱与存量治理
│   ├── architecture/local-harness-capabilities.md 完整本地能力地图与阶段验收
│   ├── architecture/module-design.md         模块 interface、目录与 spec 闭环规范
│   ├── architecture/marketplace-capability-distribution.md 市场分发目标设计（平台阶段，暂停实施）
│
├── 正式目标 Spec
│   ├── specs/local-harness/              H1–H8、执行模型、交付计划与需求追踪
│   └── specs/agent-workbench/            工作台功能 spec，按稳定目标维护
│
├── 阶段路线
│   └── roadmap.md                     当前基线、真实验收缺口和后续方向
│
├── 统一术语
│   └── glossary.md                    业务、架构和全链路标识的统一语义
│
├── 表达与图示
│   ├── style-guide.md                 中文注释、标识和文档表达
│   └── diagrams.md                    总体图、模块上下文图、状态图与时序图规范
│
├── 开发与 Git 协作
│   ├── ../CONTRIBUTING.md             分支、提交、评审、合并和文件管理
│   └── agents/                        engineering skills 的 Issue tracker 与 domain 适配配置
│
├── 本地路径（不进入 Git）
│   ├── ../.local/                     个人调研、spec 草稿、拆票与执行材料，结构自定
│   ├── ../agent.local.md              个人 AI 工作流补充，按需创建
│   └── ../.archify/                   本地架构渲染与检查证据
│
├── 模块地图
│   └── modules/README.md              模块索引、代码位置状态与文档入口
│       └── <module>/
│           ├── overview.md            稳定设计、功能、数据、边界、接口与依赖
│           └── history.md             兼容旧链接的 3 行指针；正式历史在 docs/history/
│
├── 阶段过程材料
│   └── work/<stage>/                  范围、退出标准、拆票、证据索引与收尾结论
│       ├── h2/                        H2 专家双作用域执行材料
│       └── h3/                        H3 调研、决策与实施票索引
│
├── 模块历史
│   └── history/README.md              按模块、按月归档的历史索引
│       └── <module>/
│           ├── README.md              该模块历史月度索引
│           └── YYYY-MM.md             月度历史条目
│
├── 公共契约
│   └── contracts/                     契约使用、兼容、迁移和生成说明
│
├── 测试策略
│   └── testing/README.md              测试分层、按影响选测、回归和全量触发条件
│
├── 架构决策
│   └── adr/                           决策背景、备选方案、理由及影响
│
├── 操作手册
│   └── runbooks/                      启动、构建、发布、排障和恢复
│
└── 项目变更记录
    └── changelog.md                   跨模块变更、版本发布和重大兼容性变化
```

## 2. 阅读路径

| 要做什么 | 阅读顺序 |
| --- | --- |
| 确认当前阶段与版本 | [项目当前状态](status.md) → [路线图](roadmap.md) |
| 第一次了解项目 | 根目录 README → 当前状态 → 总体架构 → 模块索引 |
| 修改一个模块 | 模块 overview → 相关公共契约 → [模块历史的最近月份](history/README.md) → 对应代码 |
| 修改跨模块接口 | 模块设计规范 → 总体架构 → 契约文档 → 生产者与消费者 overview → 双方近期月度历史 |
| 实施阶段能力 | 当前状态 → 对应 `work/<stage>/` → specs/local-harness → 执行模型与需求追踪 → 模块 overview |
| 了解某项技术选型 | 总体架构 → 对应 ADR；没有 ADR 时查看待决策事项 |
| 启动、发布或排障 | 对应模块 overview → runbook → 模块历史索引 |
| 安装或调试项目命令 | CLI overview → CLI 使用手册 → CLI history |
| 创建分支、提交或 PR | 根目录 README → CONTRIBUTING → 相关模块地图与契约 |
| 决定测试范围 | 测试策略 → 变更模块与直接调用方地图 → 相关契约和历史缺陷 |
| 编写注释或模块图 | 术语表 → 注释与文档风格 / 图示规范 → 模块 overview |
| 查看某次发布的影响 | 项目 changelog → 受影响模块的历史索引与月度文件 → 契约迁移说明 |

## 3. 各类文档的职责

| 文档 | 记录内容 | 不承担的内容 |
| --- | --- | --- |
| 当前状态 | 当前阶段、FUNCTIONAL_HEAD、生产 revision、已验证/未验证边界和活动工作 | 模块设计、历史流水账或阶段执行细节 |
| 根目录 README | 项目入口、技术栈、目录及全局规则 | 模块内部细节或重复当前状态 |
| 总体架构 | 系统边界、模块关系、全局数据与可观测性 | 每个接口的字段定义或每日完成状态 |
| 路线图 | 当前基线、未来阶段优先级和推进顺序 | 当前 head/生产 revision 或模块内部设计 |
| 阶段工作区 `work/<stage>/` | 范围、退出标准、拆票、证据索引和收尾结论 | 目标 spec 的第二事实源或大型日志 |
| 术语表 | 业务、架构和关联标识的统一语义 | 模块完整设计 |
| 表达与图示规范 | 中文注释、文档表达、模块图类型和维护方式 | 具体业务语义与字段定义 |
| CONTRIBUTING | 分支、提交、评审、合并和 Git 文件管理 | 模块业务设计与架构论证 |
| 本地路径约定 | 个人材料、个人 AI 偏好及工具证据的位置与共享边界 | 团队正式 spec、决策和契约事实源 |
| 模块 overview | 模块稳定设计及其与代码的对应关系 | 逐行复制源码、Schema 或当前阶段状态 |
| 模块历史 `history/<module>/` | 按月的功能、修复、升级、兼容性和迁移影响 | 当前 head/生产状态或每次提交的完整流水账 |
| 契约文档 | 接口和 Schema 的使用、版本、兼容及生成方式 | 模块完整的内部设计 |
| 测试策略 | 测试分层、影响分析、选测和失败处理 | 每个模块的具体测试用例 |
| 正式目标 Spec | 目标行为、模块 interface、状态、迁移与验收 | 当前实现状态或代码字段的第二事实源 |
| ADR | 为什么作出重要决策及其后果 | 日常功能修改记录 |
| Runbook | 可重复执行的操作步骤和验证方法 | 架构决策论证 |
| 项目 changelog | 跨模块变更、发布与全局兼容信息 | 重复所有模块历史 |

## 4. 模块地图的结构

模块总览的章节、图形要求和填写格式统一以[模块总览模板](templates/module-overview.md)为准；本总地图不复制字段清单。模块历史不再放在模块目录，统一由 `docs/history/<module>/` 的月度索引维护；原 `docs/modules/<module>/history.md` 只保留兼容指针。

每个模块至少有上下文图，并覆盖功能状态、边界、数据、状态流转、接口、直接依赖、失败语义和验证入口。无状态或不适用的章节明确说明原因。首个示例见[ylx CLI 总览](modules/cli/overview.md)。

## 5. 历史记录的边界

模块历史（`docs/history/<module>/YYYY-MM.md`）记录对后续维护有长期价值的变化：

- 新功能、新接口和可见行为变化。
- 数据结构、存储、状态机或依赖方向变化。
- 缺陷根因及修复影响，尤其是跨端或契约问题。
- 升级、重构、弃用、安全修复和迁移。
- 验证结果及相关提交、PR、Issue 或 ADR 链接。

文案、格式化等不改变行为的提交通常由 Git 历史承担。跨模块修改除更新各模块历史外，还要在项目 changelog 留一条汇总并链接详情。

统一使用[历史条目模板](templates/module-history.md)，每个模块的 `README.md` 维护月份索引。

## 6. 文档维护规则

- **单一事实源**：字段定义以代码或契约 Schema 为准，地图只保留模型说明和链接。当前阶段、FUNCTIONAL_HEAD、生产 revision、已验证/未验证边界和活动工作只在[项目当前状态](status.md)登记；模块 overview 只维护稳定设计，历史过程进入 `docs/history/`。
- **状态明确**：使用“规划、骨架、开发中、可用、弃用”，避免把目标设计写成已实现能力。
- **双向核对**：依赖变化时同时检查依赖方与被依赖方，并登记直接依赖，不堆砌传递依赖。
- **可追溯**：重要变化关联代码版本、提交或 PR；涉及决策时关联 ADR。
- **可验证**：地图记录最后核对日期或代码版本；发现文档与代码不一致时，以代码和契约为准修正文档。
- **可移植**：仓库文档使用仓库相对链接，不引用个人桌面、本机绝对路径或仓库外快照；仓库外个人对照文档不属于团队事实源。

### 变更类型与必更新文档

本表是同步义务的唯一清单；`AGENTS.md`、`CONTRIBUTING.md` 等入口文档只引用本表，不重复展开。

| 变更类型 | 必更新 | 按需更新 |
| --- | --- | --- |
| 功能、行为、接口或依赖变化 | 对应模块 overview；模块索引状态 | 相关 ADR（涉及系统边界/契约/数据时）、总体架构 |
| 新增/修改运行时或第三方日志接入 | 对应模块 overview §9、[总体架构 §9](architecture/overview.md) | 对应 Runbook、模块 history |
| 数据结构、存储、状态机或迁移变化 | 对应模块 overview、模块 history | 数据库 Runbook、ADR（所有权变化时） |
| 缺陷修复 | 模块 history 中记录根因与影响 | 项目 changelog（跨模块时） |
| 契约或生成物变化 | 契约事实源与生成物、受影响模块 overview、契约文档 | 项目 changelog（兼容/破坏性变化时） |
| 工具链、构建或 CI 变化 | [工具链版本治理](architecture/toolchain-versioning.md)、根 README 快速开始 | 相关 Runbook |
| 命令、启动、配置或排障流程变化 | 对应 Runbook | CLI overview、模块 history |
| 跨模块或发布级变化 | 项目 changelog、各受影响模块 history | 路线图（阶段切换时） |
| 新增/修改目标 spec 或模块设计 | 对应 spec、[模块设计规范](architecture/module-design.md)、需求追踪与受影响模块 overview | ADR、路线图、测试策略（跨阶段时） |
| 阶段开始、关闭或当前版本变化 | [项目当前状态](status.md)、对应 `work/<stage>/` 与历史索引 | 路线图、根 README |
| 纯文案、格式化 | 无（Git 历史承担） | — |

测试范围一律按[测试策略](testing/README.md)选择，不在此表重复。