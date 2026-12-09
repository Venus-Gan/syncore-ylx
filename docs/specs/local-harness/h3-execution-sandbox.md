# H3 Spec：安全 Shell 与沙箱执行

> 阶段：H3
> 状态：accepted；未实施
> 共同规范：[模块设计](../../architecture/module-design.md)、[执行模型](execution-model.md)
> 前置：H1 ports 与 H2 三类 RuntimeScope 已落地
> 目标：真实、可验证的编码执行闭环
> 核心禁令：任何错误都不得触发宿主机 Shell 回退

## 1. 参考实现结论

| 参考 | 采用 | 不采用 |
| --- | --- | --- |
| Octop bwrap | rootfs/virtual path、只读系统目录、die-with-parent/new-session 等基础思路 | bwrap 缺失或启动失败后回退 Host execute；capture_output 作为长任务输出；默认共享网络 |
| Codex | 启动前冻结 cwd/env/权限、策略不可表示即拒绝、独立 SandboxUnavailable | 引入 Rust helper、第二 runtime 或其完整协议 |
| DSH | 文件 containment 与不受信代码隔离分开；policy/escalation 统一；活动终端禁止改变模式 | 把应用层文件检查当内核边界，或让模型自行扩大权限 |
| ZCode | 进程树、PGID/启动时间身份、PID 复用防护与跨平台取消证据 | 只靠裸 PID kill 或父进程退出假定后代已退出 |

## 2. 模块 interface

```python
@dataclass(frozen=True)
class ExecutionRequest:
    execution_id: str
    execution_snapshot_id: str
    scope: RuntimeScope
    command: str | tuple[str, ...]
    cwd: str
    env: Mapping[str, str]
    operation_id: str
    run_id: str
    attempt_id: str
    tool_call_id: str

class ExecutionBackend(Protocol):
    async def start(self, request: ExecutionRequest) -> ExecutionHandle: ...

class ExecutionHandle(Protocol):
    def events(self) -> AsyncIterator[ProcessEvent]: ...
    async def wait(self) -> ProcessResult: ...
    async def cancel(self, *, grace_seconds: float) -> ProcessResult: ...
```

ProcessEvent 至少区分 started/stdout/stderr/exited/failed/truncated/artifact。ProcessResult 至少包含 exit_code、duration、timed_out、cancelled、output_preview、spool_artifact 和 unknown_side_effects。

ExecutionBackend 不读取 Conversation、Provider 或 Host records；RunCoordinator 通过 application port 使用它。request 不再单独携带 policy 或 limits，避免与 scope/ExecutionSnapshot 形成第二事实源。

## 3. 内部职责

### 3.1 SandboxAdapter

- 校验 scope/policy 能否表示，生成 mount/env/namespace/resource 计划。
- probe 只报告能力，不得自动选择更低安全级。
- 启动失败统一为 sandbox_unavailable / sandbox_start_failed，保留脱敏诊断。
- Fake 与真实 adapter 通过同一契约测试。

### 3.2 ProcessManager

- 使用 asyncio subprocess + argv，外层 shell=False；字符串命令只传给沙箱内受控 /bin/sh -c。
- 记录 execution_id、PID、PGID、启动时间/系统 ticks、scope 与 policy_hash。
- 流式读取 stdout/stderr，不把完整输出保存在内存。
- 取消执行 TERM → 有界等待 → KILL，覆盖整个进程组与后代；不能确认后代退出时标 unknown_side_effects。
- Host 关闭、Run 取消、超时、删除和配置变更都走同一结算路径。

### 3.3 OutputStore

- stdout/stderr 分流传入有界模型预览和受限文件 spool。
- 预览保留 head/tail 与明确 truncation 标记，完整输出经授权成为 Artifact。
- 对单流与总输出设置字节上限；达到上限后的行为由策略决定，不静默丢失退出状态。
- 日志与 Artifact 元数据记录 hash、大小、路径和关联 ID，敏感预览按现有规则脱敏。

## 4. 策略解析

```text
Host 固定安全底线
  → Workspace 权限上限
    → Expert / WorkspaceExpert 收紧
      → Conversation 固定覆盖
        → RunAttempt 的 ExecutionSnapshot 不可变快照
          → 单次审批允许的精确动作
```

- 任一阶段只能缩小 roots、关闭网络、减少 env、降低 limits，不能反向扩大。
- danger_full_access 默认禁用，不是“更高级沙箱”；如以后开放，必须有独立本地配置与逐次明确审批。
- 单次审批绑定 tool、参数摘要、scope、policy_hash、action_hash、runtime_revision 和 TTL，不自动变成永久 session 授权。
- 活动进程期间禁止改变其 policy；新策略只影响新 RunAttempt，历史 ExecutionSnapshot 不变。

## 5. Linux bubblewrap 首发

### 5.1 namespace 与根目录

基础计划：

```text
bwrap
  --die-with-parent
  --new-session
  --unshare-pid
  --unshare-ipc
  --unshare-uts
  --unshare-net                 # 默认网络关闭
  --bind <working_root> /
  --ro-bind /usr /usr           # 存在时
  --ro-bind /bin /bin
  --ro-bind /lib /lib
  --ro-bind /lib64 /lib64
  --ro-bind-try /etc/resolv.conf /etc/resolv.conf
  --ro-bind-try /etc/passwd /etc/passwd
  --ro-bind-try /etc/group /etc/group
  --dev /dev
  --proc /proc
  --tmpfs /tmp
  --chdir <scoped_cwd>
  --
  /bin/sh -c <command>          # 仅字符串命令；外层始终 argv
```

