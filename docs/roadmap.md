# 当前缺口与推进路线

> 当前阶段：既定非后置实施、Linux/Windows 集成验收、三协议真实矩阵和本地 Langfuse 全场景验收已完成；下一步覆盖真实外部行为、原生目录选择器与 Reasoning 上游能力。
> 目录与工程状态见根目录 [README.md](../README.md)，模块状态见[模块索引](modules/README.md)，换设备执行见[验收手册](runbooks/agent-workbench-acceptance.md)。

## 当前基线

- 产品根为 app/，包含 frontend、backend、scripts；没有旧 apps/web 双写。
- 领域关系为 Workspace → Conversation → Run，octop-harness 是唯一 Agent 内核。
- Runtime 隔离、执行快照、EventJournal/SSE reset、真实 HITL/tool/usage/Artifact、取消删除和本地 API 安全已落地。
- 前端 Workspace 导航、归档生命周期、恢复、HITL、Artifact、A2UI、Run 状态与运行轨迹已接入；浏览器回归覆盖当前归档语义。
- Provider 权威配置在 Host SQLite，密钥由独立 SecretStore 管理；未知模型能力保持 unknown。
- 确定性 Eval、SQLite 在线备份、Runtime/AST 边界和默认关闭的 Langfuse 已落地。
- OpenAI Chat、OpenAI Responses、Anthropic Messages 已在 Provider/Runtime 层和 HTTP/SSE 全链路通过真实矩阵；浏览器 UI 三协议和完整交互仍未覆盖。Linux Secret Service Keychain 已完成实机往返。
- 真实文件工具 HITL、OS 进程崩溃恢复与多进程删除竞争已通过；本地 Docker Langfuse 4.94.0 已验证成功、失败、HITL、取消 trace、session 与 run metadata，以及不可用隔离。
- 实际验证与未验证边界见[工作台历史](modules/agent-workbench/history.md)，不在本文件重复完成清单。

## 当前验收阶段

### 1. 真实外部行为与宿主交互

- 浏览器 UI 三协议和真实外部网络/浏览器工具仍未覆盖；默认安全策略继续禁用未授权工具。
- 宿主目录选择器已覆盖命令装配与接口逻辑，Zenity 实机交互和 macOS/Windows 原生分支仍需对应平台人工确认。

### 2. Reasoning 上游 gate

- 2026-12-08 S0 实测：`octop-harness==1.0.14` 的 `ModelConfig` 只有布尔 `thinking`，OpenAI/Anthropic 构建结果均无 `reasoning_effort`。
- 对话级 8 档选择需要上游新增配置契约和三协议请求映射；gate 未通过前不接入 UI，不做静默降级。

## 后续阶段

- 打包、签名、更新和桌面 Python sidecar：在上述恢复与密钥行为稳定后独立评审，不与当前缺陷修复混合。
- 专家定义、Skills/MCP、记忆管理和更多资产能力：只有真实用户需求与对应 ADR/契约就绪后进入。
- ACP、用户体系、平台服务和多 Agent Teams：继续后置，不通过空 DTO 或空导航提前引入。

## 路线维护

roadmap 只保留当前基线、正在推进的验收和未来关键结果。完成事项进入[工作台历史](modules/agent-workbench/history.md)与[项目变更记录](changelog.md)后从本文件移除，不追加执行流水账。
