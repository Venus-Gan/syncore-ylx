# 项目术语表

本文件统一架构、契约、代码和文档中的核心词汇。业务含义发生变化时同步更新，避免同一概念使用多个名称或同一名称表达多个含义。

| 术语 | 当前定义 | 使用说明 |
| --- | --- | --- |
| 应用 Application | 可独立构建或交付的客户端/运行单元 | 当前产品目标根为 `app`；其他应用位于 `apps`，独立服务位于 `services` |
| 客户端 Client | 浏览器端或桌面端应用 | 桌面客户端内部仍区分 frontend 与 src-tauri |
| 服务 Service | 具有明确职责和运行边界的后端单元 | 目录存在不代表已经独立部署 |
| 模块 Module | 文档、代码和依赖管理使用的稳定边界 | 使用稳定模块 ID；可位于应用或服务内部 |
| 领域模块 | 服务内部承载特定业务规则的模块 | 如 experts、skills、connectors，不等于独立微服务 |
| 云灵汐 | 产品品牌与用户可见名称 | Web 与未来的 Desktop Shell 共用同一品牌；不作为技术架构层或上游 runtime 的替代名 |
| Agent 工作台 Agent Workbench | 云灵汐内面向 Agent 配置、会话执行、人工介入和富内容展示的产品模块 | 当前不等于云端平台或桌面安装形态；用户界面可简称“工作台” |
| 本地 Harness | 云灵汐的本地执行架构与 H0–H8 阶段体系 | 只用于架构、spec 与阶段说明，不作为第二产品品牌或 UI 中的运行身份 |
| Host | 拥有应用 SQLite、业务用例、runtime 协调和本地生命周期的 Python 进程 | 不等于上游 octop-harness，也不等于整个云灵汐产品；桌面模式下以 sidecar 运行 |
| Desktop Shell / 桌面壳 | 复用云灵汐 React 构建产物与 Python Host sidecar 的 Tauri 原生外壳 | 只负责窗口、原生权限、进程与安装集成，不建立第二套业务或数据层 |
| 专家 Expert | 本地专家定义的领域名、代码名和用户可见名称，具有独立生命周期、提示词、能力配置、runtime_revision 与直属 Agent Home | 使用 `ExpertRecord`、`experts`、`/api/workbench/experts` 和 `experts/<expert-id>`；稳定保存来源 Workspace（`source_workspace_id`）与受管工作根（`working_root`），不再依赖迁移映射；直属对话共享专家私有记忆，Workspace 内只使用 Workspace 共享记忆；不等于市场专家或数字员工平台 |
| AgentProfile（历史名） | H2 迁移前的专家定义代码名与 `agent_profiles` 中间层；09 通过显式 contract 命令删除旧表、旧列与旧映射 | 只允许出现在历史说明、迁移前备份描述和 0001–0017 历史迁移中；当前生产代码、数据库 schema 与运行目录不再使用该名称 |
| 市场专家 Marketplace Expert | 专家市场中的领域资源 | 与本地专家分开建模；详细业务定义待市场领域设计补充 |
| Workspace | 用户选择的本地目录及其 Conversation、WorkspaceExpert、共享上下文和 runtime 配置作用域 | 直接拥有 Workspace Conversation；不拥有 Expert 定义或 Expert Home，不等于 Agent Home、仓库或应用数据根 |
| WorkspaceRuntimeConfig | 普通 Workspace 主 Agent 的内部执行配置 | 保存默认提示词、Provider/模型、runtime_revision 与 runtime_home；由 H2 的旧 default Profile 迁入，不属于 Expert，不进入专家列表；09 后不再保存旧 Profile 映射列 |
| runtime_revision | Expert 或 WorkspaceRuntimeConfig 的执行配置代次 | prompt、Provider、模型、thinking、reasoning_level 变化时递增；名称、描述等展示字段不递增；进入 Run/ExecutionSnapshot 后历史值不变 |
| Conversation | 恰好归属于一个 Workspace 或一个 Expert 的连续对话 | Workspace Conversation 可有 0..N 个参与专家；专家直属 Conversation 由专家作为主 Agent；两类所有权不互相移动，不等于 Run |
| 归档 Archive | 将 Workspace 或 Conversation 移出活跃列表但保留全部应用数据的可逆状态 | 归档不删除用户目录或消息，不是永久删除；归档项在归档视图恢复 |
| 永久删除 Permanent Delete | 仅对已归档对象执行、不可恢复的数据清除 | 只删除应用读模型、runtime 数据与内部运行目录；用户 Workspace 目录及文件永远保留 |
| Run | Conversation 中一次用户意图及其整体执行过程 | 可包含多个 RunAttempt、HITL、依赖设置与恢复；不等于单次不可变执行 |
| Artifact | Agent 执行产生并可由工作台管理的文件成果 | 不等于普通对话消息或 runtime checkpoint |
| 完整所有者备份 | 在明确一致性边界内按声明所有权收集 Host DB、memory、Runtime Checkpoint 与受管 Artifact 的备份 | Secret 与普通 Workspace 整棵目录不进入备份；只能恢复到全新隔离根，不能与仅含 Host DB 的在线备份混称 |
| 待确认 | 需要用户「批准继续」或「拒绝」的 HITL 暂停 | 对应审批 `kind=approval`；与「待回答」分开统计，不合并成单一「待处理」 |
| 待回答 | 需要用户提交非空回答的 HITL 暂停 | 对应审批 `kind=question`，由 `ask_user_question` 工具或只允许 `respond` 的审批产生 |
| 审批卡 | 工作台输入区内展示待确认 / 待回答并接收决定的卡片 | 出现时接管输入框位置；不能用 Esc 跳过，也不提供「始终允许」 |
| 待处理提醒 | 顶栏铃铛汇总的待确认 / 待回答会话入口 | 只做提醒与跳转，不等于通知中心，不自动弹出 |
| 检查器 Inspector | 工作台右栏的运行检查面板 | 运行状态卡常驻，其下为产物 / 文件 / 运行 / 计划四个页签 |
| Agent Home | 某个 Expert 直属实例的 runtime 私有状态目录 | 目标路径为 `experts/<expert-id>/`；保存直属 checkpoint、专家记忆、session 与受管产物；不等于用户 Workspace，也不保存 Host 对话读模型的唯一事实源 |
| WorkspaceExpert | 某个 Expert 在特定 Workspace 内的参与实例 | 固定 expert_revision 并允许受控覆盖；只使用 Workspace 共享长期记忆，独立 runtime/checkpoint 不构成私有长期记忆 |
| ConversationParticipant | Workspace Conversation 与 WorkspaceExpert 的参与关系 | 支持 0..N 个参与者，不表示 Conversation 所有权；首版可不实现专家互调 |
| AgentInvocation | Run 内一次主 Agent 或 subagent 调用及其父子关系 | 主调用按 Run、Attempt 和会话线程确定，Shell 和文件操作关联真实调用。受控专家子调用保留独立线程并关联同一 Attempt 的主调用。缺少证据时不得用 Run 或 Attempt ID 代替 |
| RunComposition | 某次 Run 请求的主执行者、参与者或团队及其配置组合 | Conversation.next_composition 可编辑；只在无活动 Run 时切换，不改变 Conversation 所有权 |
| ExecutionSnapshot | RunAttempt 唯一引用的不可变执行配置 | 固化 scope、模型、能力、权限、依赖代次和 config_hash，不与 RuntimeScope/Request 形成第二事实源 |
| RunAttempt | Run 内一次具体执行 | 引用唯一 ExecutionSnapshot；普通 HITL 留在原 Attempt，设置、终态重试或换配置恢复产生新 Attempt |
| 显式恢复 Resume | 用户在执行中断后发起的受控继续 | 必须核验可信 Runtime Checkpoint、执行身份、配置与副作用对账结果；终态后的恢复创建新 RunAttempt，普通 HITL 继续不属于 Resume |
| 重试 Retry | 根据既有 Run 的原始用户输入创建新 RunAttempt | 保留历史与父子来源，使用新 ExecutionSnapshot，不继承旧审批；不等于 Resume，也不自动授权副作用重放 |
| 副作用重放 Side Effect Replay | 明确再次执行可能已经产生外部效果的调用 | 必须逐项对账、具备明确幂等依据并获得用户单独确认；普通 Retry 或 Resume 不隐式包含 Replay |
| Runtime Checkpoint | runtime 保存的可用于后续恢复的执行状态 | 是显式恢复所需的证据之一，不是 Host 控制事实源，也不能证明外部副作用已经完成或未曾发生 |
| SideEffectRecord | Host 对一次可能产生外部副作用调用的持久事实记录 | 关联 Run、RunAttempt、AgentInvocation 与具体调用，记录执行进度、未知结果及对账结论；不得由 task.cancel 或模型自述推定副作用已经停止 |
| RunBudget | 同一 Run 用户意图跨全部 RunAttempt 共享的资源与控制上限 | Run 保存总预算，ExecutionSnapshot 固化单次 Attempt 的执行限额；只承诺 Host 能观测和拦截的维度，不等于 LangGraph recursion_limit 或模型自述用量 |
| 逐项对账 | 用户核实一条 `unknown` 副作用后提交人工结论 | `no_effect` 表示经核查无效果，`handled` 表示已处理，`abandoned` 表示接受剩余不确定性。保留原状态，不触发执行 |
| RunTrace | 从 Host 权威运行事实投影出的诊断与展示读模型 | 复用执行、审批、Invocation、Artifact 和事件关联，不另建终态事实源，不重复保存原始输出或 reasoning；未覆盖信号必须明确标识 |
| 排队输入 Queue | 持久保存并在当前 Run 正常结束后按序投递的后续用户输入 | 不形成第二个活动 Run；取消、中断或未知副作用未解决时不得自动提升 |
| 安全点插话 Steer | 在主 Agent 可证明的安全边界投递补充指令的控制输入 | 必须具有明确的接收、领取和应用回执；不直接投向子 Agent，无安全点时不得静默降级为 Queue |
| 中断 Interrupt | 停止新的模型、工具和子调用并等待现有资源结算的控制输入 | 结算后可恢复性或未知副作用由实际证据决定，不保证一定存在可恢复断点，不等于仅取消内存任务 |
| 取消 Cancel | 用户终止当前执行并在资源结算后进入取消终态的控制输入 | 必须结算 Attempt、Invocation、进程和副作用证据；迟到回调不得写入新 Attempt |
| TeamDefinition | 可版本化的本地专家团定义 | 包含团长、成员需求、SOP、预算与团队级能力需求，不等于 WorkspaceTeam |
| WorkspaceTeam | TeamDefinition 在特定 Workspace 内的执行实例 | 固定团队版本、成员 WorkspaceExpert 与授权；不拥有团队私有长期记忆 |
| RuntimeScope | 一次执行的工作根、私有 runtime_home、记忆与策略作用域 | 由 RunComposition/RunAttempt 固化；execution 只消费该值对象，不反查领域记录 |
| Surface | A2UI 中由 Agent 创建和更新的一块独立 UI 区域 | 不等于整个 Web 页面或 Conversation |
| 资产 Asset | 市场/资产中心管理的可版本化资源 | 市场专家、技能和连接器的共同抽象；具体模型待契约定义 |
| Provider | 模型服务连接配置 | 包含协议、Base URL、认证方式和模型目录；不保存明文密钥 |
| 模型 Model | Provider 提供的一个可调用模型 | 包含上下文窗口、最大输出、输入模态和可选推理等级 |
| 模型选择 Model Selection | Conversation/Run 对 Provider、模型、布尔 thinking 和可选 reasoning_level 的选择 | 不是 Agent 身份或 Provider 配置本身，也不保存密钥；reasoning_level 进入不可变 Run 快照 |
| SandboxPolicy | 对文件、进程、网络与环境执行权限的不可变策略快照 | 默认最小权限与网络关闭；文件路径约束不等于 OS 沙箱，活动执行只能收紧且不可回退宿主机 |
| 技能 Skill | 可按需加载的本地任务指令与可选受控脚本 | 支持来源、版本、declaration_digest 与权限收紧；脚本不等于纯提示词，市场技能后置 |
| SkillVersion | Skill 的不可变内容版本 | 由专家或实例按版本引用并共享存储，不为每个专家复制可变目录 |
| CapabilityRequirement | Expert、Team 或 Skill 对逻辑能力及版本约束的声明 | 区分必需与可选，不等于已经安装、授权或进入 Run 的依赖 |
| ReadinessReport | 依赖在当前作用域内的安装、绑定、授权与可用性结果 | 区分 ready、degraded 与 needs_setup，不代表具体 Run 已执行 |
| MemoryCommit | 向 Expert 或 Workspace 写入长期记忆的显式提交 | 记录来源 Conversation/Run/Attempt、提交者、版本与审查状态；checkpoint 不自动成为提交 |
| DependencyResolver | 将能力需求解析为参与者级不可变能力与 readiness 的模块 | 本地确定性求解，不依赖市场；处理循环、冲突、平台与权限 |
| SetupRequest | 依赖安装、审查、授权与完成的设置过程 | 区分 pending/approved/installing/ready/rejected/failed/cancelled，完成后创建新 Attempt |
| 连接器 Connector | 与本地或远程系统连接的受控配置与适配能力 | MCP/API/OAuth 等按所有权和 secret_ref 管理；市场连接器后置 |
| BrowserProfile | 某个执行作用域独立拥有的浏览器登录态与资源目录 | 不共享 default；Cookie、localStorage 和表单属于敏感数据，按所有权清理 |
| KnowledgeBase | 某个 Workspace 或 Expert 所有的本地文档、索引、检索与引用集合 | 不等于长期 memory；文档和派生索引按所有权隔离与删除 |
| BackgroundJob | 由某个 owner 启动并可在主 Run 外继续执行的进程内长任务 | 支持输出、等待、取消和完成通知；重启后未完成项标 interrupted，不等于持久 Run |
| ScheduledTask | Host 持久化并按 RRULE 投递输入的本地任务 | 支持时区、暂停、恢复和幂等；不依赖 Kafka，不表示无人审批已授予 |
| Goal | 某个 Conversation 的持久完成目标及有预算续跑状态 | 不等于 ScheduledTask，不表示定时触发；连续阻塞必须进入 blocked |
| Headless | 通过一次性 CLI、NDJSON 或 SDK 使用同一 application 的无人值守入口 | 不复制业务模型，无实时审批通道，恢复时校验 cwd、所有权与 composition |
| ylx CLI | 项目统一的开发、调试和运维命令行入口 | 位于 `apps/cli`，只编排工具，不承载业务逻辑 |
| 契约 Contract | 跨端或跨模块共同遵守的接口、事件及数据约定 | 字段以契约 Schema 或代码事实源为准 |
| `operation_id` | 一次用户操作的关联标识 | 可覆盖多个请求和重试 |
| `request_id` | 单次 HTTP 请求的标识 | 重试产生新的请求标识 |
| `trace_id` | 一次跨服务或异步调用链的标识 | 在服务和事件间传播 |
| ADR | 架构决策记录 | 记录为什么作出重要选择及其后果 |
| 模块 history | 模块长期演进记录 | 记录发生了什么、影响、迁移和验证，不替代 Git |

“规划”表示尚未实现的目标能力，“骨架”表示仅创建目录，“开发中”表示已有实现但尚未达到可用状态，“可用”表示已按对应验收与运行要求完成验证。
