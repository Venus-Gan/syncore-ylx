# 本地 Harness 架构

> 文档性质：本地阶段目标架构与模块约定
> 当前阶段：本地 Harness；平台能力暂停
> 适用范围：app/backend、进程内 octop-harness、Host SQLite、本地执行与本地契约

## 1. 目标与边界

本地 Harness 是单本地用户、单 FastAPI 进程、单 Host SQLite、进程内 octop-harness 的 Agent 执行产品。当前优先形成“任务 → 规划 → 受控执行 → 测试验证 → 恢复 → 审计”的闭环，不以云服务、Kafka/Worker、多实例调度、多 Agent Teams 或市场为前提。

本文件只划分模块、接口、所有权与依赖方向。模块 interface、目录和 spec 闭环遵循[模块设计规范](module-design.md)，阶段目标见[正式 spec](../specs/local-harness/README.md)，完整本地能力及上游/Host 现状见[能力地图](local-harness-capabilities.md)，具体阶段见[路线图](../roadmap.md)，重大领域取舍见 ADR，个人实施拆解不进入共享事实源。

## 2. 两条产品执行链

### 2.1 Workspace 主链

```text
Workspace → Conversation → Run
                 │
                 ├─ Workspace 默认主 Agent（可独立工作）
                 └─ WorkspaceExpert 0..N（可担任下一 Run 主执行者，也可受控子调用参与）
```

- Workspace 决定用户文件根、默认权限与共享项目上下文。
- WorkspaceExpert 是 Expert 在该 Workspace 内的实例，固定专家版本并允许受控覆盖。
- 普通主 Agent、单专家和团队通过下一 Run 的 composition 切换；F09/0027 已在准入时把 Conversation.next_composition 与参与者 roster 冻结为请求级 RunComposition，并写入 Run 与 ExecutionSnapshot；F10/0028 进一步冻结完整 system prompt 与 hash，HITL/retry 只读 Snapshot。只有无活动 Run 时可变更草稿，历史 RunAttempt/Snapshot 不变。
- 多专家互调属于 Run 内 AgentInvocation，不产生额外侧栏 Conversation；命名团队采用 TeamDefinition → WorkspaceTeam。

### 2.2 专家直属主链

```text
Expert（H2 后表 `experts`）→ 直属 Conversation → Run
        │
        └─ Expert Home、专家记忆与私有 runtime 状态
```

专家在直属对话中是主 Agent。两类 Conversation 的所有权与记忆隔离，详细决策见[ADR-0028](../adr/0028-workspace-run-composition-and-memory.md)；统一能力依赖见[ADR-0029](../adr/0029-local-capability-dependency-resolution.md)。

## 3. 后端模块与职责

目标模块是同一 Python 应用内的逻辑包，不是新部署单元或公共包。每个模块只通过小而稳定的 interface 暴露能力，内部实现可以独立演进。

| 模块 | 拥有的事实与行为 | 不得承担 |
| --- | --- | --- |
| `domain` | Workspace、Expert、Conversation、Run、RunAttempt、RunComposition、ExecutionSnapshot、WorkspaceExpert、RuntimeScope、SandboxPolicy、状态机和不变量 | FastAPI、SQLAlchemy、Octop、文件或进程副作用 |
| `application` | 用例、Run 协调、审批、参与关系、依赖解析、MemoryCommit、恢复、预算，以及调用方拥有的 Runtime/Execution/Output 等 ports | HTTP DTO、SQL 查询、Octop 类型、subprocess、具体沙箱命令 |
| `persistence` | SQLAlchemy records、迁移、repositories、Host SQLite、SecretStore、备份与文件索引 | 模型调用、工具执行、HTTP 路由 |
| `runtime` | OctopRuntime adapter、fake、Agent 生命周期、checkpoint、memory、runtime 事件归一化 | Host 读模型所有权、路由、Shell 的具体实现 |
| `execution` | ProcessManager、SandboxAdapter、环境投影、输出 spool、进程取消、ChangeSet 与执行审计 | Conversation 所有权、模型 Provider、FastAPI |
| `integration` | Web Search/Fetch、Browser、Skills、MCP、LSP 与可信本地扩展的连接、发现、信任和生命周期 | Conversation 所有权、隐式网络/工具授权、任意 Host 代码执行 |
| `content` | Attachment、Office、KnowledgeBase、媒体 offload、引用与内容投影 | 以长期 memory 代替知识库、无界 base64、跨作用域文档共享 |
| `automation` | BackgroundJob、PTY、ScheduledTask、Goal 与完成通知 | Kafka/Worker、隐式审批、重启后假装进程内任务仍在运行 |
| `headless` | 一次性 CLI、NDJSON、SDK、恢复与进程退出映射 | 第二套业务模型、绕过活动 Run 与审批规则 |
| `api` | FastAPI routes、请求/响应映射、SSE 序列化、Local API 安全中间件 | 直接查询 records、runtime 装配、业务规则 |
| `a2ui` | 受信 Catalog、流式投影、校验与降级 | 任意 HTML/JavaScript 执行、业务所有权 |
| `observability` | JSONL、trace、Langfuse adapter、敏感字段过滤 | Run 状态所有权、另建独立日志事实源 |
| `evaluation` | 数据集、执行器、scorer、报告、真实任务回归 | 以 fake 结果冒充真实模型能力 |
| `main` | composition root：创建依赖、装配 ports、lifespan | 业务规则与路由实现 |

