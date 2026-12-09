# ADR-0027：按 Expert 与 Workspace 划分 Agent 实例和记忆作用域

> ID：ADR-0027
> 状态：superseded
> 范围：agent-workbench、runtime、本地数据与契约
> 日期：2026-12-08
> Supersedes：ADR-0017、ADR-0018
> Superseded by：ADR-0028

## 背景与问题

ADR-0017 以普通 Harness 对话为前提，目标是取消 Workspace 与 Conversation 之间必需的 AgentProfile；ADR-0018 相应地把 runtime 目录全部归入 Workspace。当前代码仍实现为 Workspace → AgentProfile → Conversation，且每个 Workspace 只有一个默认 Profile。

现已出现真实本地专家需求：

- Expert 是独立定义、独立生命周期的 AgentProfile，拥有提示词、模型默认值、能力和直属 Agent Home。
- 在专家首页中，专家是主 Agent，可以拥有多个直属 Conversation，记忆归专家。
- 在 Workspace 中，专家以 subagent 实例参与普通 Conversation，记忆归 Workspace；同一 Conversation 以后可以包含多个专家并发生 Run 内交互。
- 普通无专家 Harness 对话继续存在，不能要求所有 Conversation 都绑定专家。
- 专家定义更新、删除和 Workspace 的更新、删除不得互相隐式级联。

因此，单一 Workspace → Conversation 或 Workspace → AgentProfile → Conversation 都不能表达两种运行上下文，Conversation 上增加一个可选 expert_id 也无法表达未来多专家参与。

## 决策

### 1. 专家定义与专家实例分离

1. Expert（代码名 AgentProfile）是本地独立定义，包含名称、提示词、模型默认值、Skills/MCP 等能力配置、runtime_revision 和直属 Agent Home。
2. Expert 在直属对话中是主 Agent；在 Workspace 中通过 WorkspaceExpert 实例以 subagent 参与。
3. WorkspaceExpert 引用 workspace_id、expert_id 和创建时 expert_revision，允许受控 config_overrides，拥有 Workspace 所有的记忆与 runtime 状态。
4. 同一 Expert 可进入多个 Workspace；不同 WorkspaceExpert 的记忆与运行状态不共享。
5. WorkspaceExpert 默认固定创建时的 expert_revision；Expert 更新不自动改变既有实例，只有显式同步才升级。每个 Run 继续保存不可变执行快照。

### 2. Conversation 有且只有一种所有权

1. Workspace Conversation 保存真实 workspace_id，expert_owner_id 为 NULL；专家参与不是 Conversation 所有权。
2. 专家直属 Conversation 保存 expert_owner_id，workspace_id 为 NULL；主 Agent 就是该 Expert。
3. 数据库约束保证 workspace_id 与 expert_owner_id 恰好一个非空。普通 Workspace Conversation 不强制存在专家参与者。
4. 两类 Conversation 使用不同记录和不同记忆作用域，不在侧栏或物理存储上混为同一种专家绑定。
5. Conversation 创建后不在 Workspace 与专家直属上下文之间移动；首轮 Run 后 Workspace、专家所有权与参与配置保持固定，换场景使用新 Conversation。

### 3. 多专家参与使用参与关系，不使用单专家字段

1. Workspace 与 Expert 通过 WorkspaceExpert 建立多对多实例关系。
2. ConversationParticipant 关联 Workspace Conversation 与 WorkspaceExpert；首版可以只有一个参与者，但结构不得限制为一个。
3. 未来专家团的内部调用通过 Run 内 AgentInvocation 树和事件表达，不为每次专家互调创建侧栏 Conversation。
4. 当前只确定模型与兼容 seam，不提前实现 Agent Teams、团队市场或平台调度。

### 4. 记忆按所有权隔离

1. 专家直属长期记忆使用 expert 作用域；直属 Conversation 的 checkpoint 各自独立，多个直属 Conversation 可共享该专家记忆。
2. Workspace 共享上下文属于 Workspace，保存项目事实、共同结论和约定。
3. WorkspaceExpert 私有记忆属于对应 Workspace，而非 Expert Home；同一实例参与多个 Conversation 时可以复用。
4. 不同 WorkspaceExpert 的私有记忆不自动混合；共享 Workspace 记忆只接收经过整理或明确提交的共同事实。
5. 专家直属记忆与任何 Workspace 记忆不自动同步，跨 Workspace 共享记忆默认关闭。

### 5. Host SQLite 与 runtime 文件继续分工

