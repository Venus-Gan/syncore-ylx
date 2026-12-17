# 08: H2 前端与验收矩阵

**What to build:** 完成 Expert 管理、WorkspaceExpert、参与者/组合切换、Run/Attempt 历史、调用树与长期记忆审查的前端入口，并跑 H2 验收矩阵：普通 Workspace、Expert 直属、单专家参与/切换、多 Workspace 隔离、配置版本、并发、删除、契约与浏览器。

**Blocked by:** 01–07 全部完成

**Status:** done

- [x] Expert 列表/创建/编辑/归档/直属多会话入口。
- [x] WorkspaceExpert 添加/同步/归档、参与者选择、next_composition 切换。
- [x] Run/Attempt 两层历史、调用树、记忆审查/撤销。
- [x] Playwright 覆盖普通 Workspace、Expert 直属、单专家参与/切换、多 Workspace 隔离；无 /profiles 旧请求。
- [x] OpenAPI/TS/契约、后端/前端全量、文档/历史/changelog 同步；H2 验收矩阵与未验证项记录。

**Follow-up:** F09 已补请求级 RunComposition、Snapshot 参与者投影与运行轨迹最小展示；审查修订将 H2 Playwright 扩为 11 条，auto fixture 统一断言无 `/profiles` 与 console/page error，并补活动 Run 409、config sync、删除清理、多 Workspace checkpoint、组合冻结、MemoryCommit DB/owner 隔离与 390px/记忆深链。
