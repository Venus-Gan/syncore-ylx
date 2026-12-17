# H2 Expert 迁移代码地图（只读探索）

> 基线：feat/agent-workbench-h2-expert-migration @ c63ab91。只记录现状与阅读入口，不代表迁移已实施。所有路径均为仓库相对路径。

## 0. 先看结论

1. 当前真实前端是 app/frontend，不是 apps/desktop/frontend（后者只有占位文件）。H2 的 UI、Playwright 和生成类型消费都应以 app/frontend 为准。
2. AgentProfileRecord 同时承担两种语义：Workspace 主 Agent 默认执行配置（kind=default）和用户专家定义（kind=expert）。目标不是把表改名，而是拆成 workspace_runtime_configs 与 experts 两张不同形状的表。
3. 恢复链的真正身份 seam 是 store.get_profile(run.runtime_id)，不是 conversation.profile_id。改写 runs.runtime_id、迁走 default Profile 后，没有兼容解析器会直接导致历史 Run 无法恢复。
4. Runtime memory namespace 由 sha256(runtime_id)[:24] 派生。新 Expert ID 会得到新 namespace；只复制 .octop/memory.sqlite 文件而不迁移 namespace 表，新 runtime 读不到旧长期记忆。
5. 当前备份白名单只有 6 张表，且不要求 artifacts；备份也不覆盖 memory/Artifact 文件。H2 验收要求历史 Artifact 可读、memory 恢复和备份恢复，不能把现有 manifest 误当成全量运行数据备份。

## 1. 数据模型、迁移链与 Store seam

### 1.1 当前表结构

核心文件：app/backend/src/db_models.py。

| 记录 | 表 | 关键事实 |
| --- | --- | --- |
| WorkspaceRecord | workspaces | 用户 Workspace 根路径、归档状态；profiles relationship 指向 AgentProfileRecord。 |
| AgentProfileRecord | agent_profiles | workspace_id 必填 FK；kind=default 每个 Workspace 最多一条（部分唯一索引）；agent_home 必填；有 model/provider_id/thinking/reasoning_level/runtime_revision。workspace 是派生 root_path 的 Python property。 |
| ConversationRecord | conversations | 只有 profile_id FK；workspace_id 是 Python property，经 profile.workspace_id 推导；不存在独立 Workspace/Expert 所有权列。 |
| RunRecord | runs | workspace_id、runtime_id 是可空字符串快照，不是 FK；另有 provider/model/thinking/reasoning/runtime_revision/config_hash/a2ui 快照。 |
| ArtifactRecord | artifacts | profile_id 必填 FK；run_id FK；root_kind 为 workspace 或 agent_home；保存相对路径、size、content_hash。 |
| MessageRecord / A2UIMessageRecord | messages / a2ui_messages | 通过 conversation_id、run_id 关联，不直接带 Profile。 |
| ApprovalRecord / RunEventRecord | approvals / run_events | 按 Run/Conversation 关联，历史恢复与备份也要保留。 |
| WorkspaceRetentionRecord | workspace_retention_records | 删除 Workspace 时保留 Agent Home 诊断信息；仍带 profile_id。 |

关键阅读位置：

- app/backend/src/db_models.py:122：AgentProfileRecord 及 default 唯一索引。
- app/backend/src/db_models.py:158：ConversationRecord.profile_id 与派生 workspace_id property。
- app/backend/src/db_models.py:192：RunRecord.runtime_id 快照。
- app/backend/src/db_models.py:247：ArtifactRecord.profile_id 与 root_kind。

### 1.2 Alembic 迁移链

当前 head 是 0015_reasoning_level。迁移入口：

- app/backend/src/migrations_runner.py：run_migrations(database_url, revision="head")、downgrade_migrations。
- app/backend/src/main.py:70：应用启动时自动执行 run_migrations，随后立即 ensure_bootstrap。
- app/backend/migrations/versions/：0001–0015。

| 版本 | 对本迁移有意义的内容 |
| --- | --- |
| 0001_initial | 初始 agent_profiles/conversations/runs/messages/a2ui_messages/artifacts/run_events；Conversation/Artifact 一开始就绑定 Profile。 |
| 0002_workspaces | 建 workspaces，把旧 workspace 字符串拆成 Workspace；为 Profile 加 workspace_id/kind/agent_home；按 Workspace 选第一条为 default，其余 expert；重建 agent_profiles。 |
| 0005_conversation_model | Conversation 增加 provider/model/thinking 请求级覆盖。 |
| 0006_run_runtime_snapshot | Run 增加 workspace_id/runtime_id 与执行快照；从 Conversation+Profile 回填；专门测试覆盖 0005→head。 |
| 0010_g2b_tools_artifacts | Artifact 增加 root_kind/content_hash，补齐工具产物模型。 |
| 0011_g3b_deletion_retention | 删除/保留相关表与字段。 |
| 0013_provider_model_capabilities | Provider/model 能力字段。 |
| 0014_workspace_conversation_archive | Workspace/Conversation 归档字段。 |
| 0015_reasoning_level | Profile、Conversation、Run 增加 reasoning_level。 |

