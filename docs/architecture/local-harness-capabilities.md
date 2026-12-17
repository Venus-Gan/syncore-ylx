# 本地 Harness 完整能力地图

> 文档性质：本地阶段目标能力边界与现状对照
> 适用范围：本地 Web、FastAPI Host、octop-harness、外部工具与本地数据
> 非目标：云端多用户、平台市场、Kafka/Worker、多实例调度与远程控制面

## 1. 完整本地 Harness 的含义

完整本地 Harness 不是“对话 + Shell”，而是以下能力在同一套 Workspace/Expert/Conversation/Run、权限和存储模型中协作：

```text
模型与对话
  → 专家与多 Agent 调用
  → 文件/Shell/网络/Browser/MCP 工具
  → 附件/文档/知识与长期记忆
  → 后台任务/定时任务/目标驱动
  → Headless CLI/SDK 与本地桌面交付

全程共同受控于：SandboxPolicy、SecretStore、Run 快照、审计、恢复与真实 Eval。
```

能力地图不代表同时开发或全部默认开启。每项必须按阶段完成 Host 配置、权限、生命周期、事件契约和真实副作用验收，不能把上游功能存在等同于本产品能力已落地。

## 2. 状态图例

- **Host 已验证**：当前工作台已经实现并有对应验收。
- **上游有，Host 未接**：Octop 或参考实现存在机制，但当前 runtime_adapter 禁用或没有 Host 契约。
- **需新增模块**：需要本项目新增应用模块或 adapter，不能只改配置。
- **按需扩展**：属于完整本地产品候选能力，但需要真实需求与独立 ADR/安全评审，不承诺默认提供。

## 3. 能力总表

| 能力域 | 当前事实 | 目标模块 | 阶段 |
| --- | --- | --- | --- |
| Provider、Reasoning、Conversation/Run、HITL、SSE、Artifact | Host 已验证 | runtime/application/api | H0 |
| 存量模块治理与公共策略 | 公共值对象、facade 与内部 AST 边界已建立 | 全部 | H1 |
| 普通 Workspace、专家直属、WorkspaceExpert | 三类作用域、请求级 RunComposition、WorkspaceExpert 直接主执行者切换与 ask_expert 已实现；团队编排未实现 | domain/application/runtime/persistence | H2 |
| 文件执行、Shell、沙箱、Diff、测试验证 | Linux bwrap、ToolchainGrant、ChangeSet 与真实编码闭环已验收；生产 Shell 仅对有效冻结 Grant 的 Run 开放 | execution/runtime | H3 |
| 恢复、副作用、Steering、预算、真实 Eval、完整备份 | 当前仅有 interrupted、Retry 与人工结算等基础；H4 目标为门禁式显式恢复、持久控制、诚实预算与离线所有者备份 | application/observability/evaluation | H4 |
| Web Search | Octop 支持多 Provider，当前 web_search_tools=False | integration | H5 |
| Web Fetch | Octop 有 SSRF 检查，当前工具禁用；Host 需补流式上限和事件 | integration | H5 |
| Chrome Browser | Octop 支持 CDP、持久 Profile、DOM/截图/eval_js，当前禁用 | integration/content | H5 |
| 图片/文件附件与多模态输入 | 上游支持 content blocks，当前 RunCreate 只有 message:string | content/api/runtime | H5 |
| Office 文档与本地知识 | 需要授权读取、渲染、解析、索引与引用，不能用长期 memory 冒充 | content/integration | H5 |
| Skills | Octop 有 catalog，当前私有 Skills 不扫描且 skill_scan=block | integration/execution | H6 |
| MCP tools/resources | Octop 支持 stdio/HTTP、工具过滤与持久会话，当前配置为空 | integration/execution | H6 |
| 可信本地插件/自定义工具 | Octop 可执行插件并安装依赖，风险高，默认不开放 | integration/execution | H6 按需 |
| BackgroundJob 与持久 PTY | 当前 Run 是进程内 asyncio.Task，没有独立 Job/Terminal registry | automation/execution | H7 |
| ScheduledTask 与 Goal | 当前没有持久调度或目标续跑；本地实现不等于 Kafka/Worker | automation | H7 |
| LSP 代码导航 | 当前只有 grep/glob/read，未接语言服务器 | integration | H7 按需 |
| Headless CLI 与 SDK | 当前只有 Workbench HTTP，缺少无人值守输入输出和退出契约 | headless/api | H7 |
| 本地专家团与 AgentInvocation 树 | team/subagents 当前禁用，ADR 只保留目标 seam | runtime/application | H7 |
| 媒体生成、Computer Use、IM 通道 | 上游或参考实现存在，当前禁用且非首要主线 | content/integration | H7 按需 |
| Desktop Shell、打包、签名、更新 | Linux X11 开发态 D0 已验证；Windows/macOS、生产打包、签名与更新未验证 | apps/desktop | D0 / H8 |
| 多用户、云同步、市场、Kafka/Worker | 平台能力 | services | 暂停 |

