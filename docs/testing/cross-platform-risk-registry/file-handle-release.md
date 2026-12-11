# 文件与目录句柄释放

- **风险**：Windows 上未关闭的 SQLite 连接、目录 watcher 或其他进程句柄会让删除/重命名 runtime Home 抛出 `[WinError 32]` 或 `[WinError 5] Access is denied`。不能仅凭错误码断定是 SQLite、杀毒软件或权限配置。
- **正确做法**：
  - SQLite 连接必须在 `finally` 或 `contextlib.closing()` 中显式关闭。
  - 生产删除/隔离保留有限重试预算（`SYNCORE_DELETE_RETRY_SECONDS`，Windows 默认 30s），仍失败返回可重试 409。
  - 数据库提交后的 quarantine 清理失败可保留受控 `.deleting-*` 作为恢复证据，应用启动时必须重试；成功删除的 E2E 同时断言无 quarantine 残留。
  - 测试如需读取 runtime DB，可复制到临时目录后查询，但这只是隔离措施，不能替代占用者诊断。
  - 持续失败时在进程仍存活期间采集 Handle/Restart Manager 证据，确认 PID、进程与具体目录或文件。
- **自动检查**：连接层由 `scripts/check_cross_platform_paths.py` 提供有限静态检查；删除重试由后端实现与 E2E 轮询覆盖。静态检查不能证明所有句柄均已释放。
- **历史事故**：PR #6 早期 fake runtime 的 `with sqlite3.connect(...)` 未关闭已改为显式 `close()`；后续持续 `WinError 5` 则经 Handle 证实来自 Vite watcher，见 [vite-watcher-handle](vite-watcher-handle.md)，不是 Node SQLite 或 Defender。
