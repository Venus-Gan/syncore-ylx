# Agent 工作台实现审视（2026-12-04）

> 文档类型：指定时间点的代码审视快照，不替代模块总览和模块索引。
> 审视基线：`70ec43f`，当时工作区无未提交修改。
> 审视范围：`apps/web/src`、`apps/web/backend`、相关契约、迁移和测试。
> 结论口径：区分代码已实现、仅 fake runtime 验收、真实链路缺口和当前明确排除的范围。

## 1. 总结

当前项目是一个可运行的 M1 本地 Agent 工作台垂直切片：React UI、Workspace/Conversation 管理、Provider 配置、SQLite 读模型、Run 状态机、SSE、A2UI 和 fake runtime 主链路已经落地。

它还不能被视为可靠的生产级 Harness。真实 octop-harness 链路中，全局单 Agent 缓存、工具审批、Artifact 投影和权限边界仍有直接影响正确性与安全性的缺口。尤其是“会话级模型切换已保存”不等于“后续真实执行已使用新模型”。

```mermaid
flowchart LR
    UI["React 三栏工作台"] -->|"HTTP / SSE"| API["FastAPI"]
    API --> Store["SQLite 应用读模型"]
    API --> Coordinator["RunCoordinator"]
    Coordinator --> Adapter["OctopRuntimeAdapter"]
    Adapter --> Harness["octop-harness<br/>当前全局单 Agent 实例"]
    Harness --> Workspace["用户 Workspace<br/>文件工具根目录"]
    Harness --> Home["Agent Home<br/>checkpoint / memory / session"]
    UI --> A2UI["受信 A2UI renderer"]
```

当前交付形态是本地 Web + FastAPI，不是 Tauri 桌面客户端，也不是多用户 Agent 平台。

## 2. 已落地能力

| 领域 | 代码实现 | 审视结论 |
| --- | --- | --- |
| 应用装配 | React 19、TypeScript、Vite、FastAPI、SQLite、进程内 octop-harness | 真实应用主链路，不是静态 UI；见 [main.py](../../../apps/web/backend/src/main.py) |
| Workspace | 创建、切换、重命名、删除、系统目录打开；自动播种默认专家 | 前后端均已接通；见 [workspaces.py](../../../apps/web/backend/src/workspaces.py) |
| Conversation | 新建、列表、重命名、删除、自动标题、手动标题保护、快照 | 已实现；见 [conversations.py](../../../apps/web/backend/src/conversations.py) 和 [store.py](../../../apps/web/backend/src/store.py) |
| Provider | 三种协议、预设、自定义服务、模型发现、手工模型元数据、密钥只写 | 已实现；凭据是权限 `0600` 的本机明文 JSON，不是系统凭据库；见 [providers.py](../../../apps/web/backend/src/providers.py) |
| 会话模型配置 | Provider/model/thinking 按 Conversation 持久化，输入区搜索选择 | 数据链路已实现，真实执行受 P0-1 阻塞 |
| Run 协调 | `operation_id` 幂等、每会话串行、跨会话并行、取消、状态机 | 应用层实现较完整；见 [coordinator.py](../../../apps/web/backend/src/coordinator.py) |
| SSE | 有序事件、内存缓冲、非 delta 事件持久化、`after=seq` 续订、快照兜底 | 已实现，并有断线浏览器回归 |
| 对话阅读 | 流式正文、reasoning 面板、Markdown、代码块复制、消息复制、首 token 等待态 | 已实现；reasoning 不持久化 |
| 三栏与主题 | 拖拽、键盘调整、收起、复位、localStorage、深浅主题 | 已完成桌面三栏体验，不覆盖移动端 |
| A2UI | 流式分离、严格 Catalog、基础组件和自定义表格、Surface 持久化 | 表格链路已实现；action 序列化为文本后启动新 Run |
| 上下文用量 | used/max、输入/输出/推理 token、来源和 unknown 状态 | 来自 runtime，不做本地 token 估算 |
| HITL | approve/reject 后延续同一个 Run | fake runtime 已验收；真实工具审批未完成产品化 |
| Artifact | 元数据、路径越界检查、下载接口、前端列表 | 存储与下载已实现；真实 runtime 缺少产物事件投影 |
| 本地恢复 | 刷新恢复读模型；重启后将非终态 Run 标为 `interrupted` | 是历史恢复，不是断点续跑 |
| 日志 | JSONL、轮转、request/trace/operation/run/conversation ID | 后端已落地；无日志 UI、指标和 tracing 产品界面 |