## 4. Web Search、Fetch 与 Browser

### 4.1 Web Search

1. 不使用环境变量 auto 隐式扩展 Provider；由 Host 配置显式 Provider 列表，凭据只保存 secret_ref。
2. 统一 query、Provider、结果标题/URL/摘要、时间、错误和用量事件；回答保留来源链接，不把搜索摘要当已核实事实。
3. Provider 超时、限流、缺失凭据、部分失败和结果为空均进入可见工具语义，单 Provider 失败不伪造成功。
4. 支持显式 fallback，但同一查询的多次外部调用必须计入预算和审计。

### 4.2 Web Fetch

1. 每个重定向跳点都做 scheme、DNS/IP、私网/回环/link-local 检查，限制超时、响应大小和内容类型。
2. 必须流式读取并限制字节，不能只复制“先读完整 response.content 再检查 5 MiB”的实现。
3. HTML 转 Markdown 与原始文本分开，下载文件进入授权 Artifact；不把任意 HTML/JavaScript 注入 A2UI。
4. 与 Shell 网络策略独立，web_fetch 不得成为绕过域名校验和私网限制的通道。

### 4.3 Browser

1. BrowserProfile 按 Workspace/WorkspaceExpert/Expert 隔离，禁止所有实例共享 default 登录目录。
2. Profile 保存登录态属于敏感数据；清理 Workspace/Expert 时按所有权处理，不能互相删除。
3. navigate/dom_tree/list_tabs/screenshot 与 click/type/submit/download/eval_js 分级授权；首版默认关闭 eval_js 和高风险下载。
4. 新页面和重定向都执行 URL 检查，页面内容、脚本和下载均视为不可信输入。
5. 截图按模型能力选择 inline 或 Artifact，不能因工具返回 image block 就假定所有模型支持。
6. 浏览器进程、标签页、Profile、取消和 Host close 纳入同一资源生命周期；动作历史可诊断但不无界持久化。

## 5. 附件、Office 与本地知识

### 5.1 附件与多模态

- RunCreate 从单一字符串扩展为受控 content parts；附件记录 mime、大小、hash、所有权和存储路径。
- 图片/文件在后续轮次可恢复，原始 base64 不进入 Host 消息、SSE 或普通日志；大媒体使用 offload。
- 模型 input_modalities 决定实际投影，不支持时给出明确错误，不能静默把图片丢弃。
- 附件删除、归档、备份和下载遵循 Conversation/Expert/Workspace 所有权。

### 5.2 Office 与文档

- 通过 content adapter 提供授权读取、render/convert/recalculate，队列、输出和临时目录有界。
- PDF、图片、表格等内容保留页码/工作表/单元格等引用，转换失败不伪造解析结果。
- LibreOffice、WASM 或其他引擎都是可替换 adapter，不进入 domain，不全局安装项目工具。

### 5.3 本地知识

- 本地 KnowledgeBase 与长期 memory 分离：文档是授权内容，memory 是经验归纳。
- 文档解析、chunk、索引、embedding、检索、重排和引用各自有状态与错误语义；首版可先完成附件检索，再评是否需要向量索引。
- 知识库按 Workspace 或 Expert 隔离，删除文档同步删除索引与派生数据，不自动跨作用域共享。
- 检索结果必须带文档和位置引用，模型回答区分原文、检索摘要和推测。

## 6. Skills、MCP 与可信扩展

Expert、Team、Skill 和 MCP 共用 CapabilityRequirement、DependencyBinding、DependencyResolver 与 ReadinessReport。必需依赖在 Run 前预检，可选依赖可延迟设置；降级必须显式确认并进入 RunComposition。安装、作用域授权、secret 授权与 Run 执行授权分别处理，设置完成后创建新 RunAttempt。市场分发属于暂停实施的平台扩展，本地依赖完整时不得强制联网，详见[ADR-0029](../adr/0029-local-capability-dependency-resolution.md)。

### 6.1 Skills

- 支持 builtin/user/workspace/expert 来源、优先级、不可变 SkillVersion、摘要、启停和按需加载，避免全量说明进入上下文；Expert 持有版本化引用，不复制可变目录。
- 工作区声明需要 declaration_digest 信任；脚本和依赖不是“纯提示词”，必须经过与 Shell 相同的执行策略。
- 不允许扫描目录时自动 pip install 或执行未知脚本；锁定依赖、校验 hash 后再进入受控执行。
- 兼容 skill tool、目录投影、压缩恢复与工具搜索，避免 catalog 在压缩后失真。

### 6.2 MCP

