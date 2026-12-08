# ADR-0026：Provider 删除解绑当前配置并保留历史 Run

> ID：ADR-0026
> 状态：accepted
> 范围：agent-workbench
> 日期：2026-12-08
> Supersedes：无
> Superseded by：无

## 背景与问题

原删除逻辑把 AgentProfile、Conversation 和全部历史 Run 的引用都视为“正在使用”。用户即使已经看到“未选择模型”，也无法删除 Provider，因为当前绑定和历史记录被混为一谈。参考 DSH、ZCode、Codex 的配置移除方式后，需要明确：删除当前配置不应等价于删除历史事实。

## 决策

1. 只有引用该 Provider 的活动 Run（pending/running/waiting_for_approval/cancelling）阻止删除，避免执行中的请求失去凭据或进入不可恢复状态。
2. 没有活动 Run 时允许删除：解除 AgentProfile 和 Conversation 的当前 `provider_id`，清空失效的 Reasoning 与 Conversation 模型选择，删除 Provider 与 SecretStore 中的凭据，并让相关 Runtime 失效。Profile 的既有非空默认模型字段保持不变。
3. 历史 Run 的 `provider_id`、模型、Reasoning、config hash、消息与 Artifact 不修改，历史阅读不回填或伪造新配置。
4. 删除后当前选择回到未配置状态；后续运行需要重新选择可用 Provider，而不是继续使用已删除的密钥。

## 备选方案

- **历史引用也全部阻止**：会形成“未选择仍不能删”的错误 UX，否决。
- **级联删除历史 Run**：丢失审计与恢复证据，否决。
- **只隐藏 Provider 而不解绑**：会留下活动配置和旧密钥，后续仍可能误用，否决。

## 后果

- `DELETE /workbench/providers/{id}` 在活动时返回 `provider_in_use`；无活动时执行解绑删除并返回 204。
- 历史 Run 只作只读快照；若未来需要恢复等待中的审批，活动 Run 保护仍必须在删除前完成或取消。
- Provider 删除与 Workspace/Conversation 归档是不同生命周期，不引入 Provider 回收站。

## 验证与复审

- 后端覆盖解绑成功、活动 Run 阻断、历史 Run 保留与 Runtime 失效。
- 浏览器覆盖删除后当前绑定清除、被删服务消失和刷新后历史消息可读。
- 全量后端、前端、E2E、生成物与静态检查通过；不改变 OpenAPI 字段。
