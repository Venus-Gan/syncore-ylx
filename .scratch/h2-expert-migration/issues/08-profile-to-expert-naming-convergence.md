# 08: Profile 到 Expert 的命名收敛（宽重构）

**What to build:** 把代码目录、模块、类型、路由文件、测试和前端中仍表达“专家定义”的 Profile 命名改为 Expert；只保留 legacy_profile_id、旧库/旧表名和历史迁移文档中的 Profile 名称。此票不改变 07 已通过的 HTTP、数据库行为或运行路径。

**Blocked by:** 07 — Expert API 硬切并移除 /profiles

**Status:** done

- [ ] 生产代码中不再存在 AgentProfile 类型/模块/路由名或 /profiles 路径引用，除迁移映射和历史说明。
- [ ] 旧 agent_profiles 仅出现在迁移、冻结快照校验和清理逻辑中。
- [ ] 前端类型、API client、测试夹具使用 Expert 命名，不再请求 /profiles。
- [ ] HTTP/OpenAPI 行为与 07 一致，生成物无业务差异。
- [ ] 后端全量、前端、迁移、Ruff、架构边界和契约生成检查通过。
- [ ] 模块 overview/history、术语链接和测试命名同步；不删除旧表或旧目录。
