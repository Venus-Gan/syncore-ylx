# H3-S8 B3 工具链与自修修复后的独立验收

[Issue #15](https://github.com/Venus-Gan/syncore-ylx/issues/15) · [验收标准 §9.2–9.3](../../specs/local-harness/h3-execution-sandbox.md) · [B1 两次采样](s8-real-agent.md) · [B2 六次采样](s8-b2-acceptance.md)

**门禁通过，分支中的生产工具 `shell` 仅向有有效冻结授权的 Run 开放。** inclusive 和 pages 各 3/3，合计 6/6。每个任务均达到 2/3，总体超过 75%（六次至少五次）。两个任务每次都完成了真实失败反馈、自修、复测与差异记录。B1 的 1/2 和 B2 的 3/6 作为历史结果保留，不计入 B3。没有追加样本、替换失败或部署服务。

## 两个缺陷与修复

1. B2 的 grant 仅提供语言工具。模型在 Shell 中调用 `cat` 时找不到命令，退出 127。[示例清单](s8-tools.example.json) 逐项声明 cat、ls、touch、mkdir、rm、cp、mv 和 git。验收在此基础上加入锁定的 Python 3.13.18 和 pytest 9.2.0。ToolchainDoctor 对 GNU coreutils 的两段版本做整行识别和精确比较，声明 9.9 不接受 9.90、9.9.1 或附加后缀。所有可执行文件仍检查真实路径、授权根和哈希，启动前复验。
2. ExecutionLoop 曾把任何中间失败保留到终态。现在按持久序号读取当前 Attempt 的工具事件，包含审批恢复前的事件。普通工具以最后一个可归因的结果结算。最后失败、无调用 ID 的失败、未知副作用、存储或输出落盘失败均不能被后续成功覆盖。Host 执行与 Agent 投影分别核对，未结算调用阻止成功。审批恢复的 `index:0` 占位成功不能证明自修。保留 ask_expert 和取消的独立处理。

[真实自修回归](../../../app/backend/tests/test_h3_real_agent.py) 使用本地确定性 Provider、真实 Coordinator、bwrap 和 pytest，核对退出码序列 0、1、0、0 及模型收到的失败内容。[终态回归](../../../app/backend/tests/test_h3_tool_outcomes.py) 在真实 Loop 和事务 Store 上注入事件，覆盖最后失败、无法归因、未知副作用与未结算等分支。RunTrace 的命令列表排除没有执行信息的纯状态投影，步骤仍保留。

## 固定采样条件

下面的脚本、清单摘要和挂载结构对应采样提交 `966fb57`。当前代码按 Host 完整根分开挂载，复现入口及新摘要见[生产装配复验](s8-production-smoke.md)。

先提交修复 `966fb57`，再用该版本的[采样脚本](https://github.com/Venus-Gan/syncore-ylx/blob/966fb57d6b7d5e1d250bd14b604721cdaba3876a/app/backend/tests/h3_real_agent.py) 和 [B1 的启动方式](s8-real-agent.md) 交替运行两项任务，每进程一个样本，每次新建 Git 仓库、Store、Agent、Run 和 Attempt。每份 JSON 的 `sample` 均为 1，`batch_index` 表示任务内序号，`runner_exit` 为进程退出码。三批共 14 个 Run ID 与 14 个 Attempt ID 分别互不重复。

沿用仓库外权限 0600 的 Provider 配置、deepseek-v4.1-flash-1214、流式 Chat Completions、Octop、Linux x86_64 和 bwrap 0.11.1。B2 的任务桩、测试、消息和闭环断言保持不变。原提示仍说 PATH 只含 Python 和 pytest，且 ls、cat 不可用。这与新增授权不符，为保持可比性保留了原文。门禁前仅在验收环境启用 shell。脚本改用 Coordinator.start_run 等待真实终态，额外要求 Run 成功。

| 冻结对象 | SHA-256 |
| --- | --- |
| 采样时的 h3_real_agent.py | `6040643eee498b589b7dbaa53b91f85bf66897c3592bc00a9b390ae486bfd6b1` |
| s8-tools.example.json 文件 | `2df342cf6e8c96bb57dc831f89c022b060c9b770fcb9d31befdd1192d52c7042` |
| 六次实际工具链 manifest | `4e807534b8a5584a8daea9975502255bd684d760e4a6f075ac1a86ff061518af` |

## 六次独立结果

| 脱敏证据 | Run 前 8 位 | HTTP 次数 | Shell 退出码 | 初测失败数 | 复测通过数 | patch 摘要前 12 位 |
| --- | --- | ---: | --- | ---: | ---: | --- |
| [inclusive 1](s8-b3-inclusive-1.json) | 8a98a939 | 6 | 0 → 0 → 1 → 0 → 0 | 4 | 4 | 96da8f048340 |
| [pages 1](s8-b3-pages-1.json) | 12a235e6 | 7 | 0 → 1 → 0 → 0 | 3 | 5 | a6f834322c6c |
| [inclusive 2](s8-b3-inclusive-2.json) | 09488740 | 6 | 0 → 0 → 1 → 0 → 0 | 4 | 4 | 96da8f048340 |
| [pages 2](s8-b3-pages-2.json) | 6e9ba6d7 | 7 | 0 → 1 → 0 → 0 | 3 | 5 | 4cdc1c342a7e |
| [inclusive 3](s8-b3-inclusive-3.json) | 94eaf397 | 7 | 0 → 1 → 0 → 0 | 4 | 4 | ce97e186d9b1 |
| [pages 3](s8-b3-pages-3.json) | d81e9b98 | 7 | 0 → 0 → 1 → 0 → 0 | 3 | 5 | a145ff882b1a |

40 次 Provider HTTP 请求均返回 200。37 次工具调用中有 27 次 Shell，五个样本使用 cat，三个还使用 ls，没有退出 127。每次初写后执行 `pytest -q -p no:cacheprovider test_solution.py`，退出 1。后续请求的工具消息带回有界失败输出，模型再次修改后同一命令退出 0，进入 verified_tests。六次均为 succeeded 和 run.completed。逐份复核 patch 的 SHA-256，在临时目录对原桩应用差异后，内容摘要均与终稿一致。只有 solution.py 变化，测试保持原样。

**证据边界**　六份 RunTrace 都保留首轮 test_failed。S7 对 ignored_shell_writes 仍标记 complete=false、change_set_incomplete，报告状态均为 unverified。门禁验证了指定测试和可复核的补丁，无法证明忽略文件的全部写入。六次结果只反映本批样本。

## 安全矩阵与生产路径

开放前 H3 全套 338 项通过，含真实 HTTP 审批。门禁通过后在 `f864537` 开放生产路径，移除验收脚本与 HTTP 测试的强制启用。仅新增 `shell`，未添加 bash 或 execute。生产配置通过 SYNCORE_TOOLCHAIN_MANIFEST 指向受信任的绝对清单路径。示例仅含通用命令，使用本机 GNU coreutils 9.7 和 Git 2.53.0，换机器需核实真实路径与版本，语言工具仍需单独声明。

执行时要求 Store 中冻结的 ToolchainGrant 与快照摘要一致，拒绝把系统命令目录直接作为 PATH 的旧授权。PATH 只从 grant 生成。通用命令逐个只读绑定到 /opt/h3-bin，再将目录挂为只读。没有挂载整个 HOME，也没有加入系统 PATH。该检查约束命令搜索路径，原有只读系统层仍存在，未对所有绝对路径建立可执行文件白名单。

[HTTP 审批测试](../../../app/backend/tests/test_h3_shell_http.py) 在本机 TCP 上运行 Uvicorn 和 HTTP 客户端，使用确定性 Provider 驱动真实 Coordinator、Octop 和 bwrap。授权客户端模拟审批人，未手工操作浏览器。

- 缺少 expected_action_hash 返回 422，错误摘要返回 409，审批仍待处理。批准后 pending → claimed → consumed，仅启动一次，标记只写一次，Run 成功。重复消费被拒，两种重复 HTTP 决定均为 409。仅授权 Git 时 git 可用，cat 和 ls 均不能按名称解析。
- 拒绝后审批 cancelled，无消费、启动或写入，Run 失败。未配置 grant 时 Provider 不收到 shell、bash 或 execute，普通文本 Run 正常。
- Linux 矩阵覆盖 bwrap 工作目录越界、合成敏感变量、网络隔离与本地包源、子进程超时和取消清理、pidfd 与 PID 身份故障注入、8/16 MiB 大输出及 spool、审批和 ChangeSet 生命周期。

开放后后端全量 **926 项通过**，其中 H3 共 **341 项**。19 条警告均为 Octop 直接赋值 ModelRequest.model 的弃用提示。原策略快照测试先断言新增项仅为 shell，再用历史摘要校验其余内容。随后在 `6ef4bdd` 将测试的主机路径探测改为读取示例清单，四项本地夹具回归及跨平台路径检查通过。

~~~sh
mise exec -- uv run --directory app/backend --offline --no-sync bash -c 'python -m pytest tests/test_h3_*.py -vv --tb=short --show-capture=no'
mise exec -- uv run --directory app/backend --offline --no-sync python -m pytest -vv --tb=short --show-capture=no
~~~
