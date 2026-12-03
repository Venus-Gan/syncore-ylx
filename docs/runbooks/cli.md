# ylx CLI 使用手册

> 所属模块：`cli`  
> 适用环境：local  
> 状态：verified  
> 最后验证：2026-12-03  
> 对应版本或提交：`syncore-ylx-cli 0.1.0`

## 1. 当前可用范围

当前提供：

```bash
ylx --help
ylx --version
ylx doctor
ylx setup
ylx dev
ylx generate contracts
ylx test
```

`logs`、`db` 仍是规划命令，尚未注册。不要在脚本或 CI 中提前调用；`--changed` 和 `--all` 仍待模块测试映射落地。

## 2. 安装

要求 Python ≥ 3.11，推荐通过 uv 安装为可编辑的本地工具：

在仓库根目录执行：

```bash
uv tool install --editable ./apps/cli
```

可编辑安装后，源码修改会直接生效；修改命令入口或包元数据后重新执行安装命令。

## 3. 验证

```bash
ylx --version
ylx --help
ylx doctor
ylx setup
ylx generate contracts
ylx test
```

`doctor` 检查：

- 当前 Python 解释器与版本。
- 从当前目录向上定位项目根目录。
- uv、Node.js、pnpm、Rust、Cargo、Docker 和 Git 的 PATH 位置及实际版本。

版本采集不等于最低版本校验；正式版本角色遵循[工具链版本治理](../architecture/toolchain-versioning.md)。工具齐全时返回 0；缺少必要工具时列出缺失项并返回 1。找不到项目根目录时仍可检查工具，但会显示“未定位”。

## 4. 运行测试

在仓库根目录执行：

```bash
cd apps/cli
uv run --extra dev pytest
```

只修改 CLI 时运行该目录测试及安装 Smoke，不需要运行其他尚未受影响的客户端或服务端测试。

## 5. 常见问题

### `ylx: command not found`

确认 `uv tool install --editable ./apps/cli` 成功，并检查 uv 的工具安装目录是否进入 PATH。必要时重新打开终端。

### 修改源码后版本或入口没有变化

可编辑安装会直接加载源码，但命令注册和包元数据变化需要重新安装。使用 `ylx --version` 核对当前安装包版本。

### `doctor` 找不到项目目录

在仓库或其子目录中执行。根目录定位依赖 `README.md` 与 `apps/cli/pyproject.toml`；在仓库外执行时只检查 PATH 工具。

### 启动或测试命令不存在

这些命令需要目标工程、测试映射或基础设施配置。先查看[模块总览](../modules/cli/overview.md)中的功能状态，不把规划命令当作已交付能力。