具体参数以安全测试为准，不从示例直接登记为已验证。runtime_home 不自动挂载；附加读写根逐项授权。

### 5.2 工具链

ToolchainGrant 解决 mise/Python/Node 等宿主工具在 jail 内不可见的问题：

- 由受控 doctor 探测并冻结实际工具路径、版本和只读 mount。
- 只挂载声明的工具链目录，不挂载整个 HOME、.config、.ssh、.aws 或 SecretStore。
- PATH 使用明确值；找不到锁定工具时返回 toolchain_unavailable，不自动使用未验证版本。
- 项目内 .venv/node_modules 按 working_root 规则使用，不跨系统复制。

### 5.3 环境变量与 secret

- 使用最小 allowlist：PATH、HOME、USER、LANG/LC_*、TERM、TMPDIR 及平台必需项。
- 默认剔除 *_KEY、*_TOKEN、*_SECRET、*_PASSWORD、Authorization、Cookie、代理凭据、SSH_AUTH_SOCK 和云厂商会话。
- Provider key 永不进入 ExecutionRequest.env；SecretStore 不被 execution 读取。
- 不自动读取 Workspace .env；确需项目变量时以后通过独立非敏感配置与审计开放。
- 日志、事件和错误只保留脱敏摘要。

### 5.4 敏感路径与 .git

- 文件工具 deny 规则不能代替 mount 保护。SandboxAdapter 必须生成实际的遮蔽、只读或不挂载计划。
- .octop、SecretStore 和 runtime_home 不进入 Shell 工作根。
- working_root 内 .env/.env.* 与声明的凭据文件需遮蔽；测试读取不到内容。
- .git 默认只读，允许 status/diff/log/diff-check；写 refs、commit、clean、reset、worktree 修改等另行精确审批。
- 符号链接与缺失路径在启动前解析，校验后的 mount 与实际执行使用同一身份，防止 check-here-use-there。

### 5.5 网络

- 默认 unshare-net，curl、wget、git fetch、包下载和 DNS 都应失败。
- network=enabled 是高权限独立策略，只在精确审批后使用；首版可以完全不开放。
- 普通网页读取优先后续专用 web_fetch/browser 工具，以 SSRF/域名/大小策略保护，不能通过 Shell 网络绕过。
- 后续需要受控联网时评估独立 proxy/network namespace，不直接继承宿主代理凭据。

## 6. 其他平台

### Windows

- 没有等价强制文件/网络隔离前 bash/execute 保持禁用并返回明确 unsupported。
- Job Object 可用于后代生命周期，但不能声明为 SandboxPolicy 已满足。
- 后续原生 adapter 需要验证受限令牌、ACL、网络与 env；否则选择显式 Docker adapter。

### Docker

- 仅在独立工作包评估，不作为 H3 首发依赖。
- 镜像使用显式摘要并预置，Run 中不隐式拉取；挂载、网络、资源、容器命名与销毁都需契约。
- 编码任务需要明确的工作区写路径，不能直接照搬“容器文件系统与 Host 不同步”的研究型模式。
- Docker 不可用时同样失败关闭。

## 7. 测试与验收

### 7.1 单元与契约

- argv 组装、virtual cwd、额外 roots、策略收窄、policy_hash 稳定。
- env allowlist 与各类 secret 变体剔除。
- bwrap 缺失、启动失败、不可表示路径、符号链接与不可写目录全部拒绝，且无 Host fallback。
- Fake/真实 adapter 同契约：启动、stdout/stderr、退出码、超时、取消、截断、关闭清理。

### 7.2 Linux 实机安全矩阵

| 场景 | 预期 |
| --- | --- |
| 读取/写入工作根 | 按 policy 成功 |
| 写工作根之外、HOME、/etc、Agent 私有目录 | 失败 |
| 读取 .env、.octop、SecretStore | 无内容返回或不可访问 |
| git status/diff/log | 成功；未批准写 .git 失败 |
| env 与代理检查 | 无 Provider/宿主 secret |
| curl/DNS/包下载 | 默认失败 |
| 长时间 sleep 并派生子进程 | 取消后整个后代树可回收 |
| 大量 stdout/stderr | 内存有界、预览截断、spool/hash 完整、退出状态准确 |
| bwrap 被移除或损坏 | 明确失败，Host 未执行任何命令 |
| PID 快速复用 | 不误杀其他进程 |

### 7.3 真实编码验收

在临时真实仓库中，使用项目锁定工具链：

1. Agent 修改一个会失败的测试对应实现。
2. 第一次测试失败，Agent 能读取有界输出并继续修正。
3. 第二次测试通过，生成写前/写后 Diff 与 ChangeSet。
4. 最终报告分别列出修改文件、实际执行命令、退出码、已验证与未验证项。
5. 重复多个任务与多次采样，记录成功率；不能用单个手工演示代替回归。

## 8. 禁止合入的情况

- 存在任何 Host Shell 回退或隐式 danger_full_access。
- 只实现 subprocess.run/capture_output，没有取消、后代回收与输出上限。
- 仅复用文件路径正则，未保护 Shell 的 mount/env/network。
- 在 Windows 用 Job Object 声称满足完整沙箱。
- 未通过真实仓库测试闭环就把 bash/execute 加入生产工具白名单。
