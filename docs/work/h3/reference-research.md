# H3 一手源码调研：安全 Shell 与编码验证闭环

> 状态：调研完成，未实施。
> 基线：Syncore d9ab9cf；参考仓库提交见下表。DeepSeek Harness 的源码实际读取于 da0d984 的 worktree；该仓库随后在 2026-12-14 18:09:49 被 checkout 到 3c8592f（Merge PR #10504），本文 DSH 引用均以 git show da0d984:<path> 复核，不随当前 worktree 漂移。
> 边界：本轮只新增本文；未修改 H3 spec、实现、测试、其他文档或参考仓库。
> 证据约定：源码事实指当前 commit 可定位代码；建议是面向 Syncore 的设计判断；未验证明确标注未执行的推断。

## 0. 结论先行

1. bwrap 不能只照 H3 spec 的示例参数落地。Codex 的 Linux helper 已形成完整的 mount 编译顺序、read-only carveout、writable symlink 拒绝、user/PID 命名空间与 capability 回收；DSH 的 bwrap 只是文件效果沙箱，没有网络隔离；Octop 的 bwrap 在不可用时明确回退宿主执行，不能作为首发实现。
2. 进程生命周期应借 ZCode 的启动身份与多轮复核，借 DSH 的托管范围，借 Codex 的父进程死亡信号。只有 PGID 不足以证明 PID 未被复用；H3 需要持久化启动身份，或使用 pidfd 一类内核句柄。
3. 输出上限必须拆成 preview 与 spool 两层，并明确“截断后继续 drain”还是“终止进程”。ZCode 的 collector/文件直写和 DSH 的 tail + spill 已证明两种形态可并存；Codex 的 head/tail 省略标记适合模型预览。H3 spec 现在只写“由策略决定”，不能直接实现。
4. Shell 审批不要复用 Octop 的通用 HITL 文本流。推荐 DSH 的“先按 standing policy 运行，沙箱拒绝后再对精确命令申请一次升级”，审批载荷绑定 command/cwd/snapshot/policy/toolchain，而不是只绑定脱敏工具名。
5. ChangeSet 的最强参考是 DSH 的 turn-start/turn-end git tree 快照，不是 Octop 的 write-point checkpoints。前者覆盖已有脏工作区、shell 写入和 untracked 文件；后者只覆盖结构化文件工具的 before/after，不能单独承担编码闭环。
6. 四个仓库都没有可称为 ToolchainGrant 的一等机制。Codex 与 ZCode 的 shell snapshot 解决的是 PATH/别名初始化，不是发现、冻结、只读挂载、失败关闭；H3 需要自建 grant，且不能把登录 shell 的副作用带进 jail。

## 1. 调研基线与当前接缝

### 1.1 参考仓库

| 仓库 | commit | 结构与 H3 相关面 | 本轮使用方式 |
| --- | --- | --- | --- |
| Octop | 3935f8438b3d9c0e7eb5c690516e52e3d97cd1fe | src/octop FastAPI、dashboard React、desktop Electron；bwrap 由外部 octop-harness 提供 | Host 集成、bwrap 路由与回退、文件 checkpoint、execute env、Artifact 归一化 |
| ZCode | a4b4445141eb7d3b3e99eada9292775383bfc44e | apps/zcode-cli 与 packages 的 TypeScript monorepo | 进程树身份、跨 PGID 取消、输出 collector、spill、permission port |
| Codex | 5d4f487e643d17c7eb0d04617631866998b44823 | Rust workspace codex-rs，含 linux-sandbox helper | bwrap argv 编译、mount 顺序、PID/user namespace、exec policy、head/tail |
| DeepSeek Harness | da0d9842537f4ce472691d53ad9467eaa5a0b0a8 | TypeScript monorepo；shell、sandbox、subprocess、deliverables 分包 | Shell seam、bwrap profile、systemd scope、输出保留、审批、ChangeSet |

> DSH 基线说明：本轮读取时 HEAD 为 da0d984；之后 worktree 被 checkout 到 3c8592f，因此不能把 3c8592f 当作本轮源码证据。选择 da0d984 是为了让引用与阅读时的 worktree 一致；上述 DSH 路径与行号已用 git show da0d984:<path> 逐项复核（24 个关键区间全部可定位）。3c8592f 与 da0d984 之间相关目录有 865 行新增、606 行删除，不能用当前 worktree 冒充同一基线。

### 1.2 当前 Syncore 事实

- ExecutionRequest 已带 execution_id、execution_snapshot_id、scope、command、cwd、env、operation_id、run_id、attempt_id、tool_call_id；策略由 scope.policy 派生（app/backend/src/domain/execution.py:131-202）。
- ProcessEvent 只有 sequence/type/data/stream/exit_code/timed_out/cancelled/artifact_id，没有 PID、PGID、启动时间、execution_id 或 tool_call_id（domain/execution.py:205-275）。
- ProcessResult 只有单个 output_preview、单个 spool_artifact 和 output_truncated，没有 stdout/stderr 各自 artifact，也没有 output_limit 结果（domain/execution.py:278-297）。
- SandboxPolicy 已有 additional_toolchain_roots，但只有路径集合，没有工具名、版本、manifest hash 或 doctor 结果（domain/policy.py:186-233；policy_hash 在 :263-276）。
- Workspace 默认策略的 env_allowlist 为空，ExecutionRequest 会拒绝 allowlist 之外的 env；H3 若要让 PATH/HOME/LANG 可用，必须同时修改策略和请求校验，不能只在 bwrap argv 中补 --setenv（domain/policy.py:245-260；domain/execution.py:179-194）。
- Fake 对输出的实际上限是 min(policy.output_bytes, 64 KiB)，策略值大于 64 KiB 时会被静默压低（execution/fake.py:18-19、:137-141）。H3 契约测试不能沿用这个上限。
- 审批 hash_action 绑定 run_id、interrupt_id、脱敏 action payload、config_hash、runtime_revision，但没有显式绑定 scope_id、policy_hash、execution_snapshot_id、tool_call_id，也没有把 TTL 放进可重算载荷（approval_actions.py:233-247；记录字段见 persistence/repositories/approval.py:62-80）。
- 当前 HITL 白名单只含 write_file/edit_file/delete，bash/execute 仍在禁用列表（domain/policy.py:25-56）。H3 开启 Shell 时必须显式改这两处，否则审批层不会接住 shell。
- 现有 Artifact 只接受 workspace 或 agent_home 的相对路径，并拒绝 .git、.env、密钥等路径和符号链接（artifacts.py:14-42、:56-75、:138-160；仓储 persistence/repositories/artifact.py:13-49）。执行 spool 通常不在 workspace，不能直接套用这个模型。

