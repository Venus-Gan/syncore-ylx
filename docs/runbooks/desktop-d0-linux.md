# Desktop D0 Linux PoC 启动与验收

> 所属模块：`desktop-local`
> 适用环境：local / Linux X11
> 状态：verified
> 最后验证：2026-12-11
> 对应版本或提交：工作树实现；提交后以模块历史为准

## 1. 目标与完成标准

启动真实 Tauri 云灵汐窗口，复用 `app/frontend` 构建产物与 Python Host，并验证：

1. 窗口非空白，Host 健康检查、token 和 bootstrap 通过。
2. 隔离 fake Run 产生 `run.started`、`message.delta` 与 `run.completed(status=succeeded)`。
3. 关闭窗口或发送 SIGTERM 后，当前 Shell 持有的 Host 子进程退出。

本手册只证明 Linux X11 开发态 PoC，不是 Windows/macOS、真实 Provider、生产 sidecar 或安装包验收。

## 2. 前置条件

- 项目工具经 `mise install` 提供；Rust 使用 `stable` channel，工程最低版本为 1.90，允许后续兼容更新。
- 前端和 Host 开发依赖已安装，`app/backend/.venv` 可用。
- Ubuntu/Debian 安装 Tauri 官方 Linux 依赖：

```bash
sudo apt update
sudo apt install libwebkit2gtk-4.1-dev \
  build-essential curl wget file libxdo-dev libssl-dev \
  libayatana-appindicator3-dev librsvg2-dev
```

- 一键验收另需 `xdotool` 与 ImageMagick（`import`/`identify`），以及图形 `DISPLAY`。无图形会话时不要用 fake API 结果冒充窗口验收。
- 准备**全新绝对隔离数据目录**，不要指向 `~/.syncore-ylx` 或其他真实数据根。

## 3. 影响与风险

D0 固定使用 fake runtime 和文件 SecretStore，不调用真实 Provider，不读取真实密钥。只有目录为空时才经项目既有命令执行空库初始化；非空目录由启动脚本复用，不重复初始化。

脚本不修改系统代理、网络服务或生产数据库。窗口会启动真实本机 Host 和 WebKit 进程；完成标准包含对应 Host 退出，不允许遗留进程被当成通过。

## 4. 操作步骤

在项目根执行，数据目录使用新的绝对路径：

```bash
apps/desktop/scripts/run_linux_poc.sh /tmp/yunlingxi-desktop-d0-manual
```

脚本先构建前端和 Rust 壳，再启动窗口。Host 使用动态回环端口，日志位于指定数据根的 `logs/`。直接运行二进制时，可传 `--repo`、`--data-dir`、`--workspace-dir`、`--python`；`--initialize-empty` 只用于全新空库。

## 5. 验证

窗口关闭验收：

```bash
apps/desktop/scripts/verify_linux_poc.sh
```

Unix 信号验收：

```bash
CLOSE_MODE=signal apps/desktop/scripts/verify_linux_poc.sh
```

脚本使用新的临时数据根，输出 `http-sse.json`、`window.png` 和 `summary.json`。成功摘要包含：

```json
{"window":"passed","http_sse":"passed","close_mode":"window","host_cleanup":"passed"}
```

窗口截图至少有 16 种颜色，避免纯白截图被误判为成功；截图仍需人工复核业务页面，不把颜色数当成完整 UI 正确性证明。

## 6. 失败处理与回滚

- **窗口白屏、Host 没有 `GET /` 请求**：检查系统代理是否接管回环地址。D0 已在 WebKit 的 `WebsiteDataManager` 设置 `NoProxy`，不要通过永久修改 GNOME 代理掩盖问题。
- **图形驱动错误或不可见**：当前验证使用 X11 和软件渲染环境；先检查 `DISPLAY` 和 WebKitGTK。Wayland 尚未验收。
- **Python 不存在**：先准备 `app/backend/.venv`，或用 `--python` 指定项目虚拟环境解释器。
- **契约闸门失败**：只在新空目录使用 `--initialize-empty`；不要对旧库或生产库重复执行。
- **Host 残留**：验收失败即不通过。记录当前 Shell/Host PID 和隔离数据根日志；不要按进程名误杀其他 Host 实例。
- **回滚**：终止当前桌面进程，删除自己创建的临时数据目录。业务代码和浏览器启动路径不受影响。

## 7. 关联资料

- [desktop-local 总览](../modules/desktop-local/overview.md)
- [ADR-0021：桌面壳复用前端与 Python sidecar](../adr/0021-desktop-shell-python-sidecar.md)
- [Desktop Shell 历史](../history/desktop-local/README.md)
