# H3-S8 生产装配与双根挂载复验

[Issue #15](https://github.com/Venus-Gan/syncore-ylx/issues/15) · [验收标准](../../specs/local-harness/h3-execution-sandbox.md) · [B3 六次独立样本](s8-b3-acceptance.md)

**生产门禁保持有条件开放。** B3 两项任务各 3/3 的分母不变。以下两次生产装配运行单列，第一次在审批处停止，第二次在修复验收脚本后完成真实自修。验证范围为 Linux x86_64、bwrap 0.11.1 的分支代码，未部署。

## 生产路径与证据

[真实 Agent 脚本](../../../app/backend/tests/h3_real_agent.py) 使用临时数据库和真实应用工厂。通过 Settings.toolchain_manifest 传递独立清单，Coordinator.admit_run 调用生产 resolver 和 ToolchainDoctor，写入 Attempt 的 ExecutionSnapshot。执行时由 Store 反序列化并核对 grant 与快照摘要，ExecutionLoop 将授权事实传给 RuntimeRequest.from_run。脚本不再手工创建 Run 或预建 Agent，不改写 allow_shell、request_from_run 或 Agent 工具配置。观测代码记录实际 Provider 工具、失败反馈和 Host 输出摘要，透传原调用。

`security_snapshot.allowed_tools` 表示策略上限。Run 实际使用 `allowed_tools_for_run` 过滤工具。无 grant 时普通文字请求仍可成功，Provider 看不到 shell、bash 或 execute。强行调用未启用的工具得到 `shell_not_allowed`，直接要求 Host 执行得到 `toolchain_unavailable`，没有启动进程或写文件。[无授权及 HTTP 审批回归](../../../app/backend/tests/test_h3_shell_http.py) 同时覆盖真实回环 HTTP、精确摘要、批准、拒绝和重复消费。

沿用真实 deepseek-v4.1-flash-1214、流式 Chat Completions、Octop 和 inclusive 任务。两次使用同一任务消息和工作区提示。原提示仍称 PATH 仅有 Python 和 pytest，少列了清单中的通用命令。运行时保留生产装配的附加提示和工具。每次使用新进程、仓库、Store、Run 和 Attempt。

| 入口版本与证据 | Run 前 8 位 | Provider HTTP 200 | 实际 Shell 退出码 | 结果 |
| --- | --- | ---: | --- | --- |
| [6ba1947 首次运行](s8-production-smoke-paused.json) | 6211e128 | 2 | 0 | 读完文件后等待审批，脚本提前收集，未得到 ChangeSet |
| [ee7d25c 修复后运行](s8-production-smoke.json) | d1b2fbb1 | 7 | 0 → 0 → 1 → 0 → 0 | 拒绝额外写入后继续，Run succeeded，持久事件 run.completed |

第一次的临时库已清理，没有记录待审批工具名。修复后脚本在同一 Run 内通过应用的 ASGI 审批接口按 action_hash 拒绝额外权限，等待恢复任务完成。最多拒绝四次，无法拒绝或超时均停止并计失败。脚本不替用户批准任何请求。该流程也有[本地确定性回归](../../../app/backend/tests/test_h3_real_agent.py)。

第二次的七个请求均提供 shell，无 bash、execute 别名。模型先读取两文件，随后申请 write_file，拒绝返回 HTTP 200。普通 shell 调用 Python 写入初版，独立执行 `pytest -q -p no:cacheprovider test_solution.py`，四项失败。第 5 次 Provider 请求带回同一调用 ID 的断言和失败摘要，随后模型修正实现。同一命令复测四项通过，进入 verified_tests。测试未变，只有 solution.py 被修改。补丁在独立目录应用到初始桩后，文件摘要等于实测终稿。

| 核验项 | 值 |
| --- | --- |
| ee7d25c 脚本 SHA-256 | `5ee271b2740cbd30d0f976205d167018ccbdf7b101ec513c494223771a39a3db` |
| [通用命令示例](s8-tools.example.json) 文件 SHA-256 | `39f8536a717d1a1905804675b94ad1128991a28731f14a145a34bd2d1123e77c` |
| 两个 Run 的冻结工具链摘要，均与各自快照相等 | `d6077d12c6a30a80b968725de802e74ced39bd9f271ae519407ac5b144f64920` |
| ChangeSet | `a8bc9607217341c9805f8a697cdf4315` |
| patch SHA-256 | `7162065c47d6017efabf8a2fef52f1b1fae74c8c58a46acbb649317596f35fc2` |

**证据限制**　RunTrace 保留初测失败，忽略文件写入仍有 ignored_shell_writes、complete=false 和 change_set_incomplete，报告为 unverified。该次复验只证明指定任务的生产准入、自修和补丁链路。

## 双根与回环对照

旧映射把不同系统根平铺在同一目录。提交 `8f02935` 改为在冻结前按完整 Host 根分配只读目录，逐个绑定已校验文件。PATH 按声明顺序仅含授权目录。示例中 /usr/bin 映射到 /opt/h3-bin/usr/bin，真实 /bin 对应 /opt/h3-bin/bin。已有 grant 不改写，摘要仍绑定实际挂载路径。新旧版本的清单摘要不能互换。原有只读系统层保持不变，PATH 过滤不代表阻止所有绝对路径执行。

- [双根真实 jail](../../../app/backend/tests/test_h3_toolchain_bwrap.py) 在本机 /usr/bin 和 /usr/sbin 中分别只投影 Git 和 GNU chroot，仅运行各自的 --version。另建两个同名 bin 目录复验旧平铺清单。两组均校验源文件摘要、冻结序列化往返、实际 PATH、命令位置、只读权限和未授权命令不可见。本机 /bin 是符号链接，未放宽真实路径检查。
- [Linux 回环对照](../../../app/backend/tests/test_h3_execution_bwrap_linux.py) 使用默认名称解析顺序。Host 的 getent hosts localhost 返回回环地址，临时 HTTP 包源正常。jail 中相同解析失败，curl 连接失败且未创建下载文件。全程不依赖保留域名的解析结果，也没有访问公共包源。

## 复现

从仓库根目录执行。使用项目锁定的 Python 3.13、后端虚拟环境和受信任的命令清单。本机为 Python 3.13.18、pytest 9.2.0、GNU coreutils 9.7、Git 2.53.0。换机器先核对示例中各项真实路径和精确版本。真实脚本会加入语言工具并将合成清单写到隔离临时目录。生产部署可用 SYNCORE_TOOLCHAIN_MANIFEST 指定受信任清单的绝对路径。

~~~bash
mise exec -- uv run --directory app/backend --offline --no-sync python -m pytest tests/test_h3_toolchain_bwrap.py tests/test_h3_shell_http.py tests/test_h3_real_agent.py tests/test_h3_execution_bwrap_linux.py
mise exec -- uv run --directory app/backend --offline --no-sync python -m pytest -vv --tb=short --show-capture=no
mise exec -- uv run --directory packages/contracts --offline --frozen --group dev python -m pytest
mise exec -- python scripts/check_docs.py
~~~

仅在需要新真实证据时执行下列命令。H3_PROVIDER_ENV 指向仓库外权限 0600 的配置。脚本仅将凭据用于 Host Provider，启动 Git 和 bwrap 前从环境移除。标准输出为单个样本和汇总两行 JSON，归档时单独添加进程退出码 runner_exit。

~~~bash
(
  set +x
  test "$(stat -c %a "$H3_PROVIDER_ENV")" = 600 || exit 1
  py=$(mise exec -- uv run --directory app/backend --offline --no-sync python -c 'import sys; print(sys.executable)') || exit 1
  source "$H3_PROVIDER_ENV" 2>/dev/null || exit 1
  export REAL_API_BASE_URL REAL_API_KEY
  PYTHONPATH=app/backend/src exec "$py" app/backend/tests/h3_real_agent.py --real --task inclusive
)
~~~

后端全量 930 项通过，其中 H3 共 345 项，25 条警告均来自 Octop 修改 ModelRequest.model 的弃用提示。默认名称解析调整后，Linux bwrap 10 项单独复验通过。公共契约 31 项通过，重新导出的 OpenAPI 与仓库快照逐字节一致。
