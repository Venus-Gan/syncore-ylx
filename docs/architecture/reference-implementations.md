# 同类 Agent/Harness 实现参考

> 状态：已蒸馏为当前实现的参考，不是上游功能清单或新项目规划。
> 适用范围：agent-workbench；上游版本以项目锁文件和实际兼容测试为准。

## 1. 使用原则

本项目采用“模型负责选择、Harness 负责可控执行、Host 负责业务事实与责任”的边界。参考其他实现时只复用已验证的模式，不复制其部署拓扑、第二套业务模型或传输协议。

当前唯一 Agent 内核为 octop-harness 1.0.14；产品根为 app/。普通主链为 Workspace → Conversation → Run，专家直属与 Workspace 参与实例按 ADR-0028 划分。

## 2. 可复用模式比较

| 参考实现 | 可借鉴的机制 | 当前项目采用方式 | 不照搬的部分 |
| --- | --- | --- | --- |
| Octop / octop-harness | per-(agent, thread) 执行锁、显式 checkpoint 删除、真实 HITL/策略、文件变更捕获、Web Search/Fetch、CDP Browser、MCP、Skills 与媒体 offload | 每 Conversation 单活跃 Run、真实 checkpoint 删除、Workspace Artifact、会话隔离 store；外部工具按 Host 权限/密钥/生命周期逐项开放 | WebSocket、平台用户体系、市场/多 Agent 管理面；bwrap 失败后的 Host 回退、共享 default BrowserProfile、目录插件自动安装 |
| DeepSeek Harness | connection generation、会话事件源与存储适配、MCP 命名/代次/凭据、Skills、BackgroundJob、ScheduledTask、Goal、PTY、LSP、Attachment 与 Headless | generation/request/stream token 防迟到写入、Host SQLite 与 SecretStore；自动化与外部工具复用同一 application/所有权 | 远端控制面、完整插件/守护循环、跨服务协议与第二套业务模型 |
| ZCode | runtime 命令队列、迁移 checksum、会话事件保留、固定 cwd 与进程树启动身份 | 条件状态迁移、Alembic/备份恢复、Workspace 路径与 Artifact 安全；执行取消参考其 PID/PGID/启动时间与后代回收 | 引入第二个 runtime、A2A/ACP、远程 worker |
| Codex | PermissionProfile、cwd/环境冻结、bubblewrap/原生沙箱与 fail-closed 错误 | Shell 采用策略快照、启动前 mount/env 校验和不可表示即拒绝；不复制 Rust 拓扑或引入第二 runtime | 把其平台 helper、用户配置体系和完整协议直接搬入 Python Host |

这些实现只用于证明某类工程取舍存在先例，不能替代本项目的真实测试。

## 3. 已落地的关键约束

1. **Runtime 隔离**：一个 HarnessAgentManager 按 runtime 懒加载隔离实例；模型走请求级覆盖，thinking 在 Octop 1.0.14 中属于 ModelConfig，变化时局部重建。
2. **路径与私有状态**：用户 Workspace、Agent Home 和 backend root 不得混用。Host backend 仅让指定上下文只读中转，私有 Skills 不扫描，不能扩大 root。
3. **事件恢复**：关键事实持久化 + 有界 delta + run.reset。慢订阅者断开重连，不能用 drop-oldest 假装序号连续。
4. **副作用责任**：审批绑定脱敏动作快照、config 和 revision；取消或重启时未知非幂等副作用标 interrupted，不自动重放。
5. **Provider 与密钥**：Provider 权威配置在 Host SQLite，密钥在独立 SecretStore；敏感 header 只保存 secret_ref，未知模型能力保持 unknown。
6. **内存与 Artifact**：Memory namespace 使用稳定带前缀哈希；Artifact 以 Workspace 相对路径、root_kind 和 content_hash 为事实源。
7. **可观测性**：Host JSONL 独立存在，Langfuse 默认关闭且故障不影响本地 Run；评测必须区分 Fake、mock Octop 和真实外部 Provider。
8. **执行与沙箱**：文件工具的 canonicalize/containment 不是不受信代码的内核边界。Shell 必须具备真实 confining backend、策略快照、流式输出、进程后代回收与失败关闭；不得复制 Octop bwrap 缺失或启动失败后回退宿主机的行为。

对应实现见[工作台总览](../modules/agent-workbench/overview.md)、[Runtime Port](../../app/backend/src/runtime_port.py)、[事件协调](../../app/backend/src/coordinator.py)、[Provider 仓储](../../app/backend/src/providers.py)和[观测适配](../../app/backend/src/observability.py)。目标执行边界见[本地 Harness 架构](local-harness.md)。

## 4. 升级时必须重证的领域

- Octop manager/agent ID、ModelConfig、checkpoint 删除和文件捕获视图。
- 私有 Skills/Memory 下载、Workspace root 与 Agent Home 路径。
- chunk 聚合、HITL interrupt/resume、usage 与 Artifact。
- SQLite PRAGMA、迁移、并发写和备份恢复。
- A2UI parser/renderer/Catalog、条件开关与非法内容降级。

Octop 的 _file_capture/_workspace 属于锁定版本的内部实现，升级时不能假定其稳定性；必须重跑真实 manager + 本地 mock Provider 集成。

## 5. 官方资料

- [LangChain Deep Agents](https://docs.langchain.com/oss/python/deepagents/)
- [LangGraph middleware](https://docs.langchain.com/oss/python/langchain/middleware)
- [SQLite foreign keys](https://www.sqlite.org/foreignkeys.html)、[WAL](https://www.sqlite.org/wal.html)、[Online Backup API](https://www.sqlite.org/backup.html)
- [Python keyring](https://keyring.readthedocs.io/en/stable/)
- [A2UI v1.0 specification](https://a2ui.org/specification/v1.0-a2ui/)
- [Langfuse OpenTelemetry](https://langfuse.com/docs/opentelemetry/get-started)
- [Tauri sidecar（后续桌面阶段）](https://tauri.app/develop/sidecar/)

## 6. 当前证据边界

当前已通过 Windows/Linux 本机核心与浏览器验收、三协议真实矩阵、Linux Secret Service、真实文件工具 HITL、真实进程崩溃、多进程竞争和本地 Langfuse 全场景。真实外部网络/浏览器工具与安全 Shell 仍未落地，不能把参考实现中的机制登记为本项目已有能力。
