# H3-S1 Fake 输出与生命周期契约证据

> 状态：实现候选完成，待 Lead 集成验收；基线 55e0d9b。

## 公开 seam

- `ExecutionBackend/ExecutionHandle`：共享契约检查顺序事件、一次终态、重复 wait/cancel、事件 execution_id/tool_call_id 和重复 backend close。
- `OutputPolicy/ProcessResult`：preview 与 spool 独立预算，公开 per-stream preview、omitted、spool metadata 和 output_limit_reached。

## 已验证行为

- preview N-1/N/N+1、head/tail、准确 omitted 和总预算。
- spool N-1/N/N+1、observed/stored bytes、artifact_truncated 与 stored SHA-256。
- truncate 保留真实 scenario 退出码；terminate 使用取消结算并独立设置 output_limit_reached。
- UTF-8 逐字节跨块、二进制输入、stdout/stderr 分流和事件关联 ID。
- Fake 不导入或调用宿主进程 API；bash/execute 白名单仍关闭。

## 验证命令

```bash
mise exec -- uv run --directory app/backend --no-sync --group dev pytest -q
mise exec -- uv run --directory app/backend --no-sync --group dev ruff check <S1 files>
mise exec -- uv run --directory app/backend --no-sync --group dev ruff format --check <S1 files>
```

结果：后端全量测试 100% 通过；Ruff lint/format 通过。依赖经国内 PyPI/Rust 镜像下载，锁文件未改。

## 未验证边界

- 未实现或验证真实 bwrap、Host 进程、ProcessIdentity、进程树回收。
- 未落盘 execution_spool Artifact，未验证 ENOSPC、授权下载或 Workspace/Run 删除。
- 未改 HTTP/OpenAPI、生产日志或 Shell 白名单；日志 §8.1 无新增运行路径可验收。
- S1 只建立共享契约，不能据此宣称 H3 真实执行或生产编码闭环完成。
