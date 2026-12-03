# 本次工作台与环境治理简要记录

日期：2026-12-03

## 已完成

- 实现本地 Agent 工作台 P0：FastAPI、SQLite、Run、SSE、取消、HITL、A2UI 表格、Artifact、刷新与重启恢复。
- Web 提供完整明暗主题、Lucide 图标、响应式和 reduced-motion；无表情符号。
- 建立 OpenAPI、RunEvent Schema、受信 Catalog 和 TypeScript 生成链。
- 实现 `ylx setup/dev/generate contracts/test` 的真实命令编排。
- 使用 mise 管理 Python、Node、uv、pnpm，删除临时 `.tools`、个人 shim 和机器绝对路径。

主要本地提交：

- `c3700fd`：实现本地工作台 P0 垂直切片。
- `bfd5c07`：统一使用 mise 管理开发环境。

## 本次需要保留的教训

- 不做全局 Node/Python 版本切换，统一通过 `mise exec` 使用项目工具链。
- 项目依赖仍由 uv、pnpm 和锁文件管理；`.venv`、`node_modules` 在各自系统重建，不跨环境复制。
- 镜像只改变下载通道，不改变依赖版本或 lock；缓存不是事实源。
- 沙箱限制、网络问题和真实产品缺陷要分开处理，不通过降低检查或修改用户权限掩盖。
- 密钥只进入忽略的 `.env`，不进入日志、前端或提交。
- **本次也存在过度设计：可选锁文件、重复 hash 校验、复杂缓存和下载策略不应成为默认。后续以 mise/uv/pnpm 原生能力为主，文档只保留必要约束，不再自行增加一套框架。**

## 对 4080 的实际操作

- 通过 SSH 核对 `~/DSHProjet/syncore-ylx`：当时与本机、GitHub 同为 `f26ac4d`，Git 工作区干净，`main` 也一致。
- 检查了分支、HEAD、tree、remote、stash、跟踪文件数和忽略目录；没有修改 4080 的项目代码、配置、提交或远程分支。
- 曾尝试在 `/tmp/syncore-wheels` 下载一个 Windows wheel 以改善本机网络，但未用于项目。该部分下载文件已删除，4080 仓库再次确认干净。
- 尚未在 4080 安装 mise、执行项目测试或运行真实模型 Smoke，后续在 Linux 上执行。

## 后续

在 4080 上按统一入口验证：

1. `mise install`
2. `mise exec -- uv run --directory apps/cli --extra dev ylx setup`
3. `mise exec -- uv run --directory apps/cli --extra dev ylx test`
4. `mise exec -- uv run --directory apps/cli --extra dev ylx dev`

- 配置 `apps/web/backend/.env` 后执行 DeepSeek Smoke，不能用 fake runtime 代替真实模型结果。
- 通过 GitHub Actions 验证 Linux、Windows、macOS 的 fresh install 和测试。
- pnpm Windows operation lock 仅是当前 DSH 沙箱的限制，不作为通用项目规则，也不据此判定普通 Windows 或 Linux 不可用。
