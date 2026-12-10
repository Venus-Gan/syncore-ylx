# 本地 Harness 总体路线

> 当前阶段：**H2 专家双作用域（命名/身份迁移已实现，09 受控出口路径已通过受控 0015 数据集 + 真实 Provider E4，真实生产根已于 2026-12-10 迁移到 0018；Expert CRUD 与直属多 Conversation 已由 0019 实现，WorkspaceExpert 生命周期已由 0020 实现，RunAttempt/ExecutionSnapshot/AgentInvocation 基础已由 0021 实现，ConversationParticipant 与 next_composition 草稿已由 0022 实现，MemoryCommit 长期记忆闭环已由 0024 实现并由 0025 与参与者分支合并，WorkspaceExpert 直接主执行者切换已由 F06/0026 实现，请求级 RunComposition、Snapshot 参与者投影与切换事件已由 F09/0027 实现，F10/0028 冻结完整 Snapshot prompt 并加固 Expert 生命周期；F08 已完成前端最终整合与 11 条 H2 Playwright 验收，F10 验证 0018 空库/真实生产副本升级 0028；团队编排仍在实施）**。整个当前周期属于本地 Harness 阶段：单本地用户、单 FastAPI 进程、本地数据与本地工具执行；平台级能力暂停，不进入当前设计、契约或验收。
> 目标模块见[本地 Harness 架构](architecture/local-harness.md)，模块与 spec 闭环规则见[模块设计规范](architecture/module-design.md)，阶段目标见[正式 spec](specs/local-harness/README.md)，完整能力与现状见[能力地图](architecture/local-harness-capabilities.md)，专家执行组合见[ADR-0028](adr/0028-workspace-run-composition-and-memory.md)，能力依赖见[ADR-0029](adr/0029-local-capability-dependency-resolution.md)。

## 路线原则

1. 先治理依赖与公共值对象，再扩功能；不按文件行数做形式主义拆分，不进行大爆炸重写。
2. 先确定执行作用域，再开放 Shell；Workspace、WorkspaceExpert、Expert 直属实例不得共享错误的目录、记忆或权限。
3. Shell 与沙箱同交付，失败关闭；任何平台或依赖缺失都不得触发宿主机兜底执行。
4. 外部工具先完成 Host 的配置、信任、密钥、生命周期和事件契约，再开放；不能仅修改 Octop disabled 开关。
5. 每阶段都以真实行为验收退出，不能用空 DTO、空导航、Fake Eval、Provider 正文返回或上游 README 冒充阶段完成。
6. 保持单进程与本地交付边界，不为了模块划分引入微服务、Kafka、Worker 或公共包膨胀。

## H0 当前基线

- 产品根为 app/，包含 frontend、backend、scripts；没有旧 apps/web 双写。
- 当前代码关系为 Workspace → Conversation/Run 与 Expert → 直属 Conversation/Run；09 提供受控 contract 删除旧 `agent_profiles`/映射（0017 及更早的默认启动仍停在闸门，0018 后正常升级到 0028），Expert 使用稳定来源 Workspace/工作根。Expert CRUD、直属多 Conversation、WorkspaceExpert 生命周期、RunAttempt/Snapshot/Invocation 基础、ConversationParticipant/next_composition 草稿、WorkspaceExpert 直接主执行者切换与 MemoryCommit 已由 0019/0020/0021/0022/0024/F06 实现，0026 放宽 Run scope 并保留 0025 合并链，F09/0027 冻结请求级 RunComposition 与 Snapshot 参与者投影；F10/0028 冻结完整 Snapshot prompt、补齐 WorkspaceExpert 活动 Run 守卫与 Expert 永久删除；F08 完成设置页/检查器最终整合与 11 条隔离数据根浏览器验收，覆盖组合冻结、多 Workspace checkpoint、config sync、删除清理、活动 Run 409 与 390px；ADR-0028 的团队编排仍待实施。octop-harness 是唯一 Agent 内核。
- Runtime 隔离、执行快照、EventJournal/SSE reset、真实 HITL/tool/usage/Artifact、取消删除和本地 API 安全已落地。
- Provider 权威配置在 Host SQLite，密钥由独立 SecretStore 管理；三种协议、Reasoning adapter、真实用量和真实文件工具审批已验证。
- 确定性 Eval、SQLite 在线备份、Runtime/AST 交付根边界和默认关闭的 Langfuse 已落地。
- 真实 OS 进程崩溃恢复、多进程删除竞争、Linux Secret Service、本地 Langfuse 全场景和 Linux 原生目录选择器已验收。
- 当前 web_search_tools=False、MCP 为空、team/subagents 禁用，browser/web_fetch/媒体等工具均在禁用列表；上游能力不视为 Host 已实现。
- 具体验证证据见[工作台历史](modules/agent-workbench/history.md)，本文件不重复完成清单。

