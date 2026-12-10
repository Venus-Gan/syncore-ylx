# ADR-0030：H2 内完成 AgentProfile 到 Expert 的命名与身份迁移

> ID：ADR-0030
> 状态：accepted
> 实施状态：命名/身份迁移、0017 pre-contract 启动模式和 0018 受控 contract 已实现；受控 0015 数据集 + 真实 Provider 的 Host/浏览器 E4 已通过，真实生产数据根已于 2026-12-10 迁移到 0018（3 Workspace/4 Conversation/1 Message/1 failed Run/0 Expert/0 Artifact）；0019 已实现 Expert CRUD 与专家直属多 Conversation，0018 后正常启动可继续到功能 head
> 范围：agent-workbench、data、contracts
> 日期：2026-12-09
> Supersedes：无
> Superseded by：无
> 关系：补充 ADR-0028 的迁移与命名，不替代其作用域和记忆结论

## 背景与问题

H2 spec 仍以“Expert（迁移期沿用 agent_profiles）”描述专家定义，当前代码也以 `AgentProfileRecord`、`agent_profiles`、`/api/workbench/profiles` 和 `agents/<profile-id>` 作为 Workspace、Conversation 与 Artifact 之间的中间层。该结构在 H1 完成后已经成为 H2 的迁移起点，但它同时承担用户专家定义和 Workspace 默认 runtime 配置两种语义。

H2 必须回答三个不能留给实现自行猜测的问题：

1. `agent_profiles` 是否只是迁移期名称，还是长期保留；
2. Expert 是否沿用旧 ID，还是生成新 ID 并重写历史引用；
3. 旧表、旧 API、旧目录和旧运行数据在什么条件下可以删除。

本决策选择在 H2 内完成一次性收敛：以 Expert 作为唯一领域名称，以新 ID 重建 Expert 身份，真实运行与验收通过后删除旧结构。

## 决策

### 1. 命名与所有表

H2 出口使用以下名称，不保留长期兼容别名：

| 当前 | H2 目标 |
| --- | --- |
| `AgentProfileRecord` | `ExpertRecord` |
| `agent_profiles` | `experts` |
| `/api/workbench/profiles` | `/api/workbench/experts` |
| `agents/<profile-id>/` | `experts/<expert-id>/` |
| Profile DTO / application profile 用例 | Expert DTO / application expert 用例 |
| `application/profile`、`api/routes/profiles.py`、`profile_view.py` 等 Profile 命名代码位置 | Expert 命名的对应模块、路由与测试；不保留 `profile` 兼容包 |

`WorkspaceExpert`、`WorkspaceRuntimeConfig`、`ConversationParticipant` 和 `AgentInvocation` 继续按 H2 spec 命名。

代码目录、路由文件、测试目录和前端模块中仍以 Profile 表达“专家定义”的名称，随同一次命名收敛改为 Expert；09 后只允许在历史迁移、历史说明和迁移前备份描述中出现 `legacy_profile_id` 或旧库映射名，当前 schema、业务类型与运行目录不再使用。

### 2. 两个模型分开

- `experts` 只保存用户可管理的 Expert，不保存普通 Workspace 的默认执行配置。
- 现有 `kind=default` 记录在 H2 内迁入 `workspace_runtime_configs`，保留原 `runtime_id` 与目录映射，不出现在 Expert CRUD 或侧栏专家列表。
- 普通 Workspace 的主 Agent 配置通过 `GET/PATCH /api/workbench/workspaces/{workspace_id}/runtime-config` 读写；Expert API 不暴露该记录。

### 3. 生成新 Expert ID 并重写历史

- 每个用户 Expert 生成新的不透明 ID，不复用旧 `agent_profiles.id`。
- 迁移期维护 `legacy_profile_id -> expert_id` 映射，映射表只用于迁移校验和回滚，不作为长期业务字段。
- Conversation 的 Expert 所有权、Artifact 的 Expert 外键和 `runs.runtime_id` 按映射重写；历史消息、Run、Artifact 与应用读模型继续可读。
- 旧 checkpoint 与 memory 数据复制到新 Expert Home 和由新 `runtime_id` 派生的 namespace，校验文件数、内容 hash 和可解析性；不做原地改名，不丢弃旧数据。
- 旧 Agent Home、旧 memory/checkpoint、旧 ID 映射保留到 H2 验收完成，再与旧表同批删除。

