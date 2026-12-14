# Desktop D0 Linux PoC 启动与验收

> 所属模块：`desktop-local`
> 适用环境：local / Linux X11
> 状态：verified
> 最后验证：2026-12-14（Linux x86_64，真实 X11 窗口）
> 对应版本或提交：基于 `b6b9ba8` 的工作树，含未提交的桌面与 Host 日志改动

## 1. 目标与完成标准

启动真实 Tauri 云灵汐窗口，复用 `app/frontend` 构建产物与 Python Host，并验证：

1. 窗口非空白，Host 健康检查、token 和 bootstrap 通过。
2. 隔离 fake Run 覆盖成功、失败和取消，SSE、Run 终态与 Host 结构化日志一致。
3. 分两轮关闭窗口和发送 SIGTERM，确认 Shell 与 Host 均已退出，再核对双端日志和探活关联。

本手册只证明 Linux X11 开发态 PoC，不是 Windows/macOS、真实 Provider、生产 sidecar 或安装包验收。

## 2. 前置条件

- 项目工具经 `mise install` 提供；Rust 使用 `stable` channel，工程最低版本为 1.90，允许后续兼容更新。
- 前端、Host 和公共契约开发依赖已安装。日志检查通过 `uv run --no-sync --frozen --project packages/contracts` 使用契约环境中的 JSON Schema 校验器。
- Ubuntu/Debian 安装 Tauri 官方 Linux 依赖：

```bash
sudo apt update
sudo apt install libwebkit2gtk-4.1-dev \
  build-essential curl wget file libxdo-dev libssl-dev \
  libayatana-appindicator3-dev librsvg2-dev
```

- 一键验收另需 `node`、`pgrep`、`xdotool` 与 ImageMagick（`import`/`identify`），以及图形 `DISPLAY`。无图形会话时不要用 fake API 结果冒充窗口验收。
- 准备**全新绝对隔离数据目录**，不要指向 `~/.syncore-ylx` 或其他真实数据根。

## 3. 影响与风险

D0 固定使用 fake runtime 和文件 SecretStore，不调用真实 Provider，不读取真实密钥。手动启动脚本对新建或空目录执行空库初始化，传入非空目录会复用已有内容。验收脚本要求开始时目录为空，随后创建证据目录并显式初始化空库。

脚本不修改系统代理、网络服务或生产数据库。窗口会启动真实本机 Host 和 WebKit 进程；完成标准包含对应 Host 退出，不允许遗留进程被当成通过。

## 4. 操作步骤

在项目根执行，数据目录使用新的绝对路径：

```bash
data_dir="$(mktemp -d)" && apps/desktop/scripts/run_linux_poc.sh "$data_dir"
```

脚本先构建前端和 Rust 壳，再启动窗口。从隔离根 `logs/desktop.jsonl` 的 `desktop.host.ready` 事件读取 `context.port`。用同一事件的 `operation_id`、`request_id` 和 `trace_id` 在 `logs/workbench.jsonl` 查找 `GET /api/health` 的 200 记录。直接运行二进制时，可传 `--repo`、`--data-dir`、`--workspace-dir`、`--python`；`--initialize-empty` 只用于全新空库。

## 5. 验证

在仓库根串行运行两种模式，第一轮成功后再执行第二轮。

```bash
CLOSE_MODE=window mise exec -- apps/desktop/scripts/verify_linux_poc.sh
CLOSE_MODE=signal mise exec -- apps/desktop/scripts/verify_linux_poc.sh
```

每次验收使用全新的临时数据根，检查脚本退出码和该次 `d0-evidence/` 下的结果。

- `http-sse.json` 中 `host_logs`、`failed_run`、`cancelled_run` 均应为 `passed`。成功 Run 应有 `message.delta` 和 `run.completed`。脚本收到 SSE 的 `run.started` 后发起取消，继续读取同一条流至 `run.cancelled`。若实际超时，`run.cancel_timeout` 必须关联取消请求。宽限期内结束时允许无超时告警，稳定复现超时见[受控测试](../modules/desktop-local/overview.md#10-验证与操作)。
- `summary.json` 中 `window`、`http_sse`、`host_cleanup`、`host_logs`、`desktop_logs` 应为 `passed`，`close_mode` 与本次方式一致。窗口关闭时 Shell 退出码为 0，SIGTERM 时为 143，两种模式的验收脚本均应返回 0。`window.png` 的颜色数须大于 16，另需目检业务页面。
- Shell 和 Host 均退出后，脚本使用同一轮请求、Run 和敏感标记复扫两端 JSONL，含 Host 轮转文件，并检查 `d0-evidence/shell.log` 有无 token 或正文标记。运行中的 `http-sse.json` 通过后，仍须等待退出检查完成并生成 `summary.json`。
- 核对 `desktop.host.starting` → `desktop.host.ready` → `desktop.host.stopped`。信号退出在停止前还有 `desktop.host.cancelled`，表示 Shell 收到退出信号。Host 应记录一次 `workbench.stopping`。日志权限、保留和脱敏要求见[总体架构 §9](../architecture/overview.md#91-桌面开发与便携验收日志)。

## 6. 失败处理与回滚

- **未取得端口**　先看本次 Shell 日志中的 `desktop.host.failed` 或 `desktop.host.timeout` 及 `error_code`。同一数据根再次成功取得日志锁后会清空旧记录，复现前只保留脱敏诊断。
- **窗口白屏、Host 没有 `GET /` 请求**：检查系统代理是否接管回环地址。D0 已在 WebKit 的 `WebsiteDataManager` 设置 `NoProxy`，不要通过永久修改 GNOME 代理掩盖问题。
- **图形驱动错误或不可见**：当前验证使用 X11 和软件渲染环境；先检查 `DISPLAY` 和 WebKitGTK。Wayland 尚未验收。
- **Python 不存在**：先准备 `app/backend/.venv`，或用 `--python` 指定项目虚拟环境解释器。
- **契约闸门失败**：只在新空目录使用 `--initialize-empty`；不要对旧库或生产库重复执行。
- **日志复扫失败**　按[关联规则](../modules/desktop-local/overview.md#9-可观测性与配置)核对本轮事件、文件权限和保留数量。只记录失败项，勿复制原始日志、token 或正文。
- **Host 残留**：验收失败即不通过。记录当前 Shell/Host PID 和隔离数据根日志；不要按进程名误杀其他 Host 实例。
- **回滚**：终止当前桌面进程，删除自己创建的临时数据目录。业务代码和浏览器启动路径不受影响。

## 7. 关联资料

- [desktop-local 总览](../modules/desktop-local/overview.md)
- [ADR-0021：桌面壳复用前端与 Python sidecar](../adr/0021-desktop-shell-python-sidecar.md)
- [双模式复验记录](../history/desktop-local/2026-12.md)