### 3.1 依赖方向

```text
api ───────────┐
runtime ───────┤
execution ─────┤
integration ───┤
content ───────┼──→ application ───→ domain
automation ────┤
headless ──────┤
persistence ───┤
observability ─┤
evaluation ────┘

main/composition root → 可按装配需要依赖所有具体 adapter
```

强制约束：

1. domain 不依赖任何框架或其他本地模块。
2. application 只依赖 domain 与自己定义的 ports，不 import FastAPI、SQLAlchemy、Octop 或 subprocess。
3. persistence、runtime、execution 是 adapter，不互相 import 实现；由 main 按 ports 装配。
4. api 不直接访问 db_models，runtime 不自行创建 Store/迁移/SecretStore，execution 不读取 Conversation。
5. 测试与生产调用跨越同一 interface；fake 是 adapter，不是另一套业务分支。
6. packages 只放至少两个交付消费者的稳定契约，本应用专属 ports 不上提到 packages。

### 3.2 目录与 interface 归属

采用“顶层按层、层内按能力、ports 靠近调用方、adapter 靠近实现”的结构，完整规则见[模块设计规范](module-design.md)。

- application/runs、dependencies、memory 等用例拥有各自 ports，不集中建立 God ports/store.py。
- WorkbenchStore、OctopRuntime 等 facade 只作迁移兼容 adapter，不作为最终 application 大接口。
- runtime/execution/persistence 不复制同义 port；兼容 re-export 必须有退出阶段。
- integration/content/automation/headless 随真实工作包加入，不预建空目录。
- 架构测试检查 domain 纯净性、application 禁止具体 adapter、API 禁止 records、重复 port 和跨 adapter import。

## 4. 执行作用域

RuntimeScope 是 application/domain 的纯值对象，execution 只消费该对象，不反向查询领域记录。

| 作用域 | 工作根 working_root | 私有 runtime_home | 记忆所有权 |
| --- | --- | --- | --- |
| Workspace 默认主 Agent | Workspace.root_path | workspaces/<workspace-id>/runtime/ | Workspace |
| WorkspaceExpert 实例 | Workspace.root_path | workspaces/<workspace-id>/runtime/participants/<workspace-expert-id>/ | Workspace 共享；无实例私有长期记忆 |
| Expert 直属主 Agent | 专家受管工作根 | experts/<expert-id>/ 内的私有区域 | Expert |

不变量：

1. working_root 与 runtime_home 是不同职责，禁止通过拼接未校验字符串推导。
2. RunAttempt 引用唯一 ExecutionSnapshot，由其固化 scope_id、policy、runtime_revision、能力和 config_hash，不能随当前配置漂移或形成第二事实源。
3. WorkspaceExpert 与 Expert 直属实例使用不同 runtime_id，即使它们引用同一 Expert。
4. Workspace 策略是参与者的上限，实例只能收紧。
5. Host SQLite 保存统一对话读模型；runtime 文件不成为第二套 Conversation DB。
6. 长期记忆只有 Expert 与 Workspace 两种所有权；参与者独立 checkpoint/session 只用于执行恢复，不自动成为长期记忆。
7. Workspace 长期记忆写入必须显式提交并记录来源，Expert 与 Workspace 记忆不自动同步。

## 5. Shell 与沙箱目标

### 5.1 固定安全原则

1. Shell 与可强制执行的沙箱作为同一能力交付；沙箱不可用、策略不可表示或启动失败时返回明确错误，**不得回退宿主机执行**。
2. 文件工具的 canonicalize/containment 只保护文件接口，不是不受信代码的内核边界。
3. 默认网络关闭、环境变量最小化、Provider secret 不注入、私有 tmp、工作根最小授权、附加目录显式授权。
4. 外层进程调用使用 argv 和 shell=False；只有沙箱内明确的 shell adapter 才解释命令字符串。
5. 所有执行具备超时、输出上限、流式 spool、进程组/后代回收、审计和取消；不能用 capture_output 作为长任务实现。
6. 取消或超时后不能确认副作用时，Run 进入 interrupted/unknown_side_effects，不自动重放。
7. 策略按 Run 固化，活动进程期间禁止改变其执行含义；专家配置只能进一步收紧。

### 5.2 执行模块内部 seam

~~~text
ExecutionBackend.start(ExecutionRequest) → ExecutionHandle
ExecutionHandle.events / wait / cancel
ExecutionBackend.close → 结算全部活动执行

ExecutionRequest
  = scope + command + cwd + env + correlation_ids
  policy / limits 只从 scope / ExecutionSnapshot 派生

SandboxAdapter
  = build/validate confinement plan

ProcessManager
  = ProcessIdentity + spawn + output + cancel + reaping

OutputStore
  = bounded model preview + live chunks + streaming file spool