## 2. Linux bubblewrap

### 2.1 四仓库事实对比

| 能力 | Octop | ZCode | Codex | DSH |
| --- | --- | --- | --- | --- |
| 首发命名空间 | 依赖 octop-harness 的 BubbledLocalShellBackend；仅 Linux + virtual_mode + 非 / root + bwrap 存在时启用 | 无 bwrap；仅进程组/宿主执行 | --new-session、--die-with-parent、--unshare-user、--unshare-pid、--unshare-ipc、条件 --unshare-net、--cap-drop ALL | --ro-bind / /、--dev /dev、--unshare-pid、--proc /proc、--die-with-parent；无 user/net namespace，无 cap-drop |
| 工作根 | 工作根绑到 /，虚拟路径与文件工具对齐 | 不适用 | read-only host root，writable root 按原绝对路径 --bind，支持 split policy 与只读 carveout | read-only host root，writable root 按原绝对路径 --bind |
| 路径保护 | 宿主 HOME 不可见（测试） | 无内核文件保护 | unreadable glob 展开、/dev/null 遮蔽、writable symlink 交叉时 fatal | 依赖 workspaceWritableRoots 的 canonical/去重，拒绝缺失/非目录/symlink extra root |
| 网络 | 默认共享宿主网络 | 宿主网络 | 条件 --unshare-net；受控 proxy 模式另建 TCP→UDS→TCP | 不在沙箱词汇内，Shell 继承宿主网络 |
| env | inherit_env=True，并在 execute 时合并 workspace .env | 登录 shell init snapshot | 启动前 env_clear，再显式 env；shell snapshot 负责 PATH | 继承经 scrub 的父 env；没有冻结 grant |
| 失败语义 | bwrap 缺失/安装失败即回落普通 host shell | 无沙箱 | 缺 bwrap/用户命名空间失败时明确 warning 或 helper 失败 | 无 runner 时 SandboxUnavailableError，禁止 unconfined passthrough |

### 2.2 Octop：可借鉴的只有“虚拟根与文件工具对齐”，其余不可照搬

源码事实：

- Octop 在 docs/agent-backend-file-io.md:237-239 明确写明：只有 Linux + virtual_mode=True + 非宿主 / 的 root_dir + 宿主有 bwrap 时才走 BubbledLocalShellBackend；其他情况走普通 HarnessLocalShellBackend，并可能把虚拟绝对路径改写到 root_dir 后直接在宿主机执行。
- tests/integration/test_bwrap_jail.py:50-77 断言：没有 bwrap 时返回普通 HarnessLocalShellBackend，而不是拒绝执行；:193-224 只验证虚拟路径可读写和宿主 HOME 路径不可见。
- bwrap 本身由外部依赖提供（pyproject.toml:24 的 octop-harness），Octop 仓库没有 bwrap argv 源码；不能把 Octop README/测试当作完整 mount 计划的源码证据。
- src/octop/infra/utils/bwrap.py:1-4 把 bwrap provisioning 定义为 best-effort，安装失败不致命；:160-211 也是尽量安装/报告，不是 fail-closed。
- src/octop/infra/agents/workspace/execute_env.py:86-94 注入 OCTOP_AUTH_DIR/OCTOP_HOME/OCTOP_SKILLS_DIR，:128-142 对 local_shell 设置 inherit_env=True；docs/agent-backend-file-io.md:3-6 说明 workspace .env 会在 execute 时合并。这是最小 env 的反面样本。

结论：

- 可直接吸收：工作根与文件工具虚拟路径对齐、宿主 HOME 不可见的验收目标。
- 需改造：把“bwrap 不可用则普通 host shell”改成 sandbox_unavailable；把 workspace .env、平台 auth 路径、宿主继承 env 全部移出默认路径。
- 不采用：best-effort 安装即视为可用、缺失 bwrap 后的 Host fallback、capture_output 式长任务输出、默认共享网络。

### 2.3 Codex：首发 mount 编译器的主要参考

源码事实：

- full-disk 路径在 codex-rs/linux-sandbox/src/bwrap.rs:269-305 生成 --new-session --die-with-parent --bind / / --dev /dev --unshare-user --unshare-ipc [--unshare-pid] [--unshare-net] --cap-drop ALL。
- 受限读策略在 :310-377 追加 --unshare-user、--unshare-pid、--unshare-ipc、条件 --unshare-net、--chdir、--cap-drop ALL。
- mount 顺序在 :382-431 有明确注释：full-read 用 --ro-bind / /；受限读从 --tmpfs / 起，再逐项 --ro-bind；--dev /dev 先于 writable bind；writable root 用 --bind root root；只读子路径再 --ro-bind 覆盖。
- :688-695 对“只读 carveout 穿过 writable symlink”直接返回 fatal，不做启动时快照式保护。
- codex-rs/core/src/spawn.rs:104-121 在 pre_exec 中设置父进程死亡信号；core/src/exec.rs:994-1048 超时/取消时先杀进程组，再在 grace 后强杀。
- 工具链侧，Codex 不是 grant：core/src/shell_snapshot.rs:542-556 创建 shell snapshot，shell_environment_policy.rs:12-38 允许 inherit/exclude/include/set。这个 snapshot 会加载用户 shell 初始化逻辑，适合交互工具，不适合作为 H3 的内核边界。

结论：

- 可直接吸收：mount 顺序、--cap-drop ALL、--unshare-user、条件网络命名空间、writable symlink fatal、只读 carveout 覆盖、父进程死亡信号、进程组取消的 grace 阶梯。
- 需改造：H3 不需要 Codex 的 Rust helper、exec-server、PermissionProfile 全协议；不要引入第二 runtime。
- 不采用：把 shell snapshot 当作 ToolchainGrant；它无法证明工具版本/路径不可替换，且会执行登录 profile。

### 2.4 DSH：文件沙箱做得好，但不能直接当 H3 完整沙箱

源码事实：

- packages/util/bwrap/src/index.ts:37-43 的 profile 只有 --ro-bind / /、--dev /dev、--unshare-pid、--proc /proc、--die-with-parent，workspace-write 再加 --tmpfs /tmp 与每个 writable root 的 --bind。
- packages/sandbox/sandbox/src/index.ts:34-40 明确写 network 与 process visibility 不在这个 policy 词汇内；sandbox-local/src/index.ts:175-201 的 runner chain 也以文件效果为主。
- packages/sandbox/sandbox-local/src/profiles.ts:13-20 的 Landlock 只给 readOnly 根与 workspace writable roots，不处理网络。
- packages/shell/bash-sandbox/src/index.ts:187-189 只把 bash -c command 交给 ctx.sandbox.confine，没有额外的 env clear 或 ToolchainGrant。

