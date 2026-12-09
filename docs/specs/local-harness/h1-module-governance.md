# H1 Spec：存量模块化治理与公共内核

> 阶段：H1
> 状态：accepted；已实现（H1，PR #4）
> 共同规范：[模块设计](../../architecture/module-design.md)、[执行模型](execution-model.md)
> 目标：不改变现有外部行为，建立专家、执行与可靠性工作可依赖的模块 interface
> 禁止：大爆炸重写、按行数机械拆包、同时开放 Shell 或专家 CRUD

## 1. 当前实现评估

当前实现有模块化意识，但治理尚未完成。已有良好 seam 包括 runtime_port、RuntimeRequest、runtime_backend、runtime_events、SecretStore、Backup、Observability 和确定性 Eval；当前 AST 只检查 app/apps/services/packages 的交付方向，明确不限制 app/backend 内部。

主要问题不是“所有文件都大”，而是核心 interface 同时暴露多类职责，后续变化会集中冲击同一批调用方。

| 当前文件 | 规模与职责 | 主要治理需求 |
| --- | --- | --- |
| store.py | 约 1038 行；连接、Workspace、Conversation、Run、Approval、Event、Artifact、快照 | facade 内按聚合抽 repository，状态常量与领域规则外移，暂时保持调用方稳定 |
| providers.py | 约 1082 行；仓储、凭据、发现、导入导出、模型能力 | 拆仓储/发现/导入导出实现，ProviderService 保持门面 |
| evaluations.py | 约 1140 行；数据集、执行器、scorer、报告 | 后续按数据集/执行/评分/报告拆分，不阻塞 H1 主链 |
| runtime_adapter.py | 约 651 行；Provider 装配、Agent 生命周期、流投影、checkpoint 删除、私有路径 | 保留 OctopRuntime facade，抽 AgentFactory、StreamProjector、CheckpointStore；取消自举 Store/迁移 |
| coordinator.py | 约 560 行；准入、执行循环、取消、审批、SSE buffer | 依赖 runtime_port，拆 RunAdmission、ExecutionLoop、EventJournal/SSE，保留 facade |
| api.py | 约 619 行；全部路由与部分 records/runtime 访问 | 按资源拆 routes，业务操作移到 application，禁止直接查询 records |
| approval_actions.py | 安全策略、脱敏、HITL 归一化、resume | 策略解析与审批 DTO 分离，供文件/Shell/网络共用 |

依赖上的具体问题：

1. coordinator 从 runtime_adapter 导入 RuntimeAdapter，而不是直接依赖 runtime_port。
2. OctopRuntime 在 providers 为空时自行运行迁移并创建 Store/SecretStore，绕过 main 的 composition root。
3. api 直接访问 ArtifactRecord、effective_profile 等持久和 runtime 细节。
4. Run 状态、默认 Profile 常量与 Store 耦合，Workspace/Conversation 的 domain 不变量没有独立归属。
5. 内部 import 没有分层门禁，新增功能容易继续跨层。

## 2. 目标目录与迁移方式

目标是同一 src 下的逻辑包，不新增部署单元。可以分阶段使用子包和兼容 re-export，不要求一次性改变 uvicorn 入口或所有 import。

```text
src/
  main.py                  # composition root
  domain/
    ownership.py           # Workspace/Expert/Conversation 所有者与 RuntimeScope
    execution.py           # Run/Attempt/Composition/Snapshot、状态与预算
    policy.py              # SandboxPolicy、权限收窄与 policy_hash
  application/
    runs/                  # 准入、协调、取消、恢复；调用方 ports 就近定义
    conversations/
    experts/               # H2 才加入具体用例
    approvals/
  persistence/
    records/               # 当前 db_models 的归宿
    repositories/          # Store 内部实现
    migrations/
    secrets/
    backup/
  runtime/
    octop/                 # 实现 application 拥有的 runtime port
      adapter.py           # OctopRuntime 兼容 facade
      agent_factory.py
      stream.py
      checkpoints.py
    fake/
  execution/
    process.py
    output.py
    sandbox/
      base.py              # 仅内部抽象；公开 seam 由 application 拥有
      bwrap.py             # H3 才实现真实 adapter
      fake.py
  api/
    routes/
    dto.py
    sse.py
    local_security.py
  a2ui/
  observability/
  evaluation/
```

