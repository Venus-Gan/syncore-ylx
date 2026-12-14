# ADR-0032：H3 采用沙箱内自主执行与分级编码证据

> ID：ADR-0032  
> 状态：accepted  
> 范围：agent-workbench、execution、contracts  
> 日期：2026-12-14  
> Supersedes：无  
> Superseded by：无

## 背景与问题

H2 已冻结 RunAttempt 与 ExecutionSnapshot，H1 已建立 ExecutionBackend、SandboxPolicy 和 Fake adapter，但 H3 首发仍缺少根目录布局、Shell 审批频率、输出存储、工具链信任和 ChangeSet 完整性的统一语义。直接按原 H3 示例实现会产生宿主绝对 cwd 与工作根绑定到 / 的冲突，也可能把文件工具审批误当成 Shell 的内核隔离。

本轮对 Octop、ZCode、Codex 和 DeepSeek Harness 做了一手源码调研。证据与版本基线见[H3 一手源码调研](../work/h3/reference-research.md)。调研只证明工程取舍存在先例，不代表 Syncore 已实现或通过相同验收。

## 决策

1. **宿主路径镜像**：Linux jail 内按原绝对路径挂载 working_root，cwd 继续使用 ExecutionRequest 的宿主绝对路径语义。不采用工作根绑定到 / 后的命令路径重写。
2. **沙箱内自主执行**：standing sandbox 内的 Shell 命令不逐条审批；更宽权限只通过绑定精确 command、cwd、ExecutionSnapshot、SandboxPolicy、ToolchainGrant、tool_call_id 与 TTL 的一次性审批开放。网络与 danger_full_access 首发仍不开放；.git 默认只读，写入需要显式策略和逐次审批。
3. **分级 ChangeSet**：Git 工作区使用执行前后树快照；非 Git 工作区允许执行，但 ChangeSet.complete=false 并披露归因限制。H3 不做非 Git 全目录 manifest 扫描。
4. **输出两层契约**：模型 preview 与持久 spool 分离。spool 默认 truncate-and-continue，持续 drain 并保留真实退出状态；terminate 只能显式配置。首发配额为单流 8 MiB、单 Attempt 16 MiB，Artifact 随 Workspace/Run 删除，不做全局 GC。
5. **显式 ToolchainGrant**：工具清单由 Host 声明，受控 doctor 冻结 realpath、版本、hash、只读 mounts 与 manifest hash；不把 PATH 扫描、登录 shell snapshot 或宿主 HOME 当作信任来源。
6. **统一执行事实**：ProcessIdentity、ExecutionBackend 关闭、工具/执行/live 输出三层事件、execution_spool 与 change_set_patch Artifact 均关联 run_id、attempt_id、execution_id 和 tool_call_id；取消或回收不完整时显式 unknown_side_effects。

## 备选方案

- **工作根绑定到 /**：路径隐藏更强，但会破坏现有绝对 cwd、测试配置和 Git 输出，且需要不可靠的命令重写，因此不采用。
- **每条 Shell 或每个 Run 首次审批**：分别造成频繁中断或较粗授权；standing sandbox 已是强制边界，因此选择精确升级审批。
- **只允许 Git 写入或首发全量扫描非 Git**：前者不必要地限制产品，后者在大目录上的性能和上限未经验证，因此选择明确完整性分级。
- **输出超限默认终止**：会把长日志误变成测试失败，因此仅在显式硬配额策略下使用。
- **引入 Codex Rust helper、DSH systemd scope 或 Octop Host fallback**：前两者扩大首发拓扑，后者违反失败关闭，均不采用。

## 后果

- H3 Spec 必须补齐内部值对象、资源生命周期、审批载荷、Artifact 类型和 ChangeSet 验收；实现票不能自行发明另一套语义。
- Shell 的文件写入不再逐文件经过文件工具 HITL，而是由 standing sandbox 和精确升级审批承担权限控制；文档与 UI 不得宣称两套工具具有相同审批频率。
- 非 Git 与 ignored Shell 写入存在明确证据边界，最终报告必须展示 complete/limitations，不能声称完整归因。
- 8/16 MiB 是首发默认值，不是全局容量承诺；真实使用后可通过新决策调整。磁盘不足与多 Attempt 累计占用必须进入测试。
- 本决策不开放 Windows Shell、Docker、网络、H4 后台恢复或 H7 PTY，也不授权自动 commit、rollback 或历史改写。

## 当前架构落点

目标行为见[H3 Spec](../specs/local-harness/h3-execution-sandbox.md)，模块边界见[本地 Harness 架构](../architecture/local-harness.md)，执行快照与 Run 所有权见[工作台总览](../modules/agent-workbench/overview.md)。当前仅完成设计，代码实现状态以[项目当前状态](../status.md)为准。

## 验证与复审

实施时必须通过 Linux 实机沙箱逃逸、secret/env/network、进程后代与 PID 复用、输出边界、审批篡改/过期/二次领取、脏 Git/非 Git ChangeSet 和真实编码闭环。若未来开放网络、danger_full_access、非 Git 全量归因、全局 GC 或其他平台，应重新评审本决策并新建 ADR。
