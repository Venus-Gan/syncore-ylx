# 项目术语表

本文件统一架构、契约、代码和文档中的核心词汇。业务含义发生变化时同步更新，避免同一概念使用多个名称或同一名称表达多个含义。

| 术语 | 当前定义 | 使用说明 |
| --- | --- | --- |
| 应用 Application | 可独立构建或交付的客户端/运行单元 | 当前产品目标根为 `app`；其他应用位于 `apps`，独立服务位于 `services` |
| 客户端 Client | 浏览器端或桌面端应用 | 桌面客户端内部仍区分 frontend 与 src-tauri |
| 服务 Service | 具有明确职责和运行边界的后端单元 | 目录存在不代表已经独立部署 |
| 模块 Module | 文档、代码和依赖管理使用的稳定边界 | 使用稳定模块 ID；可位于应用或服务内部 |
| 领域模块 | 服务内部承载特定业务规则的模块 | 如 experts、skills、connectors，不等于独立微服务 |
| Agent 工作台 Agent Workbench | 面向本地 Agent 配置、会话执行、人工介入和富内容展示的产品模块 | 当前不等于云端平台或桌面安装形态 |
| AgentProfile | 旧实现中的过渡 runtime 配置与隔离单元 | 不是当前目标领域对象；迁移后由 Workspace 直接拥有 Conversation 与 runtime 配置 |
| 专家 Expert | 后置的可复用 Agent 定义或市场资源 | 当前不开放专家 CRUD，不引入 ProjectAgent 或必需的 AgentProfile |
| 市场专家 Marketplace Expert | 专家市场中的领域资源 | 与本地专家分开建模；详细业务定义待市场领域设计补充 |
| Workspace | 用户选择的本地目录及其对话、runtime 配置作用域 | 直接拥有 Conversation；不等于 Agent Home、仓库或应用数据根 |
| Conversation | 某个 Workspace 下的一段连续对话 | 一个 Workspace 可以有多条；不等于其中某一次执行 |
| 归档 Archive | 将 Workspace 或 Conversation 移出活跃列表但保留全部应用数据的可逆状态 | 归档不删除用户目录或消息，不是永久删除；归档项在归档视图恢复 |
| 永久删除 Permanent Delete | 仅对已归档对象执行、不可恢复的数据清除 | 只删除应用读模型、runtime 数据与内部运行目录；用户 Workspace 目录及文件永远保留 |
| Run | Conversation 中一次从发起到终态的 Agent 执行 | 可包含同一执行过程中的 HITL 中断与恢复 |
| Artifact | Agent 执行产生并可由工作台管理的文件成果 | 不等于普通对话消息或 runtime checkpoint |
| 待确认 | 需要用户「批准继续」或「拒绝」的 HITL 暂停 | 对应审批 `kind=approval`；与「待回答」分开统计，不合并成单一「待处理」 |
| 待回答 | 需要用户提交非空回答的 HITL 暂停 | 对应审批 `kind=question`，由 `ask_user_question` 工具或只允许 `respond` 的审批产生 |
| 审批卡 | 工作台输入区内展示待确认 / 待回答并接收决定的卡片 | 出现时接管输入框位置；不能用 Esc 跳过，也不提供「始终允许」 |
| 待处理提醒 | 顶栏铃铛汇总的待确认 / 待回答会话入口 | 只做提醒与跳转，不等于通知中心，不自动弹出 |
| 检查器 Inspector | 工作台右栏的运行检查面板 | 运行状态卡常驻，其下为产物 / 文件 / 运行 / 计划四个页签 |
| Agent Home | 某个 Workspace 的 runtime 私有状态目录 | 保存 checkpoint、memory、session；不等于用户 Workspace |
| Surface | A2UI 中由 Agent 创建和更新的一块独立 UI 区域 | 不等于整个 Web 页面或 Conversation |
| 资产 Asset | 市场/资产中心管理的可版本化资源 | 市场专家、技能和连接器的共同抽象；具体模型待契约定义 |
| Provider | 模型服务连接配置 | 包含协议、Base URL、认证方式和模型目录；不保存明文密钥 |
| 模型 Model | Provider 提供的一个可调用模型 | 包含上下文窗口、最大输出、输入模态和可选推理等级 |
| 模型选择 Model Selection | Conversation/Run 对 Provider、模型、布尔 thinking 和可选 reasoning_level 的选择 | 不是 Agent 身份或 Provider 配置本身，也不保存密钥；reasoning_level 进入不可变 Run 快照 |
| SandboxPolicy | 文件工具可访问范围的策略 | 默认 workspace_only；不等于 Workspace 路径 |
| 技能 Skill | 技能市场中的领域资源 | 详细业务定义待技能领域设计补充 |
| 连接器 Connector | 连接器市场中的领域资源 | 详细业务定义待连接器领域设计补充 |
| ylx CLI | 项目统一的开发、调试和运维命令行入口 | 位于 `apps/cli`，只编排工具，不承载业务逻辑 |
| 契约 Contract | 跨端或跨模块共同遵守的接口、事件及数据约定 | 字段以契约 Schema 或代码事实源为准 |
| `operation_id` | 一次用户操作的关联标识 | 可覆盖多个请求和重试 |
| `request_id` | 单次 HTTP 请求的标识 | 重试产生新的请求标识 |
| `trace_id` | 一次跨服务或异步调用链的标识 | 在服务和事件间传播 |
| ADR | 架构决策记录 | 记录为什么作出重要选择及其后果 |
| 模块 history | 模块长期演进记录 | 记录发生了什么、影响、迁移和验证，不替代 Git |

“规划”表示尚未实现的目标能力，“骨架”表示仅创建目录，“开发中”表示已有实现但尚未达到可用状态，“可用”表示已按对应验收与运行要求完成验证。
