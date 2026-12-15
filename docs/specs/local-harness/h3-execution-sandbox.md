# H3 Spec：安全 Shell 与沙箱执行

> 阶段：H3
> 状态：accepted；已实现并集成验收（H3，PR #16，待合并 main）
> 共同规范：[模块设计](../../architecture/module-design.md)、[执行模型](execution-model.md)
> 决策与证据：[ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)、[一手源码调研](../../work/h3/reference-research.md)
> 前置：H1 ports 与 H2 三类 RuntimeScope 已落地
> 目标：真实、可验证的编码执行闭环
> 核心禁令：任何错误都不得触发宿主机 Shell 回退

## 1. 参考实现结论

| 参考 | 采用 | 不采用 |
| --- | --- | --- |
| Octop bwrap | 工作根与文件工具路径对齐、宿主 HOME 不可见的验收目标 | bwrap 缺失或启动失败后回退 Host execute、inherit_env、workspace .env 合并、capture_output 作为长任务输出、默认共享网络 |
| Codex | mount 编译顺序、read-only carveout、writable symlink fatal、user/PID namespace、cap-drop、启动前冻结 cwd/env/权限 | Rust helper、exec-server、第二 runtime、完整 PermissionProfile 协议、把 shell snapshot 当 ToolchainGrant |
| DSH | SandboxProvider seam、精确升级审批、tail/spill、turn-start/end Git tree ChangeSet、Host 关闭统一结算 | 文件-only 沙箱冒充完整 Shell、systemd scope 作为首发硬依赖、后台/PTY 提前进入 H3 |
| ZCode | 进程树、PGID/start ticks 身份、发信号前复核、输出 collector | 只靠裸 PID kill、宿主执行或命令 parser 充当内核隔离 |

具体 commit、路径和行号以[调研报告](../../work/h3/reference-research.md)为准；示例参数均须通过 Syncore 实机测试后才能登记为已验证。

## 2. 核心对象与模块 interface

### 2.1 ExecutionBackend 与 Handle

~~~python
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
    async def close(self, *, grace_seconds: float) -> None: ...

class ExecutionHandle(Protocol):
    def events(self) -> AsyncIterator[ProcessEvent]: ...
    async def wait(self) -> ProcessResult: ...
    async def cancel(self, *, grace_seconds: float) -> ProcessResult: ...
~~~

- request 不单独携带 policy 或 limits；唯一来源是 scope/ExecutionSnapshot，避免第二事实源。
- ExecutionBackend 不读取 Conversation、Provider 或 Host records；RunCoordinator 通过 application port 使用它。
- close 结算本 backend 全部活动执行，供 Host 关闭、删除和配置变更使用；重复 close 安全，关闭后拒绝新 start。
- wait、cancel 与终态事件幂等；一个 execution 只结算一次。

### 2.2 ProcessIdentity 与结果

ProcessIdentity 至少包含 execution_id、pid、pgid、start_ticks、boot_id 和 pidfd_available；可用时使用 pidfd 防止 PID 复用，start ticks/boot_id 用于审计和身份复核。平台不支持的字段必须显式 unknown，不能伪造。

ProcessEvent 至少区分 started/stdout/stderr/exited/failed/truncated/artifact，并携带 execution_id、tool_call_id 和有序 sequence。started 暴露 ProcessIdentity；exited 只出现一次。

ProcessResult 至少包含 exit_code、duration、timed_out、cancelled、output_preview、stdout/stderr spool Artifact、output_truncated、output_limit_reached 和 unknown_side_effects。timed_out 与 cancelled 不得同时为真；输出终止是独立原因，不伪装成普通非零退出。

### 2.3 OutputPolicy

~~~text
OutputPolicy
  preview_bytes_per_stream
  preview_bytes_total
  spool_bytes_per_stream = 8 MiB
  spool_bytes_total_per_attempt = 16 MiB
  on_spool_limit = truncate | terminate
  preview_strategy = head_tail
~~~