结论：

- 可直接吸收：SandboxProvider.confine 的 seam 形态、runner failure 与 denial 的分型、SandboxUnavailableError 的 fail-closed 语义、workspace extra root 的 canonical/symlink 校验。
- 需改造：H3 必须补 --unshare-net、--unshare-user、--clearenv/--setenv、--cap-drop ALL，并明确 HOME/TMPDIR/XDG 的 jail 内值。
- 不采用：把 DSH 的文件-only policy 宣称为完整安全 Shell。

### 2.5 建议的 bwrap 启动计划

以下是建议，不是已验证命令；必须以 H3 S2 实机安全矩阵为准。

    bwrap
      --die-with-parent --new-session
      --unshare-user --unshare-pid --unshare-ipc --unshare-uts
      --unshare-net
      --cap-drop ALL
      --clearenv
      --ro-bind /usr /usr
      --ro-bind /bin /bin
      --ro-bind /lib /lib
      --ro-bind-try /lib64 /lib64
      --ro-bind-try /etc/ld.so.cache /etc/ld.so.cache
      --ro-bind-try /etc/passwd /etc/passwd
      --ro-bind-try /etc/group /etc/group
      --dev /dev --proc /proc --tmpfs /tmp
      --ro-bind <toolchain-root> <toolchain-root>
      --bind <working-root> <working-root>
      --ro-bind <working-root>/.git <working-root>/.git
      --ro-bind /dev/null <working-root>/.env
      --setenv PATH <grant-path>
      --setenv HOME /tmp/home
      --setenv TMPDIR /tmp
      --chdir <virtual-cwd>
      -- /bin/sh -c <command>

关键点：

- --clearenv 后再 --setenv；bwrap 默认继承宿主 env，只写 allowlist 而不 clear 不能阻止 secret 进入。
- --unshare-user 不能省；否则以 root/受限容器运行时可能无法建立其余 namespace。
- /etc/resolv.conf 在 --unshare-net 下没有意义；H3 spec 的示例可以删除，或只在显式网络策略下挂载。
- HOME 必须是 jail 内私有目录（如 /tmp/home），不能是宿主 HOME；否则 .gitconfig、.npmrc、.config 仍可读出宿主配置。
- .git 的只读覆盖必须发生在 workspace --bind 之后；H3 spec 只写“默认只读”，没有写 mount 顺序，这是实现歧义。
- .env 只在存在时遮蔽；目录型敏感路径使用 --tmpfs 或 --dir，文件使用 /dev/null。所有目标路径必须在宿主侧预解析并防止 symlink 交换。
- --chdir 的目标是 jail 内的 virtual cwd，不是宿主绝对路径。见下一节。

### 2.6 虚拟根与 cwd 是 H3 spec 的最大未决点

源码事实：调研时的 H3 spec 要求 --bind <working_root> /，同时 ExecutionRequest.cwd 是宿主绝对路径且必须位于 working_root 内（domain/execution.py:168-177）。这两件事直接冲突：把工作根绑到 / 后，宿主 <working_root>/src 在 jail 内不存在；除非 shell adapter 把 cwd 重写成 /src，并同时改写命令中的绝对路径。

建议二选一，并写入 spec：

| 方案 | 做法 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 虚拟根 / | working_root -> /，cwd 映射为相对路径，命令只保证相对路径 | 宿主路径暴露最少，最接近 H3 现有示例 | 绝对路径命令/测试/工具配置会失效；需要命令重写或明确不支持绝对路径 |
| B. 宿主路径镜像 | --tmpfs / + ro 系统目录 + 在 jail 内创建同样的绝对路径，再 --bind 工作根到原绝对路径 | 保留仓库绝对路径、Git 输出、pytest/node 配置 | 需要创建父目录、处理 /bin 等 symlink；暴露路径名但不暴露宿主内容 |

建议默认 B，并把“jail 内虚拟根布局”作为 ExecutionSnapshot 的一部分；不要同时保留宿主 cwd 与 / 根而让适配器各自猜测。

## 3. 进程生命周期

### 3.1 事实对比

| 能力 | Octop | ZCode | Codex | DSH |
| --- | --- | --- | --- | --- |
| spawn | 外部 harness 的 subprocess，text=True 捕获 | Node spawn，POSIX detached: true，Windows taskkill /T | helper + pipe/PTY；父进程死亡信号 | systemd-run --user --scope 或 detached PGID fallback |
| 流式输出 | 否，harness 捕获后解码 | 是，data 事件写 collector | 是，stdout/stderr reader task | 是，collector/spill |
| 超时/取消 | 主要依赖 harness 自己的 timeout；Host 侧无统一结算 | SIGTERM→SIGKILL；generic 750ms，bash 1.5s | timeout/cancel 先杀组，grace 后强杀；IO drain 有 deadline | signal → owner SIGTERM → grace → SIGKILL；scope 等待空范围 |
| 后代回收 | 没有 Agent execute 的统一证据 | PPID 后代 + PGID + 两阶段快照 | 进程组 + --die-with-parent + PID namespace | systemd cgroup 或 PGID；TasksCurrent/PGID live member |
| PID 复用防护 | 无 | 记录 PGID + lstart，Linux 用 /proc/<pid>/stat start ticks；发信号前复核身份 | 主要依赖进程组和父死亡；启动 probe 用 pidfd | scope 由 systemd unit 身份；fallback 只查 PGID 存活 |
| Host 关闭 | 未统一 | 多入口 terminate + waiter | helper 父死亡信号 | terminateForHostExit、scope kill、PGID SIGKILL |

### 3.2 ZCode：身份复核最完整

源码事实：

