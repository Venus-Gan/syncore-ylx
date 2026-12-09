# H7 Spec：本地专家团定义、实例与调用树

> 阶段：H7  
> 状态：accepted；未实施  
> 共同规范：[模块设计](../../architecture/module-design.md)、[执行模型](execution-model.md)  
> 上级决策：[ADR-0028](../../adr/0028-workspace-run-composition-and-memory.md)  
> 前置：H2 的 WorkspaceExpert 与 H6 的依赖解析已稳定

## 1. 对象与所有权

```text
TeamDefinition
  id / name / description / team_revision / status
  leader_role / roles / sop / budget_defaults / team_requirements

TeamRoleRequirement
  role / expert_requirement / required / invocation_policy

WorkspaceTeam
  id / workspace_id / team_definition_id / team_revision
  member_bindings / budget / policy_overrides / archived_at
  created_at / updated_at

TeamMemberBinding
  workspace_team_id / role / workspace_expert_id / required
```

- TeamDefinition 是可移植定义，只引用 ExpertRequirement，不引用某台机器上的 WorkspaceExpert。
- WorkspaceTeam 属于 Workspace，固定 team_revision、成员 WorkspaceExpert、预算与授权；不拥有团队直属 Conversation、Team Home 或长期记忆。
- 团长也是受 Workspace 权限上限约束的执行者，不获得额外 secret 或 Expert 直属记忆。
- 团队与成员只使用 Workspace 共享长期记忆，MemoryCommit 记录实际提交者与来源 Attempt。

## 2. 添加与同步

### 2.1 创建 WorkspaceTeam

1. 固定 TeamDefinition.team_revision。
2. 按角色解析 ExpertRequirement，显式复用或创建 WorkspaceExpert。
3. 固定成员 ExpertRevision 与依赖；每个成员独立求解 ResolvedCapabilities。
4. 校验必需成员、预算、调用深度、Workspace 权限与 secret 授权。
5. 全部必需项 ready 后才允许成为 RunComposition；否则 needs_setup。

### 2.2 显式同步团队 revision

- 新 TeamDefinition revision 不影响既有 WorkspaceTeam 或历史 ExecutionSnapshot。
- 同步生成一份新的候选 member_bindings，明确列出复用、创建、替换、移除和成员 revision 变化。
- 不因为团队同步而隐式升级被复用的 WorkspaceExpert；需要升级时单独确认其影响范围。
- 必需成员或依赖未满足时，候选 composition 为 needs_setup，不改变当前可用 composition。
- 只有完整解析、审查并确认后才用于下一 RunAttempt；同步失败保留旧代。

## 3. 执行与 AgentInvocation

- 默认不打开 Octop team_enabled，由 Host application 使用 WorkspaceTeam 与 AgentInvocation 编排。
- RunComposition 保存 team、team_revision、roster、团长、成员能力代次、预算、depth 和 invocation 上限。
- RunAttempt 引用唯一 ExecutionSnapshot，Invocation 同时携带 run_id、attempt_id、workspace_team_id、workspace_expert_id 与 parent_invocation_id。
- 先支持多专家并列，再开放父子树；子 Agent 默认不能继续派生，递归必须有显式上限。
- 成员可使用不同 SkillVersion 和 MCP tool 子集，连接只在配置、digest、secret、owner 和策略完全一致时复用。
- 不为成员互调创建侧栏 Conversation，不复制 Conversation DB。

## 4. 切换、取消与失败

- 普通主 Agent、单专家与 WorkspaceTeam 只在无活动 Run 时切换；切换写入下一 Conversation.next_composition。
- 活动 Run 中的切换请求排队，或由用户取消并完成副作用结算后再切换。
- 取消父 Run 必须结算整棵 Invocation 树及所有 Attempt/进程。
- 单个成员失败不伪装为团队成功；最终结果分别列出成功、失败、未执行和用户批准的可选降级。
- 成员私有 runtime/checkpoint 按 WorkspaceExpert 隔离，不自动成为长期记忆。

## 5. 生命周期与删除

- 归档 TeamDefinition 阻止新 WorkspaceTeam，既有实例和历史 Run 保持可读。
- 归档 WorkspaceTeam 阻止加入新 composition，不影响 Expert 或其他 WorkspaceTeam。
- 删除 WorkspaceTeam 只清理团队绑定、参与关系和团队级执行状态，不删除成员 WorkspaceExpert、Workspace 记忆或 Expert。
- 删除 WorkspaceExpert 前必须处理其在 WorkspaceTeam 中的活跃绑定；不能留下指向不存在实例的 roster。
- 删除 Workspace 按所有权清理团队实例和 runtime，但不删除 TeamDefinition、Expert 或 Expert Home。
- 活动执行一律先停止并完成未知副作用结算。

## 6. 验收与追踪

- LH-TEAM-001：TeamDefinition 可移植，WorkspaceTeam 固定 revision 与成员绑定，显式同步不影响旧快照。
- LH-TEAM-002：成员复用/创建/替换/移除不会隐式升级其他消费者使用的 WorkspaceExpert。
- LH-TEAM-003：多专家调用树、递归限制、父子取消、部分失败与终态一致。
- LH-TEAM-004：团队只有 Workspace 共享长期记忆，成员 checkpoint、能力、secret 与删除按所有权隔离。
- LH-TEAM-005：普通/单专家/团队轮次切换正确，活动 Attempt 不热切换。
