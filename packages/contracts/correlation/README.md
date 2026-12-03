# 全链路 ID 与传播

Schema：

- [id.schema.json](id.schema.json)：ID 格式的唯一事实源。
- [context.schema.json](context.schema.json)：跨端上下文对象。

当前均为 `draft`，不包含业务资源 ID 或用户权限语义。

## ID 生命周期

| 字段 | 格式 | 生命周期 |
| --- | --- | --- |
| `operation_id` | `op_` + 32 位小写十六进制 | 一次用户操作或独立后台操作；重试保持不变 |
| `request_id` | `req_` + 32 位小写十六进制 | 单次 HTTP 请求；每次重试生成新值 |
| `trace_id` | 32 位小写十六进制，非全零 | 同一调用链内传播；独立请求可建立新 trace |
| `span_id` | 16 位小写十六进制，非全零 | 标识调用链中的一个工作单元 |
| `parent_span_id` | 同 `span_id` | 标识直接父工作单元 |

UUIDv4/UUIDv7 可以作为 operation/request 的来源，转换为小写无前缀冲突的十六进制形式。ID 是不透明关联值，不编码用户、业务状态或敏感信息。

## HTTP 传播

- 使用 W3C `traceparent` 携带 `trace_id` 与当前 `span_id`。
- 使用 `X-Operation-ID` 传播 `operation_id`。
- 使用 `X-Request-ID` 标识单次 HTTP 请求。
- 客户端在操作开始时生成 operation；服务端验证格式，无效值不直接进入日志或下游。
- 同一调用链继续传播 trace；重试通过 operation 聚合，request 用于区分每次尝试。

## Tauri IPC 传播

IPC 参数使用 `context` 字段承载 `context.schema.json`。桌面前端在操作入口创建上下文，`src-tauri` 校验后继续传递；本地命令没有 HTTP 请求时不生成虚假的 `request_id`。

## Kafka 传播

消息 header 使用 UTF-8 字符串：

```text
operation_id
trace_id
span_id
request_id（仅当确有对应 HTTP 请求）
```

具体领域事件的 payload 和事件名称尚未设计；当前只规定关联上下文的传播方式。

## 后台与定时任务

没有客户端上下文时，由任务调度方创建新的 operation 和 trace；存在父任务时保留父 operation，并按调用链规则创建或传播 trace。重试不覆盖原始 request 的日志记录。
