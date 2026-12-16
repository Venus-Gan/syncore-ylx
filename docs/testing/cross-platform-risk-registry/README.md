# 跨平台兼容风险登记表

任何新模块在写测试前，先检查这里是否已覆盖你的风险；没有就新增一条。

| ID | 风险 | 状态 | 规格 |
| --- | --- | --- | --- |
| owner-backup-links | 文件和目录符号链接、文件硬链接的创建权限与文件系统差异 | 按参数探测 | [owner-backup-links](owner-backup-links.md) |
| linux-execution-spool | Linux 目录句柄、权限、磁盘配额与原始字节 | 实机测试 | [linux-execution-spool](linux-execution-spool.md) |
| linux-process-identity | Linux PID 复用、进程组与 PID namespace | 实机测试 | [linux-process-identity](linux-process-identity.md) |
| git-private-change-set | 私有 Git object/tree、路径与 symlink 快照 | Linux 实机测试；Windows 未验证 | [git-private-change-set](git-private-change-set.md) |
| posix-absolute-path | `Path("/...")` | 已自动检查 | [POSIX-absolute-paths](POSIX-absolute-paths.md) |
| venv-interpreter | `.venv/bin` | 已自动检查 | [venv-interpreter](venv-interpreter.md) |
| runtime-sqlite-handle | `with sqlite3.connect` 不关闭 | 已自动检查 | [runtime-sqlite-handle](runtime-sqlite-handle.md) |
| posix-mode-assert | 直接断言 `st_mode` | 已自动检查 | [posix-mode](posix-mode.md) |
| subprocess-encoding | 子进程默认编码 | 人工核对 | [subprocess-encoding](subprocess-encoding.md) |
| windows-short-path | Windows 8.3 短路径比较 | 人工核对 | [windows-short-path](windows-short-path.md) |
| file-handle-release | 文件与目录句柄释放 | 有限静态检查 + 契约重试 | [file-handle-release](file-handle-release.md) |
| vite-watcher-handle | Vite watcher 持有 E2E runtime 目录 | watcher 排除 + Windows E2E | [vite-watcher-handle](vite-watcher-handle.md) |

`manifest.json` 是机器读取的事实源，`scripts/verify_cross_platform_registry.py` 在 CI 的 `registry` 作业校验它与规格文件一致。
