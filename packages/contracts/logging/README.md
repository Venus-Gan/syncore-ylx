# 结构化日志 Envelope

Schema：[log-event.schema.json](log-event.schema.json)，当前为 `draft`、`schema_version=1`。

## 必填字段

`schema_version`、`timestamp`、`level`、`environment`、`service`、`service_version`、`event`、`message`。

## 可选关联字段

`operation_id`、`request_id`、`trace_id`、`span_id`、`client_id`、`user_id`、`tenant_id`、`run_id`、`attempt_id`、`invocation_id`、`conversation_id`、`error_code`、`duration_ms`、`context`。

系统启动或定时任务可能没有 HTTP `request_id`；当存在调用链时必须传播可用的关联字段，而不是为满足 Schema 编造值。

## 语义约束

- 时间使用 RFC 3339，并归一化为 UTC、以 `Z` 结尾。
- 日志级别为 DEBUG / INFO / WARN / ERROR / FATAL。
- `event` 使用稳定的小写点分标识；程序化检索不依赖自然语言 `message`。
- `error_code` 只校验技术格式，具体业务码在对应业务模块登记。
- `context` 不允许常见敏感键名；Schema 不能识别所有敏感值，日志实现仍需在序列化前脱敏。
- 未知顶层字段会被拒绝，防止客户端与服务端默默增加不兼容字段。

通用示例使用 `system.health.checked` 等技术事件，不预定义专家、技能或连接器领域事件。
