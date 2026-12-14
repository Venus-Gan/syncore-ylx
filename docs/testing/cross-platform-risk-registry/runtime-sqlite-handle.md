# runtime Home SQLite 句柄

- **风险**：`with sqlite3.connect(...)` 只提交事务、不关闭连接；Windows 上残留句柄让删除/隔离 runtime Home 抛 `WinError 32`。
- **正确做法**：`connection = sqlite3.connect(...)` + `finally: connection.close()`，或统一用 `conftest.runtime_sqlite()`。
- **自动检查**：`scripts/check_cross_platform_paths.py` 按 AST 接受 `finally` 中的真实 `close()` 或 `contextlib.closing()`，并追踪简单变量赋值推导出的 runtime Home 路径；注释中的 `close()` 不算。默认扫描测试与 `app/backend/src/runtime_fake.py`。
- **历史事故**：PR #6 永久删除 WorkspaceExpert 返回 500。
