# H3-S5 阶段 A：Host 磁盘输出

[Issue #12](https://github.com/Venus-Gan/syncore-ylx/issues/12) · [H3 规范 §2.3、§6](../../specs/local-harness/h3-execution-sandbox.md) · [S4 进程生命周期](s4-process-lifecycle.md)

## 范围和接缝

- [Linux bwrap](../../../app/backend/src/execution/bwrap.py) 将 stdout、stderr 的原始字节分别交给 [ExecutionSpool](../../../app/backend/src/execution/spool.py)。Host 可传入绝对目录 `spool_root`，默认使用 `scope.runtime_home/execution_spool`；父目录应已存在。同一 Attempt 的所有调用须使用同一受管根和配额。根不能与工作树或系统目录挂载重叠。
- 按 Attempt ID 摘要隔离目录。目录 0700，文件 0600，逐层通过目录 fd 打开并拒绝跟随 symlink；不接受多硬链接或非私有常规文件。按 Attempt 目录加锁，在检查已存文件大小后写入，避免不同 handle 抢占同一份余额。默认每流 8 MiB、每 Attempt 共 16 MiB，不预先平分；保留文件前缀和已存内容的 SHA-256。没有保存字节的流不发布 ID。
- 每流独立保留有限的首尾预览窗口。达到 spool 上限后默认继续读至 EOF，保留真实退出码和观察字节数。仅显式 `terminate` 走 S4 取消路径并标记 `output_limit_reached`。若取消或超时先发生，TERM 处理器追加的超额输出不改变终止原因；强杀等情况独立标记未知副作用。
- 创建或写入失败后停止写该流，清除本流残片，继续 drain。结果按未存储结算，不以磁盘故障伪造输出超限。终态前按流发一次 `ProcessEvent.failed`，数据为 `spool_no_space:stdout` 等固定码和流名，其他码为 `spool_io_error`、`spool_cleanup_failed`、`spool_incomplete`。若磁盘操作超过 S4 drain 期限，不发布该文件，标记未知副作用；待在途写入结束后尽力清理。Host 沿用 S4 日志所有权、关联 ID 与单条终态，不记录文件路径、原始错误、命令或输出。
- 阶段 B 可沿用 `SpoolMetadata.artifact_id` 建立 Artifact 关联。调用方必须先按 Conversation owner、Run 和 Attempt 授权，再由 Host 构造 `ExecutionSpool(root, attempt_id)`，调用 `read_page(artifact_id, offset=..., limit=...)` 读取原始字节（页长 1–65536，EOF 为空），或 `delete(artifact_id)` 删除指定文件。文件 ID 不是授权凭据。本阶段不写数据库、RunEvent，不提供下载、Workspace/Run 删除编排或全局 GC，不开放生产 Shell。

## 验证证据

[Linux 实机与故障测试](../../../app/backend/tests/test_h3_spool_linux.py) 覆盖双流各 8 MiB 的 N−1/N/N+1、独立摘要、真实尾部与退出码 23；跨 backend 并发共享小额 Attempt 配额；创建失败、短写后零写或通过 Linux `/dev/full` 返回真实 ENOSPC 后仍排空 2 MiB 并保留退出码 13。另测迟到写入清理、超时/取消/显式输出终止竞争、私有权限、非法页范围、跨 Attempt 访问及链接替换。未模拟整块文件系统耗尽，未验证非 Linux 平台。

~~~bash
(cd app/backend && mise exec -- uv run --no-sync pytest -o addopts= -q tests/test_h1_execution*.py tests/test_h3*.py tests/test_host_logging.py tests/test_logging.py --tb=short)
(cd app/backend && mise exec -- uv run --no-sync ruff check src/execution/{spool,bwrap}.py tests/{test_h1_execution_values,test_h3_spool_linux}.py)
(cd app/backend && mise exec -- uv run --no-sync ruff format --check src/execution/{spool,bwrap}.py tests/{test_h1_execution_values,test_h3_spool_linux}.py)
mise exec -- uv run --directory apps/cli --locked --extra dev python ../../scripts/check_internal_architecture.py
mise exec -- python scripts/check_cross_platform_paths.py
mise exec -- python scripts/verify_cross_platform_registry.py
mise exec -- python scripts/check_docs.py
~~~