目录表示依赖归属，不意味着每个文件都要新建公开 Protocol。只有实际存在两个 adapter 或明确变化点的 seam 才建立 interface；其余保留为实现细节。interface 由调用方拥有，不在 runtime/execution/persistence 再复制同义 port；compat re-export 只作迁移入口。integration/content/automation/headless 按对应阶段实际实现加入，不预建空目录。

## 3. 公共值对象

### 3.1 RuntimeScope

```python
@dataclass(frozen=True)
class RuntimeScope:
    kind: Literal["workspace", "workspace_expert", "expert"]
    id: str
    working_root: Path
    runtime_home: Path
    memory_namespace: str
    policy: SandboxPolicy
```

要求：

- id 是对应 Workspace、WorkspaceExpert 或 Expert 的稳定身份，不用 Conversation ID 代替。
- working_root 和 runtime_home 都必须经过受控解析，不能由模型输入拼接。
- memory_namespace 由 Expert 或 Workspace 所有权派生；WorkspaceExpert 使用 Workspace 共享 namespace，不创建实例私有长期记忆。
- RunAttempt 引用唯一 ExecutionSnapshot，snapshot 保存 scope/kind/id、policy_hash、runtime_revision 和 config_hash。

### 3.2 SandboxPolicy

首版字段只需覆盖实际执行需要：

```python
@dataclass(frozen=True)
class SandboxPolicy:
    mode: Literal["read_only", "workspace_write", "danger_full_access"]
    readable_roots: tuple[Path, ...]
    writable_roots: tuple[Path, ...]
    network: Literal["disabled", "enabled"]
    env_allowlist: frozenset[str]
    additional_toolchain_roots: tuple[Path, ...]
    limits: ExecutionLimits
```

- danger_full_access 只表示明确的无隔离风险模式，不是沙箱 adapter；默认禁用，不能由模型自行提升。
- Workspace 是参与者权限上限，Expert/WorkspaceExpert 只能收窄。
- policy_hash 进入 RuntimeRequest.config_hash 与审批 action_hash。
- H1 只定义和验证值对象，不把 bash/execute 加入 ALLOWED_TOOL_NAMES。

### 3.3 Execution ports

```python
class ExecutionBackend(Protocol):
    async def start(self, request: ExecutionRequest) -> ExecutionHandle: ...

class ExecutionHandle(Protocol):
    def events(self) -> AsyncIterator[ProcessEvent]: ...
    async def wait(self) -> ProcessResult: ...
    async def cancel(self, *, grace_seconds: float) -> ProcessResult: ...
```

H1 仅实现 FakeExecutionBackend 和契约测试；真实 bwrap 在 H3 接入，不能为了证明 port 可用而开放宿主机实现。

## 4. 工作包

### G1：依赖方向与 composition root

修改：

- coordinator 改为直接依赖 runtime_port。
- OctopRuntime 构造函数要求注入 ProviderService/ observability 等依赖，删除自举迁移/Store/SecretStore 的 fallback。
- main 显式创建并注入所有具体 adapter。
- 保留 create_runtime 作为装配工厂，但不在 application/domain 调用具体工厂。

验收：

- 现有 RuntimeAdapter fake 与 Octop 集成测试通过。
- 新增构造依赖缺失时明确失败的测试，不再隐式修改数据库。
- 全量后端回归与真实本地 mock Provider smoke。

### G2：领域状态与策略抽离

修改：

- RunStatus、ACTIVE/TERMINAL、合法迁移和默认值移入 domain。
- approval_actions 中的 SecurityPolicy/Snapshot 解析移到 domain/application policy；脱敏、HITL normalize、resume 留在 approvals adapter。
- 保持当前 security_snapshot 公共内容等价，新增字段只能 additive。

验收：

- 当前 G2a/G2b、HITL、路径拒绝和 action_hash 测试通过。
- 策略收窄、非法 root、policy_hash 稳定和敏感值不进入 hash 原文的单元测试。

