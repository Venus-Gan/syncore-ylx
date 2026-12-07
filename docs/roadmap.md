# 当前缺口与推进路线

> 当前阶段：既定非后置实施、Linux/Windows 集成验收与 Provider/Runtime 层三协议真实矩阵已完成；下一步验证真实外部行为与 Langfuse。
> 目录与工程状态见根目录 [README.md](../README.md)，模块状态见[模块索引](modules/README.md)，换设备执行见[验收手册](runbooks/agent-workbench-acceptance.md)。

## 当前基线

- 产品根为 app/，包含 frontend、backend、scripts；没有旧 apps/web 双写。
- 领域关系为 Workspace → Conversation → Run，octop-harness 是唯一 Agent 内核。
- Runtime 隔离、执行快照、EventJournal/SSE reset、真实 HITL/tool/usage/Artifact、取消删除和本地 API 安全已落地。
- 前端 Workspace 导航、恢复、HITL、Artifact、A2UI 和 Run 状态已接入；默认 Vite proxy 浏览器测试通过。
- Provider 权威配置在 Host SQLite，密钥由独立 SecretStore 管理；未知模型能力保持 unknown。
- 确定性 Eval、SQLite 在线备份、Runtime/AST 边界和默认关闭的 Langfuse 已落地。
- OpenAI Chat、OpenAI Responses、Anthropic Messages 已在 Provider/Runtime 层和 HTTP/SSE 全链路通过真实矩阵；浏览器 UI 三协议和完整交互仍未覆盖。Linux Secret Service Keychain 已完成实机往返。
- 本地 Docker Langfuse 4.94.0 可启动并收到基础 trace；session/run metadata、失败/取消/HITL 上报仍未通过，不能标记为完整 Langfuse 验收。
- 实际验证与未验证边界见[工作台历史](modules/agent-workbench/history.md)，不在本文件重复完成清单。

## 当前验收阶段

### 1. 真实工具、崩溃与多进程恢复

- 真实文件工具 approve/reject 已通过；真实外部网络/浏览器工具默认禁用，需单独授权和隔离目标。
- 注入真实进程崩溃、HITL 重启、多进程删除竞争与工具结果未知场景，确认无自动非幂等重放。

### 2. Langfuse 开启验收

- 本地 Docker Langfuse 已能接收基础 trace；补齐 session/trace/run metadata、失败/取消/HITL、flush、脱敏和故障隔离。
- 默认关闭仍保持零上报，外部服务不可用不得改变本地 Run 终态。

## 后续阶段

- 打包、签名、更新和桌面 Python sidecar：在上述恢复与密钥行为稳定后独立评审，不与当前缺陷修复混合。
- 专家定义、Skills/MCP、记忆管理和更多资产能力：只有真实用户需求与对应 ADR/契约就绪后进入。
- ACP、用户体系、平台服务和多 Agent Teams：继续后置，不通过空 DTO 或空导航提前引入。

## 路线维护

roadmap 只保留当前基线、正在推进的验收和未来关键结果。完成事项进入[工作台历史](modules/agent-workbench/history.md)与[项目变更记录](changelog.md)后从本文件移除，不追加执行流水账。
