# H2 Expert Migration — Standards 轴审查报告

- 固定点：main 16324673967d77e475aa4f06f065bb3da5fb8c6f
- 被审对象：feat/agent-workbench-h2-expert-migration @ b10a189
- 范围：git diff 16324673967d77e475aa4f06f065bb3da5fb8c6f..HEAD（143 文件，+12187/-1709）
- 结论：共 14 条。高严重度 3 条硬性标准问题（H-1、H-2、H-3）；中 8 条（M-6、M-7、M-8 为文档/测试规范的硬性项，M-1 至 M-5 为 Fowler baseline 判断项）；低 3 条判断项（L-1 至 L-3）。架构边界与 OpenAPI/TS 生成物本身通过。
- 已执行证据：scripts/check_internal_architecture.py 通过（16 条 legacy，0 新增，0 过期）；后端导出的 OpenAPI 与 packages/contracts/openapi/workbench-openapi.json 逐字段一致；重新生成的 TypeScript workbench-api.ts 与提交版本无差异；scripts/check_docs.py 通过。已跳过 Ruff、ESLint、TypeScript、Pytest 已经强制覆盖的格式、类型和测试执行问题。

## 高（硬性标准）

### H-1 Run 只有裸 runtime_id，没有 scope_kind/owner_kind

- 标准：docs/architecture/module-design.md:44 要求“多态 owner 必须同时具有 owner_kind 与 owner_id，不能依赖跨类型可能碰撞的裸 ID”；docs/specs/local-harness/h2-expert-scopes.md:168 进一步要求“所有新 Run 保存 scope_kind/scope_id 和配置快照”。
- 证据：app/backend/src/db_models.py:241-242 只存 workspace_id 与 runtime_id；app/backend/src/persistence/runtime_identity.py:104-121 先按 runtime_id 查 workspace_runtime_configs，再查 experts，没有类型参数。app/backend/src/composition/adapters.py:236-244 与 app/backend/src/store.py:257-263 也沿用裸 ID 解析。
- 影响：WRC 与 Expert 是两个独立 ID 空间；同值或未来 ID 生成策略变化时，解析顺序会让 WRC 静默胜出，Run/恢复/Artifact 可能拿到错误身份。数据库没有跨表唯一约束，H2 spec 的跨 scope 唯一性也没有被 schema 或 resolver 强制。
- 建议：在 Run/ExecutionSnapshot 增加 runtime_kind 或 scope_kind，resolver 改为显式接收 (kind, id)；迁移时从 Conversation 所有权回填，并加约束/校验。不要继续依赖“先查 WRC 再查 Expert”的隐式规则。

### H-2 Runbook 把“启动自动复制运行数据”写成现状，实际已是显式 --prepare

- 标准：docs/runbooks/h2-expert-migration.md:182 描述 create_app 在 run_migrations、ensure_bootstrap 之后调用 migrate_runtime_data；docs/README.md:124 要求文档与代码不一致时以代码为准修正。
- 证据：app/backend/src/main.py:80-100 只把旧库升到 0017、执行 legacy 数据闸门、初始化 Store，没有调用 migrate_runtime_data。复制运行数据现在只能由 contract 命令显式触发（scripts/h2_contract_apply.py 的 --prepare 或 --apply；同手册第 12 节确实这样写）。第 10 节与第 12 节因此互相矛盾。
- 影响：操作者按第 10 节可能以为启动会自动复制 checkpoint/memory，跳过 --prepare；这会让 E0 基线缺少新 Home hash，或让后续 0018 在错误前置条件上执行。属于高风险运维文档漂移。
- 建议：把第 10 节明确标成 04 历史实现，或直接改成“09 后不会在 create_app 自动执行，必须走第 12 节 --prepare”。

### H-3 三个同义 ProviderBindings port 重复定义

- 标准：docs/architecture/module-design.md:48-49 要求 application ports 按能力聚合，只有多个用例共享同一 seam 时才提取公共 port；docs/architecture/module-design.md:49 明确不在 adapter 一侧复制同义 port。
- 证据：app/backend/src/application/conversations/ports.py:57-60 的 ProviderBindings、app/backend/src/application/experts/ports.py:34-37 的 ExpertBindings、app/backend/src/application/workspaces/ports.py:52-55 的 WorkspaceRuntimeBindings，方法是完全相同的 validate_binding / validate_reasoning_level。
- 影响：同一个 seam 被拆成三个名字，Provider 校验规则变化要改三处 port 和对应 adapter；composition 实际只注入一个 ProviderBindingAdapter（app/backend/src/composition/services.py:69），类型层却假装有三个能力。架构门禁没有报错，因为当前检查器按 import 边而非同形 Protocol 判断。
- 建议：在 application/providers 或 application/ports 定义唯一的 ProviderBindings；Conversation/Expert/Workspace 用例共同依赖它。

## 中（硬性规范或明确的判断项）

### M-1 运行配置 patch 字段形成 Data Clumps，并造成 Shotgun Surgery

