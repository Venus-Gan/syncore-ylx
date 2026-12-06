# ADR-0004：统一使用 ELK Stack 管理结构化日志

> ID：ADR-0004  
> 状态：superseded
> 范围：observability  
> 日期：2026-12-03  
> Supersedes：无  
> Superseded by：[ADR-0022](0022-local-jsonl-langfuse-otel.md)

## 背景与问题

客户端、FastAPI 和 Worker 若使用不同日志字段，将无法稳定关联一次用户操作的前后端处理，也难以统一检索和排障。

## 决策

统一使用 ELK Stack（Elasticsearch、Logstash、Kibana）管理结构化 JSON 日志。日志字段与全链路 ID 遵循公共契约，客户端、服务端和异步任务保持相同语义。

## 备选方案

分散日志检索会增加跨端关联成本。只采集服务端日志则无法完整定位客户端操作，因此客户端日志也需要明确的保存和上报边界。

## 后果

需要统一字段、时间、级别、脱敏和保留策略。ELK Stack 只覆盖日志；指标、分布式链路追踪和告警仍需独立选型，不将日志平台描述为完整可观测性方案。

## 当前架构落点

见[总体架构的日志与调用链](../architecture/overview.md)及[日志 Envelope 草案](../../packages/contracts/logging/log-event.schema.json)。

## 验证与复审

日志草案已通过 Schema 校验；后续仍需通过包含重试和异步任务的真实跨端用例验证 `operation_id`、`request_id`、`trace_id` 的关联与检索，再评估正式采用。