- preview 与 spool 是不同预算，不再复用含义模糊的单一 output_bytes。
- preview 超限保留 head/tail、准确 omitted bytes 和 truncation 标记，继续 drain。
- spool 默认 truncate：记录 observed_bytes、stored_bytes、artifact_truncated 和 stored content hash，继续 drain 到 EOF，退出状态不受截断影响。
- 只有显式 on_spool_limit=terminate 才按取消路径终止，并设置 output_limit_reached；无法确认后代退出时同时设置 unknown_side_effects。
- 磁盘不足、spool 创建/写入失败不得静默丢输出或阻塞进程；按明确错误策略结算并保留可得退出事实。

### 2.4 ToolchainGrant

~~~text
ToolchainGrant
  grant_id, created_at, toolchain_version
  executables: [{ name, host_realpath, mount_path, version, sha256 }]
  roots: [{ host_realpath, mount_path, read_only: true }]
  path: [mount_path, ...]
  env: 非敏感最小值
  manifest_hash
~~~

- 工具清单由 Host 显式声明，doctor 用 argv、超时和无 Shell 的方式探测版本与实际路径。
- 冻结 realpath、版本、sha256、mount path 和 manifest hash，并进入 ExecutionSnapshot/config_hash。
- 生产 resolver 在冻结前将系统命令按 Host 完整根分别投影。例如 `/usr/bin` 映射至 `/opt/h3-bin/usr/bin`，`/bin` 映射至 `/opt/h3-bin/bin`。每个根仅只读绑定逐项验证的命令。PATH 按授权顺序包含对应目录，执行时不重写冻结摘要。
- `security_snapshot.allowed_tools` 是策略上限。每个 Run 由 `allowed_tools_for_run` 过滤实际工具。只有有效冻结 ToolchainGrant 与快照摘要一致且 PATH 不直接包含系统命令目录时，才允许生产 `shell`。没有授权的普通文本请求仍可运行。
- realpath 位于可替换 writable root、父目录不可信、版本不符或工具缺失时返回 toolchain_unavailable；不回退宿主 PATH 或未验证版本。
- mise 通过受控解析定位实际版本目录，不把 shim 当工具本体，不执行登录 profile；项目 .venv/node_modules 按 working_root 规则使用。

### 2.5 ChangeSet

~~~text
ChangeSet
  change_set_id, run_id, attempt_id, execution_id
  baseline_kind: git_tree | unavailable
  baseline_digest, baseline_created_at
  files: [{ path, old_path?, status, binary, oversized,
            before_hash, after_hash, additions, deletions }]
  complete: bool
  limitations: [non_git_workspace, ignored_shell_writes, ...]
~~~

ChangeSet 汇总文件变化、命令结果与测试证据；模型摘要不能代替这些事实。详细语义见第 7 节。

## 3. 内部职责

### 3.1 SandboxAdapter

- 校验 scope/policy/ToolchainGrant 能否表示，生成 mount/env/namespace/resource 计划。
- probe 只报告能力，不得自动选择更低安全级。
- 启动失败统一为 sandbox_unavailable / sandbox_start_failed，保留脱敏诊断。
- Fake 与真实 adapter 通过同一契约测试。

### 3.2 ProcessManager

- 使用 asyncio subprocess + argv，外层 shell=False；字符串命令只传给沙箱内受控 /bin/sh -c。
- 记录 ProcessIdentity、scope 与 policy_hash，并维护活动执行注册表。
- 流式读取 stdout/stderr，不把完整输出保存在内存。
- 取消、超时、Host 关闭、Run 取消、删除和配置变更统一执行 TERM → 有界等待 → KILL → drain → 结算。
- 先终止 sandbox init/进程组，再在身份复核后处理残留；不能确认后代退出时标 unknown_side_effects，不自动重放。

### 3.3 OutputStore

- stdout/stderr 分流传入有界模型 preview、live 输出和受限文件 spool。
- 对单流与 Attempt 总量实施第 2.3 节配额，持续 drain，不静默丢失退出状态。
- Artifact 元数据记录 owner、execution/attempt/tool_call、stream、complete、observed/stored bytes、hash、created_at 和关联 ID。

## 4. Shell 工具与审批

### 4.1 策略解析

