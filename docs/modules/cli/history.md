# ylx CLI 历史

按时间倒序记录对后续维护有长期价值的变化。Git 保存代码差异，本文件补充变化原因、影响范围、兼容性与验证结论。

## 2026-12-09 — CI 测试环境防护与跨平台路径门禁

- **类型**：工程治理 / CI / 测试基础设施
- **状态或版本**：已实现；`ylx test` 清理旧 `.pytest_tmp` 并执行跨平台路径检查，workbench matrix 关闭 fail-fast
- **背景与原因**：PR #4 修复了 9 个 Windows 失败用例，但固定 basetemp、matrix fail-fast 和测试内 POSIX 绝对路径仍可能让同类问题重复出现。
- **变更内容**：三份 pytest 配置移除 `--basetemp=.pytest_tmp`，改由 pytest 管理临时目录；`test()` 启动前清理旧固定目录；新增 `scripts/check_cross_platform_paths.py`，扫描测试中的 `Path("/...")` 并接入 `ylx test` 与 CI 文档作业；CI workbench matrix 设置 `fail-fast: false`。
- **影响模块**：apps/cli、app/backend、packages/contracts、CI；不改变命令参数和业务行为。
- **兼容性**：`.pytest_tmp` 旧目录仍会被清理，但不再作为 pytest basetemp；直接运行 pytest 的开发者获得自动临时目录管理。
- **验证**：CLI 全量 89 项通过；完整 `ylx test` 通过（后端 311、contracts 26、前端 121，路径检查扫描 57 个测试文件，文档、工具链、交付根与内部 AST 检查均通过）；远端 Ubuntu/Windows CI 待运行。
- **关联链接**：[命令编排](../../../apps/cli/src/syncore_ylx_cli/commands/workbench.py)、[路径检查](../../../scripts/check_cross_platform_paths.py)、[CI checks](../../../.github/workflows/checks.yml)、[编排测试](../../../apps/cli/tests/test_workbench_commands.py)。

## 2026-12-09 — ylx test 接入后端内部 AST 门禁

- **类型**：功能 / 工程治理 / CI
- **状态或版本**：已实现；`ylx test` 在交付根边界之后执行 `scripts/check_internal_architecture.py`
- **背景与原因**：后端内部 layer 与 legacy baseline 需要和既有交付根检查一样成为本地统一入口；只靠 CI 会让开发者在提交前看不到新增跨层依赖。
- **变更内容**：`test()` 追加内部检查步骤并保留非零退出码传播；命令编排测试改为断言交付根与内部检查两个尾部步骤，避免把后续文档检查误当边界入口；CLI 总览同步内部检查语义。
- **影响模块**：apps/cli、CI CLI 作业、app/backend 内部门禁；不改变 CLI 既有命令参数。
- **兼容性**：新增一个子步骤；现有 `ylx test` 调用方式与退出码约定不变。
- **验证**：CLI 全量 82 项通过；`ylx test` 完整执行 backend 303、contracts 26、frontend 121、typecheck、UI、文档、工具链、交付根与内部 AST，内部检查 16 条 legacy、0 新增、0 过期。
- **关联链接**：[命令编排](../../../apps/cli/src/syncore_ylx_cli/commands/workbench.py)、[内部检查](../../../scripts/check_internal_architecture.py)、[编排测试](../../../apps/cli/tests/test_workbench_commands.py)。

## 2026-12-03 — 接入工作台 P0 开发命令

- **类型**：功能
- **状态或版本**：`syncore-ylx-cli 0.1.0`，开发中
- **背景与原因**：工作台工程与生成流程已落地，CLI 需要用统一入口编排真实命令，而不是保留空占位。
- **变更内容**：实现 `setup`、`dev`、`generate contracts`、`test`，覆盖冻结安装、联合启动、契约生成和 P0 最小必测集合。
- **影响模块**：`agent-workbench`、`contracts`、Web、开发者与 CI。
- **兼容性**：新增命令，不改变已有 `doctor` 行为；`logs`、`db` 仍未注册。
- **迁移与回滚**：无需数据迁移。
- **验证**：新增成功路径、真实命令参数和退出码测试；完整 CLI 与 P0 回归结果在工作台验收时登记。
- **关联链接**：`apps/cli/src/syncore_ylx_cli/commands/workbench.py`、`docs/runbooks/agent-workbench.md`。

## 2026-12-03 — 建立 ylx CLI 基础入口

- **类型**：功能
- **状态或版本**：`syncore-ylx-cli 0.1.0`，开发中
- **背景与原因**：项目需要统一使用 `ylx xxx`，而不是把启动和调试命令散落在不同任务文件或文档中。
- **变更内容**：新增 Python + Typer 应用，注册 `ylx` 命令；实现 `--version`、`--help` 和 `doctor`；规划 setup/dev/generate/test/logs 命令。
- **影响模块**：开发者和后续 CI；不影响现有客户端或服务端运行边界。
- **兼容性**：首次引入，无旧版本兼容负担。
- **迁移与回滚**：无需数据迁移；通过卸载本地 CLI 包回退。
- **验证**：10 个单元测试通过，覆盖命令注册、文档一致性和工具版本读取；隔离安装后的 `ylx --version`、`ylx --help` 通过；`doctor` 正确定位仓库并检测出当前缺少 Rust/Cargo，返回退出码 1。
- **关联链接**：模块 `overview.md`、运行手册 `docs/runbooks/cli.md`。