- packages/adapters/src/exec/node-execution-adapter-process.ts:152-163 在 POSIX 使用 detached: true，形成独立进程组。
- :173-226 的 terminateProcessTree：Windows taskkill /T /F；普通 POSIX 只杀原进程组；Bash 使用 PPID 后代快照，先 SIGTERM，1.5s 后 SIGKILL，并等待实际信号发送完成。
- packages/adapters/src/exec/process-tree.ts:15-31 的 generic 终止先 -pid SIGTERM，750ms 后仅在进程组仍存活时 SIGKILL；:43-60 先按 PPID 收集后代，再对根组和每个后代发信号。
- packages/services/src/process/processTreeSnapshot.ts:146-183 在 Linux 读取 /proc/<pid>/stat 的 field 22 start ticks，并要求 parent/process group 与 ps 快照一致，避免拼出混合身份；:222-241 在发信号前重新读取并比较 startTime 和 processGroupId。
- :244-283 同时保留 root、PPID 后代和 root-owned PGID 成员；:310-343 对 Windows 用 CreationDate 与 root 生命周期过滤。
- packages/services/src/process/processTreeOwnership.ts:57-129 明确：root 身份缺失或已不匹配时，不允许沿裸 PID 重新认领进程树；强制阶段也要再次复核。

建议：

- H3 在 Linux 首发采用 boot_id + /proc/<pid>/stat start ticks + pgid + pidfd（可用时）的身份。pidfd 用于避免 PID 复用，start ticks 用于审计和跨进程恢复。
- 取消时不要先对每个后代裸 PID 发信号；先终止 sandbox init/进程组，再在身份复核后处理残留。
- ProcessEvent/ProcessResult 至少持久化 pid、pgid、start_ticks、boot_id 或 pidfd 可用性标记；H3 spec 要求“记录”但 interface 没有字段，这是缺口。

### 3.3 DSH：托管范围适合 Host/Run 关闭

源码事实：

- packages/subprocess/subprocess-local/src/linux-scope.ts:546-563 用 systemd-run --user --scope --collect 启动目标；:284-371 的 SystemdScopeOwner 用 systemctl --user kill --kill-who=all 终止整个 scope，并对 SIGKILL 失败保留错误。
- :389-400 只有在 termination requested 且 TasksCurrent == 0 时才把空范围视为已结束；:519-538 自适应轮询 ActiveState/TasksCurrent，避免把“scope 还活着但任务已空”误报为退出。
- fallback packages/subprocess/subprocess-local/src/spawn.ts:205-265 使用 detached PGID、process.kill(-pid, 0) 和 Linux live member 探针；:397-429 的 direct 退出与 pipe drain 分离，避免后代持 pipe 导致父进程误判。
- :382-384 和 :451-452 提供 terminateForHostExit，供 Host 退出时同步强杀。

建议：H3 不必首发依赖 systemd scope；但“活动执行注册表 + Host/Run 关闭统一走 TERM→grace→KILL→等待→unknown”应直接采用。ExecutionBackend 目前没有 shutdown/close，这是 interface 缺口。

### 3.4 建议的结算状态

- started 事件记录 execution_id、pid、pgid、start_ticks；exited 只出现一次。
- 超时：timed_out=true、cancelled=false；取消：cancelled=true、timed_out=false；当前 ProcessResult 禁止两者同时为真，应保留。
- 取消后无法确认整个后代树退出：unknown_side_effects=true；即使 exit code 已知，也不能自动重放。
- 输出超限若选择“终止进程”：增加 output_limit_reached=true，exit_code=None 或实际信号码，不能伪装成普通非零退出。
- ProcessResult 需要能表达“stdout/stderr 各自 spool + 合并 preview”，否则 H3 的“完整输出经授权成为 Artifact”和工具展示会丢流身份。

## 4. 输出：preview、spool、Artifact

### 4.1 事实对比

| 机制 | ZCode | Codex | DSH | Octop |
| --- | --- | --- | --- | --- |
| 模型预览 | inline 上限 + tailBytes；tail 精确到字节 | HeadTailBuffer 固定 50/50 head/tail，显式 ... N bytes omitted ... | TextRetainer head/tail/headTail，UTF-8 边界裁剪，精确 omittedBytes | harness capture_output 后解码，无统一上限 |
| 完整输出 | spill 文件，on_truncate/always；单路/共享上限；超限标记 artifactTruncated | 主要保留 rollout/工具输出，exec 捕获有 retained cap；不是通用 spool 契约 | 私有 0600 spill，随机名 wx，超 maxSpillBytes 丢弃 spill 并只留 tail | 无流式 spool |
| 超限动作 | 通用 collector 可 killProcessOnPersistedLimit；Bash 文件软阈值 5GB 后台会 kill 并标 cancelled/137 | 预览截断；超时/取消独立 | spill 失败降级为 tail；不会因 spill 失败中断命令 | 无 |
| 失败诊断 | ENOSPC/inode 诊断 | 截断标记 + timeout | spill 失败报告，保留 tail | 解码失败会静默 <no output>（shell_output.py:1-16） |

### 4.2 源码事实

- ZCode packages/adapters/src/exec/output-collector.ts:89-146：先按 maxInlineBytes 保留 inline；persistOutput=on_truncate/always 时激活 spill；result() 返回 text/truncated/artifactPath/artifactBytes/artifactTruncated/tail。
- 同文件 :187-227：单路 maxPersistedBytes 与 aggregate budget 取最小；达到上限设置 artifactTruncated 并停止写盘，但流仍继续被读取以得到退出状态。bash-file-output.ts:132-183 读取完整文件时只返回 maxBytes 的 head 或 tail，truncated 表示读窗口小于文件。
- packages/adapters/src/exec/node-execution-adapter-results.ts:163-178：后台输出超限可把结果改成 status=cancelled、exitCode=137、error.type=output_limit。H3 若采用“终止”策略，必须显式模拟这种状态，而不是普通失败。
- Codex codex-rs/utils/head-tail-buffer/src/lib.rs:1-9 定义固定 head/tail 预算；:100-120 只在有 omitted 时插入 ... N bytes omitted ...；utils/output-truncation/src/lib.rs:54-79 的统一 header 给出原 token 数和总行数。
- DSH packages/subprocess/subprocess-local/src/output.ts:160-183 在内存中只保留最后 maxBytes，dropped 标记 lossy；:191-227 首次溢出才建 spill，超过 spill.maxBytes 时丢弃 spill 并只保留 tail；:261-271 的增量读在 offset 滑出窗口时返回 lossy。
- DSH packages/util/output-retention/src/index.ts:236-275 的 TextRetainer 支持 head/tail/headTail；:350-386 在裁剪边界处理 UTF-8，并按实际返回字节报告 omitted，避免截断计数说谎。

### 4.3 建议：OutputStore 的两层契约