数据库已有 5 个 Alembic 迁移版本。Run 的 `operation_id` 唯一约束和每 Conversation 单个活动 Run 的部分唯一索引真实存在于 [db_models.py](../../../apps/web/backend/src/db_models.py)，不是仅靠 Python 判断。

## 3. P0：继续日常使用前必须解决

### P0-1 全局单 Agent 缓存破坏模型切换和 Workspace 隔离

证据：

- [runtime_adapter.py](../../../apps/web/backend/src/runtime_adapter.py) 只保存一个 `manager` 和一个 `agent_id`。
- `_ensure_agent()` 在 `agent_id` 已存在时直接返回，不比较 Profile、Provider、model、thinking、Workspace 或 Agent Home。
- Workspace、Agent Home 和 Provider 只在首次 `HarnessAgentConfig` 中装配。
- [conversations.py](../../../apps/web/backend/src/conversations.py) 的 `update_model()` 只更新 SQLite，不触发 runtime 重建。
- [profile_view.py](../../../apps/web/backend/src/profile_view.py) 虽生成会话级 effective profile，但无法绕过上述缓存。

实际影响：

1. 会话切换模型后，后续真实 Run 仍可能使用首次创建的模型。
2. 切换 Workspace 后，文件工具根和 Agent Home 仍可能属于首次创建的 Agent。
3. 不同 Workspace 可能共享第一个 Agent 的 memory 和工具环境。

现有 [test_runtime_adapter.py](../../../apps/web/backend/tests/test_runtime_adapter.py) 只覆盖 Provider 字段映射，没有覆盖多 Profile、多 Workspace 和模型变更后的真实配置。

验收要求：使用两个 Workspace、两个 Provider/模型和并行 Conversation，断言每次执行使用正确的 Workspace、Agent Home、Provider、model 和 thinking，并验证 memory/checkpoint 不串用。

### P0-2 真实 HITL 尚不是完整、可信的工具审批

证据：

1. 当前 `HarnessAgentConfig` 没有显式配置写工具的 `interrupt_on`；“写入前必须审批”主要存在于默认 Prompt，而不是明确的应用层强制策略。
2. [runtime_adapter.py](../../../apps/web/backend/src/runtime_adapter.py) 从真实中断取出 `raw`，但 [coordinator.py](../../../apps/web/backend/src/coordinator.py) 只保留标题、描述和 action，具体工具名称、参数、路径和内容没有进入审批 DTO。
3. 当前 `ApprovalRequest` 只支持 `approve/reject`。锁定的 octop-harness 1.0.14 默认 `ask_user_question` 使用 `respond` 决策，二者没有适配。
4. fake runtime 的审批演示通过，不代表真实工具中断和恢复已验收。

实际影响：写操作审批可能没有系统级强制；用户即使看到审批卡片，也无法审查关键参数；人工问答型中断可能无法正确恢复。

验收要求：明确工具审批策略，传递经过脱敏的完整审批详情，支持 `approve/reject/respond` 及对应 payload，并用真实 runtime 覆盖写文件批准、拒绝和 ask-user 三条链路。

### P0-3 Artifact 仅 fake runtime 完整可用

证据：

- `FakeRuntime` 会在审批后写文件并发出 `artifact` 事件。
- 真实 `OctopRuntime.stream()` 只投影文本、reasoning、A2UI、HITL 和工具状态，没有 Artifact 投影。
- 前端产物面板、SQLite 和下载接口已经存在，但真实 Agent 文件不会经当前适配层自动进入读模型。

验收要求：明确真实文件产物的权威来源和路径归属，投影 `artifact.available`，覆盖刷新、下载、删除 Conversation/Workspace 和路径越界测试。

### P0-4 “隔离 Workspace”不是完整权限沙箱

