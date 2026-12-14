# 模块设计、目录与 spec 闭环规范

> 文档性质：跨模块设计规范  
> 状态：accepted  
> 适用范围：仓库内新模块、重构、跨模块契约与阶段 spec  
> 当前约束：规则用于目标设计与变更验收，不表示既有代码已经完成迁移

## 1. 基本语言

- **模块 Module**：具有 interface 与 implementation 的任意尺度单元，可以是函数、包、逻辑目录或跨层切片，不等于独立部署服务。
- **Interface**：调用方正确使用模块所需的全部事实，包括参数、返回、顺序、不变量、错误、配置、生命周期与性能特征，不只是类型签名。
- **Implementation**：模块内部实现；调用方不应需要了解它。
- **Seam**：可以在不修改调用方的情况下替换行为的位置。
- **Adapter**：在 seam 上满足 interface 的具体实现，例如 Octop、SQLite、Fake、bubblewrap。
- **Depth**：调用方每学习一单位 interface 能获得的可验证行为。深模块以小 interface 隐藏完整行为，不以文件数量衡量。

模块设计优先考虑调用方的 leverage、维护者的 locality 和测试的稳定性。禁止按“每类一文件、每文件一个 Protocol、每个字段一个方法”制造浅模块。

## 2. spec 闭环完成定义

阶段或模块进入实现前，必须按适用范围回答以下问题；不适用项需写明理由。

| 维度 | 必须明确的内容 |
| --- | --- |
| 对象与所有权 | 核心对象、owner、不可变字段、创建/归档/删除与跨作用域规则 |
| 模块 interface | 调用方、返回值、顺序、不变量、错误、配置、资源与生命周期 |
| 目录与依赖 | 代码归属、公开入口、允许的依赖方向、adapter 与 composition root |
| 状态与快照 | 状态集合、合法迁移、活动对象、不可变快照和恢复边界 |
| 失败与安全 | 失败、取消、超时、降级、权限、secret、未知副作用与补偿 |
| 数据与兼容 | 权威存储、ID、迁移、备份、删除、生产者/消费者和兼容窗口 |
| 可观测性 | operation/request/trace/run/attempt/invocation 等关联与脱敏 |
| 验证与追踪 | 需求 ID、interface 测试、adapter 契约、直接调用方、迁移与真实验收 |

