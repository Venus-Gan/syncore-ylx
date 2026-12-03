# syncore-ylx 公共契约

本目录保存跨端 Schema 的事实源。当前只实现与业务无关的技术 Envelope，状态为 **draft**；专家、技能、连接器、订单等领域模型和业务错误码尚未设计。

| 契约 | Schema | 当前状态 |
| --- | --- | --- |
| 全链路 ID 定义 | `correlation/id.schema.json` | draft |
| 全链路上下文 | `correlation/context.schema.json` | draft |
| 结构化日志 Envelope | `logging/log-event.schema.json` | draft |
| HTTP 错误响应 Envelope | `errors/error-response.schema.json` | draft |
| HTTP OpenAPI 快照 | `openapi/` | 等待 FastAPI 工程 |
| IPC 命令契约 | `ipc/` | 等待具体桌面命令 |
| Kafka 领域事件 | `events/` | 等待业务流程设计 |
| 版本兼容规则 | `versioning/` | 公共草案适用 additive 原则，详细规则待补 |

## 校验

```bash
cd packages/contracts
uv run --group dev pytest
```

测试使用 JSON Schema Draft 2020-12 和跨 Schema 引用注册表，覆盖合法实例、必填字段、ID 格式、UTC 时间、敏感键名和共享 ID 引用。

## 修改边界

- 技术 Envelope 只定义公共语义，不承载具体业务字段。
- 业务模型、领域事件和业务错误码需要在对应模块地图中先明确语义。
- 兼容修改优先增加可选字段；重命名、删除或改变既有字段语义需要新版本和迁移说明。
- 生成物及消费端实现由这些 Schema 或 FastAPI 事实源产生，不手工形成第二份定义。

使用与评审说明见[公共契约文档](../../docs/contracts/README.md)，模块边界见[contracts 模块地图](../../docs/modules/contracts/overview.md)。