文件 backend 的 `root_dir` 已指向用户 Workspace，但当前配置没有产品级工具白名单和独立 `SandboxPolicy`。锁定的 octop-harness 默认工具面还包括 web fetch、browser、截图、发送文件、环境文件、可选 Web Search、memory 和 ask-user 等能力。

因此输入区“隔离 workspace · 本地执行”只能说明文件根目录隔离，不能说明网络、浏览器、环境信息和其他工具均被沙箱限制。

验收要求：明确默认允许的工具集合、网络与文件权限、敏感路径规则和审批边界；界面文案与实际策略一致。

## 4. P1：主链路正确后需要补齐

### Provider 与配置一致性

- 后端支持 `OPENAI_API_KEY` 环境变量回退，前端真实模式却要求存在带已保存凭据的 Provider 才允许发送，导致仅使用环境变量时无法发送。
- 删除 Provider 只检查 Profile 引用，没有检查 Conversation 的 Provider/model 覆盖引用，可能破坏现有会话。
- Provider 创建、更新和凭据变化会直接 reset 全局 runtime，缺少活动 Run 的并发保护。

### Run Inspector 与恢复

- 工具事件只保留 name/status，没有参数、结果、diff、终端输出和结构化失败详情。
- 页面刷新后事件时间线不会从持久化事件完整重建。
- 重启只标记 `interrupted`，没有从 checkpoint 恢复或显式重试；delta 和 reasoning 不入库，中断时的部分内容可能丢失。
- `events()` 对已结束 Run 的缓冲重放没有统一的终态退出路径，存在连接等待和资源清理风险，需要补充回归。

### A2UI

[A2uiMessages.tsx](../../../apps/web/src/features/a2ui/A2uiMessages.tsx) 的 processor 只按 `conversationId` 缓存，却捕获首次 `onAction`。该回调在 App 中闭包引用 `busy/snapshot`，存在使用过期状态的风险。需要真实可交互组件的 action 回归，而不只测试静态表格。

### 产品能力

- 专家创建、切换、Prompt 编辑 UI、独立 Agent Home 和 SandboxPolicy。
- Skills、MCP、memory 查看/编辑、subagent 和工具配置。
- 附件与多模态输入；当前 Run 输入只有字符串，模型元数据中的 image/audio/video 不代表已支持上传。
- Artifact 预览、Run 历史详情、工具结果和变更 diff。
- 系统凭据库或等价安全存储。
- 三种 Provider 协议、HITL、Artifact 的真实模型组合验收，以及 Linux CI 和其他操作系统验证。

Tauri、移动端、多用户、云同步、ACP、AG-UI 和 A2A 是当前明确排除的范围，不作为 M1 缺陷计算。

## 5. 本次验证证据

在审视基线上实际执行：

| 检查 | 结果 |
| --- | --- |
| 后端 pytest | 41 passed |
| 前端 Vitest | 42 passed |
| Playwright E2E（隔离端口、fake runtime） | 16 passed |
| 后端 Ruff | 通过 |
| TypeScript + Vite 生产构建 | 通过；存在大于 500 kB 的 chunk 警告 |
| Git 工作区 | 审视后无源码修改 |

这些结果证明 fake runtime、UI 和应用层主链路可用，不覆盖 P0 中的真实 Agent 隔离、真实工具审批、真实 Artifact 和三种 Provider 协议。

本次没有使用本机真实凭据执行模型 Smoke，也没有把历史文档中的单轮真实 Smoke 当作本轮验证结果。

## 6. 建议接续顺序

1. 修复 runtime 身份和生命周期：按有效 Profile 配置创建/重建 Agent，补齐多 Workspace、多模型和并行会话测试。
2. 明确工具权限与真实 HITL：工具白名单、审批详情、`respond` 决策和活动 Run 下的 runtime reset 保护。
3. 接通真实 Artifact 投影，修正 Provider 环境变量回退与删除引用检查。
4. 执行三种 Provider 协议的真实模型 Smoke，覆盖文本、reasoning、取消、HITL 和 Artifact。
5. 上述链路稳定后，再开放专家管理、Skills/MCP/memory 和更完整的 Run Inspector。

建议把 P0 每项修复都配套一个能稳定复现当前问题的回归测试，不通过删除测试、放宽断言或仅增加文档来标记完成。