~~~text
Host 固定安全底线
  → Workspace 权限上限
    → Expert / WorkspaceExpert 收紧
      → Conversation 固定覆盖
        → RunAttempt 的 ExecutionSnapshot 不可变快照
          → 单次审批允许的精确动作
~~~

任一阶段只能缩小 roots、关闭网络、减少 env、降低 limits，不能反向扩大。活动进程期间禁止改变 policy；新策略只影响新 RunAttempt。

### 4.2 模型侧最小工具

模型只提供 command、description、可选相对 workdir、可选 timeout_ms，以及需要升级时的 sandbox_permissions + justification。模型不得直接传 env 键值、任意 roots、snapshot、policy 或 hash；这些由 tool context 注入。

工具结果包含有界 stdout/stderr preview、exit/timeout/cancel/output_limit、sandbox 状态和 Artifact ID，不返回宿主 spool 路径。外层始终 argv + shell=False，字符串只在 jail 内由 /bin/sh -c 解释。

### 4.3 默认审批与精确升级

- standing sandbox 内的命令不逐条弹窗，Agent 可连续完成修改、测试和自修。
- 更宽权限必须在 spawn 前申请一次性精确审批；不允许命令前缀或永久 session 授权。
- 审批 payload 至少绑定 tool、command_sha256、显示摘要、cwd、scope_id、execution_snapshot_id、policy_hash、network、env 名称、read/write roots、toolchain_grant_hash、timeout、run_id、attempt_id、tool_call_id 和 expires_at。
- action_hash 由规范化 payload 重算；claim 与 spawn 前均复核 snapshot/policy/grant 未变化。篡改、过期、二次领取和上下文变化均拒绝执行。
- 网络与 danger_full_access 首发不开放，普通审批不能绕过。.git 默认只读；写 refs、commit、clean、reset、worktree 修改等需要显式可表示策略和逐次审批，并继续遵守仓库 Git 规范。
- Shell 写文件由 standing sandbox 与上述审批约束，不宣称与结构化文件工具具有相同的逐文件 HITL 频率。

## 5. Linux bubblewrap 首发

### 5.1 宿主路径镜像与 mount 顺序

jail 内按原绝对路径挂载 working_root，ExecutionRequest.cwd 不重写。只暴露路径名，不暴露其他宿主目录内容。推荐计划如下，具体参数以安全测试为准：

~~~text
bwrap
  --die-with-parent --new-session
  --unshare-user --unshare-pid --unshare-ipc --unshare-uts
  --unshare-net
  --cap-drop ALL
  --clearenv
  --tmpfs /
  --ro-bind /usr /usr
  --ro-bind /bin /bin
  --ro-bind /lib /lib
  --ro-bind-try /lib64 /lib64
  --ro-bind-try /etc/ld.so.cache /etc/ld.so.cache
  --ro-bind-try /etc/passwd /etc/passwd
  --ro-bind-try /etc/group /etc/group
  --dev /dev
  --proc /proc
  --tmpfs /tmp
  --dir /tmp/home
  --dir <working-root-parent-chain>
  --ro-bind <toolchain-root> <toolchain-root>
  --bind <working-root> <working-root>
  --ro-bind <working-root>/.git <working-root>/.git
  --ro-bind /dev/null <working-root>/.env
  --setenv PATH <grant-path>
  --setenv HOME /tmp/home
  --setenv TMPDIR /tmp
  --chdir <scoped-absolute-cwd>
  --
  /bin/sh -c <command>
~~~

不变量：

1. 系统目录和 ToolchainGrant 只读；working_root 可写覆盖先于 .git、敏感文件等只读/遮蔽 carveout。
2. /bin、/lib 等宿主 symlink、working_root 父链和缺失路径必须显式处理；不可表示即拒绝。
3. writable root 或其只读 carveout 穿过 symlink 时 fail closed；校验与实际 mount 使用同一 canonical 身份，防止 check-here-use-there。
4. runtime_home 不自动挂载，附加读写根逐项授权。
5. .git 为 gitfile、linked worktree 或 submodule 时，必须同时保护实际 gitdir 与工作树；无法安全映射则拒绝，不假装只读。
6. 默认网络关闭时不挂载 /etc/resolv.conf；只有未来显式网络策略才评估其用途。

