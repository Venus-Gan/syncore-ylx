# H3-S3 ToolchainGrant 阶段 A：不可变 manifest 与受控 doctor

> 状态：阶段 A 实现完成；Issue #10 整票未完成。阶段 A 不接 bwrap、ExecutionSnapshot、config_hash、HTTP 或生产 Shell，也未操作 Issue。
>
> 依据：[Issue #10](https://github.com/Venus-Gan/syncore-ylx/issues/10)、[H3 Spec](../../specs/local-harness/h3-execution-sandbox.md)、[ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)。

## 1. 范围与公开 seam

阶段 A 新增 [execution/toolchain.py](../../../app/backend/src/execution/toolchain.py)：

- `ToolchainExecutable`：冻结 name、host realpath、mount path、实际 patch version、sha256。
- `ToolchainRoot`：冻结 host realpath、mount path 与 `read_only=True`；首版 mount 与宿主路径镜像。
- `ToolchainGrant`：冻结声明、executables、roots、PATH、非敏感 env 与 `manifest_hash`。
- `ToolRequirement` / `ToolchainDeclaration`：Host 显式工具清单；空清单或重复工具名在入口拒绝。
- `ToolchainDoctor`：逐项解析 canonical 路径、探测版本、计算 sha256、校验 roots，并生成 grant；`verify()` 可在 spawn 前复核 hash 与文件事实。
- `ToolchainUnavailable`：统一 `toolchain_unavailable` 错误码。

这是阶段 A 的独立 seam。没有把 doctor 塞进 CLI 开发诊断，也没有修改 S2 的 bwrap PATH 或 S4 的进程生命周期。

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

**不可生成 grant 的范围**：阶段 A 没有 composition resolver、RunAdmission 注入、ExecutionSnapshot 字段、config_hash 输入、数据库列或 bwrap mount。因此产品 HTTP/API/Run 路径目前不能生成或消费 grant；`execution/bwrap.py` 对 `additional_toolchain_roots` 仍按原 S2 规则失败关闭。grant 为空或宿主未显式提供声明时，不得回退到宿主 PATH。上述接线属于阶段 B，不是本阶段已实现能力。

## 5. 验证

~~~bash
cd app/backend
uv run --no-sync pytest -q tests/test_h3_toolchain.py
uv run --no-sync ruff check src/execution/toolchain.py tests/test_h3_toolchain.py
uv run --no-sync ruff format --check src/execution/toolchain.py tests/test_h3_toolchain.py
~~~

阶段 A 定向结果：12 项 pytest 通过；其中真实超限输出回归使用 5 秒超时预算，断言在 2 秒内拒绝，证明不会等待完整超大输出。Ruff check/format 通过；后端全量 pytest 通过。真实本机 doctor 另以临时 Python 脚本跑通四个工具并输出 manifest hash。

既有 `tests/test_h1_execution_values.py::test_execution_keeps_shell_tools_closed_and_restricts_host_backend_to_bwrap` 对 `execution/*.py` 使用精确文件白名单；本阶段已按 Lead 扩展 Boundary，仅把 `toolchain.py` 加入预期清单，bash/execute 关闭、Fake 禁止 Host API 与其他安全断言保持不变。

## 6. 阶段 B 接缝

1. 在 application/composition 注入显式 `ToolchainDeclaration` 的安全解析器，生成 grant；不得从 PATH 或登录环境反推。
2. 把 grant 的 manifest hash 纳入 `config_hash`，并随 `ExecutionSnapshot` 不可变持久化；空 grant 对 Shell 继续 `toolchain_unavailable`。
3. bwrap 只挂载 grant roots（只读），PATH 只来自 grant.path；在 `create_subprocess_exec` 前调用 `ToolchainDoctor.verify(grant, workspace_roots=..., writable_roots=...)`。
4. 集成测试需要覆盖：grant 与 policy roots 不一致、活动 Attempt 冻结、retry 语义、旧 Snapshot 无 grant、真实 jail 内四工具版本与 root 只读。

## 7. 未验证与风险

- 未运行真实 jail 内四工具版本；阶段 A 只验证 host doctor 与 manifest。
- 未验证 Windows/macOS；doctor 在非 POSIX 直接 `toolchain_unavailable`。
- 版本输出仅解析首行唯一完整 semver；若工具改变输出格式需新增显式解析规则，不能放宽为 startswith。
- doctor 与 spawn 之间仍有理论 TOCTOU 窗口；阶段 B 必须在 spawn 前调用 verify，不能把 doctor 结果当作永久文件保证。
- 未接入 mise 版本解析；调用方需提供 canonical 实际路径。该边界是阶段 A 的明确限制，不是 fallback。
