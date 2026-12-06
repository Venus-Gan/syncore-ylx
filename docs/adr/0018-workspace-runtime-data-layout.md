# ADR-0018：保留本地数据根并按 Workspace 派生 runtime 目录

> ID：ADR-0018  
> 状态：accepted  
> 范围：agent-workbench  
> 日期：2026-12-06  
> Supersedes：ADR-0012  
> Superseded by：无

## 背景与问题

ADR-0012 正确地区分了用户 Workspace 与 Agent Home，但以 profile-id 派生私有目录，并把 providers.yaml 画入固定布局。领域模型与 Provider 权威存储变化后，需要替代内部布局，同时保留已验证的数据根原则。

## 决策

1. 数据根仍为 ~/.syncore-ylx，SYNCore_DATA_DIR 是显式覆盖；不可写时启动失败，不回退仓库或临时目录。
2. 用户 Workspace 与 runtime 私有目录继续分离；目标目录为 workspaces/<workspace_id>/runtime/，octop agent_id 的目标值为 workspace_id。
3. 数据根包含 Host SQLite、设置、日志、缓存和 Workspace runtime 状态；Provider 权威配置进入 Host SQLite，不再固定 providers.yaml。
4. 密钥仍不进入 SQLite、日志、SSE 或普通 API 响应，只保存 secret_ref。
5. 旧 agents/<profile_id> 迁移必须停写、备份并校验 checkpoint/memory。若保留旧 runtime id，Host 必须持久化 workspace_id ↔ runtime_id，禁止猜测映射。
6. SYNCore_DATABASE_URL 的高级覆盖语义与数据根解耦；备份必须同时考虑 Host DB、Workspace 与 runtime 状态。

## 备选方案

- 使用 platformdirs：符合平台惯例，但违背已批准的透明固定数据根。
- 把 runtime 状态写入 Workspace：会污染用户项目并暴露内部文件。
- 直接改目录键：实现简单，却会使历史 checkpoint/memory 看似消失。

## 后果

- 需要显式迁移、回滚限制、备份恢复与跨平台路径测试。
- runtime id 与 Workspace id 在过渡期可以不同，但必须有持久映射。
- 当前布局尚未迁移，不得将目标路径写成已实现。

## 当前架构落点

当前 config.py 已实现数据根覆盖，store.py/main.py 仍使用 Profile 派生目录；目标迁移与 ADR-0017、ADR-0019 协调。

## 验证与复审

验证停写迁移、checkpoint/memory 可读、重复迁移、失败恢复、只读目录、备份恢复和符号链接/路径逃逸。改变固定数据根或便携模式时复审。