### G3：Store facade 内部抽离

修改：

- 保留 WorkbenchStore 的方法签名与事务语义作为迁移兼容 facade，不把它当成最终 application interface。
- 按 Workspace/Conversation/Run/Approval/Event/Artifact 抽内部 repository；不要求全部一次完成，优先 H2 将修改的聚合。
- application 按用例定义所需的小 ports，禁止用 ports/store.py 重建 God Store；facade 在适配层实现这些 ports。
- SQLAlchemy records 不进入 api；逐步由 application 返回 DTO/领域视图。

验收：

- 现有迁移、并发、快照、审批一次性领取、事件序号和删除测试全部通过。
- 直接调用方测试不依赖新的内部 repository。
- 没有批量接受快照或改变数据库结果。

### G4：Runtime facade 内部抽离

修改：

- OctopRuntime 保留为 RuntimeAdapter。
- 抽 Provider/Model 装配、AgentFactory、Stream 事件投影、Checkpoint 删除。
- runtime 只接受 RuntimeRequest/ExecutionSnapshot 的明确子视图并产生带 attempt_id 的 runtime events，不读取 Host records。
- 公开 runtime port 由 application 拥有，runtime 只保留 adapter 与迁移兼容入口。

验收：

- 当前 runtime_request、runtime_adapter、runtime_backend、G1 runtime isolation、真实三协议和 HITL 测试通过。
- Octop 1.0.14 私有 _file_capture/_workspace 访问集中在一个 adapter 内，升级重证范围不扩散。

### G5：Coordinator 与 EventJournal 抽离

修改：

- 保留 RunCoordinator 对外准入、取消、审批、events。
- 抽 RunAdmission、ExecutionLoop、EventJournal/SSE subscriber；draft/live buffer 与 durable event 的所有权保持明确。
- application 不 import FastAPI StreamingResponse 或 API schemas。

验收：

- G3a 事件持久化、慢订阅者、reset、取消、HITL、崩溃恢复和并发测试通过。
- 100k delta、QueueFull、断连和终态 replay 保持既有语义。

### G6：API routes 与内部 AST 门禁

修改：

- api 按 workspaces/providers/conversations/runs/artifacts 拆 routes，业务调用进入 application。
- 新增 app/backend 内部策略文件与检查入口，复用现有 AST 检查器能力，不额外引入大型依赖。
- 对 legacy 违规建立逐项基线，只禁止新增和未登记依赖；每批收缩基线。

验收：

- OpenAPI 重复生成无差异，TypeScript 生成物无差异。
- 合法依赖通过，application→runtime implementation、api→db_models、runtime→persistence、重复 port、跨 adapter import 等新增依赖被拒绝。
- CI 与 ylx test 都执行内部检查，不能只本地手跑。

## 5. 禁止事项

- 不按“每个类一个文件/每个文件一个 Protocol”拆分。
- 不把 app 专属 ports 移到 packages/python。
- 不在 H1 改变 Run 状态、HTTP、SSE、数据库或目录语义。
- 不用兼容 re-export 永久维持双事实源；每个兼容入口必须有收缩阶段。
- 不用基线 ratchet 为新增依赖开口，也不把存量违规一次性隐藏为全局 allow。
- 不把真实 Shell 作为 ExecutionBackend 的“临时简单实现”。

## 6. H1 退出矩阵

| 维度 | 必须证据 |
| --- | --- |
| 行为等价 | 后端全量、浏览器关键回归、真实 mock Octop、OpenAPI/TS 无差异 |
| 依赖方向 | 内部 AST 正反例与存量基线，新增违规为 0 |
| Runtime | 三协议、HITL、取消、checkpoint 删除和私有路径集成通过 |
| Store | 迁移、并发、事件、审批、删除与快照全部通过 |
| Execution port | Fake 契约覆盖启动、输出、退出、取消、超时和未知结果；request 带 attempt_id 且只有单一 policy 来源；未开放 Shell |
| 文档 | 模块地图、直接依赖、测试选择、history 与生成物一致 |