## H1 存量治理与公共内核

**目标**：在不改变现有外部行为的前提下，建立能承载专家、执行、外部工具和自动化的模块边界。

关键结果：

- 保留 WorkbenchStore、OctopRuntime、RunCoordinator facade，逐步抽离 persistence、runtime、application 内部实现。
- coordinator 只依赖 runtime_port；runtime 不再自举 Store、迁移和 SecretStore；api 不直接查询 records。
- 形成 domain 的 RuntimeScope、SandboxPolicy、执行状态和所有权值对象，以及 application 的 Execution/Output ports；此阶段不开放 Shell。
- 将安全策略解析从 HITL 动作脱敏中分离，文件、Shell、网络、MCP 和 Skills 共用同一策略事实源。
- 为 app/backend 内部增加 AST 分层与公开入口检查，以基线 ratchet 禁止新增违规。
- 现有测试继续通过，并补 runtime/execution/store facade 的契约测试与禁止反向依赖正反例。

**退出条件**：全量现有回归、生成一致性和新边界检查通过；没有计划中的行为变化，后续功能不再依赖 God object 的内部实现。

## H2 专家双作用域垂直切片

**目标**：落地 ADR-0028，使普通 Workspace、专家直属和 Workspace 专家实例拥有清晰且互不污染的生命周期。

关键结果：

- 按 Expand/Contract 回填 Conversation.workspace_id，引入 expert_owner_id、WorkspaceExpert 与 ConversationParticipant；旧 default Profile 不自动变成专家。
- 保留普通无专家对话；实现本地 Expert CRUD/归档、专家直属多 Conversation，以及 Workspace 单专家参与的首个垂直切片。
- RunComposition 与 RunAttempt：F09/0027 已在准入时冻结请求级主执行者、参与者 roster、revision 与 hash，并投影到 ExecutionSnapshot；普通主 Agent 与单专家可在无活动 Run 时切换，历史 Attempt 不变。
- WorkspaceExpert 固定专家版本、支持显式同步；多专家参与关系可持久化，但本阶段不实现专家互调或 Teams。
- 只实现 Expert 直属记忆与 Workspace 共享记忆两类长期 namespace；WorkspaceExpert 保留独立 checkpoint/runtime，但不拥有私有长期记忆。
- 重写 Expert、Workspace、Conversation、WorkspaceExpert 的归档删除和 Artifact/checkpoint/memory 清理规则；Workspace 记忆写入显式提交并记录来源。
- Host SQLite 继续统一保存对话读模型；目录只保存 runtime 私有状态。

**退出条件**：旧数据迁移与回滚演练、重启恢复、并发删除、契约生成和三类作用域隔离测试通过；任何删除都不误伤另一所有者的数据。

## H3 安全 Shell 与编码验证闭环

**目标**：Agent 能在授权作用域内修改、执行、测试并根据结果迭代，形成真实编码能力。

关键结果：

