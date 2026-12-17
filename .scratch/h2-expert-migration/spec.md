# H2 Expert 命名与身份迁移

**Status:** ready-for-agent

## Problem Statement

H2 之后，用户会看到 Expert，但当前数据、API、运行目录和代码命名仍以 AgentProfile、`agent_profiles`、`/api/workbench/profiles` 和 `agents/<profile-id>` 为中心。直接升级会让历史 Conversation、Run、Artifact、checkpoint 和 memory 面临四类风险：

- 旧对话和旧产物在新 Expert 身份下打不开；
- 普通 Workspace 的默认模型、提示词和 runtime 配置消失或无法编辑；
- 前端、API、备份白名单和运行目录对“哪个名字是事实源”理解不一致；
- 旧表被保留成第二条运行路径，H2 结束后仍无法判断哪套数据可信。

用户需要的不是一次只改表名的迁移，而是一条可验收的升级路径：历史数据继续可读可恢复，普通 Workspace 仍能编辑默认配置，用户 Expert 使用唯一的新命名，旧结构在真实运行验收后彻底退出。

## Solution

在 H2 内完成一次受控的命名与身份迁移：

- 用户 Expert 统一使用 `Expert`、`experts` 和 `/api/workbench/experts`；代码与测试中仍表达“专家定义”的 Profile 命名同步收敛。
- 普通 Workspace 的默认执行配置迁入 `workspace_runtime_configs`，通过 Workspace 级 runtime-config API 读写，不再混在 Expert 列表里。
- 为每个用户 Expert 生成新 ID，重写数据库所有权引用与 `runs.runtime_id`；把旧 checkpoint/memory 复制到新 Expert Home 和 namespace，并校验可解析。
- 旧表、旧 API、旧目录先冻结，真实验收和恢复演练通过后再删除；删除属于 H2 出口，不留给 H3。
- 不保留 `/profiles` 兼容别名，不做长期双写；迁移期的双读只用于校验。

最终用户体验是：升级后历史对话、产物和运行记录仍在，普通 Workspace 配置仍可编辑，Expert 只有一个名字和一套 API，旧入口明确消失。

## User Stories