建议把 H3 spec 的“单流与总输出字节上限”拆成两个独立策略对象，不要继续复用模糊的 ExecutionLimits.output_bytes：

    OutputPolicy
      preview_bytes_per_stream: int
      preview_bytes_total: int
      spool_bytes_per_stream: int
      spool_bytes_total: int
      on_spool_limit: truncate | terminate
      preview_strategy: head_tail

行为建议：

1. preview 超限：head/tail 保留，ProcessEvent.truncated 每流最多一次，最终 preview 带 ... N bytes omitted ...；继续 drain，退出码不受影响。
2. spool 超限且 truncate：保留前 N 字节（或按策略保留 head+tail），设置 artifact_truncated=true、observed_bytes、stored_bytes、sha256(stored)；继续 drain 到 EOF，退出码必须准确。
3. spool 超限且 terminate：按取消路径终止，output_limit_reached=true，cancelled 与 timed_out 不能同时为真，后代未确认时 unknown_side_effects=true。
4. Artifact 元数据：kind=execution_spool、execution_id、attempt_id、tool_call_id、stream、complete、observed_bytes、stored_bytes、sha256、created_at。不要把宿主 spool 路径作为模型可见结果。
5. stdout/stderr 分开：ProcessResult 增加 stdout_artifact_id/stderr_artifact_id 或一个 artifact 列表；否则 H3 的“分流传入有界预览和受限文件 spool”无法在结果中表达。

### 4.4 回答 H3 的“OutputStore 超限行为”

建议默认采用 truncate-and-continue，而不是默认杀进程。理由是编码闭环首先需要准确的退出状态和测试结论；输出本身可以标记不完整并通过 Artifact 读取。只有显式策略或后台任务硬配额才选择 terminate。无论哪种，都必须同时记录 observed_bytes 和 stored_bytes，不能把“未完整保存”误报成“命令失败”。

## 5. Agent 工具集成：Shell、HITL、事件、Artifact

### 5.1 四仓库事实

| 维度 | ZCode | Codex | DSH | Octop |
| --- | --- | --- | --- | --- |
| Shell 接口 | ExecutionCommand 区分 argv/shell；ExecutionOutputLimit 明确 inline/persist/tail | helper argv + exec policy；ExecApprovalRequestEvent 带 command/cwd/environment | ShellExecutor.resolve/execute；ShellExecution 有 result/readOutput/kill | harness 工具；Host 侧 HITL 归一化 |
| 审批 | PermissionBrokerPort 有 allow/deny/ask、risk、toolCallId、input | exec policy 按命令段/前缀规则返回 Forbidden/Prompt/Allow；审批事件绑定 command/cwd/permission profile | 只有沙箱升级审批；approveEscalation 要求 strictly wider、exact call、allowed-once | normalize_hitl_event + hash_action；当前 hitl 不含 shell |
| 事件 | 执行事件流 | exec approval event / command item | process events + tool result；job 注册 | tool.started/completed/failed 投影 |
| Artifact | 输出文件路径/大小/截断 | 不是统一 execution artifact 模型 | spill path 只作为结果字段，不是持久 Artifact | 文件变更事件与线程 artifact 路径 |

### 5.2 Syncore 当前审批的具体缺口

1. hash_action(run_id, interrupt_id, action_payload, config_hash, runtime_revision) 没有把 scope_id、policy_hash、execution_snapshot_id、tool_call_id 纳入哈希（approval_actions.py:233-247）。H3 spec 第 85 行要求 scope/policy_hash/action_hash/runtime_revision/TTL，当前实现无法满足。
2. action_payload 只存脱敏参数、路径、内容长度、风险；shell 需要显式 command/cwd/env 名称/网络/可写根/toolchain grant，而不是把这些塞进 parameters 的任意 JSON。
3. ApprovalRecord 没有 execution_snapshot_id/policy_hash/scope_id 字段；claim 只复核 config_hash、runtime_revision、action_hash、expiry（repositories/approval.py:105-143）。
4. HITL_TOOL_NAMES 不含 bash/execute，DISABLED_TOOL_NAMES 反而包含它们（domain/policy.py:25-56）。H3 启用时必须同时改白名单、工具注册和测试，不能只改 agent prompt。

### 5.3 建议的 Shell 工具接口

模型侧只暴露一个最小 Shell 工具，避免把 policy、snapshot、env、argv 的构造权交给模型：

- 参数：command（字符串，必填）、description（显示用，必填）、workdir（可选，相对 Session cwd）、timeout_ms（可选）、sandbox_permissions（仅在需要升级时出现）、justification（与 sandbox_permissions 成对出现）。
- 不接受的参数：任意 env 键值、任意可写根、任意 snapshot/policy/hash；这些只能由 tool context 从 ExecutionSnapshot 注入。
- 结果：kind（foreground/background/promoted）、cwd、exitCode、signal、timedOut、aborted、timeoutMs、stdout/stderr（text/truncated/artifact_id）、sandbox（mode/enforcement/denied/runnerFailed）。不返回宿主 spool 路径。
- 外层始终 argv + shell=False；command 字符串只在沙箱内由 /bin/sh -c 解释，argv 形式留给内部验证与未来非 Shell 执行器。
- 工具负责审批与结果投影，ExecutionBackend 只负责启动/流/取消/结算；两者不得各自维护第二套 policy 或第二套事件。

### 5.4 建议的 Shell 审批载荷

审批必须在 spawn 之前完成；payload 至少包含：

    {
      tool: bash,
      command_display: pytest -q,
      command_sha256: ...,
      cwd: /workspace/project,
      scope_id: ...,
      execution_snapshot_id: ...,
      policy_hash: ...,
      network: disabled,
      env_names: [PATH, HOME, LANG],
      readable_roots: [...],
      writable_roots: [...],
      toolchain_grant_hash: ...,
      timeout_seconds: 300,
      expires_at: ...
    }

action_hash 应重算上述规范化 JSON，并加入 run_id、attempt_id、tool_call_id；执行前再次核对 snapshot/policy/grant 未变化。不要允许“批准一次命令前缀后永久免审”的 session 授权；H3 首发只做一次调用授权。

审批策略建议：

- 推荐默认：standing sandbox 内的工作区命令不逐条弹窗；当沙箱拒绝且模型请求更宽 mode 时，按 DSH approveEscalation 的模式对精确命令弹一次审批。这样既保留 HITL，又避免每条 pytest 都打断。
- 网络、写 .git refs/commit/clean/reset、danger_full_access 必须逐次审批；活动进程期间禁止改变 policy。
- 如果产品要求每条 shell 都审批，则应把“审批”作为独立产品决策，不要伪装成安全边界；沙箱仍是最终边界。