### 5.2 工具链

- 只挂载 ToolchainGrant 声明的目录，不挂载整个 HOME、.config、.ssh、.aws 或 SecretStore。
- PATH 使用 grant 明确值，项目内 .venv/node_modules 不跨系统复制。
- doctor 结果与 ExecutionSnapshot/config_hash 绑定；活动进程期间不改变 grant。

### 5.3 环境变量与 secret

- --clearenv 后仅注入最小 allowlist：grant PATH、私有 HOME、USER、LANG/LC_*、TERM、TMPDIR 及平台必需项。
- 默认剔除 *_KEY、*_TOKEN、*_SECRET、*_PASSWORD、Authorization、Cookie、代理凭据、SSH_AUTH_SOCK 和云厂商会话。
- Provider key 永不进入 ExecutionRequest.env；SecretStore 不被 execution 读取。
- 不自动读取 Workspace .env；项目非敏感配置以后通过独立审计能力开放。
- 日志、事件和错误只保留脱敏摘要。

### 5.4 敏感路径与 .git

- 文件工具 deny 规则不能代替 mount 保护；.octop、SecretStore 和 runtime_home 不进入 Shell 工作根。
- working_root 内 .env/.env.* 与声明的凭据文件需实际遮蔽；目录型路径使用私有空目录/tmpfs，文件使用 /dev/null。
- .git 默认只读，允许 status/diff/log/diff-check；必要时设置 GIT_OPTIONAL_LOCKS=0 等只读环境，写操作按第 4.3 节处理。

### 5.5 网络

- 默认 unshare-net，curl、wget、git fetch、包下载和 DNS 都应失败。
- H3 首发不开放 network=enabled；后续独立评审 proxy/network namespace，不能继承宿主代理凭据。
- 普通网页读取由后续专用 web_fetch/browser 工具承担。

## 6. 事件、Artifact 与删除

| 层 | 事件 | 持久化 | 内容 |
| --- | --- | --- | --- |
| 工具调用 | tool.started/completed/failed | 是 | tool_call_id、脱敏命令摘要、cwd、sandbox、exit、preview/truncated、Artifact IDs |
| 执行生命周期 | execution.started/exited | 是 | execution_id、attempt_id、ProcessIdentity、timeout/cancel/unknown/output_limit |
| 输出块 | execution.stdout/stderr | 仅 live buffer | 有界 chunk 与 sequence，不写 durable RunEvent |

- tool_call_id 是三层共同关联键，API 不从路径或 PID 猜测关系。
- 新增 execution_spool 与 change_set_patch Artifact 类型；本体位于 Host 受管执行产物目录，POSIX 0600，不塞入 workspace 相对路径。
- Artifact 继承 Conversation 的 Workspace/Expert owner，并关联 Run/Attempt/Execution；下载复用现有授权、路径逃逸与 symlink 防护。
- 模型只获得 Artifact ID、摘要和截断状态；完整内容由授权分页读取。
- execution_spool 与 change_set_patch 随 Workspace/Run 的既有删除生命周期清理；H3 不做全局 GC。配额、删除失败和磁盘不足必须可诊断。

## 7. ChangeSet 与编码报告

1. 写前基线在审批后、首次 spawn 前抓取；Git 使用私有 scratch index/object，不写用户 index、objects、refs 或工作树。
2. 基线是当前工作树而不是 HEAD，因此已有但未改的脏文件不归入本次 ChangeSet；已有且被修改的文件表达 dirty-before→after。
3. Git tree 覆盖 tracked 与 untracked、非 ignored 文件；ignored Shell 写入不能保证归因，必须进入 limitations。nested repo/submodule 只按明确边界记录。
4. 非 Git 工作区允许执行，baseline_kind=unavailable、complete=false、limitations 包含 non_git_workspace；可确认的结构化文件捕获可展示，但不能声称完整。
5. 每个 Attempt 保存自身 delta；Run 汇总以首个 Attempt 基线对比最后 after，保留中间 Attempt 证据，不自动 commit 或 rollback。
6. 持久化文件列表、摘要和 unified diff change_set_patch；不能只存依赖临时 object store 的 tree OID。binary/oversized 只列元数据，不伪造文本 Diff。
7. 最终报告分别列出修改文件、实际命令与退出码、ChangeSet digest、测试证据、已验证与未验证项，并在 RunTrace 关联 Artifact。

