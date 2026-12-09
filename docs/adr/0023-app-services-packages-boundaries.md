# ADR-0023：按 app、apps、services、packages 治理交付与复用边界

> ID：ADR-0023
> 状态：accepted
> 范围：repository
> 日期：2026-12-06
> Supersedes：ADR-0015
> Superseded by：无

## 背景与问题

ADR-0015 的模块化单体、真实复用准入和机器检查原则正确，但把 apps/web 固定为本地产品路径。引入 app 产品根后，需要只适配目录事实，不改变依赖治理原则。

## 决策

1. app/ 是当前本地工作台的唯一目标产品根；apps/ 承载其他独立应用入口（如 CLI 和未来桌面壳）；迁移期当前实现仍只在 apps/web。
2. services/ 只承载独立部署、独立数据和独立生命周期的运行单元；当前 FastAPI Host 不因此成为平台服务。
3. packages/ 只承载至少两个真实消费者复用的共享资产；公共契约继续是必须存在的特殊包。
4. 应用与服务之间只能通过 HTTP/IPC/消息契约交互；packages 不反向依赖 app、apps 或 services。
5. 保留 architecture-policy.yaml 与 AST 边界检查目标，并在 G4 最小实现，不为当前单一消费者提前拆公共包。
6. 桌面复用 app/frontend 构建产物，不复制业务页面；有第二个真实源码消费者时才复审 packages/ui。

## 备选方案

- 把所有复用代码提升 packages：会产生公共包泛滥与隐藏耦合。
- 按目录直接拆微服务：把本地复杂度转化为网络与运维复杂度。
- 只保留文字约定：边界会随实现漂移，仍需机器检查。

## 后果

- 目录迁移必须同步依赖规则、CI、脚本、生成物和文档。
- G4 才实施边界检查，不在 G0 借治理名义重构生产模块。
- 当前不存在合法的 app/apps 双写阶段。

## 当前架构落点

当前产品根为 app，其他应用位于 apps，服务与共享包位于 services/packages；architecture-policy.yaml 与 scripts/check_boundaries.py 已实现并接入 CLI/CI。产品根见 ADR-0016，桌面复用见 ADR-0021。

## 验证与复审

迁移时运行同一行为测试和生成物一致性；G4 用正反 import 用例验证边界检查。出现新部署单元或第二个真实消费者时复审。
