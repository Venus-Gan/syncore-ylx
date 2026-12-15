# H3-S8 B1 两个真实 Agent 小样本

[Issue #15](https://github.com/Venus-Gan/syncore-ylx/issues/15) · [验收标准 §9.3](../../specs/local-harness/h3-execution-sandbox.md) · [阶段 A](s8-provider-fixtures.md) · [Runner](../../../app/backend/tests/h3_real_agent.py)

以 `bf7eb4c` 为起点，使用 `deepseek-v4.1-flash-1214`、OpenAI Chat Completions 流式工具调用、Octop、Linux bwrap、Python 3.13.18 和 pytest 9.2.0。每个任务只采一次，使用独立进程、临时 Git 初始提交、Store、工作区、Agent、Run 与 Attempt。首次失败后修复了工具错误回传，并向第二个样本明确说明 PATH 限制。两个样本使用的条件有变化，合计 **1/2（50%）** 仅描述本次观测，无法据此估计修复后成功率。B1 结束时生产 Shell 仍关闭。

| 任务及脱敏证据 | Run ID | HTTP 200 次数 | Shell 退出码 | 样本成功率 | Runner 退出码 |
| --- | --- | ---: | --- | ---: | ---: |
| [inclusive](s8-inclusive.json) | `2a3caa73471842878f3372a1a74f9334` | 1 | 127 | 0/1 | 1 |
| [pages](s8-pages.json) | `63397251b5364259a42c780fa7104ecb` | 7 | 0 → 1 → 0 → 0 | 1/1 | 0 |

## 采样口径

两个任务沿用中断现场的全部参数化测试。inclusive 含反向区间，pages 含零输入、整页和部分页。初始文件只有抛出 `NotImplementedError` 的桩。为测失败后的修复，要求模型先写简化初版，inclusive 先考虑端点距离，pages 先考虑满页。提示限定调试步骤，未提供源码或修复公式。实际工具、参数和写入内容均由模型生成。该实验衡量引导下的调试，未测无引导的一次解题能力。

成功要求模型先修改实现，独立运行 `pytest -q -p no:cacheprovider test_solution.py` 并因断言失败退出 1。在修复前，真实模型请求的 tool 消息须含对应调用 ID、断言与失败摘要。再次修改后，同一命令须退出 0、全部用例通过，且进入 RunTrace 的 `verified_tests`。另核对每步测试文件摘要、实现摘要变化、原始 stdout/stderr 预览字节数（各不超过 64 KiB）、沙箱状态、RunTrace 命令与退出码、Attempt 及工具 ID、Git 基线、仅修改 `solution.py` 和授权读取的非空补丁摘要。

## inclusive 首轮终止

唯一一次 shell 调用 `call_00_sveyFznKAakMlBdh2KHn2383` 请求 `ls -la`、`printf` 和两次 `cat`。授权 PATH 只有 Python 和 pytest，预览 stdout 8 字节、stderr 80 字节，退出 127。初版和 pytest 均未执行，Agent 抛出 `ToolException`，没有后续请求。Host 命令已持久化，流未产出已结算的工具事件，因此 JSON 中 `commands` 有一条，`tools` 为空。没有文件变化，ChangeSet `fa24d11c87974652b93a712407200831` 的 patch 为空，RunTrace 另有 `no_test_evidence`。未重采。

在相同 grant 下离线重放该只读命令确认 `ls: not found` 和两次 `cat: not found`。原样本只存了 stderr 字节数，诊断文本来自离线复现。此前的图测试传入额外的异常处理函数，掩盖了默认 ToolNode 对 ToolException 的重新抛出。去掉测试专用处理器后，非零退出、人工拒绝和 spool 登记失败三个用例均复现中断。现在 [Shell 工具](../../../app/backend/src/runtime/octop/shell.py) 通过 `handle_tool_error` 返回带 error 状态的 ToolMessage，保留 Host 失败事件和审批中断。[默认图回归](../../../app/backend/tests/test_h3_agent_shell_graph.py) 覆盖以上路径。没有扩大 PATH 或生产工具白名单。

## pages 完成自修

模型先调用只读工具 `ls`、`glob` 和两次 `read_file`，随后执行四次受控 Shell。工具列表中的 ls 是 Octop 读取工具。写入和 pytest 均在 bwrap 内完成。

| 请求轮次 | 事实 | 退出码 | stdout / stderr 预览字节数 |
| --- | --- | ---: | ---: |
| 3 | Python 写入仅计满页的初版 | 0 | 290 / 0 |
| 4 | 独立 pytest，3 failed、2 passed，11 件每页 10 件时得到 1，期望 2 | 1 | 1653 / 734 |
| 5 | 请求带回第 4 轮的 `call_d1f9b77cb5d64b6f929ee998`、断言与失败摘要，模型用 Python 改为向上取整 | 0 | 365 / 0 |
| 6 | 同一 pytest，5 passed，RunTrace 收录 `call_57ee1dfb303b4e8e94b573f7` | 0 | 98 / 734 |

两次 pytest 的 stderr 都有 pytest-asyncio 默认作用域弃用警告。仅 `solution.py` 变化，Git 树基线，新增 10 行、删除 1 行。ChangeSet `fd8f3e96fba74677a52399dc0678686d`，Artifact `6640c28afef3ca8b34f3d64b229fa444`，patch SHA-256 为 `1b4491ac19f0e5eab9bfdf1c33ada7c538327e113a1cb85f357e3698eb118831`。完整统一差异见 JSON 的 `patch`。临时库已清理，ID 仅用于关联。RunTrace 的写入命令显示按产品规则截至 300 字符，未保留完整请求、响应或推理文本。

## 复现与边界

仅在需要**新的真实样本**时执行。按阶段 A 准备锁定的后端虚拟环境。将 `H3_PROVIDER_ENV` 指向仓库外 0600 配置，每个任务独立执行下列子 Shell，`TASK` 取 `inclusive` 或 `pages`。当前脚本通过 Settings 和 Coordinator 走生产准入，核对冻结授权并在请求额外权限时拒绝。当前示例清单、逐次证据与门禁说明见[生产装配复验](s8-production-smoke.md)。

~~~bash
(
  set +x
  py=$(mise exec -- uv run --directory app/backend --offline --no-sync python -c 'import sys; print(sys.executable)') || exit 1
  source "$H3_PROVIDER_ENV" 2>/dev/null || exit 1
  export REAL_API_BASE_URL REAL_API_KEY
  PYTHONPATH=app/backend/src exec "$py" app/backend/tests/h3_real_agent.py --real --task "$TASK"
)
~~~

凭据仅在 Host 进程中装配，Git 和沙箱启动前移除环境变量。运行器按行输出样本和汇总。uv 虚拟环境可能通过次版本别名引用解释器，原脚本只挂载解析后的补丁版本目录，pytest 启动曾返回 127。现将实际解释器目录只读映射到链接所用路径，关闭字节码与 pytest 缓存。[本地回归](../../../app/backend/tests/test_h3_real_agent.py) 涵盖原始桩的真实收集和错误判定，离线结果不计入采样。

两个 RunTrace 均为 `unverified`。[S7](s7-changeset.md) 对 Shell 忽略文件归因保留 `ignored_shell_writes`、`complete=false` 和 `change_set_incomplete`，pages 还保留首次 `test_failed`。未验证修复后的 inclusive、多次采样稳定性、完整 §9.2 安全矩阵、真实人工审批、前端呈现和生产开放。未更改 HTTP、事件或生成物契约。
