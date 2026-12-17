# H2 Expert 迁移 Spec 轴审查

**审查基线：** `main@16324673967d77e475aa4f06f065bb3da5fb8c6f` → `feat/agent-workbench-h2-expert-migration@b10a189`  
**审查方式：** 读取主 spec、01–09 票、ADR-0030、H2 scopes E0–E4、Runbook 与全部 diff；运行 H2 回归测试；用临时库做了 0017/0018 启动与 retention 值探针。  
**结论：** H2 单元测试和多数迁移行为通过，但“真实 E4 验收 → 人工闸门 → 删除旧结构”的核心顺序没有闭环，且存在可绕过闸门的 Alembic 路径。当前分支不应被标记为已完成真实 H2 出口。

## P0（阻断 H2 出口）

### P0-1 实际 E4/真实 Host 验收未完成，删除出口却已实现

- Spec 要求：真实 Host 边界验收、无 P0/P1 后才删除；`.scratch/h2-expert-migration/spec.md:70`、`:98`；`issues/09-real-acceptance-and-delete-legacy.md:3-5`、`:14-16`；`docs/specs/local-harness/h2-expert-scopes.md:172-174`。
- 证据与实现状态自相矛盾：ADR 明说“验收证据来自 tmp_path 临时数据根与 Fake/受控 Provider，真实用户数据根和真实外部模型未验证”（`docs/adr/0030-h2-expert-naming-and-identity-migration.md:5`）；Runbook 同样写明“尚未在真实用户数据根执行”（`docs/runbooks/h2-expert-migration.md:6`）；验收测试使用 `tmp_path` 与 fake runtime（`app/backend/tests/test_h2_ticket09_acceptance.py:72-143`）。
- 然而 0018 已删除旧表、旧列、旧映射并登记旧 Home 清理（`app/backend/migrations/versions/0018_h2_contract_cleanup.py:324-339`），测试证据还把六项验收直接写成全部 passed（`app/backend/tests/h2_contract_evidence.py:80-84`）。
- 影响：这是对有损迁移的“完成”声明，不是真实恢复能力的证明；一旦旧结构已删除，真实数据根上的失败只能依赖尚未真实验证过的备份恢复。  
- 结论：至少应把 09 标记为“临时数据根已实施、真实 Host/E4 未完成”，在真实恢复演练通过前不得声称 H2 出口完成。

### P0-2 E4 Host 验收在 0018 之前无法执行，验收报告是预先写好的 JSON

- Spec 要求：先做 Host 边界验收、历史恢复和浏览器验收，再做 0018 删除；`.scratch/h2-expert-migration/spec.md:68-74`；`issues/09`:3、14-16。
- 实现把“有旧结构的 0017 库”直接判为需要人工 contract，启动即抛 `h2_contract_approval_required`，不会执行 bootstrap/API（`app/backend/src/main.py:84-94`）。测试也明确断言 0017 启动必须失败（`app/backend/tests/test_h2_ticket09_acceptance.py:173-185`），随后才在 `_apply_with_evidence` 中先应用 0018（同文件 `:146-157`），真正的 API 验收从 `0018` 之后才开始（`:186` 起）。
- 0018 闸门要求先提供 E4 报告（`app/backend/src/contract_gate.py:361-364`）；但测试中的 E4/恢复报告由 helper 直接写成六项全过，没有执行任何对应检查（`app/backend/tests/h2_contract_evidence.py:80-84`）。
- 同时 `_assert_current_database_matches_e0` 要求当前稳定表与 E0 完全一致（`app/backend/src/contract_gate.py:127-138`）。如果真在同一个 0017 数据库上跑浏览器验收，任何新增 Conversation/Message/Run 都会让该检查失败；仓库没有隔离副本或 standalone pre-contract acceptance 模式。
- 影响：闸门实际上只能校验“有六个 passed 字符串的 JSON”，不能证明 E4；这直接违反“验收后才删除”的顺序。修复方向是提供受控的 pre-0018 Host 验收模式，或明确在 E0 副本上验收并把证据与当前库/Home 绑定。

## P1（必须修复或明确阻断）

### P1-1 所谓 E0 备份其实是 0017 迁移后快照，真 E0 v2 被拒绝，且不含旧 Home hash