- 配置支持 stdio 与 Streamable HTTP，按 Host/Workspace/Expert 明确所有权；WorkspaceExpert 只能使用 Workspace 授权子集。
- stdio 子进程使用最小环境、受控 cwd 与执行策略；HTTP 做 SSRF、header secret_ref、超时和重定向限制。
- 模型名采用稳定的 server/tool 命名，server 级 allowlist 与每次请求 opt-in，工具代次原子替换，失败保留或明确移除。
- tools、resources、instructions 分开处理；资源按需读取，instructions 标为不可信文本，不变成 Host 权限指令。
- 连接、重连、调用、取消和关闭都有预算；替换前确认旧连接清理，写操作不因重连自动重放。
- OAuth 是独立本地授权流程，不能将 401 当作普通重连；需要 needs-auth、state/PKCE、回环回调与凭据轮换。
- 输出有大小限制，图片/资源按能力投影；工具搜索只用于减少 schema 上下文，不能放宽执行准入。

### 6.3 本地插件与自定义工具

- 插件可以执行任意 Host 代码，与 MCP 不是同一信任级别；默认不启用 Octop 的目录扫描和自动依赖安装。
- 只有明确的本地可信来源、代码审查、依赖锁与权限声明后才评估开放；不允许模型自行安装插件扩大权限。

## 7. 自动化与开发者入口

### 7.1 BackgroundJob 与 PTY

- BackgroundJob 按 owner/session 隔离，提供 list/output/wait/cancel 和完成通知，长任务不阻塞主 Run。
- 进程内 Job 与持久 Run 分开；进程重启后的未完成 Job 必须明确 interrupted，不假装仍在运行。
- PTY 保留交互 shell 的 cwd/env/子进程，owner 精确隔离、输出有界、关闭等待资源清理；首版不承诺进程重启后 PTY 恢复。
- 后台任务仍受 SandboxPolicy、预算和删除语义约束，不因“后台”绕过审批。

### 7.2 ScheduledTask 与 Goal

- ScheduledTask 由 Host 持久化，支持 RRULE、暂停、恢复、删除、立即执行和最近投递记录，不依赖 Kafka。
- 崩溃后的补发策略、单会话活动 Run、时区/DST、重复投递与幂等必须明确；默认只补最新错过 occurrence。
- 无人值守执行使用独立 approval policy，ask_user 关闭，任何需要审批的动作拒绝或转待处理，不能假装用户已批准。
- Goal 是 Conversation 的可持久完成目标，可按预算续跑；它与 ScheduledTask 不同，不表示定时触发。
- Goal 的自动恢复只能复用执行模型的 `policy_gated_automatic_resume` 门禁；BackgroundJob、PTY 和 ScheduledTask 不因此统一获得自动恢复能力。

### 7.3 LSP

- 作为只读代码导航 adapter，提供 definition/references/implementation/hover 的统一结果。
- 语言服务器命令、扩展映射、工作目录、超时和环境必须受控；未配置时保持 grep/glob/read 可用，不伪造 LSP 结果。

### 7.4 Headless CLI 与 SDK

- Headless 一次性任务复用同一 application 与工具，不建立第二套业务模型。
- 默认最终文本 stdout、诊断 stderr；--json 输出 NDJSON 事件，并明确 Run 终态与进程退出码不是同一事实。
- --session-id 恢复时校验 cwd、Conversation 所有权、Agent/Expert composition 和活动 Run，禁止跨作用域接管。
- 无人值守没有实时审批通道，approval_policy=never 时凡需审批均失败或转待处理。
- SDK 在 Headless 契约稳定后提供 JSON-RPC/client，保持事件、错误、取消和关闭语义一致。

### 7.5 本地专家团

- 采用 TeamDefinition → WorkspaceTeam 固定团队版本、成员 WorkspaceExpert、预算与授权，复用 Host AgentInvocation，逐步允许多专家、父子调用和消息路由，不复制 Conversation。
- 递归深度、参与者名单、共享上下文、取消与失败隔离都纳入 RunComposition；团队与成员均无额外私有长期记忆。
- 不默认打开 Octop team_enabled；只有 Host 所有权与权限矩阵验证通过才映射上游能力。

### 7.6 媒体、Computer Use 与通道

- 图像/视频/3D、桌面截图/控制、IM/Webhook 属于独立高权限 adapter，按真实需求逐个评审，不纳入基础能力默认包。
- 任何外部动作都需要资源所有权、审批、预算、审计和故障隔离，不以“本地运行”豁免风险。

## 8. 贯穿性要求

- Provider 多模态、fallback、成本与结构化输出必须服从模型能力和 Run 快照。
- 所有新工具都复用 operation_id/request_id/trace_id/run_id/invocation_id 与脱敏契约。
- 所有外部结果均视为不可信输入，工具搜索、Skills、MCP instructions 和网页内容不能提升权限。
- 所有新能力都需要真实成功、失败、取消、超时、重启、删除和敏感数据测试。
- 完整能力以模块齐备和验收为判断，不以目录、按钮、配置字段或上游 README 为判断。
