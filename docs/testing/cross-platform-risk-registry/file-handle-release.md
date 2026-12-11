# 文件句柄释放延迟 / 访问被拒

- **风险**：Windows 上 SQLite 连接（含 Node `node:sqlite` 的 `DatabaseSync`）即使在 `close()` 后，句柄也可能延迟释放；此时删除/重命名所在目录会抛 `[WinError 32]` 或 `[WinError 5] Access is denied`。
- **正确做法**：
  - 生产删除/隔离要有有限重试预算（`SYNCORE_DELETE_RETRY_SECONDS`，Windows 默认 30s），仍失败返回可重试 409。
  - 测试**不要在待删除目录内直接打开 SQLite**；如需读取，拷贝到临时目录后再查（见 `h2-acceptance.checkpointRows`），保证目标目录无句柄。
- **自动检查**：连接层由 `scripts/check_cross_platform_paths.py` 守护；删除重试由后端实现与 E2E 轮询保证。
- **历史事故**：PR #6 永久删除 WorkspaceExpert —— fake runtime 写 checkpoint 未关闭（`WinError 32`）；随后测试自身用 `node:sqlite` 读目标目录 `checkpoints.sqlite` 未释放（`WinError 5`）。Defender 排除只是额外保险，不是根因。