- Spec 的 E0 定义是迁移前停写、记录当前 schema/行数/旧 runtime_id 映射和旧目录 hash：`h2-expert-scopes.md:141-145`；`spec.md:68`；`issues/01-migration-baseline-backup-recovery.md:3`、`:9-12`。
- 当前闸门却要求 `schema_version == 0017_h2_rewrite_history_ownership`（`app/backend/src/contract_gate.py:210-215`）；基线创建也只支持 0017 之后的新结构（`app/backend/src/backup.py:1371-1377`），迁移前 v2 明确被拒（`app/backend/src/backup.py:878-882`）；Runbook 因此把“E0”重定义为 prepare 后的 0017 快照（`docs/runbooks/h2-expert-migration.md:34-38`、`:288`）。这已经发生在 0016/0017 改写身份、04 复制运行数据之后。
- 此外 `_agent_homes_from_database` 只枚举 WRC 与 experts 的新 Home（`app/backend/src/backup.py:619-633`），完全忽略 `legacy_profile_expert_map.legacy_agent_home`；因此 0017 “E0”不会记录旧 `agents/<profile-id>` 的文件数/hash，正好缺了票据 01 要求的旧 Home 证据。
- 影响：闸门没有“迁移前恢复点”；失败时按该备份恢复只能回到已经生成新 ID、重写 Run、复制 Home 的 0017，而不是 H2 前状态。建议保留真正的 pre-0016/0017 E0 v2 作为 0018 证据，或显式承认无法 pre-E0 并把恢复方案改成可验证的双备份。

### P1-2 普通启动在空库上自动执行 0018

- Spec/ADR 明确“普通启动默认只升级到 0017，不执行 0018，不删除旧 Home”（`issues/09`:15；`docs/adr/0030...:83`、`:109`）；0018 只能由显式 contract 命令应用。
- 但 `main.py` 在 0017 且 `legacy_data_present` 为 false 时直接调用 `apply_contract_upgrade(..., require_evidence=False)`（`app/backend/src/main.py:84-94`）。全新空库没有旧数据，因此命中该分支。Runbook 自行豁免了空库（`docs/runbooks/h2-expert-migration.md:273`），但这与票 09 和 ADR 的无条件表述不一致。
- 实测：用临时数据根创建空 Host，启动后 `current_migration_revision` 为 `0018_h2_contract_cleanup`。
- 影响：虽然空库无旧数据可破坏，但“normal startup cannot cross 0017”的验收项不成立；任何未来初始数据或空表旧库都可能被自动跨过闸门。应将空库也停在 0017，要求显式命令。

### P1-3 `run_migrations(head)` 可绕过证据闸门，且不会清理旧 Home

- 0018 迁移本身没有 evidence/CLI 守卫（`app/backend/migrations/versions/0018_h2_contract_cleanup.py:324-339`）；`migrations_runner.run_migrations` 默认目标就是 `head`（`app/backend/src/migrations_runner.py:33-34`）。任何脚本或测试调用 `run_migrations(database_url)` 都会直接删表删列。
- 仓库测试正是这样做的：`app/backend/tests/test_h2_ticket09_contract.py:82-86` 从 0015 直接升级到 head；`test_h2_ticket09_acceptance.py:348`、`:391` 也直接应用 0018。0018 成功后也没有清理旧 Home，测试甚至断言旧 Home 仍存在（`test_h2_ticket09_contract.py:203-204`）。
- 影响：这与“0018 只能由显式 contract 命令应用”（`issues/09`:3；ADR `:83`）不符；“旧表已删但旧 Home 未登记/未清理”会留下不可追踪的旧运行目录。修复应在 0018 内部或 migration 入口强制 contract token/evidence，并确保所有应用路径都执行 cleanup manifest 流程。

## P2（应修复或补充说明）

### P2-1 WorkspaceRetention 的 `profile_id → runtime_id` 只改名，不重写 Expert 旧 ID

- `0018` 只执行 `ALTER TABLE workspace_retention_records RENAME COLUMN profile_id TO runtime_id`（`app/backend/migrations/versions/0018_h2_contract_cleanup.py:262-267`）。历史 retention 行可能保存过 kind=expert 的旧 Profile ID；表里没有 FK，0018 也没有按 `legacy_profile_expert_map` 回填。
- 实测种子：旧 retention 行为 `profile_id='e'`，迁移后 `runtime_id` 仍为 `'e'`，而 experts 表中的新 ID 是随机 ID；旧 Profile 表随后被删除。
- 测试只检查列名存在/不存在（`app/backend/tests/test_h2_ticket09_contract.py:96-97`），未检查值。结果是“保留旧 Home 诊断记录”的 runtime_id 悬空，无法追溯对应 Expert。应把 expert 类型 retention 值映射到新 expert_id，并补值级回归。

