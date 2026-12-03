# 桌面 SQLite 迁移

当前尚未初始化 Rust 迁移执行器，具体库在 Tauri 工程初始化时选择。迁移必须随客户端版本分发，并考虑旧版本地数据库升级、应用回退和数据备份。

迁移规则与恢复要求统一见[数据库迁移与恢复手册](../../../../docs/runbooks/database-migrations.md)，迁移计划使用[模板](../../../../docs/templates/migration-plan.md)。真实迁移按客户端兼容版本登记，不与服务端 PostgreSQL 迁移混用。
