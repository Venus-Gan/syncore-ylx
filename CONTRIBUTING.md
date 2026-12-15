# 开发与 Git 协作规范

本文规定分支、提交、变更集成和评审方式。文档地图及模块历史的详细分工见 [docs/README.md](docs/README.md)。

## 1. 分支模型

采用轻量级主干开发：

- `main` 是主干分支，始终保持可审查、可构建的目标状态。
- 新功能、修复和文档调整在短生命周期分支进行，完成后合并回 `main`。
- 分支从最新主干创建，避免在分支中混入无关修改。
- 长期不合并的分支需要主动同步主干并解决契约冲突。

分支命名：

```text
feat/<module-id>-<short-description>
fix/<module-id>-<short-description>
docs/<short-description>
refactor/<module-id>-<short-description>
chore/<short-description>
```

示例：

```text
feat/marketplace-skill-versioning
fix/logging-async-trace-id
docs/module-map
```

模块 ID 使用 [docs/modules/README.md](docs/modules/README.md) 中的稳定标识。

## 2. 提交规范

提交信息采用 Conventional Commits：

```text
<type>(<scope>): <summary>
```

常用类型：

| 类型 | 用途 |
| --- | --- |
| `feat` | 新功能或新接口 |
| `fix` | 缺陷修复 |
| `docs` | 文档变更 |
| `refactor` | 不改变外部行为的重构 |
| `perf` | 性能优化 |
| `test` | 测试及测试基础设施 |
| `build` | 构建、依赖或生成流程 |
| `ci` | CI 配置 |
| `chore` | 其他维护工作 |
| `revert` | 回退既有提交 |

示例：

```text
feat(marketplace): 增加技能版本发布
fix(logging): 保留异步任务 trace_id
docs(architecture): 明确客户端数据边界
```

提交要求：

- 一个提交表达一个完整、独立的逻辑变更。
- `type` 和 `scope` 使用小写；摘要简洁说明结果，不以句号结尾。
- 接口事实源、生成的代码、迁移、测试和对应文档在同一个逻辑变更中保持一致。
- 不把无关格式化、临时调试或本地环境文件混入提交。
- 缺陷修复在提交正文或模块 history 中记录根因和影响，而不只写“修复问题”。

## 3. 变更集成检查

提交或请求评审前：

1. 按[模块设计、目录与 spec 闭环规范](docs/architecture/module-design.md)检查变更是否位于正确的模块、目录和 interface 所有者。
2. 按 [docs/README.md §6 变更类型与必更新文档](docs/README.md)更新对应文档；实现状态以根目录 README 和模块索引为准，不在各处重复登记。
3. 按[测试策略与按影响选测规范](docs/testing/README.md)确定范围，运行变更模块、直接调用方、契约和针对性回归测试，并完成相关静态检查。
4. 契约和数据变化说明生产者/消费者、生成物、兼容策略、迁移顺序及回滚要求；跨模块或高风险需求同步 `docs/specs/local-harness/traceability.md`。
5. 自查差异中没有密码、Token、密钥、本地数据库和构建产物；CI 使用 Gitleaks 扫描当前内容及完整 Git 历史，扫描输出必须脱敏。

## 4. 评审与合并

- PR 使用 `.github/PULL_REQUEST_TEMPLATE.md`，完整填写影响范围、验证和兼容性。
- 评审重点包括领域边界、interface 深度、目录与依赖方向、契约兼容、数据迁移、失败语义及文档同步，不只检查代码风格。
- CI 配置完成后，要求的检查通过方可合并。
- 阶段收尾 PR 合并前，必须同步对应 spec 状态、spec 索引和 roadmap 当前阶段，避免实现状态与路线入口不一致。
- 临时修复和 WIP 提交在合并前整理；具体使用 squash 或 merge commit 由仓库托管策略统一。
- 发布、破坏性变更和跨模块迁移必须关联项目 changelog；重要技术取舍关联 ADR。

## 5. 开发环境

版本角色、升级规则和事实源分工见[工具链版本治理](docs/architecture/toolchain-versioning.md)，本文件不重复具体版本与命令。

- 运行时统一由 `mise.toml` 中锁定的版本管理，使用 `mise install` 与 `mise exec`，不在任务中全局切换或安装项目工具。
- Python 依赖使用 uv 和锁文件，Node 依赖使用 pnpm 和锁文件；`.venv`、`node_modules` 在各自操作系统重新生成，不跨环境复制。
- 克隆后执行 `mise exec -- uv run --directory apps/cli --extra dev ylx install-hooks` 启用 `.githooks/pre-commit`；它只跑快速跨平台静态检查，不替代 `ylx test` 与 CI。
- 依赖下载镜像由使用者按网络环境自行选择，项目不固定镜像源；任何镜像都只改变下载通道，不得改变锁定版本或 hash。缓存、个人 shim、机器绝对路径和本地密钥不进入提交。
- `.local` 只保存个人资料和本机缓存，不作为环境定义或跨机器安装来源。

## 6. 文件与目录

- 空目录使用 `.gitkeep` 占位；目录中已有实际项目文件后，可移除不再需要的占位文件。
- `.gitignore` 用于本地环境、依赖、缓存、日志、数据库和构建产物，不用于排除应共享的契约或生成物。
- 根目录 `.local/`、`agent.local` 和 `.archify/` 是个人或工具本地路径，不通过强制添加进入 Git；正式 spec、团队决策和公共契约应整理到共享文档或契约目录。
- 锁文件和需要跨端一致的生成物应纳入版本控制。
- 文本文件统一使用 LF；二进制资源按 `.gitattributes` 处理。
- 大型安装包、模型文件及数据集不直接提交，存储与发布方式确定后在架构文档中记录。
