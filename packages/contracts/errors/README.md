# HTTP 错误响应 Envelope

Schema：[error-response.schema.json](error-response.schema.json)，当前为 `draft`、`schema_version=1`。

## 当前范围

只定义 HTTP 错误响应外壳：

- `code`：稳定的机器可读错误码。
- `message`：面向调用方的可阅读说明。
- `request_id` 与 `trace_id`：定位本次失败请求及调用链。
- `operation_id`：可选，用于关联一次完整用户操作。
- `retryable`、`retry_after_ms`：可选重试提示。
- `details`：可选、安全的结构化补充信息。

HTTP 状态码由 HTTP 响应承载，不在 body 中复制。`message` 不用于程序化分支，生产响应不返回堆栈。

## 业务边界

当前只校验错误码格式，不定义具体业务错误目录。`VALIDATION_FAILED`、`UPSTREAM_UNAVAILABLE` 等技术码的注册与 HTTP 映射在首个服务端实现时确定；`SKILL_*`、`EXPERT_*` 等领域码必须等待业务设计。

字段新增应优先保持可选和向后兼容；删除、重命名或改变语义需要新契约版本及迁移说明。
