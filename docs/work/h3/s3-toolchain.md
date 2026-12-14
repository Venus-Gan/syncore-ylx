# H3-S3 ToolchainGrant 阶段 A/B1/B2：manifest、doctor、bwrap 与 Snapshot 生产链

> 状态：阶段 A/B1/B2 实现完成；Issue #10 的实现范围完成，但生产 Shell 仍由 #13/#15 关闭。B2 已接 composition resolver、ExecutionSnapshot、config_hash、API/DTO 与 0031 迁移；未操作 Issue。
>
> 依据：[Issue #10](https://github.com/Venus-Gan/syncore-ylx/issues/10)、[H3 Spec](../../specs/local-harness/h3-execution-sandbox.md)、[ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)。

## 1. 范围与公开 seam

值对象位于 [domain/toolchain.py](../../../app/backend/src/domain/toolchain.py)，执行适配位于 [execution/toolchain.py](../../../app/backend/src/execution/toolchain.py)：

- `domain/toolchain.py` 拥有 `ToolchainExecutable`、`ToolchainRoot`、`ToolchainGrant` 与 `ToolchainUnavailable`；它们只表达不可变 manifest 事实，不访问文件系统或执行 doctor。
- `ToolchainExecutable` 冻结 name、host realpath、mount path、实际 patch version、sha256；`ToolchainRoot` 冻结 host realpath、mount path 与 `read_only=True`。
- `ToolchainGrant` 冻结声明、executables、roots、PATH、非敏感 env 与 `manifest_hash`；从持久化 JSON 恢复时 `schema_version`、`manifest_hash` 等必需字段缺失即失败关闭。
- `execution/toolchain.py` 拥有 `ToolRequirement`、`ToolchainDeclaration` 与 `ToolchainDoctor`：Host 显式工具清单、空清单/重复工具名拒绝、canonical 路径与版本探测、sha256 和 spawn 前复核。
- 执行 adapter 只依赖 domain 值对象；application/composition 同时可见 port 与 doctor。

阶段 A 是独立 seam；B1 由 [bwrap.py](../../../app/backend/src/execution/bwrap.py) 的可选 `toolchain` 参数消费。没有把 doctor 塞进 CLI 开发诊断，也没有改变无 grant 时既有 S2 的显式系统模式；S4/S5 生命周期与 spool 行为保持不变。

## 2. Manifest 与 hash

参与 hash 的规范化对象包含 `schema_version`、`toolchain_version`、`declared`、executables、roots、PATH 顺序与 env；不包含 `grant_id`、`created_at` 和 `manifest_hash` 自身。

- executables 按 name 排序，roots 按 mount path 排序，declared/env 按 key 排序；PATH 保持显式顺序。
- 路径统一使用 POSIX 字符串；hash 为 canonical JSON 的 SHA-256，64 位小写 hex。
- 构造时重新计算并校验 `manifest_hash`；executables/roots/declared/PATH 的语义变化会改变 hash。
- 所有值对象 frozen；declared 与 env 使用只读映射。`verify_integrity()` 与 `ToolchainDoctor.verify()` 均失败关闭。

## 3. Doctor 信任边界

阶段 A 只信任显式声明与逐项文件事实：

1. 调用方必须给出已经定位到实际版本目录的 canonical executable 与 root；doctor 不读取 `PATH`、不调用 `shutil.which`、不执行登录 profile，也不在模块内解析 mise shim。
2. 路径必须是绝对路径、无 `..`、无任何 symlink 组件；缺失、非普通文件、不可执行、不是目录的 root 都拒绝。
3. 版本探测使用显式 argv、`shell=False`、固定 cwd `/`、最小 env（仅 PATH=工具目录、LANG/LC_ALL），2 秒超时；stdout/stderr 分别按 `max_output_bytes + 1` 有界读取，任一超过上限立即 SIGKILL 整个探测进程组、限时 drain 并返回 `toolchain_unavailable`，不会等完整输出结束。版本必须从成功输出的首行提取出唯一的完整 `major.minor.patch` 并与声明精确相等。
4. 每个工具的 host 路径必须位于声明的 root 内；root 与 executable 均拒绝 workspace、writable root，以及 `.ssh`、`.aws`、`.config`、`.octop`、SecretStore 等敏感目录。
5. 父链与文件只允许 root 或当前 euid 拥有；非当前 egid 的 group-writable 与普通 world-writable 拒绝。root/当前 uid 所有的 sticky 公共目录（如 `/tmp`）仅作为公共命名空间放行，已有条目不因 sticky 位被其他用户改名或删除；这不是对普通 0777 目录的放行。
6. 探测前后比较文件 dev/inode/mode/uid/gid/size/mtime/ctime；sha256 通过 `O_NOFOLLOW` 读取并在读取后复核 fingerprint。doctor 结束前调用 `verify()` 再核对 grant hash、root 与 executable 内容。spawn 前的最终复核仍由阶段 B 调用。

这对应探索记录中的现实规则 B：允许当前 uid 所有、当前组可写的 mise/uv 目录，但拒绝其他 principal 可写、非 sticky 的 world-writable 目录、workspace/writable root 与残留 symlink。没有为了让本机通过而接受不可信路径；实际本机路径仍逐项经过上述检查。

## 4. 本机可验证与不可生成 grant 的边界

2026-12-14 在本机以显式 canonical 路径运行 doctor，四个工具均通过并生成一份只读审计 grant：

| 工具 | 实际 patch | 结果 |
| --- | --- | --- |
| Python | 3.13.18 | realpath、sha256、root、mount path 与版本已冻结 |
| Node | 26.14.0 | 同上 |
| uv | 0.13.9 | 同上 |
| pnpm | 12.21.0 | 同上 |

本机验证证明 manifest/doctor 可在真实主机工具链上工作；实际绝对路径、机器相关 sha256 与 manifest hash 不写入仓库，避免把机器事实变成项目版本承诺。单元测试使用临时可执行文件和真实 argv 探测，不硬编码本机 patch。

**B2 后的生成与消费链**：Host 通过 `SYNCore_TOOLCHAIN_MANIFEST` 指定显式 JSON manifest，composition resolver 读取并交给 doctor；RunAdmission 在运行身份锁内解析，把 manifest hash 传给 runtime config_hash，把完整 grant 交给 store 写入 ExecutionSnapshot。HTTP/API 只读取 `toolchain_manifest_hash`，不暴露完整宿主路径。未配置 manifest 时保持无 grant 的旧运行配置；Shell 仍未接入生产白名单。

## 5. 验证

~~~bash
cd app/backend
uv run --no-sync pytest -q tests/test_h3_toolchain.py tests/test_h3_toolchain_bwrap.py
uv run --no-sync ruff check src/execution/{toolchain,bwrap}.py tests/test_h3_toolchain*.py
uv run --no-sync ruff format --check src/execution/{toolchain,bwrap}.py tests/test_h3_toolchain*.py
~~~

阶段 A 定向结果：12 项 pytest 通过；其中真实超限输出回归使用 5 秒超时预算，断言在 2 秒内拒绝，证明不会等待完整超大输出。

B1 定向结果：7 项 `test_h3_toolchain_bwrap.py` 通过，包括真实 jail 内 Python/Node/uv/pnpm 版本与声明一致、四个 grant root 不可写、临时 `/tmp` toolchain root、篡改 executable 与 roots 不一致均在 spawn 前拒绝；S2/S4/S5 相关回归 97 项通过。Ruff check/format 通过。

既有 `tests/test_h1_execution_values.py::test_execution_keeps_shell_tools_closed_and_restricts_host_backend_to_bwrap` 对 `execution/*.py` 使用精确文件白名单；本阶段已按 Lead 扩展 Boundary，仅把 `toolchain.py` 加入预期清单，bash/execute 关闭、Fake 禁止 Host API 与其他安全断言保持不变。

## 6. B1 实现与后续接缝

B1 已实现：

1. `BwrapExecutionBackend(toolchain=...)` 显式接收 grant；`build_bwrap_plan(..., toolchain=...)` 校验 manifest hash、非空 roots/executables/PATH，以及 policy `additional_toolchain_roots` 与 grant roots 的精确集合一致。
2. grant 的每个 root 以 `--ro-bind host mount` 挂载，不挂载完整 HOME；PATH 只由 `grant.path` 以 `os.pathsep` 连接；非敏感 env 只取 `grant.env`，保留固定的私有 HOME/TMPDIR/USER/GIT_OPTIONAL_LOCKS，忽略 request env，并拒绝 grant 覆盖 PATH/HOME/TMPDIR/USER。
3. `_launch` 在构建计划、创建 spool 和 spawn 前调用 `ToolchainDoctor.verify(grant, workspace_roots=..., writable_roots=...)`，复核 hash、roots、文件内容与 symlink；失败映射为 `toolchain_unavailable`。
4. 无 grant 时保留 S2 的 `_DEFAULT_PATH` 显式系统模式；这仍不是生产 Shell 能力，生产工具白名单继续关闭 bash/execute。

后续（不计入 B1）：

1. application/composition 注入显式 `ToolchainDeclaration` 的安全解析器，生成 grant；不得从 PATH 或登录环境反推。
2. 把 grant 的 manifest hash 纳入 `config_hash`，并随 `ExecutionSnapshot` 不可变持久化；空 grant 对 Shell 继续 `toolchain_unavailable`。
3. 补活动 Attempt 冻结、retry 语义、旧 Snapshot 无 grant 与 API/DB 接线测试。
4. 当前 B1 仍由 backend 构造参数注入 grant；尚未提供 HTTP/Run 入口。

## 7. 未验证与风险

- B1 已运行真实 jail 内四工具版本与 root 只读；未做 Snapshot/config_hash/HTTP 接线。
- 未验证 Windows/macOS；doctor 在非 POSIX 直接 `toolchain_unavailable`。
- 版本输出仅解析首行唯一完整 semver；若工具改变输出格式需新增显式解析规则，不能放宽为 startswith。
- doctor 与 spawn 之间仍有理论 TOCTOU 窗口；B1 在 spawn 前调用 verify，但仍不能把 doctor 结果当作永久文件保证；最终 mount/spawn 语义仍需后续审查。
- 未接入 mise 版本解析；调用方需提供 canonical 实际路径。该边界是阶段 A/B1 的明确限制，不是 fallback。

## 8. B2 生产链接线与验收

- **resolver**：[composition/toolchain.py](../../../app/backend/src/composition/toolchain.py) 从 Settings 的绝对 manifest 读取 `ToolchainDeclaration`，调用受控 doctor；manifest 缺失、格式错误、工具不可用均失败关闭，不扫描 PATH 反推。
- **admission**：[application/runs/admission.py](../../../app/backend/src/application/runs/admission.py) 在运行身份锁内调用 resolver，并将 hash 传入 `RuntimeAdapter.prepare_request`、将 grant 传入 `store.create_run`。
- **config_hash**：Octop 和 Fake runtime 仅在有 grant 时把 `toolchain_manifest_hash` 加入 payload；无 grant 的既有 hash 不变。
- **Snapshot/DB**：`execution_snapshots.toolchain` 保存完整审计 grant，`toolchain_manifest_hash` 保存派生 hash；Host 在写入前把 grant roots 纳入冻结 policy 与 `policy_hash`，恢复时无需另造策略。[0031 迁移](../../../app/backend/migrations/versions/0031_h3_toolchain_snapshot.py) 对旧行保持 NULL/空串，API 将空串归一为 `null`。
- **冻结与 retry**：Snapshot 不更新；retry 复制同一 grant/hash 并在复制前复核 manifest hash，新 policy 只影响新 Run/Attempt。旧 Snapshot 无 grant 时 `BwrapExecutionBackend(require_toolchain=True)` 失败关闭。
- **API**：`ExecutionSnapshotDTO` 增加可空 `toolchain_manifest_hash`；OpenAPI 与 TypeScript 已重新生成，不暴露完整 grant。

B2 验证命令：

~~~bash
cd app/backend
uv run --no-sync pytest -q tests/test_h3_toolchain.py tests/test_h3_toolchain_bwrap.py tests/test_h3_toolchain_snapshot.py
uv run --no-sync pytest -q tests/test_h2_f04_run_attempts.py tests/test_h2_f07_migrations.py tests/test_h2_f09_run_composition.py tests/test_h1_g6_api_application.py
cd ../..
mise exec -- pnpm generate:contracts
mise exec -- pnpm typecheck
~~~

B2 定向与迁移/API 回归通过；真实 bwrap 四工具与只读 roots 沿用 B1 证据。完整后端、契约、生成一致性和架构检查结果以提交前最终运行记录为准。本文只记录 S3 分支实现与隔离验证，不宣告 S3 整票验收；生产 Shell、#13/#14 和真实编码闭环仍需后续票与 #15 验收。
