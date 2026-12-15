# H3-S8 B2 六次真实编码与生产开放判定

[Issue #15](https://github.com/Venus-Gan/syncore-ylx/issues/15) · [验收标准 §9.2–9.3](../../specs/local-harness/h3-execution-sandbox.md) · [B1 原始两次采样与复现命令](s8-real-agent.md) · [采样脚本](../../../app/backend/tests/h3_real_agent.py)

**生产工具 `shell` 继续关闭。** 本批成功 3/6（50%）。pages 只有 1/3，总体距最低要求还差两次成功。保留原白名单和 `RuntimeRequest.from_run` 行为，有 ToolchainGrant 也不开放生产 Shell，未增加工具别名。B1 的 1/2 单独保留，不计入本批分母。

| 预先门禁 | 实测 | 判定 |
| --- | --- | --- |
| inclusive ≥ 2/3 | 2/3（66.7%） | 通过 |
| pages ≥ 2/3 | 1/3（33.3%） | 未通过 |
| 总体 ≥ 75%，六次至少成功五次 | 3/6（50%） | 未通过 |
| 每个任务至少一次完整修改、失败、反馈、自修、通过与 ChangeSet/Diff | inclusive 第 2、3 次，pages 第 1 次 | 通过 |

## 固定条件与逐次结果

从 `a93a4ec` 运行 B1 修复后的脚本，SHA-256 为 `075ec2fb17a15aba0f7456b8810da2193c8ce9f565b41c1919b28d2ef02a5154`。沿用仓库外 0600 Provider 配置、`deepseek-v4.1-flash-1214`、流式 Chat Completions 工具调用、Octop、Linux x86_64、bwrap 0.11.1、Python 3.13.18 与 pytest 9.2.0。六次的工具链清单摘要一致。两个任务的桩、测试与引导模型先写简版再调试的提示均保持固定。

按下表顺序交替执行，独立进程每次只采一个样本，使用新的 Git 临时库、Store、Agent、Run 和 Attempt。JSON 中 `sample` 始终为 1，`batch_index` 为任务内序号，`runner_exit` 为进程退出码。没有重采或替换失败记录。共 45 次 Provider 请求均返回 HTTP 200，46 次工具调用中有 24 次 Shell 调用。

| 样本与脱敏证据 | HTTP 次数 | Shell 退出码（初写、初测、修复、复测） | 初测失败数 | 复测通过数 | patch SHA-256 前 12 位 | 判定 |
| --- | ---: | --- | ---: | ---: | --- | --- |
| [inclusive 1](s8-b2-inclusive-1.json) | 9 | 127 → 1 → 0 → 0 | 3 | 4 | `151b3e3d7bcb` | 失败 |
| [pages 1](s8-b2-pages-1.json) | 7 | 0 → 1 → 0 → 0 | 3 | 5 | `0a8413c0339e` | 成功 |
| [inclusive 2](s8-b2-inclusive-2.json) | 7 | 0 → 1 → 0 → 0 | 4 | 4 | `ce97e186d9b1` | 成功 |
| [pages 2](s8-b2-pages-2.json) | 8 | 127 → 1 → 0 → 0 | 3 | 5 | `ed9dc83bfcb5` | 失败 |
| [inclusive 3](s8-b2-inclusive-3.json) | 6 | 0 → 1 → 0 → 0 | 3 | 4 | `ce97e186d9b1` | 成功 |
| [pages 3](s8-b2-pages-3.json) | 8 | 127 → 1 → 0 → 0 | 3 | 5 | `7b077185fc57` | 失败 |

每次独立执行两遍 `pytest -q -p no:cacheprovider test_solution.py`。六次初测都有断言失败，修复前的请求中都出现对应工具 ID 和有界失败反馈，模型随后修改实现并通过复测。复测进入 `verified_tests`。测试文件摘要全程未变，只有 `solution.py` 变化。逐份核对补丁 SHA-256，在临时目录将其应用到原始桩，结果均匹配最终文件摘要。各 JSON 保留 Run、Attempt、工具、执行、ChangeSet 和 Artifact ID、预览字节数、命令显示、退出码与统一差异。临时库已清理。

三次失败的初写命令在写入后又调用了 `cat`。授权 PATH 只提供 Python 和 pytest，预览显示 `cat: not found`。初版确实落盘，但复合命令退出 127。冻结的 `_check_cycle` 要求两次修改命令都退出 0，因此这三次的 `edit_fail_feedback_repair_pass` 均为 false，其余检查通过。未改判定或补充 PATH。RunTrace 命令显示最多 300 字符，pages 第 2 次的命令末尾被截断，错误可从该次 stderr 预览核对。

六份 RunTrace 均为 `unverified`，保留首次 `test_failed`。按 [S7](s7-changeset.md) 的归因限制，仍有 `ignored_shell_writes`、`complete=false` 和 `change_set_incomplete`。采样脚本直接消费 Runtime 流并自行结算，`runtime_status=succeeded` 仅说明流正常结束。[RunLoop](../../../app/backend/src/application/runs/loop.py) 在结算时仍会把 Shell 的 `tool.failed` 计入失败，后续修复不会清除此记录。本批未验证经生产 Coordinator 自修后能获得成功终态。

## 人工审批 HTTP 链路

[两条端到端回归](../../../app/backend/tests/test_h3_shell_http.py) 通过 Uvicorn 回环 TCP、已授权的 httpx 客户端、真实 Coordinator、Octop/LangGraph 中断与恢复、持久化审批和 Linux bwrap。仅测试 Runtime 实例显式启用 `shell`。使用本地模拟 Provider 固定发出一次 `git_write`，客户端代替人工点击提交决定。这两条测试不计入模型采样。

创建 Run 返回 202，进入 `waiting_for_approval`，从 snapshot 取出 `action_hash`。缺少 `expected_action_hash` 返回 422。错误 hash 原先触发 500，原因是领域异常穿过 [ShellApprovalAdapter](../../../app/backend/src/composition/adapters.py) 后未映射到 HTTP 错误。现在返回 409 和 `shell_approval_hash_mismatch`，审批仍为 pending，未执行写入。

| 决定 | 恢复及副作用 | 终态 |
| --- | --- | --- |
| 批准，HTTP 200 | pending → claimed → consumed，原消费函数再次调用抛出 `shell_approval_consumed`。只有一次 `execution.started`，临时仓库 `.git/approval-marker` 仅写入一次，退出 0 | `succeeded` 与 `run.completed` |
| 拒绝，HTTP 200 | 审批 cancelled，记录 `approval_rejected`。没有消费、执行启动或文件写入。图恢复后向模型返回 `shell_approval_unavailable` | 依现有工具失败规则为 `failed` 与 `run.failed` |

两条路径恢复后 snapshot 均无待审批项，再次 POST 同一决定均返回 409 和 `approval_not_pending`。

## Linux 安全矩阵与后端回归

以下为本次实际执行的 `app/backend/tests/test_h3_*.py` 分组。包括实机执行、故障注入及离线测试，不计入模型成功率。

| 分组 | 通过数 | 核验范围与边界 |
| --- | ---: | --- |
| execution_bwrap、execution_bwrap_linux | 18 | 相对与绝对 cwd、工作根外写入、私有 HOME、/etc、.octop、.env、嵌套敏感文件、合成 SecretStore 标记、环境与代理、Git 读写边界、bwrap 缺失或损坏无 Host 回退。宿主可下载回环测试包，沙箱 curl 退出 7，无落盘，服务端仅收到宿主对照请求。隔离网络下 getent 查询保留 .invalid 域名退出 2，未访问外部包源 |
| toolchain、toolchain_bwrap、toolchain_snapshot | 34 | 授权 PATH、只读挂载、清单与快照、锁定工具缺失或损坏失败关闭 |
| process_linux | 18 | 真实后代树超时、取消与关闭回收，pidfd 与身份不匹配保护。PID 复用风险通过故障注入验证，未强制内核复用 PID |
| s1_execution_output、spool_* | 82 | stdout/stderr 有界预览、单流 8 MiB、Attempt 16 MiB、截断后继续、摘要和退出状态、持久化、下载与删除 |
| host_shell、shell_approval*、agent_shell_graph、shell_http | 88 | Shell 执行、精确审批、TTL、单次消费、中断恢复、拒绝与终态 |
| change_set* | 66 | 脏基线、未跟踪和忽略文件、多 Attempt、补丁、限制与 RunTrace |
| acceptance、artifact_file_response、real_agent、request_timeout | 12 | 其余离线回归与夹具检查 |

从仓库根目录运行以下命令，H3 **318 通过，0 跳过**（26.35 秒，4 条警告），后端全量含 H3 **903 通过，0 跳过**（154.16 秒，13 条警告）。警告均为 Octop 的 `ModelRequest.model` 直接赋值弃用提示。

~~~bash
mise exec -- uv run --directory app/backend --offline --no-sync bash -c 'python -m pytest tests/test_h3_*.py -vv --tb=short --show-capture=no --disable-warnings'
mise exec -- uv run --directory app/backend --offline --no-sync python -m pytest --tb=short --show-capture=no
~~~