~~~

这些 interface 属于 execution/application，不暴露 Octop 私有类型。FakeSandbox 与真实 SandboxAdapter 通过同一契约测试。ProcessIdentity 至少记录 PID/PGID/start ticks/boot identity，并在可用时使用 pidfd；close、Run 取消、超时和 Host 关闭走同一结算路径。

### 5.3 首选实现路径

- **Linux 首选 bubblewrap adapter**：采用 Codex 的 mount 顺序、user/PID namespace、capability 回收与 writable symlink fatal，但不引入 Rust helper 或第二 runtime。
- **宿主路径镜像**：working_root 与 cwd 在 jail 内保持原绝对路径，不采用工作根绑定到 / 后的命令重写。
- **失败关闭**：bwrap 缺失、策略不可表示或工具链不满足时拒绝执行，不回退宿主 Shell。
- **进程所有权**：参考 ZCode 的发信号前身份复核和 DSH 的统一关闭，不只用裸 PID 或父进程退出推断后代状态。
- **Windows**：没有等价强制隔离时 Shell 保持不可用；Job Object 只解决生命周期。
- **Docker**：独立后续 adapter，不作为 H3 首发依赖。

### 5.4 bubblewrap mount/env 与工具链

首发实现必须显式生成并校验：

1. 只读系统目录、私有 /tmp 与 HOME、working_root 可写挂载，以及其后的 .git/敏感路径只读或遮蔽 carveout。
2. 默认 unshare network、user、PID、IPC、UTS，cap-drop ALL，clearenv 后只注入最小环境。
3. ToolchainGrant 由显式清单和受控 doctor 冻结 realpath、版本、hash、只读 roots 与 manifest hash；不扫描 PATH 或执行登录 profile 建立信任。
4. runtime_home、SecretStore、宿主 HOME/.config/.ssh/.aws 不进入 Shell；workspace .env 不自动读取。
5. writable root、只读 carveout、gitfile/worktree 和 symlink 不可安全表示时 fail closed。
6. 网络与 danger_full_access 首发不开放；.git 写操作需要显式策略和精确逐次审批。

完整参数、审批载荷和失败语义见[H3 Spec](../specs/local-harness/h3-execution-sandbox.md)与[ADR-0032](../adr/0032-h3-sandboxed-coding-evidence.md)。

## 6. 输出、变更与验证

- OutputPolicy 分离 preview 与 spool；模型只看 head/tail 有界预览，live 输出不进入 durable RunEvent，完整输出形成授权 execution_spool Artifact。
- spool 默认 truncate-and-continue；首发单流 8 MiB、单 Attempt 16 MiB，随 Workspace/Run 删除，不做全局 GC。显式 terminate 才因输出上限终止进程。
- ChangeSet 使用执行前后 Git tree 和私有 index/object，区分已有脏工作区、多 Attempt、untracked/ignored 与 binary/oversized；非 Git 允许执行但 complete=false。
- change_set_patch 与最终“已修改/已验证/未验证”报告关联 Run/Attempt/Execution 和 Artifact，不把模型摘要当作验证证据。
- standing sandbox 内 Shell 自主执行；更宽权限使用绑定 command/cwd/snapshot/policy/toolchain/TTL 的一次性精确审批。
- Git worktree、回滚和自动提交不是默认前提；真实模型 Eval 必须覆盖修改、测试失败自修、取消、长输出、提示注入和沙箱逃逸。

## 7. 存量实现治理

当前已有 runtime_port、RuntimeRequest、事件投影、SecretStore、Backup 等良好 seam，但现有 AST 策略只检查 app/apps/services/packages，不限制 app/backend 内部。store、runtime_adapter、coordinator、api、providers 等文件承担多类职责，需要在功能扩张前治理。

治理原则：

1. 先保留 WorkbenchStore、OctopRuntime、RunCoordinator 等 facade，再抽离内部实现，避免大爆炸重写。
2. 先修依赖方向，再拆文件；不按行数机械拆包，不为一一对应的类增加虚假 interface。
3. coordinator 依赖 runtime_port 而非 runtime_adapter；runtime 不再自举 Store、迁移和 SecretStore。
4. approval/security policy 从 HITL DTO 与动作脱敏中分离，供文件、Shell、网络共同使用。
5. Store 内部按聚合抽 repository，但 facade 暂时保持现有调用方稳定；api 逐步只调用 application。
6. 内部 AST 门禁采用基线 ratchet：记录存量违规，禁止新增，随切片收缩；不得以批量豁免掩盖新依赖。
7. 每个治理切片保持行为等价，运行现有回归和对应 interface 契约测试后再进入功能切片。

## 8. 阶段与验收入口

阶段依赖和关键结果统一见[路线图](../roadmap.md)。测试范围遵循[测试策略](../testing/README.md)，专家所有权与执行组合遵循[ADR-0028](../adr/0028-workspace-run-composition-and-memory.md)，能力依赖遵循[ADR-0029](../adr/0029-local-capability-dependency-resolution.md)，交付边界遵循[ADR-0023](../adr/0023-app-services-packages-boundaries.md)。