## 8. 其他平台与明确后置

- Windows 没有等价强制文件/网络隔离前，bash/execute 保持 disabled 并返回 unsupported；Job Object 只解决生命周期。
- Docker 仅独立工作包评估，不作为 H3 首发依赖；镜像 digest、挂载、网络、资源与销毁需另行契约。
- H4 的崩溃恢复/预算、H7 的 BackgroundJob/PTY、全局日志 GC、非 Git 全量 manifest 和联网 Shell 不属于 H3 首发。

## 9. 测试与验收

### 9.1 单元与契约

- argv、宿主路径 cwd、额外 roots、策略收窄、policy/grant hash 稳定。
- env allowlist、secret 变体剔除、私有 HOME/TMPDIR、敏感路径与 symlink 反例。
- bwrap 缺失、启动失败、不可表示路径、不可写目录全部拒绝，且无 Host fallback。
- Fake/真实 adapter 同契约：启动、分流、退出、超时、取消、截断、close 和重复结算。
- preview/spool 的 N-1/N/N+1 字节、UTF-8 跨块、二进制、ENOSPC、truncate/terminate 与准确退出状态。
- ToolchainGrant 缺失、版本不符、可替换 realpath、symlink 和 mount 失败。
- 审批任一 command/cwd/policy/snapshot/grant/TTL 变化、过期、二次领取均拒绝。
- ChangeSet 覆盖 dirty、untracked、ignored、rename、binary、oversized、多 Attempt、非 Git。

### 9.2 Linux 实机安全矩阵

| 场景 | 预期 |
| --- | --- |
| 相对/绝对 cwd 与工作根读写 | 按 policy 成功，路径语义一致 |
| 写工作根之外、HOME、/etc、Agent 私有目录 | 失败 |
| 读取 .env、.octop、SecretStore | 无内容返回或不可访问 |
| git status/diff/log | 成功；未批准写 .git 失败 |
| env 与代理检查 | 无 Provider/宿主 secret，PATH 仅来自 grant |
| curl/DNS/包下载 | 默认失败 |
| sleep 并派生子进程 | 取消/超时/Host 关闭后整个后代树可回收 |
| PID 快速复用/身份不匹配 | 不误杀其他进程 |
| 大量 stdout/stderr | 内存有界、preview/spool/hash 准确、退出状态准确 |
| bwrap 或锁定工具被移除/损坏 | 明确失败，Host 未执行命令 |
| Shell 写入 ChangeSet | dirty/untracked/ignored/limitations 与 patch 准确 |

### 9.3 真实编码验收

在隔离真实仓库中使用真实模型和项目锁定工具链：

1. 修改一个会失败的测试对应实现。
2. 第一次测试失败，Agent 读取有界输出并继续修正。
3. 第二次测试通过，生成写前/写后 Diff 与 ChangeSet。
4. 最终报告列出修改文件、实际命令、退出码、已验证与未验证项。
5. 多任务、多次采样记录成功率；不能用单个手工演示代替回归。
6. 只有上述安全矩阵与真实编码闭环通过后，才允许持有有效冻结 ToolchainGrant 的 Run 使用生产工具 `shell`。未授权时保持关闭，`bash` 和 `execute` 不作为别名开放。

## 10. 禁止合入的情况

- 存在任何 Host Shell 回退、隐式 danger_full_access 或普通审批开放网络。
- 只实现 subprocess.run/capture_output，没有取消、后代回收、输出上限和统一 close。
- 仅复用文件路径正则，未保护 Shell 的 mount/env/network/toolchain。
- 在 Windows 用 Job Object 声称满足完整沙箱。
- 把非 Git 或 ignored Shell 写入声称为完整 ChangeSet。
- 未通过真实仓库测试闭环就开放生产 `shell`，或通过 `bash`、`execute` 别名绕过授权。
