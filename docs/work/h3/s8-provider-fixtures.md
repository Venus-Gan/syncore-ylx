# H3-S8 阶段 A 真实 Provider 预检与隔离编码夹具

[Issue #15](https://github.com/Venus-Gan/syncore-ylx/issues/15) 的最终门禁见 [H3 Spec §9](../../specs/local-harness/h3-execution-sandbox.md) 和 [ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)。本阶段只验证 Provider 工具协议和测试夹具。阶段 A 完成时生产 `shell` 尚未开放。当前复现入口见[生产装配复验](s8-production-smoke.md)。

## 预检记录

候选来自真实模型列表。固定选择带版本的 `deepseek-v4.1-flash-1214`，协议为 OpenAI Chat Completions `tools`，非流式。探针只校验一次 `edit_and_test` 调用的 ID、函数名和指定的结构化参数，不执行工具。

| 请求 | HTTP | 脱敏结果 |
| --- | --- | --- |
| GET `/models` | 200 | 返回 5 个候选，包含所选模型 |
| POST `/chat/completions` | 200 | `invalid_response`，HTML 无法解析为 JSON，判失败 |
| GET `/v1/models` | 200 | 确认所选 ID |
| POST `/v1/chat/completions` | 200 | 返回单个合法工具调用，`operator=add`、`offset=2`，`error=null` |

[探针](../../../app/backend/tests/h3_provider.py) 对没有路径的 HTTPS 配置补 `/v1`，保留显式前缀。无重定向、无重试，最多读取 1 MiB 加一个判超限字节。HTTP 失败只记录状态与错误类别。成功不代表真实 Agent 已能编码。

## 复现

当前脚本先复核持久化 ToolchainGrant 和快照摘要，并确认 `allowed_tools_for_run(allow_shell=False)` 不含 `shell`。`security_snapshot.allowed_tools` 记录策略上限，`bash`、`execute` 继续禁用。本页命令仅测试受限夹具。

从仓库根目录执行。需要 Linux、可用的 bwrap、Git、mise 锁定的 Python 3.13 和按后端锁文件准备好的开发环境。以下命令不安装依赖。`H3_PROVIDER_ENV` 由调用者指向仓库外的私有配置文件。只有真实请求才在子 Shell 中加载，关闭命令跟踪。请勿把配置文件、凭据、原始响应或环境转储写入报告。

~~~bash
# 真实预检
(
  set +x
  py=$(mise which python) || exit 1
  source "$H3_PROVIDER_ENV" 2>/dev/null || exit 1
  export REAL_API_BASE_URL REAL_API_KEY
  exec "$py" -I app/backend/tests/h3_provider.py
)

# 夹具自测及离线重复采样
mise exec -- uv run --directory app/backend --offline --no-sync python -m pytest tests/test_h3_acceptance.py
PYTHONPATH=src mise exec -- uv run --directory app/backend --offline --no-sync python tests/h3_acceptance.py --samples 2

# 后续阶段可选，仅采一个任务的一个受限真实样本。阶段 A 未执行此命令。
(
  set +x
  py=$(mise exec -- uv run --directory app/backend --offline --no-sync python -c 'import sys; print(sys.executable)') || exit 1
  source "$H3_PROVIDER_ENV" 2>/dev/null || exit 1
  export REAL_API_BASE_URL REAL_API_KEY
  PYTHONPATH=app/backend/src exec "$py" app/backend/tests/h3_acceptance.py --real --task inclusive --samples 1
)
~~~

[Runner](../../../app/backend/tests/h3_acceptance.py) 默认离线，每任务一次。省略 `--task` 运行两个任务，`--samples N` 为每任务次数。每次重新建立临时 Git 初始提交、SQLite、工作根、Run 和 Attempt，退出清理。只在临时仓库初始化期间调用固定 Git argv。执行器从后端 Python 实际路径和项目 minor 约束生成显式 ToolchainGrant，doctor 校验版本并冻结摘要，HostShellExecutor 只允许带 grant 的 bwrap。所有编辑和测试都在 jail 内执行。

离线模式使用固定的两轮参数。`--real` 每次最多两次独立模型请求。首轮要求先复现零偏移的常见错误，第二轮提供上轮表达式和实际失败预览。外部响应只允许一个运算符枚举和 -10 至 10 的整数，命令、源码模板与测试全部由本地夹具控制。第二轮只接收匹配固定格式的至多 120 字符预览。首次直接通过、未读到预期失败、工具参数越界、HTTP 错误、第二次失败或证据不匹配均计失败。此模式衡量受限参数修复能力，未覆盖 Octop Agent 自主选工具、自由编辑、审批或最终回答。

## 证据与实测

标准输出为 JSONL，每个样本一行，末行按任务给出成功数、失败数与成功率。任一样本失败时进程返回 1。按 `mode` 分开统计，不能把 `fixture` 计入 `provider` 成功率。

- `task/sample/run_id/attempt_id` 标识独立样本。`model/protocol/http` 记录请求事实，`toolchain` 记录 Python 版本和 manifest hash。
- `commands` 按顺序记录实际命令、退出码、tool_call_id、execution_id 和允许公开的测试预览，与持久化 RunTrace 逐项核对。`modified_files`、`change_set`、`patch` 来自 S7 的 Git 基线和授权 Artifact 回读，复核 SHA-256 后内嵌统一差异。临时库销毁后可用 JSONL 复查，Artifact ID 只用于关联。
- `success/error` 表示夹具判定，`verified/unverified` 列出已完成和仍缺少的证据。部分失败保留已发生的命令与可取得的补丁，尚未产生的字段可缺省。仅真实 Provider 请求使用外部配置，启动 Git 和 jail 前从环境移除两个变量。无新增生产日志、事件、HTTP 契约或生成物。

本次离线验证使用 Python 3.13.18、真实 Git 和 bwrap。各两次共四个独立 Run，均只改 `solution.py`。实际顺序为 `printf` 写实现、`python -B check.py`、`printf` 修正、`python -B check.py`，退出码依次为 0、1、0、0。第二次测试均输出 `PASS`。

| 任务 | 首次失败预览 | 离线成功数 | 最终 patch SHA-256 |
| --- | --- | --- | --- |
| inclusive 闭区间计数 | `FAIL x=3 y=3 expected=1 actual=0` | 2/2 | `f48aa6c15b0cb761c3dee522aea8693d0a672145d7466abced9139ce9f4197aa` |
| pages 整页与不足一页 | `FAIL x=11 y=10 expected=2 actual=1` | 2/2 | `e91d05351aa94f744f9684793b209e6516c6698fd252c99425c3e1605e22d366` |

[回归用例](../../../app/backend/tests/test_h3_acceptance.py) 另以模拟响应覆盖缺失工具调用、额外命令字段拒绝、失败预览反馈和修复请求 HTTP 429 后保留部分证据。

## 未过门禁

[S7](s7-changeset.md) 对 Git Shell 写入保留 `ignored_shell_writes`、`complete=false`。RunTrace 不把自定义 `python -B check.py` 识别为标准测试命令，本次 `trace_status=unverified`，含 `change_set_incomplete` 和 `no_test_evidence`。夹具独立核对退出码与预览，不能提升生产报告状态。

建议下一阶段先各跑一次受限真实样本检查反馈链，再接真实 Agent、锁定且可被 RunTrace 识别的测试命令，预先约定通过标准，每任务至少三次独立采样，保留每个失败。尚未验证真实 Agent 成功率、完整安全矩阵、生产审批和前端展示。只有 §9 全部安全与编码门禁通过后才能另行开放生产白名单。