### P2-2 前端没有调用新的 `/experts` API，只从 Bootstrap 读取 experts

- Spec/票要求前端专家入口调用新的 Expert API（`.scratch/h2-expert-migration/spec.md:41`；`issues/07`:3、`:14`）。当前 `workbenchApi` 只新增了 WRC 的 `runtimeConfig/updateRuntimeConfig`（`app/frontend/src/api/client.ts:181-185`），没有 experts 列表/读取/更新方法；App 只是把 `bootstrap.experts` 传给 Sidebar（`app/frontend/src/app/App.tsx:922`）。
- E2E 只验证侧栏可见和没有 `/profiles` 请求（`app/frontend/tests/e2e/expert-migration.spec.ts:48-56`），没有调用 `/experts`，也没有验证 Expert update。
- 影响：后端 API 硬切完成，但前端“专家入口”仍依赖 Bootstrap DTO；若 Bootstrap 的 experts 字段被移除/分页，前端没有按新 API 的独立路径。若产品暂时不需要 Expert 编辑 UI，至少应在票/文档中明确这是未覆盖项，而不是标记 07 全部 done。

### P2-3 H2 E3 要求的 Run `scope_kind/scope_id` 未落库

- `docs/specs/local-harness/h2-expert-scopes.md:168` 明确要求“所有新 Run 保存 scope_kind/scope_id 和配置快照”。
- 当前 `RunRecord` 只有 `workspace_id/runtime_id`（`app/backend/src/db_models.py:239-243`），全仓 `scope_kind|scope_id` 搜索结果为 0；0016–0018 也没有对应列。现在只能通过 runtime_id 反查 WRC/Expert 推断 scope。
- 如果本分支只承诺迁移范围，应在 H2 状态/票中把 E3 这一项标为未完成；如果声称完成 E3，则这是缺失字段。建议明确 scope_kind 的枚举与 scope_id 的语义，并补迁移/新 Run 回归。

## P3（清理项）

### P3-1 非迁移测试仍保留 Profile 命名

- 票 08 要求测试夹具/命名收敛（`issues/08`:13）。仍可见 `app/backend/tests/test_g1_runtime_isolation.py:140` 的 `name=f"Profile {suffix}"`，以及 `app/backend/tests/test_g2a_security_hitl.py:503` 的 `profile, conversation = store.ensure_default(...)` 变量名（实际返回 WRC）。
- 不影响生产行为，但会使“代码与测试只有一套 Expert 语言”的验收项保持半完成。迁移测试中的 `agent_profiles/profile_id` 属于历史夹具，可保留。

## 已核对并基本符合的项

- `/api/workbench/profiles` 已从路由移除，OpenAPI/TS 生成物无 `profiles/profile_id`；旧路径由 middleware 统一返回 404（`app/backend/src/main.py:170-180`）。
- 0016 生成新 Expert ID、WRC 保留 default runtime_id；0017 重写 Expert Run 的 runtime_id；0018 加入 Conversation/Artifact 恰好一个所有者的 CHECK（`0018_h2_contract_cleanup.py:157-225`）。
- 备份必需表白名单已切到 `workspace_runtime_configs/experts/...`，post-09 备份/恢复测试通过；旧 API 请求无残留。
- 旧 Home 删除边界（数据根、中间目录、尾斜杠、symlink）有 `workspaces.py:348-402` 与 `test_h2_ticket07_workspace_home_safety.py` 覆盖。
- checkpoint/memory 复制、namespace 映射、SQLite integrity/FK 校验有 04 测试覆盖；不同 Expert/Workspace 的隔离测试通过。

## 验证记录与数量

- 已运行 `test_h2_ticket09_contract.py + test_h2_ticket09_acceptance.py`：13 passed。
- 已运行 ticket 02/03/04/05/07 的 H2 回归：全部 passed。
- 额外探针 1：空数据根启动后 revision=`0018_h2_contract_cleanup`。
- 额外探针 2：带 expert retention 旧行的 0015 库升级到 head 后，retention.runtime_id 仍为旧 `profile_id`，与 experts 新 ID 不一致。
- 测试通过不代表上述验收顺序/闸门问题被覆盖；现有测试本身将 0018 后的 API 行为当作 E4 验收。

**合计 9 项：P0 2 项、P1 3 项、P2 3 项、P3 1 项。**