### 5.5 事件投影与 Artifact 关系

建议事件分三层：

| 层 | 事件 | 持久化 | 内容 |
| --- | --- | --- | --- |
| 工具调用 | tool.started / tool.completed / tool.failed | 是 | tool_call_id、脱敏 command 摘要、cwd、sandbox mode、exit code、preview/truncated、artifact ids |
| 执行生命周期 | execution.started / execution.exited | 是 | execution_id、attempt_id、pid/pgid/start identity、timed_out/cancelled/unknown/output_limit |
| 输出块 | execution.stdout/stderr | 否，仅 live buffer | 有界 chunk，带 sequence；不进入 durable RunEvent，避免长输出写爆 DB |

这样模型侧仍看到 bounded preview，UI 可通过 live buffer 展示流，完整内容通过 Artifact 授权读取；tool_call_id 是三层共同关联键。当前 ProcessEvent 没有 execution_id/tool_call_id，EventJournal.emit 也只加 attempt_id（application/runs/journal.py:59-84），需要新增投影而不是让 API 猜。

Artifact 关系建议：

- 新增 ArtifactKind = workspace_file | execution_spool | change_set_patch；不要复用 ArtifactRecord 的 workspace 相对路径语义。
- execution_spool 存在 Host 管理的执行产物目录，0600，按 Run/Attempt 归属；下载仍走现有授权和敏感路径检查，但解析根不是 workspace/agent_home（当前 artifacts.py:120-160 只支持这两种根）。
- 工具结果只返回 artifact_id + truncated + 摘要，不返回 spool 绝对路径；保留“完整输出可成为 Artifact”而不把路径变成新的能力。

## 6. ChangeSet

### 6.1 事实对比

| 实现 | 基线 | 覆盖范围 | 已有脏工作区 | 非 Git | 结论 |
| --- | --- | --- | --- | --- | --- |
| Octop | 每次结构化写入前的 before/after，存 OCTOP_HOME/file_checkpoints | 只有 harness 捕获的文件工具写入 | 只对后续被再次写入的路径保留 dirty before | 可用，但只限文件工具 | 可借鉴 before/after 与 rewind，不可承担 shell ChangeSet |
| ZCode | 无统一 ChangeSet；有 apply-patch 与工具结果 | 结构化 patch/工具 | 不适用 | 不适用 | 不作为 ChangeSet 主参考 |
| Codex | 无统一 ChangeSet；依赖 apply_patch/工作区状态 | 结构化 patch | 不适用 | 不适用 | 不作为主参考 |
| DSH | turn 开始/结束各一次 git tree；文件工具写入前 whole-file capture | git 跟踪 + untracked（非 ignored）；忽略文件只覆盖结构化写入 | 是，树快照包含当前脏内容 | 无 git 时只列文件工具 capture | 最接近 H3 需要，但非 Git/ignored 有明确缺口 |

### 6.2 DSH 的源码事实

- packages/deliverables/workspace-changes/src/git.ts:143-172：复制仓库 index 到私有 scratch index，设置 GIT_OBJECT_DIRECTORY 到私有对象库、GIT_ALTERNATE_OBJECT_DIRECTORIES 指向仓库对象库，再 git add --all --ignore-errors + git write-tree。不写用户 index/objects/refs。
- :127-141：git rev-parse --show-toplevel --absolute-git-dir --git-path objects 定位仓库；非 Git 返回 null。
- recorder.ts:150-168：turn 开始立刻抓 baseline tree；:322-388 turn 结束再抓 after tree，diffTrees 比较两棵树，而不是 HEAD。
- capture.ts:38-70：文件工具写入前读取 whole-file（有 maxBytes），存 content-addressed copy；:81-84 用 hash 判断是否相同。
- recorder.ts:327-369：没有 git 时只用 captures；git 路径下，ignored 文件只有在被结构化文件工具写入时才额外纳入；:350-358 明确 nested repo/submodule 是 gitlink，不进入摘要。
- types.ts:24-40：摘要包含 before/after tree id、files、total、added/deleted；:56-76 明确 binary/oversized 只列文件、不给比较。

### 6.3 建议的 ChangeSet 模型

    ChangeSet
      change_set_id, run_id, attempt_id, execution_id
      baseline_kind: git_tree | manifest | unavailable
      baseline_digest, baseline_created_at
      files: [
        { path, old_path?, status, binary, oversized,
          before_hash, after_hash, additions, deletions }
      ]
      complete: bool
      limitations: [ignored_shell_writes, untracked_not_scanned, ...]

语义建议：

1. 写前基线在 spawn 前、审批后抓取；对 Git 使用私有 index/object，不触碰用户工作树。
2. 已有脏工作区：基线抓当前工作树，不 diff HEAD；因此只把本次执行造成的差异归入 ChangeSet，已有但未改的脏文件不出现，已有且被改的文件显示 dirty before→after。
3. 多轮修改：每个 attempt 记录自己的 delta；Run 最终 ChangeSet 以第一次 attempt 的基线对比最后一次 after，避免中间 attempt 的修改被覆盖。
4. 非 Git：首发至少提供 manifest（writable roots 的 path + type + size + sha256 + symlink target，带条目/字节上限）；若超出上限，complete=false 并明确限制。否则 shell 写入无法进入 ChangeSet。
5. ignored 文件：Git tree 默认排除 ignored；结构化文件工具写入 ignored 文件可额外捕获，但 shell 写入 ignored 文件无法保证。必须在 limitations 中显式披露，不能静默声称完整。
6. 持久化：tree OID 依赖 scratch object store，不能只存 OID；应持久化变更列表 + unified diff artifact（change_set_patch），需要时再保留树对象。
7. 最终报告：每次编码执行汇总修改文件、实际命令与退出码、ChangeSet digest、执行过的测试、已验证/未验证项；报告引用 ChangeSet 与 Artifact id，不把模型摘要当作验证证据。
8. 不自动 commit/rollback；重写历史仍按仓库 Git 规范。

### 6.4 回答“Octop 文件捕获能提供什么、不能提供什么”

能提供：结构化文件工具写入的 before/after、per-turn summary、单文件 unified diff、rewind 预览；对已有脏文件的 before 保留是正确的。不能提供：shell 直接写入、命令产生的构建产物、无文件工具调用的重命名/删除、非 Git 目录中的 shell 变更、完整的多轮 Run 基线。Octop 的 checkpoint 不能替代 ChangeSet，只能作为非 Git/结构化写入的补充捕获。

## 7. ToolchainGrant

