# ADR-0013：以 Workspace 分隔本地目录，以专家定义 AgentProfile

> ID：ADR-0013  
> 状态：superseded
> 范围：agent-workbench  
> 日期：2026-12-04  
> Supersedes：无  
> Superseded by：[ADR-0017](0017-workspace-conversation-run.md)

## 背景与问题

当前实现把 `workspace` 作为 `AgentProfile` 的一个绝对路径属性，默认 Profile 在启动时创建，Conversation 只关联 Profile。这个模型能支撑单个默认 Agent，但无法清楚表达以下产品关系：

- 主界面按 Workspace 分组展示对话；
- 每个 Workspace 有自己独立的默认专家、记忆和会话；
- 专家可以有独立的受管目录和沙箱边界；
- 对话不是 Profile，一个专家可以拥有多条对话。

同时，产品中的“专家”与未来“专家市场资源”容易混淆，必须在术语和领域模型上分开。

## 决策

### 1. 三个对象

本 ADR 把“专家”定义为本地工作台中的 `AgentProfile` 展示身份。市场中的资源统一称“市场专家”，不再用同一个词表示两者。

```text
Workspace
  └── 默认专家 AgentProfile
        └── Conversation × N

专家 AgentProfile（后续）
  └── 自己的 Agent Home / 受管目录
        └── Conversation × N
```

- **Workspace**：用户选择的本地目录及其对话作用域；是持久化对象，不是 Profile 的字符串属性。
- **专家 AgentProfile**：人格、模型、工具、Workspace、Agent Home 和沙箱策略的配置单元。它不是用户、租户、运行形态或一次会话。
- **Conversation**：某个专家下的一段连续对话；一个专家可以有多条 Conversation。
- **Agent Home**：某个专家的 runtime 私有状态目录，与用户 Workspace 分开。
- **SandboxPolicy**：文件工具可访问范围的独立策略，不混入 Workspace 路径。

### 2. Workspace 与 Profile 的关系

1. 每个 Workspace 恰好有一个 `kind=default` 的默认专家。
2. 一个 Workspace 后续可以拥有额外的 `kind=expert` 专家；v1 只创建默认专家，不开放专家 CRUD。
3. Conversation 只关联 `profile_id`。Workspace 通过 Profile 的 `workspace_id` 派生，报告和侧边栏按 Workspace 分组。
4. 同一个 Workspace 下的不同专家共享目录边界，但各自有独立 Agent Home、记忆和会话。
5. 不允许在同一 Conversation 中途切换专家；切换专家意味着新建 Conversation。

### 3. 目录归属

- 默认专家：
  - `workspace_id` 指向用户的本地 Workspace；
  - `agent_home` 指向 `~/.syncore-ylx/agents/<profile-id>`；
  - 文件工具根是 Workspace，runtime 状态在 Agent Home。
- 受管专家：
  - `workspace_id` 可以指向 `kind=managed` 的 Workspace；
  - `agent_home` 指向自己的受管目录；
  - 默认 `SandboxPolicy=workspace_only`，只能访问自己的目录；
  - 追加目录或 host 级权限属于后续能力，不能靠修改 Workspace 字符串绕过。

### 4. 数据模型

```text
Workspace
  id, name, root_path, kind(user|managed), last_opened_at

AgentProfile
  id, workspace_id, kind(default|expert)
  name, system_prompt, model_binding, tool_policy
  agent_home, sandbox_policy

Conversation
  id, profile_id, title, created_at, updated_at
```

约束：

- 同一 Workspace 的 `kind=default` Profile 唯一；
- Conversation 的 Profile 决定其 Workspace；
- 专家删除前必须处理其 Conversation、Artifact 和 Agent Home；
- 运行中的 Conversation 不允许切换 Profile 或修改 Workspace 归属。

## 备选方案

- **保留 Profile.workspace 字符串**：改动最小，但无法稳定支持多 Workspace、重命名和迁移，侧边栏只能靠路径字符串分组，否决。
- **一个全局默认 Profile 跨所有 Workspace**：身份简单，但不同项目的记忆和文件上下文会混在一起，否决。
- **把 Profile 当用户或租户**：会让认证、配额和密钥隔离混入 Agent 配置，超出本地工作台边界，否决。
- **把 Profile 当运行形态（Web/无头/SDK）**：运行形态属于交付入口，不是 Agent 身份，否决。
- **Conversation 同时保存 workspace_id 和 profile_id**：v1 会产生两套可冲突的事实源；先由 Profile 派生，等允许会话切换 Workspace 时再增加。

## 后果

- 侧边栏可以稳定按 Workspace 分组，默认专家和后续专家有明确的归属。
- 每个 Workspace 的默认专家拥有独立记忆，避免跨项目污染。
- 需要新增 Workspace 表、Profile workspace_id 和迁移，现有 Profile.workspace 绝对路径需要转换。
- 默认专家与专家共用同一套 AgentProfile 模型，但 v1 不开放专家创建/切换 UI。
- 旧 Conversation 需要回填到默认 Workspace；不能靠路径猜测多条历史。
- 专家目录、SandboxPolicy 和权限提升需要单独的安全验证，不能只靠 UI 开关。

## 当前架构落点

- [store.py](../../app/backend/src/store.py) 已使用 Workspace 记录、每 Workspace 默认专家和 Conversation 派生归属。
- [workspaces.py](../../app/backend/src/workspaces.py) 提供 Workspace 创建、切换、重命名、删除，并在删除时拒绝当前工作区和活动 Run。
- [conversations.py](../../app/backend/src/conversations.py) 提供 Conversation 重命名、标题来源和级联删除。
- [Conversation 路由](../../app/backend/src/api/routes/conversations.py) 创建 Conversation 时显式接受 `workspace_id`，缺省使用当前 Workspace；管理操作成功后前端重拉 bootstrap。
- 数据根和 Agent Home 的目录规则见 [ADR-0012](0012-local-data-root.md)。
- 术语定义见[术语表](../glossary.md)，模块目标见[Agent 工作台总览](../modules/agent-workbench/overview.md)。

## 验证与复审

实施后至少验证：

- 一个 Workspace 只创建一个默认专家；
- 同一 Workspace 下多条 Conversation 归属稳定；
- 不同 Workspace 的默认专家记忆和文件根互不串用；
- 删除专家不会遗留可访问的 Conversation 或 Artifact；
- 运行中的会话不能切换专家；
- 旧数据迁移后每个 Conversation 仍有确定的 Workspace。

当产品需要真正的多用户、租户或共享专家时，新建 ADR 定义 User/Tenant/市场边界，不直接扩展本决策。
