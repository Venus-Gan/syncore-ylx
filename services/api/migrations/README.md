# FastAPI 主服务迁移

当前尚未初始化迁移执行器。Python/PostgreSQL 迁移器优先评估 Alembic；真实迁移进入 `versions/` 前，需要先确定项目数据库访问栈。

迁移规则与执行流程统一见[数据库迁移与恢复手册](../../../docs/runbooks/database-migrations.md)，迁移计划使用[模板](../../../docs/templates/migration-plan.md)。本服务拥有自己的迁移记录，其他服务不得直接修改。