### 7.1 事实：四个仓库都没有 grant

- Octop：execute_env.py:86-94 注入平台路径，:141-142 对 local_shell inherit_env=True；bwrap 内看到的是宿主 PATH 对应的路径（若挂载），没有版本/路径冻结。
- ZCode：shell-init-snapshot.ts:126-171 创建登录 shell init snapshot，:174-190 解析 Git Bash PATH；这是 shell 初始化缓存，不是 grant。
- Codex：core/src/shell_snapshot.rs:542-556 创建 snapshot，shell_environment_policy.rs:12-38 只描述 inherit/exclude/include/set；也没有锁定工具版本并只读挂载的契约。
- DSH：subprocess-local/src/spawn.ts:44-53 从 scrubbed parent env 继承；bash-local/src/index.ts:151-173 只合并显式 env 与 PATH，没有 grant。

### 7.2 建议的 ToolchainGrant

    ToolchainGrant
      grant_id, created_at, toolchain_version
      executables: [{ name, host_realpath, mount_path, version, sha256 }]
      roots: [{ host_realpath, mount_path, read_only: true }]
      path: [mount_path, ...]
      env: { LANG, LC_ALL, ... }
      manifest_hash

流程建议：

1. 宿主侧 doctor 探测：按显式配置的工具名（python、node、pnpm、uv、git、bash、编译器）用 argv 执行 --version/which，超时、无 shell、无 workspace 写入。
2. 拒绝可替换候选：realpath 后若位于 writable root、父目录可被当前用户替换、或是符号链接指向不可信位置，返回 toolchain_unavailable（Codex sandboxing/src/bwrap.rs:266-340 的预沙箱可执行选择可作为参考）。
3. 冻结：记录 realpath、版本、sha256、mount path、manifest hash；写入 ExecutionSnapshot/config_hash。
4. 投影：只 --ro-bind 已冻结 roots；PATH 是显式 grant path，不继承宿主 PATH；不挂载 HOME/.config/.ssh/.aws/SecretStore。
5. 失败关闭：工具/版本不一致返回 toolchain_unavailable，不回退未验证版本。
6. 项目工具：.venv、node_modules 位于 working_root 内，按 workspace 规则可写，不纳入不可变系统 grant；但必须在 ChangeSet 中体现其变化。

对 mise 的具体建议：宿主侧用 mise which/mise where 解析实际安装目录，挂载实际版本目录，不把 mise shim 目录当作工具本体；不执行项目内登录 profile 来发现工具。ZCode/Codex 的 snapshot 可以用于交互终端，但不能作为 H3 的信任来源。

## 8. H3 spec 对照：缺失、含糊、冲突、过度设计

| 位置 | 问题 | 证据 | 建议 |
| --- | --- | --- | --- |
| spec §2 ExecutionBackend | 没有 shutdown/close；PIDs、output store、ChangeSet、ToolchainGrant 没有类型 | h3-execution-sandbox.md:35-44；application/runs/execution.py:11-32 | 增加 backend 生命周期、ProcessIdentity、OutputPolicy、ChangeSet、ToolchainGrant 或明确它们属于内部实现 |
| spec §3.2 | 要求记录 PID/PGID/启动身份，但 ProcessEvent/Result 无字段 | spec :57-63；domain/execution.py:205-297 | 把 process identity 放进事件/结果，至少审计可读 |
| spec §3.3 | “达到上限后的行为由策略决定”没有枚举，也没有 per-stream/total 区分 | spec :65-70；ZCode execution.port.ts:124-148 | 定义 OutputPolicy 与 on_spool_limit；preview 与 spool 分开 |
| spec §4 | 审批要求 scope/policy_hash/action_hash/TTL，但当前 action hash 未绑定 scope/policy/snapshot | spec :83-86；approval_actions.py:233-247 | 新增 shell approval payload 与 hash 字段；TTL 作为可重算字段 |
| spec §5.1 | 示例没有 --unshare-user、--cap-drop ALL、--clearenv；working_root -> / 与宿主 cwd 冲突 | spec :94-116；Codex bwrap.rs:269-305、:347-368；DSH bwrap/src/index.ts:37-43 | 明确 root 布局；补 user/cap/env；把 virtual cwd 写成契约 |
| spec §5.1 | /etc/resolv.conf 在 --unshare-net 下无意义 | spec :107 | 删除或只在网络策略开启时挂载 |
| spec §5.2 | ToolchainGrant 只有三条 bullet，没有 interface、版本、hash、doctor、失败码 | spec :120-127 | 增补 grant 类型与 toolchain_unavailable 验收 |
| spec §5.3 | 只说 HOME 在 allowlist，没有说 HOME/TMPDIR/XDG 必须是 jail 私有值 | spec :129-135 | 明确宿主 HOME 永不挂载；设置私有 HOME/TMPDIR |
| spec §5.4 | .git 只读没有 mount 顺序、gitfile/worktree、GIT_OPTIONAL_LOCKS=0 | spec :137-143 | 增加 .git 覆盖顺序、gitdir 解析失败关闭、Git 只读 env |
| spec §6 Windows | 只写禁用/Job Object，边界清楚 | spec :152-158 | 保留；H3 首发不开放 Windows Shell |
| spec §7.1 | 契约测试没有 output policy、ChangeSet、ToolchainGrant、approval hash | spec :169-174 | 增加对应契约测试；Fake 不能固定 64 KiB |
| spec §7.2 | 安全矩阵没有 shell 写入 ChangeSet、dirty workspace、.git 只读 status | spec :176-189 | 增加真实仓库行 |
| spec §7.3 | 验收要求最终 Diff/ChangeSet，但没有定义非 Git 与 dirty 语义 | spec :191-199 | 先定义 ChangeSet，再写验收 |

过度设计风险：把 Codex 的 PermissionProfile/helper/exec-server 全搬入 Python Host、把 DSH 的 systemd scope 作为首发硬依赖、把 Octop 的 best-effort 安装与 Host fallback 带进来，都会扩大 H3 S2/S3 的范围。首发应只做 Linux bwrap + 单一 Python backend + 最小审批/变更集。

## 9. 可直接吸收、需改造、不采用

### 9.1 可直接吸收