- 落地 ExecutionBackend、ProcessManager、OutputStore、ChangeSet 与 Linux bubblewrap adapter，Fake 与真实 adapter 共用契约测试。
- 默认网络关闭、环境变量最小化、Provider secret 隔离、私有 tmp、工具链只读授权、敏感路径 mount 保护和 .git 默认只读。
- 实现流式输出 spool、模型预览上限、超时、进程组/后代回收、PID 复用保护与未知副作用结算。
- bwrap 缺失、策略不可表示或启动失败时明确拒绝；Windows 在等价强制隔离落地前不开放 Shell，不提供 Host 执行回退。
- 形成写前 Diff、写后 ChangeSet、测试结果与最终“已修改/已验证/未验证”报告。
- 用真实仓库完成“修改 → 测试失败 → 自我修正 → 测试通过 → Diff”端到端验收。

**退出条件**：沙箱逃逸、敏感文件、网络、环境泄露、长输出、超时、取消和后代存活测试通过；真实编码任务可重复成功。

## H4 长任务可靠性与可控性

**目标**：长任务可恢复、可 steering、可预算、可诊断，不因进程崩溃或用户取消而失去事实。

关键结果：

- 增加显式 resume/retry、checkpoint 代次校验、持久副作用记录和 unknown_side_effects 人工对账，不自动重放非幂等动作；每次恢复或重试创建新 RunAttempt，原 Attempt 快照不变。
- 支持运行中消息排队/插话、打断后续跑，以及 wall-clock、token、工具次数和成本预算。
- 补齐计划、模型尝试、重试、压缩、参与者调用和进程事件的结构化 RunTrace。
- 备份覆盖声明扩展到必要的 memory、Artifact 与完整 runtime 所有权，恢复演练验证隔离。
- 建立真实模型、多次采样、多任务的成功率与回归矩阵，覆盖长上下文、提示注入、工具失败和恢复。

**退出条件**：崩溃、取消、断连、预算耗尽和配置变化均有确定终态；真实 Eval 能阻止执行成功率与安全回归。

## H5 信息获取、Browser 与内容理解

**目标**：Agent 能检索公开信息、操作真实网页，并处理图片、文档和本地知识，且所有外部内容都不可信且有出处。

### H5a Web Search / Fetch

- 显式配置搜索 Provider 与 secret_ref，统一结果、错误、预算和来源链接；取消环境 auto 隐式扩展。
- Fetch 实现逐跳 SSRF、流式大小限制、超时、内容类型与授权 Artifact，不继承 Shell 网络或宿主代理凭据。
- 以真实公开站点验证搜索、重定向、私网拒绝、限流、空结果、部分失败与引用。

### H5b Browser

- 接入 CDP Browser，按作用域隔离 BrowserProfile 和登录态，管理标签页、截图、DOM、动作历史与进程生命周期。
- 动作分为读取、表单/下载和高风险脚本；首版默认关闭 eval_js 与高风险下载，逐跳检查 URL。
- 完成真实页面 navigate/dom/click/type/screenshot、取消、崩溃恢复和 Profile 隔离，图片按模型能力投影。

### H5c 附件、Office 与本地知识

- RunCreate 支持受控 content parts 与附件 hash/mime/size/所有权，支持历史恢复、媒体 offload 和模型能力 gate。
- 通过 content adapter 接入授权 Office render/convert/recalculate，保留页码/工作表等引用，队列与临时文件有界。
- 建立本地知识与长期 memory 分离的文档/索引/检索/引用模型；先附件检索，后按需求评估向量索引。
- 完成图片/PDF/表格的真实解析、错误、删除、备份和跨作用域隔离测试。

**退出条件**：公开信息、真实浏览器与三类文档均有成功/失败/取消/安全矩阵；任何网页、附件或检索结果都不能提升权限。

## H6 Skills、MCP 与本地连接扩展

**目标**：在统一信任与执行策略下，复用本地技能、外部 MCP 工具和资源。

### H6a Skills

