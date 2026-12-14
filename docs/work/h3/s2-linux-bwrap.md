# H3-S2 Linux bwrap 最小真实执行证据

> 状态：本票实现与验证完成，待 Lead 集成验收；基线 6491f25。

## 公开 seam 与实现

- 通过既有 `ExecutionBackend/ExecutionHandle` 启动真实 bwrap，复用 S1 的事件顺序、关联 ID、有界输出、取消、超时、重复 wait/close 和 output_limit_reached 契约。
- `execution/bwrap.py` 只启动 `/usr/bin/bwrap`；字符串命令在 jail 内交给 `/bin/sh -c`，没有 Host execute fallback。
- 默认 unshare user/PID/IPC/UTS/network、cap-drop ALL、clearenv；系统目录只读，工作根按原绝对路径挂载，私有 HOME/TMPDIR 位于独立 tmpfs。
- 工作根挂载后覆盖只读 `.git`，递归遮蔽 dotenv、.octop、.ssh、.aws、SecretStore 与声明凭据；gitfile、嵌套 Git 工作树和敏感 symlink fail closed。
- 完成挂载后重挂只读 `/tmp` 与 `/` 骨架，避免在 `/etc` 或工作根父链创建文件；授权工作根和私有 HOME/TMPDIR 子挂载保持可写。

## 真实 Linux 安全矩阵

- 工作根内写入成功，嵌套 cwd 的 `pwd` 保持宿主绝对路径；私有 `$HOME` 与 `$TMPDIR` 同时写入、回读成功；写 `/etc` 和工作根外失败。
- 额外 writable root 与 working root 外 readable root 均在创建任何进程前以 `sandbox_unrepresentable` 拒绝。
- `/proc/net/dev` 仅包含 loopback；宿主 secret 和代理环境不可见，根级/嵌套敏感文件无内容或不可访问。
- 真实 Git 仓库内 `status/diff/log` 成功，直接写 `.git` 失败。
- network=enabled、danger_full_access、gitfile、敏感 symlink 和缺失 bwrap 在进程创建前拒绝。
- 损坏 bwrap 返回非零，Host sentinel 未创建；取消、超时、truncate 和显式 terminate 均通过 S1 共享契约。
- 正常、非零退出、取消和超时日志携带 operation/run/attempt/execution/tool_call ID，不记录命令输出或环境值；`operation_id` 有逐记录断言。

## 验证命令与结果

```bash
mise exec -- uv run --directory app/backend --no-sync pytest -q
mise exec -- uv run --directory app/backend --no-sync ruff check src/execution/bwrap.py tests/test_h3_execution_bwrap.py tests/test_h3_execution_bwrap_linux.py tests/test_h1_execution_values.py
mise exec -- uv run --directory app/backend --no-sync ruff format --check src/execution/bwrap.py tests/test_h3_execution_bwrap.py tests/test_h3_execution_bwrap_linux.py tests/test_h1_execution_values.py
mise exec -- python scripts/check_cross_platform_paths.py
mise exec -- uv run --directory apps/cli --no-sync --extra dev python ../../scripts/check_internal_architecture.py
```

- 后端全量：584 项通过，8 条既有 Octop DeprecationWarning。
- Lead 验收补充后，两组 bwrap 相关测试 16 项通过（含 HOME/TMPDIR、额外 roots 和 operation_id 回归），无需修改挂载实现。
- Ruff check/format、跨平台路径（104 个测试文件）通过。
- 内部架构：16 条 legacy 基线，0 新增，0 过期。
- 新 worktree 依赖经清华 PyPI 镜像同步；锁文件未改。

## 未验证与后续边界

- S2 只提供 adapter 和基本生命周期；未实现 #11 ProcessIdentity、PID 复用保护、完整后代树回收或 Host 全关闭矩阵。
- 未实现 #12 磁盘 execution_spool Artifact、ENOSPC、授权下载与删除；当前仅有有界内存统计。
- 未实现 #10 ToolchainGrant；PATH 是固定系统路径，不继承宿主 PATH。
- 未实现 Shell 工具、审批、ChangeSet 或真实模型闭环；bash/execute 生产白名单保持关闭。
- 真实矩阵仅 Linux x86_64 + bubblewrap 0.11.1；Windows/macOS 不因此获得沙箱能力承诺。