- 标准：Fowler Data Clumps / Shotgun Surgery；docs/architecture/module-design.md:48 的 port 聚合原则。
- 证据：同一组 provider_id、provider_id_set/provider_set、model、thinking、thinking_set、reasoning_level、reasoning_level_set 依次出现在 app/backend/src/schemas.py:51-57 和 74-80、app/backend/src/application/workspaces/ports.py:30-43、app/backend/src/application/experts/ports.py:14-27、app/backend/src/application/workspaces/use_cases.py:95-137、app/backend/src/application/experts/use_cases.py:45-77、app/backend/src/composition/adapters.py:74-103、app/backend/src/store.py:161-203 和 app/backend/src/persistence/repositories/expert.py:24-37。
- 影响：新增一个可 patch 字段要跨 schema、route、use case、port、adapter、store、repository 七层修改；布尔 set 标志表达“字段是否出现”，既冗长又容易被漏传。
- 建议：定义 RuntimeConfigPatch（含显式字段存在性，例如 sentinel 或 Pydantic model_fields_set 映射），应用层只接收一个命令对象；各 adapter 不再重复展开。

### M-2 Expert 与 Workspace 的绑定回退/校验逻辑重复

- 标准：Fowler Duplicated Code。
- 证据：app/backend/src/application/experts/use_cases.py:54-80 与 app/backend/src/application/workspaces/use_cases.py:107-137 都计算 next_provider、next_model、next_level/reasoning，再依次调用 validate_binding、validate_reasoning_level。只有“当前对象来源”不同，逻辑形状相同。
- 影响：两处对“provider 清空时使用 default_model”“provider 为空时跳过 reasoning 校验”的边界很容易分叉；当前 Expert 与 WRC 的更新语义已经略有差异。
- 建议：抽取一个无状态 resolve_runtime_binding(current, patch, default_model) 校验/解析函数，由两个用例共享。

### M-3 backup.py 同时承担 manifest、schema、所有权、Home hash、恢复和迁移基线

- 标准：Fowler Divergent Change；docs/architecture/module-design.md:17 反对浅模块和按字段堆接口。
- 证据：app/backend/src/backup.py 已增长到 1421 行、41 个函数；同一文件内包含 _schema_metadata（229）、_ownership_metadata（290）、_baseline_metadata（648）、_write_manifest/_read_manifest（849/863）、_validate_contents/verify_backup（979/1011）、restore_backup（1274）和 create_migration_baseline（1363）。这些功能分别因 schema、所有权规则、manifest 契约、恢复策略或迁移证据变化而修改。
- 影响：任意一个关注点变化都要改同一个大文件，review 范围和回归面被放大；本次 776 行变更已经使该文件成为 diff 的集中风险点。
- 建议：至少拆成 manifest/backup、baseline、restore 三个模块；迁移基线可以留在独立模块，而不是继续扩张 backup.py。

### M-4 WorkspaceRepository 反向承担 ExpertRecord 的读写

- 标准：Fowler Feature Envy / Divergent Change；module-design 的“按能力/所有权聚合”判断。
- 证据：app/backend/src/persistence/repositories/workspace.py:111-145 同时查询 ExpertRecord、更新 ExpertRecord，并更新 WorkspaceRuntimeConfigRecord；项目已有独立的 app/backend/src/persistence/repositories/expert.py。
- 影响：Workspace 仓储因 Expert/provider 规则变化而修改；Expert 的持久化规则出现了两个所有者。当前用同一 session 保证事务是合理的，但实现位置不应落在 WorkspaceRepository。
- 建议：把 Expert 相关查询/更新移入 ExpertRepository，或新增 RuntimeBindingRepository 统一处理跨 WRC/Expert 的 provider 解绑；调用方仍共享同一事务。

### M-5 runtime_identity 文档字符串描述已不存在的旧 Profile 补建路径

- 标准：docs/style-guide.md:21 要求修改行为、数据或边界时同步更新注释，过时注释直接修正或删除。
- 证据：app/backend/src/persistence/runtime_identity.py:3-5 声称“冻结的旧 agent_profiles 仅用于迁移期默认运行配置补建”，但该模块全文没有 agent_profiles 查询；默认配置由 ensure_workspace_runtime_config 创建 WRC。
- 影响：维护者会误以为 resolver 仍依赖旧表，和 ADR-0030/当前代码的实际事实相反。
- 建议：改为“旧 agent_profiles 只存在于 0001–0017 历史迁移；本模块只解析 WRC/Expert”。

### M-6 源码注释含 U+FFFD 替换字符

- 标准：docs/style-guide.md:10 要求注释使用完整、简洁的中文；CONTRIBUTING.md:107 要求文本文件统一 LF，仓库文本完整性是提交前检查的一部分。
- 证据：app/backend/src/workspaces.py:153 的注释以 U+FFFD 结尾：失败补偿必须显式上报，不能静默吞掉。这是本次 diff 引入的实际损坏字符，不是终端显示问题。
- 影响：注释语义被截断，说明生成/编辑链路曾写入无效 UTF-8；同批次其他文本文件未发现 U+FFFD 或 CRLF。
- 建议：改为完整句子“不能静默吞掉”，并检查产生该字符的生成/编辑流程。