这是对 H2 spec 原有“历史 Attempt 的 runtime_id 语义不变”和“memory namespace 不因改名漂移”的有意例外。例外必须由本 ADR 承担，不得在实施时静默改写。

### 4. API 与写入事实源

- `/api/workbench/profiles` 直接删除，不保留兼容别名；前端、OpenAPI、TypeScript 生成物和测试同批切换。
- 切换后 `experts` 与 `workspace_runtime_configs` 是唯一写入源；旧 `agent_profiles` 只作为冻结快照保留到删除。
- 不做长期双写。迁移期如需双读，只用于校验，结束条件为 H2 验收通过，不得成为第二事实源。
- 备份工具的必需表白名单与表名切换同批完成，不能让备份继续寻找已不存在的 `agent_profiles`。

### 5. 迁移与出口顺序

1. **E0 停写与基线**：停止 Host 写入和活动 Run，备份 Host DB 与显式 checkpoint DB，记录 schema、行数、旧 ID 映射和目录 hash，跑通恢复基线。
2. **E1/E2 结构、身份与数据迁移**：建立 `experts`、`workspace_runtime_configs`、`workspace_experts` 等结构；生成新 Expert ID；重写 Conversation/Artifact/Run 引用；迁入 default 配置；复制并校验旧 checkpoint/memory；保留旧表与旧目录作为冻结快照。
3. **切换**：同一次发布完成 API 硬切、前端与生成物更新、备份白名单切换；新表转为唯一写入源。
4. **真实运行与验收**：覆盖普通 Workspace、Expert 直属、WorkspaceExpert 参与/切换、历史 Run/Artifact/checkpoint/memory、备份恢复演练；无 P0/P1 缺陷。
5. **删除旧结构**：确认旧运行数据不再被引用后，删除旧 `agent_profiles`、旧 Agent Home、旧 ID 映射，关闭 H2。

旧表删除属于 H2 出口，不留给 H3；未完成 Host 边界验收（真实用户数据根/外部模型需另行验收）和恢复演练，不得删除旧表或旧运行数据。

### 6. 验收硬门禁

- 迁移前备份完成且恢复路径已验证。
- Conversation、Artifact、Run 的行数、外键和旧到新映射逐项一致。
- 历史 checkpoint/memory 在新 Expert Home 下可解析，至少每类 scope 抽一个历史 Run 完成恢复验证。
- API、前端、OpenAPI/TypeScript 生成物和备份白名单没有旧名称残留。
- Host 边界验收覆盖 H2 验收矩阵，且不存在未关闭的 P0/P1 缺陷；真实用户数据根/外部模型必须另行验收，不能由临时数据根测试替代。
- 0018 只能由显式 contract 命令应用：在 DDL 前校验 0017 pre-contract 快照、E4 报告、恢复演练和当前 Home hash，并确认当前生产库稳定旧表未被 E4 写入；普通启动（包括空库）不得自动越过 0017，直接 Alembic head 被拒绝。唯一例外是全新空库的显式初始化命令，仅在没有旧表行、旧映射或任何业务数据时允许。
- 任一门禁失败立即停止，按迁移 Runbook 人工恢复；不自动回滚，不通过降低校验掩盖失败。

## 备选方案

- **仅把 Expert 当 UI 文案，表名永久保留 `agent_profiles`**：否决。领域模型、API、代码目录和运行目录会长期使用两套词汇。
- **H2 只做领域改名，物理表和目录留给后续阶段**：否决。会形成长期双事实源，且与本决策要求的真实验收不一致。
- **沿用旧 Expert ID，只改表名**：否决。无法满足“生成新 ID 并重写历史”的目标，也不能验证新身份下的运行数据迁移。
- **只重写数据库，不迁移 checkpoint/memory**：否决。历史 Run 会失去可恢复性，验收矩阵无法满足。
- **长期双写或保留 `/profiles` 兼容别名**：否决。双写会产生第二事实源，永久别名会让命名收敛无法完成。
- **旧表删除留给 H3**：否决。H2 将在两套结构并存的状态下关闭，下一阶段很难判断哪套是事实源。