- Codex 的 mount 编译顺序与 read-only carveout 覆盖（linux-sandbox/src/bwrap.rs:382-431、:688-695）。
- Codex 的 --cap-drop ALL、--unshare-user、父死亡信号与取消 grace（bwrap.rs:269-305、core/src/spawn.rs:104-121、core/src/exec.rs:994-1048）。
- ZCode 的 start ticks + PGID 身份复核与发信号前再验证（processTreeSnapshot.ts:146-183、:222-241；processTreeOwnership.ts:57-129）。
- ZCode/DSH 的 tail + spill + 增量 lossy 读（output-collector.ts:89-146、:187-227；output.ts:160-227、:261-271）。
- DSH 的 TextRetainer omittedBytes/UTF-8 边界（output-retention/src/index.ts:236-386）。
- DSH 的 git tree baseline + private index/object（workspace-changes/src/git.ts:143-172；recorder.ts:150-168、:322-388）。
- DSH 的 deny-then-escalate exact-call 审批（sandbox/src/escalation.ts:223-278）。

### 9.2 需改造

- Octop 的虚拟根对齐 → 改成 fail-closed，去掉 Host fallback 与 workspace .env 合并。
- Codex 的 shell snapshot → 改成显式 doctor + ToolchainGrant，不能执行登录 profile 作为信任基础。
- DSH 的文件-only bwrap → 增加 network/user/cap/env/HOME 策略，才可作为 H3 Shell。
- ZCode 的 output collector → 增加 H3 的 preview/spool 双层语义与 Artifact identity。
- Syncore 的 approval hash → 增加 scope/policy/snapshot/tool_call/TTL 绑定。
- Syncore 的 ArtifactRecord → 增加 execution_spool/change_set_patch kind，不把 spool 塞进 workspace 相对路径。

### 9.3 不采用

- Octop bwrap 缺失/安装失败后的宿主 shell 回退（docs/agent-backend-file-io.md:237-239、tests/integration/test_bwrap_jail.py:50-77）。
- Octop 的 inherit_env=True + workspace .env 合并（execute_env.py:128-142；docs/agent-backend-file-io.md:3-6）。
- Codex 的 Rust helper、exec-server、PermissionProfile 全协议作为 H3 依赖。
- DSH 的“文件-only sandbox 等于完整 sandbox”假设。
- ZCode 的命令只读 parser 作为内核隔离（ZCode 没有 bwrap；其 ExecutionSandboxPolicy 只是契约字段）。
- 只用 PGID 裸杀、只用父进程退出推断后代已退出。

## 10. 测试增量建议

在 H3 spec §7 之外至少增加：

| 类别 | 用例 | 断言 |
| --- | --- | --- |
| bwrap root | 相对 cwd、宿主绝对 cwd、工作根外绝对路径 | 只有契约允许的路径可用；越界明确失败 |
| bwrap env | --clearenv 后 Provider key、token、SSH_AUTH_SOCK、代理凭据、宿主 HOME/XDG | 全部不可见；PATH 只来自 grant |
| bwrap mount | .git 只读 + git status/diff/log；.env 遮蔽；symlink 指向工作根外 | status/diff 成功；写 refs/commit 失败；.env 无内容；symlink fatal |
| network | curl、wget、git fetch、DNS | 默认全部失败；无宿主代理凭据 |
| process | sleep + 派生子进程，取消/超时/Host 关闭 | 后代无可达存活；exit 只结算一次；unknown 仅在无法确认时 |
| PID | 模拟快速 PID 复用/身份不匹配 | 不向新进程发信号；不误杀 |
| output | N-1/N/N+1 字节、UTF-8 跨块、二进制、spool 超限 | preview 有界；spool 元数据准确；exit code 准确；terminate 有独立标志 |
| approval | command/cwd/policy/snapshot/toolchain 任一变化、过期、二次领取 | hash/claim 拒绝；不执行 |
| ChangeSet | 已有脏文件、untracked、ignored、rename、binary、oversized、多轮、非 Git | 只归因本次差异；complete/limitations 准确 |
| toolchain | 缺失、版本不符、realpath 位于 writable root、symlink 可替换 | toolchain_unavailable；不回退宿主 PATH |
| event/artifact | tool_call_id → execution → stdout/stderr artifact | 三层可关联；模型只见 bounded preview；下载需授权 |

## 11. 需要用户拍板的最小决策集合

| 编号 | 决策 | 建议默认 | 不决定的后果 |
| --- | --- | --- | --- |
| D1 | jail 内根布局：工作根绑 /（虚拟 cwd）还是宿主路径镜像 | 宿主路径镜像，保留绝对路径 | cwd/绝对路径行为会由实现各自猜测 |
| D2 | Shell 审批默认：standing sandbox 不逐条审批，仅 deny 后精确升级审批，还是每条命令审批 | deny-then-escalate exact call | HITL 体验与安全边界无法同时验收 |
| D3 | 非 Git ChangeSet：要求 Git 才能 complete，还是实现 manifest 全量扫描 | Git 为完整；非 Git 允许执行但 complete=false | 无法定义编码闭环的“已验证”含义 |
| D4 | 输出 spool 超限默认：truncate-and-continue 还是 terminate | truncate-and-continue；显式策略才 terminate | 长测试输出可能误杀，或 Artifact 语义不清 |
| D5 | Execution artifact 的保留配额与生命周期 | 单流 8 MiB、单 attempt 16 MiB；随 Workspace/Run 删除，不做 H3 全局 GC | 磁盘上限和删除语义无法验收 |
| D6 | ToolchainGrant 来源：显式配置工具清单还是扫描 PATH | 显式清单 + doctor 冻结 | 无法保证锁定版本，容易把宿主 HOME 挂进 jail |

## 12. 未验证边界

- Octop 仓库没有 bwrap 实际 argv 源码；本文对 Octop bwrap 的判断只来自其 Host 集成文档、测试和外部 octop-harness 依赖声明，未把外部实现当成 Octop commit 的源码事实。
- 本文没有在本机执行真实 bwrap 安全矩阵；第 2.5 节是建议计划，不是已验证命令。
- Codex 的 linux-sandbox helper 与 exec-server 拓扑没有完整展开；本文只采用其 mount/进程语义，不采用其部署拓扑。
- ZCode 没有 bwrap；本文没有把它的 ExecutionSandboxPolicy 字段当作已实现的 confinement。
- DSH 的 systemd scope 依赖用户 systemd 环境；本文没有在目标发行版上验证 systemctl --user、TasksCurrent 和 scope 回收。
- ChangeSet 的 manifest 全量扫描成本、非 Git 大仓库上限、Artifact 配额均未实测；Open decision D3/D5 需要真实工作区数据。
- 当前 Syncore 的 approval/Artifact/EventJournal 只在源码层核对，未运行 HITL 端到端回归。