### M-7 迁移测试使用中文自然语言 message 作为断言

- 标准：docs/testing/README.md:159 要求错误响应稳定，避免只断言包含某段自然语言 message。
- 证据：app/backend/tests/test_h2_ticket04_runtime_data.py:601、626、629、671、706、731、736、935 使用 match="复制后"、“无 journal”、“符号链接”、“旧 Agent Home 缺失”、“运行目录初始化失败”等；对应生产异常 runtime_homes.py:29-32 与 runtime_data_migration.py:61-68 只提供中文 reason/message，没有稳定错误码。
- 影响：文案调整会让回归测试无意义地失败；调用方也无法按稳定 code 分支。
- 建议：为 RuntimeHomeError/RuntimeDataMigrationError 增加稳定 code，测试断言 code；自然语言只作为展示文本。

### M-8 模块 overview 仍把“默认专家播种”写成 WorkspaceService 职责

- 标准：docs/README.md:124 要求发现文档与代码不一致时修正文档；docs/README.md:120 要求实现状态以代码/契约为准。
- 证据：docs/modules/agent-workbench/overview.md:288 仍写“WorkspaceService ... 默认专家播种”，但本分支已改为 ensure_workspace_runtime_config 创建 WorkspaceRuntimeConfig；同文档第 8 行又宣称已删除 Profile/default 中间层。
- 影响：文档同时描述两种互斥的启动模型；后续维护者可能恢复旧 Profile 播种。
- 建议：改为“默认 WorkspaceRuntimeConfig 播种”，并检查同文件第 99 行旧的 agents/<profile-id> 上下文图是否也应同步。

## 低（判断项）

### L-1 effective_expert 返回无类型 SimpleNamespace

- 标准：Fowler Mysterious Name / Primitive Obsession；module-design 对 application 显式 views DTO 的要求（docs/architecture/module-design.md:13、17）。
- 证据：app/backend/src/application/runs/expert.py:6-23 返回 SimpleNamespace，没有返回类型注解；字段 workspace 实际是 working_root，id 实际是 runtime_id，且用 getattr 给 runtime_revision/a2ui_enabled 兜底。application/runs/ports.py:9-22 已有 RuntimeExpertView Protocol。
- 影响：调用方无法从类型知道字段含义；SimpleNamespace 可以静默缺字段，直到运行期才报错。
- 建议：改成显式的 frozen dataclass 或实现 RuntimeExpertView 的小值对象，去掉 getattr 兜底。

### L-2 迁移 revision 字面量在 main 与 contract_gate 重复出现

- 标准：Fowler Primitive Obsession / Duplicated Code；docs/style-guide.md:37 要求程序化判断使用稳定标识。
- 证据：app/backend/src/main.py:80-84 直接比较 "0017_h2_rewrite_history_ownership" 与 "0018_h2_contract_cleanup"；contract_gate.py:34-35 又各自定义 REVISION_0017/REVISION_0018；0016/0017/0018 迁移文件各自再声明同一字符串。字符串字典序比较也把“版本时间线”当成了普通文本。
- 影响：未来新增 revision 或重命名时容易漏改；字典序不等于迁移顺序的语义没有被类型表达。
- 建议：集中定义 Alembic revision 常量/枚举，main 复用 contract_gate 常量，并提供按有序 revision 列表比较的助手。

### L-3 contract CLI 的 --apply 只捕获 ContractGateError

- 标准：docs/style-guide.md:37 要求程序化错误使用稳定标识，CLI 入口应保持稳定失败输出。
- 证据：scripts/h2_contract_apply.py:73-77 只捕获 ContractGateError；apply_contract_upgrade 还会触发 RuntimeDataMigrationError、LegacyHomeCleanupError、BackupError 或 SQLAlchemy 异常，这些会直接打印 traceback。--prepare 分支（57-63）则捕获 Exception 并输出 JSON，两个分支错误契约不一致。
- 影响：自动化脚本无法稳定解析 --apply 失败；同一命令两种错误格式。
- 建议：在 CLI 边界统一捕获可预期异常并输出 {status, code, message}；未知异常保留 traceback 但返回非零。

## 未发现的问题（已核对）

- Python 架构边界：internal architecture gate 通过，未发现 application → persistence/runtime/adapter、api → records、shared → domain 等新增反向依赖；新增运行时模块被正确列入 persistence/shared policy。
- OpenAPI/TypeScript 生成物：导出的 OpenAPI 与快照相等，重新生成的 workbench-api.ts 与提交版本无差异。
- 注释语言：新增 Python 文件未发现英文注释或英文 docstring；仓库文本未发现 CRLF。
- HTTP 契约：/profiles 已从 OpenAPI 移除，Expert/Workspace runtime-config 路由由 FastAPI 事实源生成。

## 统计

| 严重度 | 数量 | 条目 |
| --- | --- | --- |
| 高（硬性） | 3 | H-1、H-2、H-3 |
| 中 | 8 | M-1 至 M-8 |
| 低（判断项） | 3 | L-1、L-2、L-3 |
| 合计 | 14 | — |
