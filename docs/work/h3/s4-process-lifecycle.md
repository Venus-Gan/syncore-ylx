# H3-S4 进程身份与统一生命周期

[Issue #11](https://github.com/Venus-Gan/syncore-ylx/issues/11) · [H3 Spec](../../specs/local-harness/h3-execution-sandbox.md) · [ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md) · 基线 83046a9。

## 契约与边界

- 已有 application port 不变。真实 adapter 在 `started.identity` 暴露 Host 视角的 bwrap 启动器 PID、PGID、start ticks、boot ID、execution ID 和 pidfd 可用性；无法读取的身份字段为 None，Fake 无真实身份。活动 handle 持有原始 scope、策略摘要和独立 pidfd，事件不传递 fd。没有 HTTP、持久化或生成物变化。
- 启动器独立会话，沙箱保留 S2 的 `--new-session --unshare-pid --die-with-parent`。按 procfs 父子关系定位 PID namespace 的 init，并在发信号前复核身份。用 pidfd 通知 init 所在进程组 TERM；内核拒绝组标志（EINVAL）时只通知复核过的 init 直接子进程。宽限后向 init 发送 KILL，由 Linux 在 PID 1 退出时同步收回包括独立会话在内的后代，外层 bwrap 负责等待 init。无需 systemd scope。
- 超时、取消、输出终止及 backend close 共用此路径。close 先拦截新执行，等在途启动登记后并发收尾。首个取消请求决定宽限（默认 0.1 秒，至多 5 秒）；退出与 drain 额外等待至多 0.5 秒。释放读管道、任务与自持 pidfd，移出注册表，再发布唯一结果。日志沿用 Host logger 及关联 ID，补充策略摘要和未知副作用，不记录命令、输出或环境值。
- **失败关闭**：启动前缺少 Linux pidfd 或 procfs 身份支持时报 sandbox_unavailable，不以数字 PID/PGID 发信号，不退回 Host。强杀、异常信号退出、复核失败、发信号受阻或无法确认退出/drain 时标记 unknown_side_effects，不自动重放。全部信号被拒时不能保证目标已经退出；只关闭本端读管道，不主动关闭可能按数字 PID 杀进程的整个 transport。仍存活的进程由 asyncio 子进程观察器在其实际退出后收割，未知状态不等于已清理成功。

## 实机与故障注入

Linux x86_64、内核 7.0、bubblewrap 0.11.1、CPython 3.13。见[进程测试](../../../app/backend/tests/test_h3_process_linux.py)。

- 从 Host 观察启动器、init、命令、setsid 子进程与孙进程；取消、超时、重复关闭均收到 TERM 输出，强杀后整棵树从 procfs 消失。启动登记与 close 并发、启动调用方中途取消不遗留活动 handle。
- 改变 procfs 返回的 start ticks、PGID、boot ID 模拟 PID 复用及身份失配；另注入信号权限拒绝、pidfd 缺失、启动后 pidfd 打开失败、旧内核组标志 EINVAL。未向失配目标发信号、未重放命令；故障测试用独立持有的 pidfd 清理仍存活的测试进程。外部终止启动器后核对管道与 pidfd 数量、日志字段及单一终态。
- 仅验证 backend 作为 Host 关闭、删除和配置变更的 close 接缝，未开放生产 Shell，未接入 #12 磁盘 Artifact。旧内核行为和 PID 复用为故障注入，不是旧内核实机或强制内核 PID 回绕。未验证 Windows、macOS、其他 Python 实现或外部模型；紧急读端关闭依赖 CPython asyncio StreamReader 的底层 transport。

## 命令与结果

~~~bash
mise exec -- uv run --directory app/backend --no-sync pytest -o addopts= -q tests/test_h3_process_linux.py tests/test_h3_execution_bwrap.py tests/test_h3_execution_bwrap_linux.py tests/test_h3_s1_execution_output.py tests/test_h1_execution_values.py
mise exec -- uv run --directory app/backend --no-sync pytest -o addopts= -q
mise exec -- uv run --directory app/backend --no-sync ruff check src/execution/{bwrap,process}.py src/domain/execution.py tests/test_h3_process_linux.py tests/test_h1_execution_values.py
mise exec -- uv run --directory app/backend --no-sync ruff format --check src/execution/{bwrap,process}.py src/domain/execution.py tests/test_h3_process_linux.py tests/test_h1_execution_values.py
mise exec -- python scripts/check_cross_platform_paths.py
mise exec -- python scripts/verify_cross_platform_registry.py
mise exec -- uv run --directory apps/cli --no-sync --extra dev python ../../scripts/check_internal_architecture.py
~~~

以上退出码均为 0。定向 57 项、全量 600 项通过（9 条告警，含 Octop DeprecationWarning）；Ruff、跨平台路径（105 个测试文件）与风险登记（9 条）通过；内部依赖方向检查 16 条 legacy 基线，0 新增、0 过期。