1. Conversation、Message、Run、RunEvent、Approval、A2UI 和 Artifact 元数据统一保存在 Host SQLite，不按专家或 Workspace 拆成多套 Conversation DB。
2. Conversation 的所有权通过 workspace_id 或 expert_owner_id 表达；全局搜索、待处理提醒、归档、备份和迁移继续使用统一读模型。
3. checkpoint、memory、session 与 Artifact 文件按 runtime 所有权保存；它们不是 Web 对话历史的事实源。
4. 目标目录按所有权划分：experts/<expert-id>/ 保存专家直属状态；workspaces/<workspace-id>/runtime/ 保存 Workspace 共享状态和 participants/<workspace-expert-id>/ 状态。
5. 固定数据根仍为 ~/.syncore-ylx，用户 Workspace 与 runtime 私有目录继续分离，ADR-0018 的该原则原样保留。

### 6. 生命周期与权限互不提升

1. 归档 Expert 阻止新的直属 Conversation 和新的 Workspace 引用；既有 WorkspaceExpert 可继续使用固定版本，历史保持可读。
2. 删除直属 Conversation 只清理自己的应用记录和 checkpoint，不清空整个专家记忆。
3. 删除 Expert 不删除 Workspace 文件或 WorkspaceExpert 记忆；删除 Workspace 不删除 Expert 定义或 Expert Home。
4. 删除 WorkspaceExpert 只清理该实例在 Workspace 内的状态，不影响 Expert 或其他实例。
5. Workspace 的文件、网络和环境策略是参与者权限上限；Expert 和 WorkspaceExpert 只能收紧，不能通过人格或配置覆盖提升。

## 备选方案

- 保留 Workspace → AgentProfile → Conversation 并允许多个 Profile：实现较小，但专家仍依附 Workspace，无法满足独立生命周期、直属对话和跨 Workspace 实例化。
- Workspace Conversation 仅增加可选 expert_id：可表达单专家标签，不能表达专家直属 Conversation、多专家参与、实例记忆和专家互调。
- Expert 作为所有资源的根：会把文件权限和身份耦合，难以保留普通 Harness 对话，并造成 Workspace 与 Expert 双向级联删除。
- 每个专家一套 Conversation DB：物理隔离看似直接，但会破坏统一搜索、审批、备份、迁移和事务一致性。
- WorkspaceExpert 自动跟随 Expert 最新版本：配置简单，但会悄悄改变既有项目行为并破坏历史可复现性。

## 后果

- 需要按 Expand/Contract 回填 Conversation.workspace_id，引入 expert_owner_id、WorkspaceExpert 和参与关系，并保留旧 runtime_id 映射。
- 当前 kind=default 的 AgentProfile 仍是 Workspace 内部 runtime 配置，不能自动转成用户可见 Expert。
- Runtime 必须按执行作用域解析工作根、私有目录和 memory namespace；文件工具根与私有 runtime 状态仍不得混用。
- Workspace 删除、Expert 删除、Provider 解绑、Artifact 归属、备份和恢复都必须按新所有权重新验证。
- HTTP/OpenAPI、SSE、TypeScript 生成物和前端查询投影需要同步，但侧栏只是按所有者与参与者过滤，不形成第二套事实源。
- 本决策接受的是目标模型，不表示数据库迁移、专家 CRUD、多专家运行或新目录已经完成。

## 当前架构落点

- 目标模块与执行作用域见[本地 Harness 架构](../architecture/local-harness.md)。
- 当前代码仍以 [AgentProfileRecord](../../app/backend/src/db_models.py) 为 Workspace 与 Conversation 的中间层，尚未开始本决策的迁移。
- 实施顺序见[项目路线图](../roadmap.md)；详细个人实施 spec 不进入共享事实源。

## 验证与复审

1. 旧数据回填后，每个 Conversation 恰好一个所有者，历史 Run 的 runtime_id 与配置快照可解析。
2. 普通对话、专家直属对话、Workspace 单专家与多专家参与不会串消息、checkpoint、memory 或 Artifact。
3. Expert 更新、显式同步、归档和删除不改变历史 Run，不级联删除其他所有者的数据。
4. Workspace 权限上限不可被 Expert 或 WorkspaceExpert 提升。
5. 全量迁移、备份恢复、并发删除、重启恢复和契约生成一致性通过后，才能登记实现状态。
6. 出现跨 Workspace 共享记忆、专家团独立长期任务或市场共享需求时新增 ADR，不直接扩张本决策。
