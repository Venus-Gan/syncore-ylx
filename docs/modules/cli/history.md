# ylx CLI 历史

按时间倒序记录对后续维护有长期价值的变化。Git 保存代码差异，本文件补充变化原因、影响范围、兼容性与验证结论。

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
