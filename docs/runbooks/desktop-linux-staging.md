# Desktop Linux 便携 staging 构建与验收

> 所属模块：`desktop-local`
> 适用环境：local / Linux x86_64
> 状态：verified
> 最后验证：2026-12-14（Linux x86_64，完整构建后重定位验收 14 项通过）
> 对应版本或提交：基于 `b6b9ba8` 的工作树，含未提交的 staging、清单与日志检查改动

## 1. 目标与完成标准

在 Linux x86_64 上构建可重定位的 Python Host 与 Web 资源。用[本次构建](../../apps/desktop/scripts/build_linux_staging.py)生成的副本验证空库初始化、首页、bootstrap、fake Run/SSE 和 SIGTERM 退出。初始化后和退出后均须与同一副本的初始安装树逐路径一致。

[旧摘要漏检字节码](../history/desktop-local/2026-12.md)，不能作为新流程通过的证据。验收不启动 Tauri 窗口，不覆盖生产安装包、真实 Provider、Windows/macOS 或完整 H8。

## 2. 前置条件

- 从仓库根执行。准备项目锁定的 Python、uv、pnpm、Node 和前端依赖。构建测试和日志检查以 `--no-sync --frozen` 使用 `app/backend` 和 `packages/contracts` 的开发环境。
- 需要 `curl`、`cmp`、`readlink` 和可读取子进程信息的 `/proc`。首次构建需要下载 PBS 和 wheel。可更换下载通道，保持[运行时锁](../../apps/desktop/packaging/runtime-lock.json)中的版本与摘要。
- 构建成功会替换 `apps/desktop/dist/staging/linux-x86_64/`。验收脚本自动创建独立数据根和模拟配置，全程使用 fake runtime 与文件 SecretStore，禁止传入个人或生产数据。

## 3. 操作步骤

### 3.1 构建并核对清单

```bash
mise exec uv@0.13.9 python@3.13 node@26 pnpm@12.21.0 -- python apps/desktop/scripts/build_linux_staging.py
```

确认命令退出码为 0 后再开始验收。检查 PBS SHA-256 与解释器版本、`uv export --frozen`、wheel-only 安装、分发版本和关键导入结果。按[产物布局](../../apps/desktop/packaging/README.md#产物布局)核对 `web/index.html`、`portable/launch.sh` 和 `release-manifest.json`。清单字段及其校验来源见[打包说明](../../apps/desktop/packaging/README.md#清单与安装树)。正式复验不要用 `--skip-frontend` 或上次构建的副本。

### 3.2 重定位并验收

```bash
mise exec uv@0.13.9 python@3.13 node@26 -- apps/desktop/scripts/verify_linux_staging.sh
```

[验收脚本](../../apps/desktop/scripts/verify_linux_staging.sh)将产物复制到带空格的路径。脚本先调用 [verify_manifest.py](../../apps/desktop/packaging/verify_manifest.py) 核对该副本，再记录初始安装树快照。清单不符时在 `manifest` 阶段失败，不启动便携解释器。通过后从带模拟 `.env` 的目录用 `env -i` 和显式参数执行以下检查。

1. 初始化和正常启动共用 `portable/launch.sh`。首个解释器使用 `-I -X "pycache_prefix=$SYNCore_DATA_DIR/cache/pyc"`。核对初始化后 `workbench.db` 中 Run 数为零，缓存落在隔离根的 `cache/pyc/`。
2. 正常启动后，`/proc` 显示解释器来自重定位副本，工作目录位于隔离根内。调用目录的诱饵数据库和错误数据根均不得出现。
3. 验证静态首页、token、bootstrap、成功、失败和普通取消的 Run/SSE。核对 `logs/workbench.jsonl` 的请求和 Run 关联。仅在实际超时时检查 `run.cancel_timeout` 的告警级别和取消请求标识，详见[共用日志规则](../modules/desktop-local/overview.md#9-可观测性与配置)。
4. SIGTERM 后 Host 必须退出，退出码为 0 或 143。`stopped-logs` 阶段用同一轮请求与 Run 复扫全部 Host JSONL 和轮转文件，核对唯一的 `workbench.stopping`，检查初始化、Host 标准输出和错误输出、验收脚本的控制台记录中有无 token 或正文标记。不得出现 Shell 日志或旁路日志。
5. 核对初始化后及退出后的两次安装树比较，覆盖新增或删除的路径、空目录、`.pyc`、文件模式、修改时间、链接目标和普通文件内容摘要。按日志中的 Run 身份核对数据库、三种终态及运行目录。

以本次退出码 0 和 `apps/desktop/dist/staging/linux-x86_64-verification.json` 中的 `status=passed` 为准。确认 `bytecode_isolated`、`database_and_runtime_isolated`、`install_tree_unchanged`、`host_logs`、`failed_run` 与 `cancelled_run` 均为 `passed`。

## 4. 失败处理与回滚

- PBS 校验失败时检查资产与下载通道。依赖只提供 sdist 时检查目标平台的 wheel 与原生依赖。导入失败时核对冻结导出和目标平台标记，保留失败退出码，不降低校验要求。
- 验收失败返回非零。按终端提示读取 `apps/desktop/dist/verification/run.*.json` 的 `phase` 与 `exit_code`。退出清理会移除本轮副本、数据库、令牌和原始日志。不要依赖旧的成功摘要，也不要导出敏感内容。
- `manifest` 失败时核对运行时锁、依赖锁和副本中的导出文件，重新完整构建。`stopped-logs` 失败时按[日志所有权与权限](../architecture/overview.md#91-桌面开发与便携验收日志)排查，保留脱敏诊断。
- 在 `initialized-tree` 或 `stopped-tree` 阶段失败，先核对本次构建是否带新入口及首个解释器参数。隔离检查失败时核对工作目录与显式数据根，只用新建的模拟数据复验。
- 回滚仅移除本次生成的 staging 和验收摘要。保留其他构建与缓存，浏览器和 D0 使用原有启动路径。

## 5. 关联资料

- [desktop-local 总览](../modules/desktop-local/overview.md)
- [ADR-0031：目录型便携 Python staging](../adr/0031-portable-python-staging.md)
- [打包目录说明](../../apps/desktop/packaging/README.md)
- [重定位复验记录](../history/desktop-local/2026-12.md)
