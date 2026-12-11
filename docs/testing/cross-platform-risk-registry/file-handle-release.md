# 文件句柄释放延迟 / 访问被拒

- **风险**：Windows 上 SQLite 或实时防护（Defender）可能占用 runtime Home，删除/重命名时抛 `[WinError 32]` 或 `[WinError 5] Access is denied`。
- **正确做法**：删除/隔离要有有限重试预算（`SYNCORE_DELETE_RETRY_SECONDS`，Windows 默认 30s），仍失败返回可重试 409；调用方（含 E2E）按契约轮询重试。
- **CI 环境**：GitHub Windows runner 的 Defender 实时扫描会持续占用新写入的 SQLite。工作流在 Windows E2E 前把 `.e2e-data` 加入 Defender 排除（最小范围）；这是环境干扰，不是产品缺陷，不能靠放宽产品断言掩盖。
- **自动检查**：连接层由 `scripts/check_cross_platform_paths.py` 守护；删除重试由后端实现与 E2E 轮询保证。
- **历史事故**：PR #6 永久删除 WorkspaceExpert 先后出现 `WinError 32`（500）、`WinError 5`（409，Defender 占用）。
