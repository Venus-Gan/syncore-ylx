# ADR-0016：以 app 作为本地工作台产品根

> ID：ADR-0016  
> 状态：accepted  
> 范围：agent-workbench  
> 日期：2026-12-06  
> Supersedes：ADR-0011  
> Superseded by：无

## 背景与问题

ADR-0011 以 apps/web 同时表示 Web 前端和完整本地应用。产品需要让前端、后端与联合脚本具有清晰边界，并为未来桌面壳复用同一实现，而不是让 Web 入口代表整个产品。

## 决策

1. 目标产品根为 app/，包含 app/frontend、app/backend 和 app/scripts；前端与后端分离开发、独立测试和构建。
2. app/backend/src 直接承载应用模块，不增加无实际收益的具名 Python 包层。
3. 保留单 FastAPI 进程内嵌 octop-harness、应用 SQLite 与 runtime 状态分离、每 Conversation 单活跃 Run。
4. 当前实现仍位于 apps/web；迁移必须独立进行，先证明路径、构建和测试等价，再删除旧路径，禁止双写。
5. packaging 仅在有真实安装器时创建；当前不迁移目录、不实现安装器。

## 备选方案

- 保留 apps/web：无需迁移，但 Web 与产品身份继续混淆。
- 拆成 apps/frontend 与 apps/backend：能分开工程，却不能表达同一产品的联合交付。
- 迁入 services/api：混同本地产品与未来平台服务的生命周期。

## 后果

- 迁移会涉及 pnpm 工作区、uv/CLI、脚本、CI、文档和测试路径，必须与行为修复分开。
- 未来安装包组装前端静态资源、Python runtime 和锁定依赖；用户数据不进入安装目录。
- 目录迁移完成前，所有实现仍只写 apps/web。

## 当前架构落点

当前代码入口为 apps/web 与 apps/web/backend；目标映射见本地设计 06-current-repository-mapping。正式模块状态以模块索引为准。

## 验证与复审

迁移时分别运行前端构建/测试、后端测试、契约生成一致性、CLI 启动和 CI 路径检查。只有出现新的独立交付单元时才复审产品根。
