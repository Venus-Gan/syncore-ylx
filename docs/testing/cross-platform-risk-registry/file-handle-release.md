# 文件句柄释放延迟

- **风险**：Windows 上 SQLite 或安全扫描可能短暂占用 runtime Home，句柄释放晚于一次请求。
- **正确做法**：删除/隔离要有有限重试预算（`SYNCORE_DELETE_RETRY_SECONDS`，Windows 默认 10s），仍失败返回可重试 409；调用方（含 E2E）按契约轮询重试。
- **自动检查**：连接层由 `scripts/check_cross_platform_paths.py` 守护；删除重试由后端实现与 E2E 轮询保证。
- **历史事故**：PR #6 永久删除 WorkspaceExpert 先 500，后 409 但测试未重试。