1. 作为本地工作台用户，我希望升级后仍能打开旧 Conversation 并看到完整历史消息，这样迁移不会让我丢掉已有工作。
2. 作为本地工作台用户，我希望旧 Run 的状态、错误和用量仍可读取，这样我不需要重新执行已经完成的对话。
3. 作为本地工作台用户，我希望旧 Artifact 仍可下载且归属正确，这样文件不会因为 Expert 改名而失效。
4. 作为专家用户，我希望旧 Expert 获得新的 Expert ID 后仍能通过新 API 找到，这样我不需要手工重建专家。
5. 作为专家用户，我希望历史 Conversation 的 Expert 所有权指向新 ID，这样新界面不会显示悬空引用。
6. 作为普通 Workspace 用户，我希望默认模型、提示词和 runtime 配置迁移后仍可编辑，这样重命名不会造成配置功能回退。
7. 作为普通 Workspace 用户，我希望默认配置不出现在专家列表里，这样内部执行配置不会被误当成用户专家。
8. 作为本地工作台用户，我希望历史 checkpoint 和 memory 能在新 Expert Home 下恢复，这样旧对话可以继续。
9. 作为本地工作台用户，我希望不同 Expert 的 checkpoint 和 memory 仍然隔离，这样迁移不会把记忆串到别的专家。
10. 作为开发者，我希望用户 Expert 使用 `ExpertRecord`、`experts` 和 `/experts`，而不是在 Profile 与 Expert 之间来回翻译，这样代码和文档只有一套领域语言。
11. 作为开发者，我希望代码目录、路由和测试中仍表达“专家定义”的 Profile 命名同步改成 Expert，这样旧名称不会在代码里继续扩散。
12. 作为前端用户，我希望专家入口调用新的 Expert API，普通 Workspace 设置调用 Workspace runtime-config API，这样界面不会继续依赖已删除的 `/profiles`。
13. 作为前端用户，我希望旧 `/profiles` 请求明确失败而不是悄悄回退，这样前后端切换不一致时能立即暴露。
14. 作为本地运维者，我希望迁移前有 Host DB 和 checkpoint 备份、迁移后能验证恢复，这样失败时不会只能前滚。
15. 作为本地运维者，我希望备份必需表白名单和新表名同批切换，这样备份不会继续寻找已删除的 `agent_profiles`。
16. 作为本地运维者，我希望旧 Expert Home、旧 memory/checkpoint 和旧 ID 映射保留到验收结束，这样复制或映射失败时仍有回退依据。
17. 作为本地运维者，我希望旧表、旧目录和旧映射只在真实运行与恢复演练通过后删除，这样 H2 不会以两套事实源收尾。
18. 作为本地运维者，我希望删除旧结构后不能悄悄回退到旧路径，这样后续运行不会误用已过时的数据。
19. 作为实现者，我希望迁移按停写、结构/身份迁移、切换、验收、删除的顺序执行，这样每一步都有明确的失败边界。
20. 作为实现者，我希望迁移采用新表唯一写入、旧表冻结的方式，而不是长期双写，这样验收结果能证明新结构真的可用。
21. 作为实现者，我希望历史 ID 映射、行数、外键、文件数和内容 hash 都有校验，这样“迁移完成”不是只看数据库建表成功。
22. 作为实现者，我希望测试从 Host application boundary 观察升级后的 API 和数据，而不是只测迁移脚本内部，这样我能验证用户真正经历的行为。
23. 作为实现者，我希望备份恢复通过现有备份函数 seam 验证，这样恢复能力不是靠迁移报告自证。
24. 作为实现者，我希望浏览器验收覆盖 Expert 与普通 Workspace 两条入口，这样 API 硬切不会只停留在后端测试。
25. 作为项目维护者，我希望 H2 spec、ADR-0030、术语表和实现代码使用同一组词汇，这样后续票不需要重新解释 Expert 与 AgentProfile 的关系。

## Implementation Decisions

- 采用 ADR-0030 的命名集：用户 Expert 使用 `ExpertRecord`、`experts`、`/api/workbench/experts` 和 `experts/<expert-id>`；`AgentProfile` 只作为历史名和迁移映射名。
- `experts` 只保存用户可管理的 Expert；现有 `kind=default` 记录在 H2 内迁入 `workspace_runtime_configs`，不进入 Expert CRUD。
- 普通 Workspace 主 Agent 配置使用 Workspace 级 runtime-config API 读写；Expert API 不暴露该记录。
- 为每个用户 Expert 生成新的不透明 ID；迁移期保留 `legacy_profile_id -> expert_id` 映射，但映射不作为长期业务字段。
- 重写 Conversation 的 Expert 所有权、Artifact 的 Expert 外键和 Run 的 `runtime_id`；不保留旧 ID 作为运行主键。
- 为新 Expert ID 建立新的 Agent Home 和 memory namespace；复制旧 checkpoint/memory，校验文件数、内容 hash 与可解析性，不做原地改名，不丢弃旧数据。
- 旧 `agents/<profile-id>`、旧 memory/checkpoint 和旧映射保留到 H2 验收完成，再与旧表同批删除。
- 旧 `/api/workbench/profiles` 直接删除，不保留兼容别名；前端、OpenAPI、TypeScript 生成物和测试同批切换。
- 切换后新表是唯一写入源，旧表只读冻结；迁移期双读只用于校验，结束条件为 H2 验收通过，不做长期双写。
- 代码目录、路由文件和测试中仍表达“专家定义”的 Profile 命名同步改为 Expert；只保留 `legacy_profile_id` 等迁移描述名。
- 迁移顺序固定为：E0 停写与基线；E1/E2 建新结构、生成新 ID、迁移 default 配置、重写历史引用、复制运行数据；切换 API 与备份白名单；真实运行与验收；删除旧结构并关闭 H2。
- 备份工具的必需表白名单与表名切换同批完成；备份和恢复必须覆盖新表和历史数据，不能继续引用 `agent_profiles`。
- 验收硬门禁包括：映射完整、外键一致、历史消息/Run/Artifact 可读、每类 scope 至少一个历史 Run 恢复验证、备份恢复演练通过、旧 API 无残留、无 P0/P1 缺陷。
- 任一门禁失败立即停止，按迁移 Runbook 人工恢复；不自动回滚，不通过降低校验掩盖失败。
- 迁移期的旧结构是冻结快照，不是第二条运行路径；旧表删除属于 H2 出口的一部分。

