# ADR-0003：统一管理跨端契约并生成消费端产物

> ID：ADR-0003  
> 状态：accepted  
> 范围：contracts  
> 日期：2026-12-03  
> Supersedes：无  
> Superseded by：无

## 背景与问题

React、FastAPI、Tauri 和 Kafka 消费端若分别维护字段与类型，容易出现 Schema 不一致、运行时错误和跨端排障困难。

## 决策

由 `packages/contracts` 统一归属 IPC、Kafka、日志、错误和版本契约。HTTP API 以 FastAPI 为事实源，导出 OpenAPI 快照并生成 TypeScript 类型与 Client；其他契约使用明确源定义生成消费端产物。

## 备选方案

各端手写类型初期较自由，但会重复维护且缺少兼容约束。仅依靠人工评审无法稳定防止生成物过期。

## 后果

契约变化需要核对生产者、消费者、生成物和迁移策略。CI 应检查生成一致性；生成文件不通过手工编辑形成第二事实源。

## 当前架构落点

见[总体架构的公共契约](../architecture/overview.md)及[公共契约模块总览](../modules/contracts/overview.md)。日志、错误和全链路 ID 技术 Envelope 草案已落地；工作台 OpenAPI 已随 P0 生成；IPC 和领域事件仍待实现。

## 验证与复审

首个 HTTP、IPC 或事件契约实现时，增加生成一致性及生产者/消费者兼容测试，再固定具体生成工具。