异步执行与进程交付还需说明资源等待和交接期间的不变量及其反例，分别见 [H4 的并发约束](../specs/local-harness/h4-run-reliability.md#21-事件循环与实例互斥规划)和 [H8 的进程与交付边界](../specs/local-harness/h8-local-delivery.md)。

只有目录、字段或成功路径不能视为闭环。spec 的 accepted 表示目标设计已评审，不表示代码已实现或测试已通过。

## 3. 对象与事实所有权

1. **值对象**表示不可变语义，例如 RuntimeScope、SandboxPolicy、ExecutionSnapshot；相等性由内容决定。
2. **实体**具有稳定身份与生命周期，例如 Workspace、Expert、Conversation、Run、RunAttempt。
3. **DTO**只服务传输或展示，不反向成为领域事实源。
4. **ORM Record**只属于 persistence，不进入 domain、application interface 或 API 路由。
5. **快照**只保留一个权威来源。其他对象保存 snapshot_id 或可重建引用，不同时携带可互相矛盾的 policy/capability 副本。
6. 可变启停、授权和绑定不得放入不可变 PackageVersion；它们属于 Installation 或 DependencyBinding。
7. 多态 owner 必须同时具有 owner_kind 与 owner_id，不能依赖跨类型可能碰撞的裸 ID。

## 4. Interface 与 seam 所有权

1. interface 由调用方或用例拥有，adapter 实现它；不在 adapter 一侧复制同义 port。
2. application 的 ports 按能力聚合，只有多个用例确实共享同一 seam 时才提取公共 port。
3. Facade 可以用于迁移兼容，但兼容 facade 不是目标 application interface。调用方最终只依赖其用例所需的小接口。
4. 一个 adapter 时不为了假想未来创建 seam；生产 adapter 与测试 adapter、两个真实运行环境或明确变化点可以证明 seam 合理。
5. 内部 seam 不自动成为公开 interface。测试优先跨公开 interface，不窥探内部私有辅助类。
6. 返回 handle 的资源必须按同一 handle 或带 generation 的 ID 关闭，不能用可复用 profile/name 误关新资源。
7. 公共 HTTP/IPC/Kafka/日志 Schema 与进程内模块 interface 分层管理，二者不能用彼此代替。

## 5. 目录设计

### 5.1 总体规则

采用“顶层按层、层内按能力、ports 靠近调用方、adapter 靠近实现”的结构。目录随真实工作包形成，不预建空壳，不以目录存在代表能力已实现。

```text
app/backend/src/
├─ main.py                       # composition root
├─ domain/                       # 纯值对象、实体、状态与不变量
├─ application/                  # 用例及调用方拥有的 ports
│  ├─ runs/
│  ├─ experts/
│  ├─ teams/
│  ├─ dependencies/
│  └─ memory/
├─ persistence/                  # records、repositories、迁移、secret、备份
├─ runtime/                      # Octop 与 Fake runtime adapter
├─ execution/                    # 进程、输出与沙箱 adapter
├─ integration/                  # Search/Browser/Skills/MCP 等 adapter
├─ content/                      # 附件、文档、知识与媒体 adapter
├─ automation/                   # 本地自动化 adapter
├─ headless/                     # CLI/SDK adapter
├─ api/                          # HTTP/SSE 路由、DTO 与本地安全
├─ observability/
└─ evaluation/
```

这只是目标归属示例，不要求一次性创建全部目录或文件。既有扁平文件按工作包迁移，兼容 re-export 必须有退出阶段。

### 5.2 依赖方向

```text
api/runtime/execution/integration/content/automation/headless/persistence
  ──→ application ──→ domain

main/composition root → 按装配需要依赖具体 adapter
```

- domain 不依赖框架、文件、网络、进程或其他本地模块。
- application 只依赖 domain 与自己拥有的 ports，不 import FastAPI、SQLAlchemy、Octop 或 subprocess。
- adapter 不互相 import 实现，跨能力协作经 application 或公开 interface。
- API 不直接查询 records，runtime 不自行创建 Store/迁移/SecretStore，execution 不反查 Conversation。
- 只有至少两个真实消费者共享的稳定契约才进入 packages；应用专属 ports 不上提。

## 6. 测试与架构门禁

1. **Interface 是测试面**：调用方与测试穿过同一 seam，验证可观察结果而不是内部状态。
2. Fake 与真实 adapter 使用同一契约测试；不能给 Fake 单独设计一条业务分支。
3. 测试目录按用例、契约、集成、迁移和架构组织，不机械镜像每个实现文件。
4. 架构测试至少覆盖 domain 纯净性、application 禁止具体 adapter、API 禁止 records、adapter 禁止反向查询所有权。
5. 旧浅模块测试在公开 interface 已覆盖相同行为后可以迁移，不以保留重复测试制造覆盖率。
6. 正常、失败、取消、超时、恢复、兼容、权限和敏感数据检查按风险选择，不只用成功路径验收。

## 7. 需求追踪与文档分工

跨模块或高风险需求使用稳定 ID，例如 LH-EXEC-001、LH-DEP-003。追踪表连接“需求 → 模块/interface → 契约/迁移 → 测试”，只保存链接与覆盖状态，不复制字段。

- ADR 记录为什么这样取舍；语义变化时新增 ADR。
- docs/specs 记录目标行为、interface、状态、迁移与验收。
- packages/contracts 保存精确公共 Schema 与生成物。
- docs/modules 登记导航、当前实现状态、现实差距和验证入口。
- .local 只保存调研、讨论草稿与执行记录，不双写正式 spec。

实现状态只能使用规划、骨架、开发中、可用、弃用等项目状态词，不能把 accepted spec 写成已验证能力。
