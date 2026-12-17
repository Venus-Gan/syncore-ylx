# 公共契约模块总览

> 模块 ID：`contracts`  
> 代码路径：`packages/contracts`  
> 状态：开发中；技术 Envelope 为 draft  
> 维护责任：暂未指定  
> 最后核对：2026-12-16

## 1. 功能与目标

维护跨端公共 Schema 及其校验，不提前定义尚未明确的业务语义。

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| 全链路 ID 共享定义 | 已实现草案 | operation/request/trace/span 及不透明身份 ID |
| 全链路上下文 | 已实现草案 | HTTP、IPC、Kafka 的公共关联字段 |
| 日志 Envelope | 已实现草案 | 公共字段、UTC、级别、事件和敏感键限制 |
| HTTP 错误 Envelope | 已实现草案 | 错误码、关联 ID、重试提示和安全 details |
| OpenAPI 快照 | 已实现 | FastAPI 导出工作台 HTTP 契约，含[中断、取消与条件重试的幂等回执和 503 响应](../../contracts/README.md#工作台中断与取消)、[显式恢复与错误响应](../../contracts/README.md#工作台显式恢复) |
| Run SSE Envelope | 已实现 | `workbench/run-event.schema.json` 约束有序事件、[执行生命周期与实时输出](../../contracts/README.md)及 run.reset 快照恢复 |
| A2UI 受信 Catalog | 已实现 | `a2ui/workbench-catalog.json` 只允许工作台表格扩展 |
| TypeScript 生成物 | 已实现 | OpenAPI 与 JSON Schema 生成到 `packages/typescript` |
| IPC 命令 Schema | 规划 | 等待具体桌面命令 |
| Kafka 领域事件 | 规划 | 等待业务流程设计 |
| 业务错误码目录 | 规划 | 等待业务模块设计 |

## 2. 边界

- **负责**：技术契约事实源、共享 ID 定义、Schema 校验和兼容评审入口。
- **不负责**：业务数据所有权、运行时数据库、具体业务流程、手工维护生成代码。
- **代码归属**：`packages/contracts`；使用与演进说明位于 `docs/contracts`。

## 3. 图形视图

### 3.1 模块上下文图

```mermaid
flowchart LR
    Producer["客户端 / 服务端 / Worker<br/>生产者"] -->|"实现并校验"| Schemas["packages/contracts<br/>JSON Schema"]
    Schemas -->|"共享引用"| IDs["correlation/id.schema.json"]
    Schemas -->|"本地与 CI 校验"| Tests["pytest + jsonschema"]
    Schemas -. "规划：生成与消费" .-> Consumer["TypeScript / Python 消费者"]
```

### 3.2 状态流转

本模块没有运行时内部状态。契约文档生命周期为 draft → 采用 → 弃用/替代；具体规则见[公共契约使用与演进](../../contracts/README.md)。

## 4. 上下文与依赖

### 4.1 直接依赖

| 模块/外部系统 | 方向与类型 | 用途 | 接口/契约 | 必需性 |
| --- | --- | --- | --- | --- |
| JSON Schema 2020-12 | 标准依赖 | Schema 结构与引用 | Draft 2020-12 | 必需 |
| pytest / jsonschema / referencing | 开发时依赖 | 校验和跨 Schema 引用测试 | `pyproject.toml` | 仅测试 |
| rfc3339-validator | 开发时依赖 | 校验 RFC 3339 时间格式 | FormatChecker | 仅测试 |

### 4.2 直接被依赖方

| 调用方 | 使用的能力 | 接口/契约 | 变更影响 |
| --- | --- | --- | --- |
| CLI 与 CI | 执行契约校验 | pytest 命令 | 命令或依赖变化影响检查 |
| 客户端、服务端、Worker | 实现技术 Envelope | JSON Schema 文件 | 字段和 ID 变化影响实现与兼容 |
| Agent 工作台后端与 Web | 生产/消费 OpenAPI、SSE、A2UI | FastAPI、JSON Schema、生成的 TS 类型 | 契约漂移会阻断生成一致性与跨端测试 |

## 5. 对外接口

| 名称 | 类型 | 状态 | 事实源 |
| --- | --- | --- | --- |
| 全链路 ID | JSON Schema | draft | `correlation/id.schema.json` |
| 全链路上下文 | JSON Schema | draft | `correlation/context.schema.json` |
| 日志 Envelope | JSON Schema | draft | `logging/log-event.schema.json` |
| HTTP 错误 Envelope | JSON Schema | draft | `errors/error-response.schema.json` |
| 工作台 OpenAPI | OpenAPI JSON | P0 | `openapi/workbench-openapi.json`；由 FastAPI 生成，含[会话控制输入](../../contracts/README.md#会话控制输入)的能力预读、提交、列表与队首确认、404、409 与两类 422 的 [Shell 逐项对账](../../contracts/README.md#shell-逐项对账)及 execution_spool/change_set_patch 的[受管输出下载与分页](../../contracts/README.md#受管输出下载) |
| 工作台 RunEvent | JSON Schema | P0 | [执行生命周期、实时块和工具摘录](../../contracts/README.md#工作台执行事件)见 `workbench/run-event.schema.json` |
| 工作台 A2UI Catalog | JSON Schema | P0 | `a2ui/workbench-catalog.json` |

字段定义只以这些文件为准。说明文档链接到 Schema，不复制完整字段。

## 6. 数据结构与存储

契约文件是唯一持久内容，使用 Git 版本控制；没有数据库或运行时状态。ID 格式通过共享 `$defs` 和 URN 引用复用，避免在日志、错误和调用链中重复定义。

## 7. 失败与安全边界

- 未知顶层字段和非法 ID 校验失败，防止静默漂移。
- 时间必须是 UTC；上下文中的 operation/trace 为必填。
- 日志 context 和错误 details 拒绝常见敏感键名，但实现仍负责值脱敏。
- 草案阶段不承诺长期兼容；采用后，删除或语义变化需要新版本和迁移说明。

## 8. 可观测性与配置

本模块只有开发时校验，没有远程日志上报。CI 失败需要输出具体 Schema、字段及校验错误。

## 9. 验证与操作

- 23 个测试覆盖技术 Envelope、合法/非法 RunEvent、run.reset 必填快照、未知事件、附加字段和受信 Catalog 关闭边界。
- 执行：`cd packages/contracts && uv run --group dev pytest`。
- 使用与评审流程见[公共契约文档](../../contracts/README.md)。
- 后续增加真实 HTTP/IPC/Kafka 链路验证后，再评估草案转为正式采用。

## 10. 历史

参见[模块历史](../../history/contracts/README.md)。