## Testing Decisions

- 好的测试只通过 Host application boundary 观察用户可见行为：用临时数据根和旧 schema 数据库启动新的 Host，调用 HTTP API、读取历史数据、检查文件系统和备份结果；不直接断言迁移函数的私有步骤。
- 主 seam 使用现有 Host application boundary：旧 SQLite 先停在 H2 前的最后一个迁移版本，写入 Workspace、default Profile、Conversation、Run、Artifact 与旧 Agent Home 夹具，然后启动新 Host，验证迁移、`/experts`、Workspace runtime-config、旧 `/profiles` 消失和历史数据可读。
- 迁移前状态用现有 Alembic 往返测试准备，不新增“只测迁移脚本”的 seam；迁移后行为从主 seam 观察。
- 备份恢复使用现有 `backup_host_database` / `verify_backup` / `restore_backup` seam，验证新表白名单、manifest、恢复后的历史数据和运行状态。
- 运行时使用确定性 fake runtime 和临时 Agent Home，不依赖真实外部 Provider；重点验证新 namespace 下 checkpoint/memory 的可解析性和隔离性。
- 浏览器验收复用现有 Playwright Host 启动方式，覆盖 Expert 入口和普通 Workspace runtime 配置入口，验证 UI 不再请求 `/profiles`。
- 测试应覆盖迁移失败门禁：映射缺失、外键不一致、文件复制失败、备份缺表时必须明确失败并保留旧结构。
- 优先复用现有 Host API、迁移往返、备份恢复和浏览器测试模式；不新增页面级或 Store 私有测试夹具。
- 前端类型与 OpenAPI 生成物一致性检查纳入验收，防止 API 已切换但消费端仍保留旧 DTO。

## Out of Scope

- 不在本 spec 实现完整 H2 Expert CRUD、WorkspaceExpert 生命周期、RunComposition、ask_expert 或专家团；这些是 H2 的功能切片，本 spec 只覆盖支撑它们的命名与身份迁移。
- 不实现市场专家、跨 Workspace 记忆共享、自动专家互调、团队模板或云端同步。
- 不做移动端适配或新的 UI 设计；只做现有入口的 API 与命名切换。
- 不扩大备份覆盖范围到 Octop memory 全量或 Artifact 文件全量；仍按现有备份边界登记限制。
- 不提供自动回滚或删除后的旧路径兼容；旧结构删除后只能依赖备份恢复。
- 不把旧 `agent_profiles`、`/profiles` 或 `agents/<profile-id>` 保留为长期运行路径或兼容别名。

## Further Notes

- 架构决策见 [ADR-0030](../../docs/adr/0030-h2-expert-naming-and-identity-migration.md)，阶段契约见 [H2 spec](../../docs/specs/local-harness/h2-expert-scopes.md)，术语以 [项目术语表](../../docs/glossary.md) 为准。
- 这是破坏性迁移，不是普通重命名。核心风险是历史 `runtime_id` 重写后 checkpoint/memory 是否仍可解析；验收必须用真实恢复演练证明，而不是只看数据库行。
- 拆票时应按 expand–contract 和 wide refactor 处理，不按数据库、后端、前端分层切票；每张票要能独立验证，最终由一张集成验收票保证整体绿色。
- 当前分支为 `feat/agent-workbench-h2-expert-migration`；本 spec 发布到本地 markdown tracker，不依赖 GitHub/Linear。
- H2 spec 仍标记 accepted、未实施；本 spec 是实现输入，不代表迁移已完成。
