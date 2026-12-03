# 公共契约使用与演进

实际 Schema 位于 `packages/contracts`，本目录记录使用、评审、兼容和迁移规则，不复制字段定义。

## 当前技术草案

| 契约 | 事实源 | 状态 |
| --- | --- | --- |
| 全链路 ID | [id.schema.json](../../packages/contracts/correlation/id.schema.json) | draft |
| 全链路上下文 | [context.schema.json](../../packages/contracts/correlation/context.schema.json) | draft |
| 日志 Envelope | [log-event.schema.json](../../packages/contracts/logging/log-event.schema.json) | draft |
| HTTP 错误 Envelope | [error-response.schema.json](../../packages/contracts/errors/error-response.schema.json) | draft |

这些草案不包含领域模型、领域事件或业务错误码。业务流程明确后，先在对应模块地图中定义语义，再添加独立 Schema。

## 草案到采用

1. `draft`：结构和校验测试存在，可以评审和试验，不承诺长期兼容。
2. 使用一个真实技术链路验证 HTTP、IPC 或 Kafka 的传播与日志检索。
3. 评审通过后记录 ADR 或更新既有 ADR 的验证链接，再标记为采用。
4. 采用后优先进行向后兼容的可选字段扩展；破坏性变化使用新版本、迁移说明和相应 history。

## 修改检查

- 运行 `cd packages/contracts && uv run --group dev pytest`。
- 核对所有引用方、生成物和直接消费者。
- 新增字段说明必填性、默认值、时间和 ID 语义。
- 敏感字段、日志脱敏和错误 details 必须经过人工审查。
- 业务术语与[术语表](../glossary.md)保持一致。

模块边界见[contracts 总览](../modules/contracts/overview.md)。
