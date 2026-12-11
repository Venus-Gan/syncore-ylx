# runtime Home SQLite 句柄

- **风险**：`with sqlite3.connect(...)` 只提交事务、不关闭连接；Windows 上残留句柄让删除/隔离 runtime Home 抛 `WinError 32`。
- **正确做法**：`connection = sqlite3.connect(...)` + `finally: connection.close()`，或统一用 `conftest.runtime_sqlite()`。
- **自动检查**：`scripts/check_cross_platform_paths.py`（仅 `.octop`/`memory.sqlite`/`checkpoints.sqlite` 等 runtime Home 库）。
- **历史事故**：PR #6 永久删除 WorkspaceExpert 返回 500。
