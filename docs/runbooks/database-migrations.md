# 数据库迁移与恢复手册

> 所属模块：`api`  
> 覆盖模块：`api`、`marketplace`、`desktop-local`  
> 适用环境：local / test / prod  
> 状态：draft  
> 最后验证：未执行；2026-12-03 仅完成框架设计  
> 对应版本或提交：执行器尚未初始化

## 1. 当前可用范围

当前只有迁移目录、决策和操作框架，没有 Alembic/SQLite 执行器、真实迁移文件或备份任务。本手册中的 `ylx db ...` 均为规划命令，尚不可执行。

Git 回退只恢复迁移源码，不会撤销已经应用的数据库变化。生产恢复不能默认依赖 `downgrade`。

## 2. 目录与责任

| 数据归属 | 迁移目录 | 执行器状态 |
| --- | --- | --- |
| FastAPI 主服务 | `services/api/migrations` | 未初始化 |
| 市场/资产中心 | `services/marketplace/migrations` | 未初始化 |
| 桌面本地后端 | `apps/desktop/src-tauri/migrations` | 未初始化，Rust 工具待选 |

每个服务拥有自己的迁移和版本记录，不让其他服务直接执行或修改其迁移。

## 3. 新迁移的必需材料

1. 使用[迁移计划模板](../templates/migration-plan.md)记录结构与数据变化。
2. 明确受支持的旧版本、影响的 API/事件/客户端和迁移顺序。
3. 给出旧版本升级、重复执行防护、业务验证和失败恢复测试。
4. 明确锁、耗时、批处理、备份和恢复方式。
5. 破坏性变化关联 ADR、模块 history 和项目 changelog。

## 4. Expand / Contract 流程

### Expand

先新增兼容字段、表或索引，保持旧读写路径可用。新增字段优先允许空值或提供兼容默认值。

### 迁移与回填

部署能够同时理解新旧结构的代码，按批回填数据并记录进度、失败和校验结果。双读/双写只在确有兼容需要时使用，并明确结束条件。

### 验证

验证新旧读取路径、约束、行数或校验和，以及旧客户端/旧服务的兼容行为。

### Contract

旧路径停止使用并完成发布后，再在独立版本中移除旧字段、表或代码。不得在同一个不可回退步骤中同时删除旧结构并切换到新读取路径。

## 5. 规划命令

以下命令展示目标入口，当前尚未注册：

```bash
ylx db status --service api
ylx db migrate --service api --dry-run
ylx db migrate --service api
ylx db backup --service api
```

恢复备份是高风险操作，需要单独确认目标环境、备份版本和影响范围，不提供默认无人值守回滚。

## 6. 执行前检查

- 确认目标环境、数据库和模块所有权。
- 确认备份完成且恢复步骤经过验证。
- 确认当前迁移版本、应用版本和发布顺序。
- 确认迁移事务、锁和超时策略。
- 确认没有不兼容的旧实例仍在运行。

## 7. 失败处理与恢复

优先判断数据库是否处于部分迁移状态，并保留迁移 ID、执行日志和 `trace_id`。根据迁移性质选择前滚修复、暂停后续发布或恢复备份。

恢复后必须验证应用兼容、数据约束和关键业务路径。未经过恢复演练的备份只能视为未验证恢复能力。

## 8. 工作台在线备份与临时恢复验证

当前 app/backend/src/backup.py 已提供 Python API，尚未注册为 ylx db 命令：

- backup_host_database：使用 SQLite Online Backup API 备份 Host DB 与显式 Octop checkpoint DB，生成唯一目录、manifest、大小和 SHA-256。
- verify_backup：只读校验 manifest 自摘要、artifact hash、路径边界、integrity_check、外键、关键表和 Run 状态。
- restore_backup：仅复制到全新临时目录并验证；活动 Run 在副本中标记为 interrupted，不写回 Host DB。

覆盖边界：不包含 Octop memory、Artifact 文件或完整 Agent Home；providers.yaml、credentials.json、.env、local-api-token 等凭据文件不复制。数据库内部已有内容按原样备份，备份目录仍属敏感数据。恢复目标已存在时拒绝覆盖，损坏 manifest/hash/路径逃逸明确失败。

## 9. 关联资料

- [ADR-0007：数据库版本化迁移与 Expand/Contract](../adr/0007-database-schema-evolution.md)
- [迁移计划模板](../templates/migration-plan.md)
- [测试策略](../testing/README.md)中的迁移和回归要求
