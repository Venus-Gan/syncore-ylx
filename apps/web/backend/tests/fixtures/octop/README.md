# Octop 1.0.14 事件 fixture

本目录只保存由锁定运行时产生、再经过脱敏和 JSON 序列化的真实事件样本。

## 来源

- 运行时：`octop-harness==1.0.14`，Python 3.13.16；版本由 `apps/web/backend/pyproject.toml` 和 `uv.lock` 锁定。
- 记录脚本：`record_events.py`。
- 执行方式：在仓库根目录运行 `mise exec -- uv run --directory apps/web/backend --no-sync python tests/fixtures/octop/record_events.py`。
- 网络与凭据：脚本只构造本地 LangGraph 图和本地假模型，不连接外网、不读取 API key。

脚本调用已安装包中的 `octop_harness.protocols.langgraph.LangGraphProtocol`，使用与生产 Adapter 相同的协议投影代码；图中的模型、工具、自定义事件、HITL 和异常都是固定合成场景，因此样本可由脚本重复生成，不需要真实上游模型。

## 文件

- `events.jsonl`：每行一个 JSON 对象。
- `record_events.py`：可重复生成 `events.jsonl` 的脚本。

每条记录字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `octop_version` | string | 固定为 `1.0.14`。 |
| `python` | string | 记录时的 Python 版本。 |
| `kind` | string | `event` 或 `exception`。 |
| `scenario` | string | `model_tool_custom_usage`、`hitl` 或 `exception`。 |
| `event` | object | `kind=event` 时为协议事件，形状见下表。 |
| `exception_type` / `message` | string | `kind=exception` 时记录的类型和消息。 |

事件对象至少包含 `type`；不同事件的附加字段由 Octop 决定。当前覆盖：

| `event.type` | 来源 |
| --- | --- |
| `token` | 流式模型正文 chunk。 |
| `reasoning` | 流式模型 reasoning chunk。 |
| `tool_call_chunk` | 流式模型 tool call 分片。 |
| `tool_result` | LangGraph 工具消息更新。 |
| `state_update` | LangGraph 节点更新。 |
| `state_snapshot` | LangGraph values 快照。 |
| `custom` | LangGraph custom writer。 |
| `hitl_required` | LangGraph interrupt。 |
| `usage` | 模型 usage metadata。 |
| `kind=exception` | 图节点抛出的固定异常。 |

## 脱敏和边界

样本只含固定的 fixture 文本、合成工具名 `write_file` 和合成路径 `fixture.txt`；不含真实 key、用户正文、本机绝对路径或本机目录。`state_snapshot` 中的 LangChain 消息对象在写入前通过 `message_to_dict` 转为普通 JSON；其他无法 JSON 化的对象使用 `repr` 兜底。

LangGraph/LangChain 在每次执行时生成的随机 message `id` 和 usage `call_id` 会被归一为固定的 `fixture-message-id` / `fixture-call`，其余字段保持运行时原值。因此重复执行脚本得到相同文件，便于审查契约差异。

生成脚本只写入本目录的 `events.jsonl`，测试只读取它。若 Octop 升级，必须重新生成并审核差异，不能手工修改某条事件来迎合当前 Adapter。