- 支持 builtin/user/workspace/expert 来源、不可变 SkillVersion、启停、declaration_digest 与按需加载，兼容压缩和工具搜索。
- 统一 Expert/Team/Skill/MCP 的 CapabilityRequirement、DependencyBinding、ReadinessReport 与设置流程；必需依赖预检，可选降级必须显式确认。
- 工作区声明先授权，脚本与依赖进入同一 Shell/沙箱；不自动 pip install 或执行未知代码；依赖完整时完全离线运行，市场 adapter 不属于本阶段实现。

### H6b MCP

- 支持 stdio/Streamable HTTP 的 tools/resources、server allowlist、每次请求 opt-in、输出限制与工具代次原子替换。
- 实现凭据引用、超时、取消、重连、关闭、失败隔离和写操作不重放；旧连接未清理不得替换。
- Workspace/Expert 只获得授权子集，WorkspaceExpert 不继承专家直属凭据或工具；设置完成后创建新 RunAttempt，不改写原执行快照。
- OAuth 单独实现 needs-auth、state/PKCE、回环回调与凭据轮换，不把 401 当普通断线。

### H6c 可信本地扩展

- 本地插件与 MCP 分级信任，默认禁用目录扫描和自动依赖安装；只有代码审查、依赖锁与权限声明后评估开放。

**退出条件**：至少一个本地 Skill、一个 stdio MCP 和一个 HTTP MCP 完成工具/资源/密钥/重连/取消/删除矩阵，且压缩后名称与权限稳定。

## H7 自动化、Headless 与本地专家团

**目标**：长工作可以后台化、定时化、脚本化，并在已验证的单专家基础上扩展协作。

关键结果：

- BackgroundJob 按 owner 隔离，支持 list/output/wait/cancel 和完成通知；进程内 Job 与持久 Run 分开。
- PTY 保留 cwd/env/子进程与有界输出，资源关闭可等待，首版不承诺重启后恢复。
- ScheduledTask 支持 RRULE、暂停/恢复/删除/立即执行、时区/DST、错过策略和幂等；无人值守使用独立审批策略。
- Goal 支持 Conversation 持久目标和有预算续跑，与 ScheduledTask 明确区分。
- LSP 以只读 adapter 提供 definition/references/implementation/hover，未配置时保留 grep/glob/read。
- Headless 支持一次性文本、stderr 诊断、NDJSON、session 恢复和退出码；SDK 复用同一协议与生命周期。
- 本地专家团采用 TeamDefinition → WorkspaceTeam 固定版本、成员与授权，通过 Host AgentInvocation 树扩展多专家、递归预算、取消与失败隔离，不复制 Conversation，不建立团队私有长期记忆。
- 媒体生成、Computer Use、IM/Webhook 仅在真实需求与独立高权限评审后逐个开放。

**退出条件**：后台/定时/无人值守没有审批旁路；Headless 与 Web 共用同一业务事实，专家团不破坏记忆、权限与 Run 终态。

## H8 本地交付与完整支持矩阵

- 桌面打包、签名、更新和 Python sidecar 独立评审，不与核心执行变更混合。
- 对 Linux/Windows/macOS、不同沙箱/浏览器/MCP/文档引擎建立明确支持矩阵，未验证能力显式降级，不静默降低安全级。
- 完成全量数据备份、迁移、升级、故障恢复和真实能力回归，形成可发布的本地 Harness 基线。

## 平台阶段（暂停）

- ACP、用户体系、云端同步、平台服务、Kafka/Worker、多实例调度和远程控制面暂停。
- 专家/技能/连接器市场及其他共享资产平台暂停；本地 Skills、MCP、ScheduledTask、插件和专家团不等于开放这些平台能力。
- 市场专家包、依赖锁、离线下载 bundle、来源信任和商业授权仅记录在[市场能力分发目标设计](architecture/marketplace-capability-distribution.md)，不生成当前 API、契约或实现。

## 路线维护

roadmap 只保留当前基线、正在推进的阶段和未来关键结果。完成事项进入[工作台历史](modules/agent-workbench/history.md)与[项目变更记录](changelog.md)后从本文件移除，不追加执行流水账。阶段顺序表示主要依赖，不禁止独立的源码研究、原型验证或不冲突的文档工作。