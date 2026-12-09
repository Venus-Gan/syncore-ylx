# ADR-0022：本地观测采用 JSONL、Langfuse 与可选 OTel

> ID：ADR-0022
> 状态：accepted
> 范围：observability
> 日期：2026-12-06
> Supersedes：ADR-0004
> Superseded by：无

## 背景与问题

ADR-0004 默认以 ELK 统一管理全部结构化日志，对单本地用户产品过重，也不能覆盖 Agent trace 与评测。需要本地自足的审计日志，并按需启用 Agent 观测和开放遥测。

## 决策

1. 本地默认使用结构化 JSONL，遵循公共日志 Envelope 与 operation_id、request_id、trace_id 规则。
2. Langfuse 复用 octop-harness 已有 callback 能力，默认关闭；Host 审计不得因外部上报关闭或故障而消失。
3. OTel 是可选 traces/metrics/logs 接入，不要求当前部署额外基础设施。
4. ELK 仅作为未来平台或明确需求下的日志 sink，不是本地默认依赖。
5. 日志、trace、事件与导出均须脱敏；密钥和敏感正文不进入观测后端。

## 备选方案

- 本地默认 ELK：检索能力强，但安装与资源成本不符合当前产品。
- 只用 Langfuse：覆盖 LLM trace，却不能替代本地审计和一般应用日志。
- 只输出自由文本：实现简单，但无法稳定关联、检索和测试。

## 后果

- 需要定义 JSONL 轮转、权限、保留、诊断与备份边界。
- Langfuse 开启后需验证 session/trace/run 元数据、flush、脱敏和故障隔离。
- 当前不因此新增远程 worker、MQ 或平台日志服务。

## 当前架构落点

当前 logging_setup.py 与公共日志 Schema 提供独立 JSONL 审计；observability.py 已复用 Octop LangfuseConfig/Tracer/CallbackHandler，默认关闭，支持 Run metadata 与故障隔离。OTel 仍为可选后续能力。

## 验证与复审

验证正常、失败、取消日志关联，默认零上报、开启后的 trace 对齐、flush 与敏感值扫描。出现真实平台集中检索需求时再评估 ELK sink。
