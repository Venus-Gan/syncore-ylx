# ADR-0028：按 RunComposition 切换执行者并彻底隔离长期记忆

> ID：ADR-0028  
> 状态：accepted  
> 范围：agent-workbench、runtime、本地数据与契约  
> 日期：2026-12-09  
> Supersedes：ADR-0027  
> Superseded by：无

## 背景与问题

ADR-0027 建立了 Expert、WorkspaceExpert 与两类 Conversation 所有权，但仍允许 WorkspaceExpert 拥有私有长期记忆，并规定首轮 Run 后参与配置固定。实际产品需要支持普通主 Agent、单专家和专家团在同一 Workspace Conversation 中随轮次切换，同时又不希望不同专家的记忆、凭据和私有运行状态发生隐式混合。

因此需要重新明确：切换究竟修改 Conversation 还是只修改下一次执行；Workspace 内是否确实需要每专家长期记忆；命名专家团如何实例化；依赖设置或失败恢复如何保持历史执行快照不变。

## 决策

### 1. 长期记忆只有 Expert 与 Workspace 两种所有权

1. Expert 直属 Conversation 使用 Expert 私有长期记忆。同一 Expert 的多个直属 Conversation 可以共享该记忆，checkpoint 仍按 Conversation 隔离。
2. Workspace 内只有 Workspace 共享长期记忆。普通主 Agent、WorkspaceExpert 和 WorkspaceTeam 均不拥有额外长期 memory namespace。
3. WorkspaceExpert 仍拥有独立 runtime_home、checkpoint、session 和临时执行状态，但这些内容不是长期记忆，不得仅因存在就自动注入后续 Run。
4. Expert 与 Workspace 的长期记忆不自动同步。确需迁移时，由用户显式复制经过审查的摘要。
5. Workspace 记忆按授权共享读取；长期写入必须显式提交，并记录来源 Expert、Conversation、Run 和时间。普通 checkpoint 不自动转化为 Workspace 记忆。

### 2. 切换是下一 Run 的 composition 变化

1. RunComposition 描述下一次执行的主执行者、参与者或团队 roster、各实例 revision、能力解析结果、预算和策略。
2. 普通主 Agent、单专家和专家团可以在同一 Workspace Conversation 中随轮次切换，用户可见历史保留。
3. 单专家切换后，对应 WorkspaceExpert 真正成为下一 RunAttempt 的主执行者，不由 Workspace 主 Agent 调用后冒充直接对话。
4. 只有没有活动 Run 时才能改变下一 Run 的 composition。活动 Run 中的切换请求只能排队，或由用户先取消并完成未知副作用结算。
5. 每次切换记录显式事件；历史 RunComposition 与执行快照不变。
6. Conversation 所有权不因切换改变。Workspace Conversation 与 Expert 直属 Conversation 之间仍不能移动，跨所有权使用新 Conversation。

### 3. Run 与 RunAttempt 分离

1. Run 表示一次用户意图及其整体预算、设置过程和最终状态。
2. RunAttempt 表示一次不可变执行，固化 RunComposition、模型、能力、权限和 runtime 配置。
3. 普通 HITL 问答或审批在同一 Attempt 内继续；从终态重试、需要替换执行配置的恢复以及依赖设置完成后的继续创建新 Attempt，不改写已有 Attempt。
4. needs_setup 是 Run 等待用户处理依赖的状态，不是把新工具静默插入正在执行的 Attempt。
5. Web、Headless 和事件契约必须区分用户意图的关联 ID 与具体 Attempt 的关联 ID。

### 4. 命名专家团采用定义与 Workspace 实例分离

1. TeamDefinition 是独立、可版本化的本地团队定义，包含团长、成员需求、SOP、预算和团队级能力需求。
2. WorkspaceTeam 属于 Workspace，固定 team_revision、成员 WorkspaceExpert、预算和授权；更新团队定义不自动改变既有实例。
3. 团队首版只在 Workspace 内运行，不建立团队直属 Conversation、Team Home 或独立长期记忆。
4. 团队执行复用同一 Run 的 AgentInvocation 树，不为成员互调创建侧栏 Conversation。
5. 取消父 Run 必须结算整棵调用树；成员失败、未执行和可选降级分别记录，不伪装为完整团队成功。

### 5. 存储与删除按新边界实施

1. Host SQLite 继续统一保存 Conversation、Message、Run、RunAttempt、RunComposition、事件、审批和 Artifact 元数据。
2. Expert Home 只服务 Expert 直属上下文；Workspace runtime 保存共享状态以及各参与者的执行状态，不派生参与者私有长期记忆。
3. 删除 WorkspaceExpert 或 WorkspaceTeam 只清理其配置、参与关系和执行状态，不删除 Workspace 共享记忆或 Expert 定义。
4. 删除 Expert 不删除 Workspace 记忆；删除 Workspace 不删除 Expert Home。活动执行仍需先停止并完成副作用结算。

## 备选方案

- **保留 WorkspaceExpert 私有记忆**：会增加切换交接、团队协作和跨 Conversation 污染的复杂度，用户也难以判断事实保存在哪里，因此放弃。
- **切换即修改 Conversation 唯一 expert_id**：无法表达普通对话、多专家和历史执行者，因此放弃。
- **活动 Run 内直接替换执行者**：会破坏模型、能力和权限快照，并可能造成未结算副作用，因此放弃。
- **团队作为第三种 Conversation 所有权**：会引入额外 Home、记忆和删除级联，因此首版放弃。
- **通过改写原 Run 实现设置后续跑**：会破坏审计和重放，因此采用新 Attempt。

## 后果

- ADR-0027 被本决策替代；Expert 独立定义、两类 Conversation 所有权、Host SQLite 统一读模型和权限不可提升等原则保留。
- H2 不再实现 WorkspaceExpert 私有长期记忆，但需要实现 RunComposition、切换事件和参与者独立执行状态。
- H4 的恢复、重试和预算需要按 Run/RunAttempt 对齐；H6 的依赖设置复用 Attempt；H7 需要 TeamDefinition 与 WorkspaceTeam。
- HTTP/OpenAPI、SSE、TypeScript、Headless、备份和前端读模型需要同步，不能只增加 UI 切换器。
- 当前代码尚未迁移。本决策不表示专家、团队、切换或 Attempt 已实现。

## 当前架构落点

- 目标模块与执行作用域见[本地 Harness 架构](../architecture/local-harness.md)。
- 能力依赖与设置流程见[ADR-0029](0029-local-capability-dependency-resolution.md)。
- 当前代码仍以 [AgentProfileRecord](../../app/backend/src/db_models.py) 为 Workspace 与 Conversation 的中间层，尚未开始迁移。
- 实施顺序见[项目路线图](../roadmap.md)。

## 验证与复审

1. 普通主 Agent、单专家和团队在同一 Conversation 轮次间切换时，历史 RunComposition 与 Attempt 不变。
2. Workspace 内任何执行者都不能读取 Expert 直属记忆；WorkspaceExpert 不存在私有长期 memory namespace。
3. 参与者 checkpoint、取消和恢复互不影响，且不会自动成为长期记忆。
4. 团队同步、成员失败、取消和删除不破坏 Workspace 共享记忆或其他所有者数据。
5. 依赖设置、终态重试和需要替换执行配置的恢复创建新 Attempt，普通 HITL 仍在原 Attempt 内继续，预算、审计与事件关联保持一致。
6. 出现团队直属长期记忆、跨 Workspace 共享记忆或活动 Run 热切换需求时，新增 ADR，不直接扩张本决策。