## 后果

- 正面：H2 出口只保留 Expert 一套领域、存储、API 与目录命名；新 ID 和运行数据经过真实运行验证；旧结构有明确删除门禁。
- 成本：这是破坏性迁移，需要同时修改数据库、API、前端、生成物、备份白名单、测试和运行目录；历史运行身份会被重写，恢复链路必须逐项验证。
- 风险：checkpoint/memory 复制失败、旧到新映射不完整、API 与前端切换不同步、备份白名单遗漏，都会让历史数据不可恢复。上述风险通过 E0 备份、映射校验、恢复演练和“旧结构最后删除”收敛。
- 可逆性：H2 验收前保留旧表和旧运行数据，可按 Runbook 恢复；旧结构删除后不可回退，只能依赖备份恢复。
- 复审条件：如果 Octop 无法在新 namespace 下解析复制后的 checkpoint/memory，或旧到新 ID 映射无法在验收矩阵内闭合，应停止删除旧结构并重新评估本决策。

## 当前架构落点

- [H2 专家作用域 spec](../specs/local-harness/h2-expert-scopes.md)
- [ADR-0028：Workspace RunComposition 与记忆边界](0028-workspace-run-composition-and-memory.md)
- [Agent 工作台总览](../modules/agent-workbench/overview.md)
- 09 后旧结构入口只剩：0001–0017 历史迁移、历史文档、迁移前备份说明与 `scripts/migrate_legacy_workbench.py` 的只读恢复指引；当前 `db_models` 不再有 Profile ORM 类型或旧列，`/profiles` 404 守卫只作为历史契约注释。
- 0018 contract 迁移删除旧表、旧列、旧映射与登记旧 Home；`RuntimeIdentity` 使用显式 `scope_kind/scope_id` 和 `experts.source_workspace_id/working_root`。删除不可降级，恢复只能使用迁移前备份。普通启动（含空库）只到 0017；0018 由 `scripts/h2_contract_apply.py` 在证据闸门通过后显式应用，直接 Alembic head 在 0018 入口被拒绝。无数据的全新空库通过 `--initialize-empty` 显式初始化，不伪造 E0/E4 证据。
- 真正的原始 E0 v2 备份（0016/0017 之前、旧 schema/旧 Home）与 `--prepare` 后的 0017 pre-contract 快照（v3、含新 Home hash）是两份不同证据：前者用于回到 H2 前身份，后者用于 0018 闸门。E4 在从 0017 快照恢复的副本上以 `SYNCore_H2_PRECONTRACT_ACCEPTANCE=1` 执行，闸门用稳定旧表摘要证明生产库未被 E4 写入。

本 ADR 记录目标决策。截至本修复分支，Expert API、所有权 DTO、代码命名收敛、0017 pre-contract 验收模式与 0018 受控删除路径已实现；自动化验收只使用 tmp_path 临时数据根与 Fake/受控 Provider。真实 Host/E4、真实用户数据根和真实外部模型仍未执行，09 票不得标记为真实完成。完整 Expert CRUD、WorkspaceExpert、RunComposition 等 H2 功能仍未实现。

## 验证与复审

实施时至少验证：

1. 旧库升级后每个 Conversation 恰好一个所有者，历史消息、Run、Artifact 可读。
2. 新旧 ID 映射完整，所有 Expert 所有权外键指向新 ID。
3. 新 Agent Home 下历史 checkpoint/memory 可解析，恢复演练通过。
4. 旧 `agent_profiles`、旧 API、旧目录在 H2 出口后不再被运行路径引用。
5. 备份白名单、恢复工具和迁移 Runbook 同步更新。

若未来需要改变“新 ID + 重写运行身份”这一前提，应新建 ADR，不直接改写本决策的历史结论。