实现 H2 时应新增 0016 及后续版本；不要修改已发布迁移的历史语义。0002 已经证明本项目会在 Alembic 中做数据回填和 SQLite 表重建，但 H2 的文件复制不能照搬成同一个不可回滚步骤。

### 1.3 Store 与 repository seam

现状有两套并存入口，H2 会同时踩到：

1. WorkbenchStore facade：app/backend/src/store.py。
   - 公开方法稳定，内部委托 persistence/repositories/*。
   - ensure_bootstrap 会遍历所有活跃 Workspace，缺 default Profile 就创建；再确保当前 Workspace 有 default Conversation（store.py:98）。
   - default_profile_for_workspace、list_profiles、get_profile 是 Profile 语义入口。
   - update_profile 只在 name/prompt 变化时增加 runtime_revision；model/thinking/reasoning 变化不增加（store.py:212）。
   - create_run 的默认快照把 runtime_id 设为 conversation.profile_id，workspace 也从 Conversation property 推导（store.py:249）。
   - snapshot 按 conversation.profile_id 取 Profile，并按 profile_id 取 Artifact（store.py:469）。
2. WorkspaceService：app/backend/src/workspaces.py。
   - 面向 API 的 Workspace 生命周期，独立于 WorkspaceRepository。
   - create_default_profile 在创建 Workspace 时创建 default Profile 和 agents/<id>（workspaces.py:35）。
   - archive/delete_host/conversation_ids_for_workspace 通过 Profile 关联 Conversation/Run；delete_host 会删 Profile/Artifact 并返回 Home 路径（workspaces.py:156、:218）。
   - delete_agent_homes 只允许删除 data_dir/agents 下的目录（workspaces.py:324）。

Repository 文件：

- persistence/repositories/workspace.py：Profile 查询、default Profile、Provider 引用、revision bump。
- persistence/repositories/conversation.py：创建 Conversation 必须传 profile_id；列表通过 Conversation→AgentProfile→Workspace JOIN 过滤。
- persistence/repositories/artifact.py：保存/按 Profile 列表 Artifact。
- persistence/repositories/run.py：Run 查询、活动 Run、Provider 引用；恢复入口另有 application/runs/loop.py。

高信号坑：ConversationRecord.workspace_id 现在是 property；新增真实列时必须删掉 property，否则同名映射冲突。AgentProfileRecord.workspace property 同样会被新模型打破。store.ensure_bootstrap 和 WorkspaceService.create 是两条 default Profile 创建路径，不能只改一条。

## 2. Agent Home、runtime_id、memory namespace 与恢复路径

### 2.1 当前目录布局

- 数据根：config.py 的 data_dir，默认 ~/.syncore-ylx，可由 SYNCore_DATA_DIR 覆盖；Host DB 默认 <data_dir>/workbench.db。
- Agent Home：<data_dir>/agents/<profile_id>。
  - 创建位置：store.py:118、workspaces.py:50，以及旧数据导入脚本。
  - 权限：mkdir(mode=0o700) + chmod 0700。
- 实际开发数据样本（app/backend/agents/<id>）显示 Home 顶层有 AGENTS.md/BOOTSTRAP.md/MEMORY.md/USER.md/PROACTIVE.md，.octop/ 下有 memory.sqlite、agents/、sessions/、_builtin_skills/。_builtin_skills 是随包生成的大体量目录（大量 Markdown/模板/脚本），不能无脑纳入迁移 hash 和复制清单。

### 2.2 runtime_id 与 namespace

- RuntimeRequest：app/backend/src/runtime_request.py:9。
- runtime_memory_namespace(runtime_id) = "syncore_" + sha256(runtime_id)[:24]：runtime_request.py:88。
- AgentFactory.agent_config 把 workspace_dir 设为 request.agent_home，name=request.runtime_id，system_files_path=".octop"，memory_namespace 用上面的 hash（runtime/octop/agent_factory.py:52）。
- ProviderModelAssembly.build_request 也把 runtime_id 固定为 profile.id，把 agent_home 固定为 profile.agent_home，并把 namespace 写进 config_hash（runtime/octop/provider_assembly.py:133）。

实测内部结构：样本 .octop/memory.sqlite 同时含：

- 通用 LangGraph 表：checkpoints、writes。checkpoints.thread_id 是 Conversation ID，样本 checkpoint_ns 为空；metadata JSON 里仍记录旧 agent_id。
- 按 namespace 前缀的 memory 表：syncore_<sha24>_meta/atoms/episodes/...。
- 样本中 checkpoints 与 namespace 表在同一个 memory.sqlite，不存在必然独立的 checkpoints.sqlite；CheckpointStore 同时尝试 checkpoints.sqlite 和 memory.sqlite（runtime/octop/checkpoints.py:25）。

因此 04 的“复制 checkpoint/memory”不能只是 shutil.copytree：

1. checkpoint 行按 Conversation thread 保留，可直接随库复制；
2. 长期 memory 表必须按旧 runtime_id→新 runtime_id 重新映射表名前缀（或把行导入新 namespace），否则新 runtime 看到空 memory；
3. checkpoints.metadata.agent_id/旧 ID 需要校验或回填，确保恢复时不被旧身份误导；
4. 旧库保留，复制失败不能覆盖旧数据。

### 2.3 恢复路径实际读什么

- Run admission：application/runs/loop.py:117。
  - run = get_run(run_id)
  - profile = store.get_profile(run.runtime_id)
  - runtime.request_from_run(run, profile)
- RuntimeRequest.from_run 用 run.runtime_id or profile.id 作为 identity，profile.agent_home 作为 Home，run.model/thinking/reasoning/provider 作为执行快照（runtime_request.py:59）。
- 因此恢复既不读 Conversation.profile_id，也不保存 per-run Agent Home。runs.runtime_id 必须始终能被 get_profile 解析到带正确 agent_home 的记录。
- Artifact 下载：artifacts.py:120。
  - root_kind=workspace → run.workspace_id 找 Workspace 根。
  - 否则 profile_id = run.runtime_id or record.profile_id，再 store.get_profile(profile_id).agent_home。
  - 所以重写 runtime_id 后，新 Expert Home 必须包含旧 Artifact 文件；只迁 checkpoint/memory 不够。
- 删除 Conversation 的 checkpoint：runtime/octop/adapter.py:174，未加载 Runtime 时按 profile.agent_home 打开 SQLite 删除 thread。

domain/ownership.py 已定义 RuntimeScope（workspace/expert/workspace_expert）和 memory namespace 的语义，但主执行链目前仍用 profile.id + runtime_memory_namespace，没有接入 RuntimeScope。04/07 若接入，需要显式改 RuntimeRequest/AgentFactory/ProviderModelAssembly，否则测试会误以为 scope 已生效。

## 3. API、Bootstrap、DTO 与前端调用链

### 3.1 后端调用链

| 入口 | 路由 | 应用层 | 结果/DTO |
| --- | --- | --- | --- |
| Bootstrap | api/routes/system.py:23 GET /api/workbench/bootstrap | application/workbench/use_cases.py:29 | BootstrapResponse，含 profiles、conversations、snapshot。 |
| Profile 列表 | api/routes/profiles.py:11 GET /api/workbench/profiles | ProfileQueries.list | list[ProfileDTO]。 |
| Profile 更新 | api/routes/profiles.py:16 PATCH /api/workbench/profiles/{id} | ProfileCommands.update | ProfileDTO；活动 Run 冲突在 Store 层。 |
| Workspace | api/routes/workspaces.py | WorkspaceCommands/Queries | WorkspaceDTO；没有 runtime-config 路由。 |
| Conversation | api/routes/conversations.py:24 | ConversationQueries/Commands | ConversationDTO；查询参数仍叫 profile_id。 |
| Snapshot | api/routes/conversations.py:78 | ConversationQueries.snapshot | ConversationSnapshot，含单数 profile: ProfileDTO。 |
| Artifact | api/routes/artifacts.py:11 | ArtifactDownloads.download | FileResponse。 |

组合根：

- api/__init__.py 按固定顺序注册 routers；删除 Profile 路由要同时移除这里，否则 OpenAPI 仍会有路径。
- api/dependencies.py 只暴露 ApplicationServices。
- composition/services.py 组装 ProfileQueries/ProfileCommands/BootstrapQueries/...。
- composition/adapters.py 把 Store record 适配成 application view；composition/records.py 做 record→view 映射。
- application/views.py 的 ProfileView 同时被 Bootstrap、Snapshot、runtime profile 复用。

### 3.2 DTO 现状与缺口

- schemas.py:33 ProfileDTO：含 id/workspace_id/kind/name/model/provider_id/thinking/reasoning_level/prompt/workspace/agent_home/timestamps，不含 runtime_revision。ticket 05 的 revision 需要新 DTO 字段。
- schemas.py:50 ProfileUpdate：name/prompt/provider/model/thinking/reasoning，不含 revision、不含显式“是否设置”的独立模型；靠 model_fields_set。
- schemas.py:59 ConversationDTO：profile_id 是必填字段；没有 expert_owner_id 或真实 workspace_id 所有权语义。
- schemas.py:286 ArtifactDTO：profile_id 必填；未来需要 Expert/Workspace 所有者表达。
- schemas.py:345 ConversationSnapshot：单数 profile 是前端唯一直接读取的 owner 字段。
- schemas.py:358 BootstrapResponse：profiles 是列表，App/Sidebar 依赖它。
- ProfileDTO 与 ProfileView 有重复字段；profile_view.py 还有一个兼容的 effective_profile。

### 3.3 前端调用链

实际源码在 app/frontend/src：

- api/client.ts:130：bootstrap()。
- api/client.ts:235：updateProfile(profileId, ...) 指向 /profiles/{id}，但全仓库 UI 没有调用点；属于“客户端方法存在、入口未接”的现状。
- api/types.ts：类型全部来自 @syncore-ylx/contracts 生成的 components['schemas']。
- app/App.tsx:100 起加载 Bootstrap；:349 找当前 Workspace 的 default Profile，作为 provider/model/thinking/reasoning 回退；:894 把 bootstrap.profiles 传给 Sidebar。
- app/Sidebar.tsx:447 找 active default Profile，:815 只用于显示 current model。
- app/SettingsPage.tsx 当前只有 providers 与 appearance 两节；没有普通 Workspace runtime config 或 Expert 管理入口。ticket 05 的“现有设置入口切到该 API”需要先定义/新增入口，不能假设已有表单。
- app/conversationStore.ts:217 在收到 artifact.available 时用 entry.snapshot.profile.id 填 Artifact DTO；Snapshot owner DTO 变化会影响这里。
- features/conversation/ConversationRow、Sidebar 和测试只消费 profile_id 作为数据字段，未直接显示 Profile 名称。

### 3.4 契约生成

- 事实源：FastAPI + packages/contracts/openapi/workbench-openapi.json。
- 生成器：scripts/generate-contracts.mjs，先运行 app/backend/scripts/export_openapi.py，再用 openapi-typescript 生成 packages/typescript/types/workbench-api.ts，同时生成 SSE 类型。
- 当前生成物明确包含 /api/workbench/profiles、ProfileDTO、ProfileUpdate；CI 会重新生成并 git diff --exit-code，所以 07/08 必须同批提交 OpenAPI 与 TS。
- 前端 api/types.ts 只消费 components；不会自动保证 runtime 路径或路由调用已切换。

## 4. 备份、manifest、verify/restore seam

核心文件：app/backend/src/backup.py。

### 4.1 当前 REQUIRED_TABLES 与 manifest

REQUIRED_TABLES（backup.py:38）只有：

workspaces, agent_profiles, conversations, runs, messages, run_events

不含 artifacts、a2ui_messages、approvals、provider_accounts。当前 manifest 主要字段：

- format / format_version=1 / backup_id / created_at
- source.database_filename
- checkpoint：源 SQLite 的 journal_mode、page_count、wal checkpoint、sidecar 状态
- database：host.sqlite3 的 filename/size/sha256/schema
- octop_checkpoints：显式传入的 checkpoint DB 列表及 schema/hash
- coverage：host_database=true、显式 checkpoint 列表、octop_memory=false、artifact_files=false
- artifacts：每个备份文件的 size/sha256
- manifest_sha256 自摘要

_schema_metadata 还记录 alembic_version、schema/user_version、tables、missing_tables、key_table_counts、run_statuses、active_runs、integrity_check、foreign_key_violations（backup.py:203）。

### 4.2 verify / restore

- verify_backup（backup.py:434）：校验 manifest 自摘要、路径/文件名、artifact hash/size、SQLite integrity_check、foreign_key_check、required tables、Run 状态合法性；只读。
- restore_backup（backup.py:616）：只恢复到全新临时目录或调用方指定的全新目录，拒绝覆盖已有目标；复制 Host DB 后重新校验；_recover_active_runs 在副本里把活动 Run 改成 interrupted，取消 pending approvals；不写回 Host DB。
- remove_restore 清理临时目录。
- 备份是 SQLite Online Backup API，允许 WAL 并发写；源库/目标库都有 busy timeout。

### 4.3 现有测试夹具

app/backend/tests/test_backup.py：

- _host_database：临时 DB + run_migrations + WorkbenchStore.ensure_default。
- _make_running_run：创建 Run 并置 running，验证恢复后 interrupted。
- _resign_manifest / _refresh_database_artifact：测试先篡改备份，再重新签 manifest，专门验证 verify 的 fail-closed。
- 覆盖：正常备份/恢复、重复目录、目标不覆盖、损坏 hash/manifest、路径逃逸、凭据文件混入、并发写、显式 checkpoint、外键违规、缺表。
- 当前断言硬编码 alembic_version == "0015_reasoning_level"（test_backup.py:80），新 head 必然要更新。

### 4.4 备份相关坑

1. 06 改白名单后，旧的 1 版备份无法通过新代码 verify（新表不存在）；需要明确“旧备份只用于旧版本恢复”还是做 manifest/表清单兼容。不要静默接受缺表。
2. manifest 当前不记录 runtime_id 映射或运行数据文件 hash；01 的基线报告若要求这些，要么新增 manifest 字段并升 format_version，要么把文件基线放在独立报告，不要伪造“备份全量”。
3. 恢复只覆盖 Host DB，不恢复 Agent Home/checkpoint/memory。06 验收里的 checkpoint/memory 恢复必须另外实现/演练，不能只断言 restore_backup 成功。
4. 备份白名单若遗漏 artifacts，恢复后 Artifact 元数据或可读性无法被 verify 门禁覆盖；当前 6 张表已经存在这个缺口。
5. verify_backup 的 missing_key_tables 是硬失败，新增表时同步更新测试与 Runbook。

## 5. 测试入口、命令与可复用模式

### 5.1 命令

后端（工作目录 app/backend）：

uv run --no-sync --frozen pytest
uv run --no-sync --frozen pytest tests/test_backup.py
uv run --no-sync --frozen ruff check src tests scripts migrations
uv run --no-sync --frozen ruff format --check src tests scripts migrations

前端（仓库根或 app/frontend）：

pnpm --filter @syncore-ylx/web typecheck
pnpm --filter @syncore-ylx/web test          # Vitest
pnpm --filter @syncore-ylx/web build
pnpm --filter @syncore-ylx/web exec playwright test
pnpm generate:contracts

契约：

cd packages/contracts && uv run --group dev pytest

架构门禁：

cd apps/cli
uv run --extra dev python ../../scripts/check_boundaries.py
uv run --extra dev python ../../scripts/check_internal_architecture.py

CI 的实际命令见 .github/workflows/checks.yml：文档检查、contracts pytest、CLI pytest + 架构边界、workspace 后端 ruff/pytest、前端 typecheck/vitest/build、契约再生成 + git diff、Playwright。

### 5.2 旧库升级测试模式

最可复用的模式在 app/backend/tests/test_store_and_migrations.py：

1. run_migrations(database_url, "0001_initial") 或 "0005_conversation_model" 停在旧版本；
2. 用原生 sqlite3 直接插入旧 agent_profiles/conversations/runs 和 Workspace 数据；
3. run_migrations(database_url) 升到 head；
4. 通过 WorkbenchStore 或 create_app 的应用边界读取历史数据。

已有样例：

- 0001 Profile 回填 Workspace：test_legacy_0001_profile_is_backfilled_into_a_workspace。
- 0001 多 Profile 保留一条 default：test_legacy_multiple_profiles_keep_one_default_per_workspace。
- 0005→head Run 快照回填且可重复：test_g1_runtime_isolation.py:287。

应用边界：

- tests/conftest.py 的 client fixture：create_app(Settings(runtime="fake", ...)) + authorized_client 读取 /api/workbench/local-token 并加 X-Syncore-Token。
- test_g3c_process_recovery.py 用真实子进程崩溃、重启 Host、从 API 读 Run，是历史 Run 恢复最贴近用户的现有模式。
- test_g1_runtime_isolation.py 有 RecordingManager，可断言构造出的 HarnessAgentConfig 的 workspace_dir/name/memory_namespace，但 FakeRuntime 不读取 SQLite checkpoint/memory；要验证真实文件解析，应使用 SQLite 直读 + Octop manager stub 或真实 Octop 恢复路径。

### 5.3 Playwright 旧库升级 seam

- app/frontend/playwright.config.ts 启动两个 webServer：app/scripts/run_backend_for_e2e.py 和 Vite；默认使用临时数据根。
- run_backend_for_e2e.py 设置 SYNCore_RUNTIME=fake、SYNCore_DATA_DIR=<tmp>/data、SYNCore_WORKSPACE_DIR=<tmp>/workspace、file secret store，并调用 create_app；启动时会自动迁移。
- 它支持 SYNCore_E2E_DATA_DIR 和 SYNCore_E2E_WORKSPACE_DIR 覆盖。可预先在指定数据根放旧版 workbench.db，再启动 Playwright，观察真实浏览器升级路径；这是最省改动的 E2E 旧库夹具。
- E2E fixtures 统一从真实 /api/workbench/local-token 取 token，默认经 Vite proxy；SYNCORE_E2E_DIRECT_BACKEND=1 才直连。
- 现有 E2E 有 management.spec.ts:143 断言 bound.snapshot.profile.model；Snapshot DTO 改名/拆分时必须同批修改。
- apps/desktop/frontend/tests 是空占位，不要在那里找 H2 UI 测试。

## 6. 按 ticket 的阅读入口、冲突面与坑

### 01 建立迁移前基线、备份与恢复闸门

阅读入口：

- backup.py（REQUIRED_TABLES、manifest、verify、restore）。
- tests/test_backup.py。
- docs/runbooks/database-migrations.md（当前写“Python API 已提供、ylx db 未注册”）。
- docs/specs/local-harness/h2-expert-scopes.md:137 E0。

最可能冲突：

- backup.py 的 manifest schema/版本与 REQUIRED_TABLES。
- test_backup.py 的 head 断言和 _host_database helper。
- docs/runbooks/database-migrations.md 与模块 history。
- app/backend/tests/test_backup.py 之外的恢复演练入口不存在。

坑：

- 现有 manifest 没有 Agent Home 文件数/hash、旧→新 ID 映射或 memory 覆盖；01 若把这些塞进 backup manifest，要同时改 verify/restore 和格式版本。
- 备份明确不覆盖 memory/Artifact 文件；01 只能“登记限制”，不能声称全量恢复。
- 停写窗口、活动 Run 处理和人工恢复 Runbook 目前没有实现，只有框架文档。
- restore_backup 只写临时副本，不能作为“恢复 Host”的生产入口；不要把它误当原地恢复。

### 02 Expand Expert 与 WorkspaceRuntimeConfig

阅读入口：

- db_models.py。
- 迁移 0001/0002/0006/0015。
- store.py 的 ensure_bootstrap/create_run/update_profile。
- workspaces.py:35 的 create_default_profile。
- persistence/repositories/workspace.py。

最可能冲突：

- db_models.py 新增 ExpertRecord/WorkspaceRuntimeConfigRecord/LegacyProfileExpertMap。
- 新迁移 0016_*；SQLite 表重建与索引。
- WorkspaceRepository/WorkspaceService 的 default Profile 创建。
- ConversationRecord.workspace_id property 与新增列。

坑：

- 不要把 agent_profiles 直接 rename 成 experts：目标 Expert 没有强制 workspace_id，且不能保留 per-workspace default 唯一索引；default 必须进 workspace_runtime_configs。
- 旧 default 的 runtime_id 必须保留；用户 Expert 必须分配新 ID，不能复用旧 Profile ID。
- 活跃 Workspace 启动时 ensure_bootstrap 会自动补 default Profile；迁移期间若它仍写旧表，会形成“迁移完成后又长出一条旧记录”的双写。
- 重复执行防护不能只依赖 Alembic 版本号：数据回填要有唯一键/幂等或迁移日志；Alembic 版本已到 head 后不会再执行同一 upgrade。
- ConversationRecord.workspace_id 是 property，直接新增同名列会冲突；要一次性改 ownership 读模型。
- default 唯一索引 uq_default_profile_per_workspace 不要带到 experts；新 WRC 用 workspace_id 唯一约束。

### 03 重写历史所有权、Artifact 归属与 Run 身份

阅读入口：

- application/runs/loop.py:117。
- runtime_request.py:59。
- artifacts.py:120。
- store.py:249/469。
- persistence/repositories/conversation.py、workspace.py、artifact.py。
- workspaces.py 的 archive/delete。

最可能冲突：

- Conversation/Artifact 新所有权列与 DTO。
- Run runtime_id 重写。
- get_profile 解析器（必须同时支持新 Expert ID 和 default 旧 runtime_id）。
- ConversationRepository 的 Profile JOIN 和 profile_id 过滤。
- Provider 引用检查。

坑：

- 恢复链读 store.get_profile(run.runtime_id)；只改 Run 行不改 Store 解析，历史 Run 会 404 或读到错误 Home。
- default Run 的 runtime_id 保持不变，但 default Profile 已不是运行表；必须能从 workspace_runtime_configs 按旧 runtime_id 解析出配置和 Home。
- Artifact 的 profile_id 是硬 FK；把所有 Artifact 改成 Expert FK 时，default/Workspace Artifact 不能指向不存在的 Expert。SQLite 下需要重建表或新列，不要直接 UPDATE 破坏 FK。
- artifact_root 优先用 run.runtime_id，不是 record.profile_id；重写后必须保证新 Home 含旧 Artifact 文件，否则历史 Artifact 下载会 404。
- Conversation 的 workspace_id 目前经 Profile 推导；新增真实列后，所有列表、归档、删除、Run 快照和前端 conversation.workspace_id 都要切过去。
- “恰好一个所有者”需要 backfill 后校验；现有数据只有 Profile 一条路径，不能只加列不校验空值/双非空。
- WorkspaceService.delete_host 会按 Profile 删除 Artifact；H2 删除 Workspace 不能误删 Expert 的直属 Artifact 或 Home。

### 04 复制运行数据并验证新 Home 恢复

阅读入口：

- runtime/octop/agent_factory.py:52。
- runtime/octop/provider_assembly.py:133。
- runtime/octop/checkpoints.py。
- runtime_request.py:88。
- docs/adr/0018、docs/adr/0027、docs/adr/0028。
- 实际开发 Home 样本：app/backend/agents/（只读观察，不要写入）。

最可能冲突：

- profile.agent_home 的创建位置（store/workspaces/legacy import）。
- runtime_memory_namespace 与 AgentFactory。
- WorkspaceService.delete_agent_homes 只允许 agents/。
- runtime/octop/checkpoints.py 的文件名假设。

坑：

- 新 Expert ID → 新 namespace；整文件复制 memory.sqlite 会保留旧 namespace 表，新 runtime 看不到旧记忆。必须重命名/复制 namespace 表并校验。
- checkpoint 的 thread_id 是 Conversation ID，通常不因 Expert 改名变化；但 metadata.agent_id 和 checkpoint_ns 仍需检查。
- _builtin_skills 体积大且可重建；如果 04 以“文件数/hash 全等”作为门禁，要先定义复制白名单，否则会把大量无关资产纳入迁移和备份演练。
- 新 Expert Home 的 Artifact 文件必须随 Home 迁移；否则 03 的 Artifact 可读性验收失败。
- 只改 agent_home 字符串不改文件，历史 Run 恢复会指向空目录；只复制文件不改 Store 解析，则会读旧目录。
- FakeRuntime 不读 checkpoint/memory，不能单独证明恢复；需要 SQLite 结构/行校验 + 真实 Octop 或受控 manager stub。
- 新目录必须在受控数据根内并 0700；不要跟随 symlink 或把用户 Workspace 当私有 Home。

### 05 普通 Workspace runtime-config 读写切片

阅读入口：

- api/routes/workspaces.py。
- application/workspaces/use_cases.py、ports.py。
- store.update_profile、WorkspaceRepository。
- schemas.ProfileDTO/ProfileUpdate。
- app/frontend/src/app/SettingsPage.tsx、App.tsx、Sidebar.tsx。
- composition/services.py/adapters.py。

最可能冲突：

- 新增 runtime-config 路由和 DTO。
- Workspace 创建/启动时的 default 配置创建。
- Provider 引用检查。
- App/Sidebar 的 default Profile 回退。
- OpenAPI/TS 生成物。

坑：

- 当前 UI 没有普通 Workspace 的 prompt/model 设置页；SettingsPage 只有 providers/appearance。05 需要新增入口或明确放在既有设置页的哪一节，不能假设“切 API”即可。
- 当前 update_profile 只对 name/prompt 增 revision；runtime config 的“允许字段”若包含 provider/model/thinking/reasoning，revision 语义必须重新定义并测试。活动 Run 冲突目前是 profile_busy，新错误码/语义要同步。
- store.ensure_bootstrap 会为每个活跃 Workspace 创建 default Profile，并创建一个默认 Conversation；启动本身就会写数据，旧库升级 E2E 的行数校验要把这个行为算进去。
- Provider 删除检查目前只覆盖 Profile/Conversation/Run；WRC 若引用 provider，必须加入 ProviderReferenceAdapter/Store。
- default 配置不得出现在 experts；Expert API 也不得返回 WRC。两者共享字段但 DTO 要分开。
- ProfileDTO 当前无 runtime_revision，前端无法做乐观并发/显示 revision；05 的 DTO 要补。

### 06 切换备份白名单与恢复链路

阅读入口：

- backup.py:38、:203、:434、:527、:616。
- tests/test_backup.py。
- docs/runbooks/database-migrations.md。

最可能冲突：

- REQUIRED_TABLES、manifest 的 key_table_counts、schema 断言。
- 与 02/03 的新表/新列迁移同批上线。
- 备份测试 helper 的 ensure_default。

坑：

- 只替换 agent_profiles 为 experts 不够：workspace_runtime_configs、映射表、Artifact 所有权表也必须被 verify 覆盖；当前白名单甚至没有 artifacts。
- verify_backup 对旧备份会因缺新表而失败；要么明确旧备份不兼容新校验，要么按 manifest 版本分支，不能静默跳过。
- manifest.format_version=1 与新增字段的关系要明确；只加字段不改版本会让旧代码/新代码都难以判断能力。
- restore_backup 只恢复 Host DB 和显式 checkpoint DB；不要把它当成 Agent Home/memory 恢复。
- 测试中的 alembic_version == "0015_reasoning_level" 会随新 head 失效；不要只改断言而不覆盖新表。
- test_backup 的 _host_database 依赖 ensure_default 创建 Profile；02/05 后该 helper 应改为创建 WRC，否则测试仍在走旧路径。

### 07 Expert API 硬切并移除 /profiles

阅读入口：

- api/routes/profiles.py、api/__init__.py:8。
- schemas.py:33/358、application/workbench/use_cases.py:29。
- app/frontend/src/api/client.ts:129、app/frontend/src/api/types.ts、App.tsx:349/894、Sidebar.tsx:447。
- OpenAPI 快照与生成 TS。
- app/frontend/tests/e2e/management.spec.ts:143。

最可能冲突：

- 路由注册、DTO、Bootstrap、Snapshot、Artifact DTO。
- ConversationDTO.profile_id 必填字段与前端 store。
- /profiles 的测试和 live 脚本。
- 生成契约。

坑：

- 只删除 profiles.py 文件但保留 api/__init__.py 的 include，路由仍可能注册/导入失败；要同批移除并让 OpenAPI 路径消失，测试断言 404。
- Snapshot 的单数 profile 是前端唯一 owner 依赖；改成 Workspace/Expert 所有者时要同时改 conversationStore.ts:217 的 Artifact 归属和所有测试 fixture。
- ConversationSnapshot.profile、BootstrapResponse.profiles、ProfileDTO 是三个不同的兼容面；不要只改其中一个。
- ConversationDTO.profile_id 是 Pydantic 必填，删除/改名前端所有 mock 和 E2E 夹具都会一起失败。
- 07 只切 API，不做 08 的全面命名收敛；可保留内部 Store/Profile 命名，但对外 DTO/路由必须硬切，避免半套兼容。
- api/routes/profiles.py 的 PATCH 是当前唯一专家配置更新入口；删除后必须有等价 Expert PATCH，否则设置能力回退。

### 08 Profile 到 Expert 命名收敛

阅读入口：

- 全仓库 Profile 命中：db_models.py、store.py、workspaces.py、persistence/repositories/*、application/profiles/*、api/routes/profiles.py、composition/*、schemas.py、application/views.py、runtime_request.py、runtime/octop/*、测试与前端 client/types。
- docs/glossary.md、docs/modules/agent-workbench/overview.md、history.md。
- scripts/migrate_legacy_workbench.py（遗留导入脚本仍直接读写 agent_profiles）。

最可能冲突：

- 几乎所有后端模块和测试。
- 架构 baseline（app/backend/architecture-policy.yaml、architecture-baseline.yaml）。
- OpenAPI/TS 生成物和文档链接。

坑：

- 宽重构会掩盖行为变化；07 先固定 API，08 只改名不改行为，避免同一提交既切 DTO 又改运行路径。
- profile_id 在数据库中仍是迁移期旧列；代码改名时只保留 legacy_profile_id 等历史名，不能把旧列一起 rename 掉，否则 09 无法做冻结快照校验。
- application/profiles、ProfileView、profile_view.py 被 Bootstrap/Snapshot/Runtime 共用；改名要一次性改完，不能留两个 port。
- 生成物和测试夹具中的 Profile 名字也要清；CI 契约 diff 和 E2E mock 会暴露残留。
- scripts/migrate_legacy_workbench.py 只支持 0001_initial，直接写 agent_profiles 和 agents/；09 删旧表后它会失效。需要明确迁移到新导入器、冻结为历史脚本，或删除并在 Runbook 说明。
- 文档检查会校验链接/目录生命周期；改名后同步 overview/history/glossary。

### 09 真实运行验收、删除旧结构并关闭 H2

阅读入口：

- docs/adr/0030 第 5/6 节。
- docs/specs/local-harness/h2-expert-scopes.md:248 删除/恢复矩阵与 :260 验收矩阵。
- backup.py、db_models.py、workspaces.py:218。
- test_g3c_process_recovery.py、test_backup.py、Playwright。
- docs/runbooks/database-migrations.md。

最可能冲突：

- 删除 agent_profiles 需要重建所有仍带 FK agent_profiles.id 的表（Conversation/Artifact），并清理 WorkspaceRetentionRecord.profile_id 语义。
- 备份 REQUIRED_TABLES、manifest、恢复测试。
- 删除 agents/<profile-id> 目录的安全边界。
- 旧导入脚本/旧映射表。
- 历史 Run 的 runtime_id 解析。

坑：

- 09 不能在 04/07/08 验收前删除旧结构；删除后只能依赖备份恢复，不能自动回滚。
- SQLite 删表前要处理 FK、索引、触发器和旧数据；直接 DROP TABLE agent_profiles 会被外键或遗留查询破坏。
- 删除旧 Agent Home 必须仅限数据根内、校验路径、拒绝 symlink；WorkspaceService.delete_agent_homes 现在只认 agents/，新 experts/ 需要独立安全实现。
- 旧 mapping 表删除后，任何仍按 legacy_profile_id 查 Run/Artifact 的读模型会断；先全局消除引用。
- 旧 API 404 不只是前端不调用；要验证 OpenAPI 无路径、路由无注册、生成 TS 无 ProfileDTO、E2E 无 /profiles 请求。
- 历史 Artifact 文件不在备份覆盖范围；删除旧 Home 前必须有单独的 Artifact 迁移/校验证据。
- Playwright 必须覆盖普通 Workspace 和 Expert 入口；现有 E2E 只有 Workspace 工作台，Expert 入口需要新增夹具/页面。

## 7. 横切风险清单

1. 两套 Workspace 服务：WorkspaceService 与 WorkspaceRepository 都会创建/查询 default Profile；H2 要统一到 WRC，不能只改 API 层。
2. 启动即写库：create_app → 迁移 → ensure_bootstrap 会创建 default Profile/Conversation。旧库升级测试和 E2E 行数校验必须考虑。
3. 身份解析优先级：Run 恢复用 run.runtime_id，Artifact 也用 run.runtime_id；Conversation.profile_id 只用于迁移期校验。不要把三者混为同一字段。
4. namespace 不是普通目录：新 runtime_id 改变 sha256[:24] 前缀；memory 迁移必须做表级映射，不能只 copy。
5. Artifact 文件不是 DB 行：备份不覆盖、Home 迁移可能遗漏；历史 Artifact 下载验收必须单独做。
6. SQLite FK/表重建：新增所有权列、删除 agent_profiles、改 Artifact FK 都需要重建表；不要用简单 UPDATE 绕过 FK。
7. 生成物同批：OpenAPI、packages/typescript/types/*、前端 types、E2E mocks、测试夹具必须同批；CI 会 diff。
8. 不要改历史迁移：0001–0015 已发布；新增 0016+，旧库升级测试从旧 revision 起跑。
9. 文件复制不能靠 DB 事务回滚：若在 Alembic 内 copytree，失败可能留下半套文件；需要迁移 journal、幂等重跑/校验和旧数据保留。
10. 空占位目录：apps/desktop/frontend、packages/typescript/api-client 等是占位，不要据此判断 H2 前端或 client 已实现。
