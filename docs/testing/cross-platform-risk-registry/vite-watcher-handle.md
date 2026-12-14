# 开发服务器 watcher 目录句柄

- **风险**：Vite/chokidar 会监视前端根目录。若 E2E runtime 数据也放在该根目录下，Windows watcher 会持有新建目录句柄，使 runtime Home 的改名隔离持续失败；Linux 通常不会暴露同一问题。
- **正确做法**：E2E 数据优先放到源码 watcher 之外；必须放在前端根目录时，在 E2E Vite 配置中通过 `server.watch.ignored` 排除整个数据目录，不监视数据库、checkpoint 或诊断工具。
- **回归方式**：Windows Playwright 永久删除 WorkspaceExpert 必须成功；出现持续 409 时，在测试进程仍存活期间用 Handle 对比 watcher PID 与测试 PID，不能靠延长重试猜测。
- **已验证事故**：运行 48705820975 中，另一个 Node PID 在 Run 和 checkpoint 读取前已持有 runtime Home/`.octop`；`run_frontend_for_e2e.mjs` 排除 `**/.e2e-data/**` 后，运行 48707127593 的所有采样均无匹配，Windows 42 条 E2E 通过。
