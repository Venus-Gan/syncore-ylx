# ADR-0017：采用 Workspace、Conversation、Run 领域模型

> ID：ADR-0017  
> 状态：accepted  
> 范围：agent-workbench  
> 日期：2026-12-06  
> Supersedes：ADR-0013  
> Superseded by：无

## 背景与问题

ADR-0013 让 AgentProfile 成为 Workspace 与 Conversation 之间的所有权中间层，把 runtime 配置误解为用户必须管理的 Agent 身份。当前产品只需要工作区、会话和运行，不需要 ProjectAgent 或公共 AgentProfile CRUD。

## 决策

1. 持久领域关系为 Workspace → Conversation → Run；Conversation 直接保存 workspace_id。
2. Workspace 拥有默认指令、工具、安全策略和 runtime 配置；模型与 thinking 选择属于 Conversation/Run，而非 Agent 身份。
3. live Agent Runtime 是 Workspace 的运行时实现，不是新的持久所有权对象；octop-harness 是唯一 Agent 内核。
4. 删除 ProjectAgent 概念，不引入当前必需的 AgentProfile。未来出现真实专家需求时另行定义 AgentDefinition 并评审。
5. 现有 profile_id 只可作为过渡 runtime_id；迁移采用 Expand/Contract，先新增并回填 Conversation.workspace_id，再切换消费者，保留兼容窗口后才收缩。
6. 每 Conversation 单活跃 Run；不同 Conversation 可并行。

## 备选方案

- 保留 Profile 中间层：可复用现表，但持续暴露无用户价值的身份概念。
- Workspace 与 Conversation 合并：无法独立管理多段会话及其运行历史。
- 当前引入专家/多 Agent：增加所有权、权限和生命周期复杂度，没有对应当前需求。

## 后果

- 需要迁移 Conversation、Run 配置快照、Artifact 归属及相关 API/前端消费者。
- 旧 profile_id 不能在迁移完成前直接删除；运行中修改 Workspace 归属仍被禁止。
- 删除、恢复、记忆与 checkpoint 测试必须以 Workspace/Conversation 归属验证隔离。

## 当前架构落点

当前 store.py、conversations.py 和 runtime_adapter.py 仍有过渡 Profile 概念；目标只表示迁移方向，不宣称已完成。

## 验证与复审

验证旧数据回填、Workspace 隔离、模型切换、运行互斥、删除与恢复。出现可复用专家定义或真实多用户场景时新增 ADR，不直接扩张本决策。
