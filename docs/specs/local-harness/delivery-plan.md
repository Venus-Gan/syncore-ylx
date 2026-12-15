# 本地 Harness 交付计划与验收矩阵

> 状态：accepted；按实际工作包维护
> 共同规范：[模块设计](../../architecture/module-design.md)、[执行模型](execution-model.md)、[需求追踪](traceability.md)
> 原则：每个工作包独立形成完整逻辑单元，不大爆炸重写，不跨阶段夹带功能

## 0. 阶段门禁

- H1 开工前必须完成跨阶段执行模型、H1 spec、目录/interface 规则与追踪入口。
- H2–H8 在对应阶段开工前，按[模块设计规范](../../architecture/module-design.md)逐项复核对象、interface、状态、失败、迁移、日志和测试；未闭环项不得用实现补空白。
- 阶段内部细节可以随工作包细化，但跨阶段语义变化必须同步全部消费者与追踪表。
- accepted spec 不代表实现或测试完成；每批仍按真实行为验收。

## 1. 工作包顺序

| 顺序 | 工作包 | 主要修改面 | 退出证据 |
| --- | --- | --- | --- |
| 1 | H1-G1 composition root | main、runtime 构造、coordinator import | 现有后端与真实 mock Runtime，构造不再自举 DB |
| 2 | H1-G2 domain/policy | Run 状态、安全策略、approval 映射 | HITL/路径/action_hash 回归，policy 单元测试 |
| 3 | H1-G3 Store facade | persistence、Workspace/Conversation/Run repositories | 迁移、并发、事件、删除与快照回归 |
| 4 | H1-G4 Runtime facade | OctopRuntime 内部装配、stream、checkpoint | 三协议、隔离、HITL、checkpoint 测试 |
| 5 | H1-G5 Coordinator/EventJournal | 准入、执行循环、SSE 分离 | 100k delta、reset、取消、慢订阅者 |
| 6 | H1-G6 API 与内部 AST | routes、application DTO、架构策略与 CI | OpenAPI/TS 无差异，新增违规为 0 |
| 7 | H2-E0/E1/E2 Expand | DB 结构、回填、旧 runtime 映射、备份 | 旧库升级、双读一致、恢复演练 |
| 8 | H2-E-A 专家直属 | Expert CRUD、直属 Conversation、Agent Home | 同专家多会话与专家隔离 |
| 9 | H2-E-B WorkspaceExpert | 实例生命周期、revision、目录与 namespace | 多 Workspace 隔离、显式同步与删除 |
| 10 | H2-E-C 单专家参与与切换 | RunComposition/RunAttempt、ask_expert、AgentInvocation、Run 事件 | 直接切换与子调用分离，独立 runtime，历史 Attempt 不变 |
| 11 | H2-E4 Contract | 消费者切换、旧字段与目录收缩评审 | 无 legacy 所有权读取，完整迁移回归 |
| 12 | H3-S1 Fake Execution/Output | OutputPolicy、preview、spool 元数据、Fake/真实同契约 | 有界输出、分流、一次性结算与 close |
| 13 | H3-S2 Linux bwrap 最小执行 | 宿主路径镜像、mount/env/network、fail closed | Linux 安全矩阵，无 Host fallback |
| 14 | H3-S3 ToolchainGrant | 显式清单、doctor、只读工具链与 manifest hash | 锁定工具可用，不可替换/版本不符拒绝 |
| 15 | H3-S4 进程身份与生命周期 | ProcessIdentity、超时、取消、后代、PID 身份、close、unknown | 进程树、Host 关闭与故障注入 |
| 16 | H3-S5 Spool Artifact 与事件 | 8/16 MiB、truncate/terminate、Artifact、三层事件 | 大输出有界、授权读取与关联 ID |
| 17 | H3-S6 Shell 与精确审批 | 最小工具参数、standing policy、action_hash/TTL | 自主执行、篡改/过期/二次领取拒绝 |
| 18 | H3-S7 ChangeSet 与报告 | Git tree、dirty/multi-Attempt、非 Git 限制、patch、RunTrace | 只归因本次变化，报告证据完整 |
| 19 | H3-S8 真实编码闭环 | 真实模型、多任务采样、生产白名单门禁 | 修改→失败→自修→通过→Diff，未通过不开放 |
| 20 | H4-R1 恢复与副作用 | SideEffectRecord、门禁式显式 Resume、Retry/Replay 边界、逐项对账 | 崩溃与未知副作用安全恢复，可信断点才可续图 |
| 21 | H4-R2 Steering/预算 | 持久 Queue、能力门控 Steer、Interrupt、RunBudget | 状态机、超限、计量覆盖与迟到事件回归 |
| 22 | H4-R3 Trace/备份/Eval | 权威事实投影、离线完整所有者备份、真实数据集 | 隔离恢复演练与真实成功率基线 |
| 23 | H5a Web Search/Fetch | 搜索 Provider、SSRF、流式 Fetch、来源与 Artifact | 公开搜索/重定向/私网/限流/超限矩阵 |
| 24 | H5b Browser 与内容 | CDP Profile、动作、附件、Office、知识 | 真实页面、模态投影、文档与所有权隔离 |
| 25 | H6 Skills/MCP | 不可变 SkillVersion、统一依赖/readiness、stdio/HTTP MCP、可信扩展 | 真实工具/资源/密钥/设置/离线/重连/取消/删除矩阵 |
| 26 | H7 自动化 | BackgroundJob、PTY、ScheduledTask、Goal、LSP | 无人审批、重启与资源清理 |
| 27 | H7 Headless/专家团 | CLI、NDJSON、SDK、TeamDefinition/WorkspaceTeam、AgentInvocation 树 | 同一业务事实、退出码、成员同步/递归/取消与共享记忆隔离 |
| 28 | H8 本地交付 | 桌面/sidecar、安装、升级回滚、离线恢复与平台支持矩阵 | 各目标安装包、崩溃/迁移/恢复与完整能力回归 |

H4-R1b 是条件工作包，不是当前必做票：只有 R1 的 recovery Eval 或真实使用证明默认 `exit` 经常没有可用断点时，才专项评审逐步 checkpoint 持久化。它必须同时给出恢复收益、写入代价和崩溃矩阵，并新增 ADR；不能只改 durability 参数就宣称恢复能力升级。

H2-E4 可与后续不冲突工作并行准备，但旧字段未收缩前必须持续验证兼容。H3 未通过 S2/S4 前不得为了后续演示绕过安全门禁，未通过 S8 真实编码验收前不得开放生产 Shell 白名单。

## 2. 推荐首批实际开发切片

### 第一批：H1-G1

只做：

- coordinator 直接依赖 runtime_port；
- OctopRuntime 依赖全部由 main 注入；
- 删除构造时运行迁移、创建 Store/SecretStore 的隐式路径；
- 更新构造测试与模块依赖说明。

不做：

- 新建所有目标目录；
- 改 API、DB、工具白名单或专家模型；
- 同步进行大规模格式化。

验收：后端全量、真实 mock Octop、Runtime 隔离、Ruff、内部/交付根边界与生成一致性。

### 第二批：H1-G2

只抽 Run 状态和策略解析，保持 security_snapshot、action_hash 和审批行为等价。H1 的 ExecutionRequest/Fake 可以在这一批或独立小批加入，但不能加入 Host 实现。

### 第三批：H1-G3/G4

Store 与 Runtime facade 可以分别提交，不能打包成一个“后端重构”大提交。每批只选择后续最需要的内部实现抽离，未触碰部分留给后续。

## 3. 修改面控制

| 类型 | 必须同步 | 不应混入 |
| --- | --- | --- |
| 行为等价重构 | 直接调用方、现有回归、模块 overview、边界检查 | 新 DTO、新工具、新数据库字段 |
| 领域/存储变化 | ADR、迁移、生产者/消费者、OpenAPI/TS、备份、history | 无关 UI 优化或沙箱功能 |
| 执行安全变化 | policy、事件、日志、故障注入、真实安全矩阵 | 专家团、市场或平台依赖 |
| 契约变化 | 事实源、生成物、兼容说明、消费者测试 | 手工第二份 Schema |
| 文档/路线 | docs/README、相关 overview/history/changelog | 把目标写成已实现 |

## 4. 全局验收矩阵

| 维度 | H1 | H2 | H3 | H4 |
| --- | --- | --- | --- | --- |
| 行为等价 | 必需 | 普通对话必需 | 文件/HITL 必需 | 现有 Run 恢复必需 |
| 数据迁移 | 无变化 | Expand/Contract 与恢复 | scope/policy 快照兼容 | SideEffect/预算迁移 |
| 依赖边界 | 内部 AST 建立 | 不新增违规 | execution 不反查领域 | application 不被 adapter 反向依赖 |
| 安全 | 当前矩阵通过 | 三类所有权隔离 | 沙箱/网络/secret/进程矩阵 | 未知副作用与恢复隔离 |
| 真实执行 | 不做 | 直属/单专家调用 | 真实编码迭代 | 长任务与 Steering |
| 真实 Eval | 不做能力承诺 | scope 用例 | coding-basic/iterative | 完整矩阵与阈值 |
| 文档/生成物 | 无差异或明确说明 | 全部同步 | 全部同步 | 全部同步 |

## 5. H5–H8 能力验收矩阵

| 能力 | 必须真实验证 | 不得作为完成证据 |
| --- | --- | --- |
| Web Search/Fetch | 搜索来源、重定向、私网拒绝、流式超限、错误 key 与取消 | 修改 web_search_tools 或 web_fetch 开关 |
| Browser | DOM/点击/输入/截图、Profile 隔离、Chrome 崩溃与登录态清理 | 共享 default Profile、截图返回成功或 eval_js 未授权执行 |
| 附件/Office/知识 | 后续轮次恢复、模型 gate、文档引用、删除派生数据 | base64 入库、无引用回答、memory 代替知识库 |
| Skills | 不可变版本、digest 授权、按需加载、依赖 readiness、压缩恢复、脚本沙箱 | 扫描目录、自动 pip install、每专家复制目录或文档存在 |
| MCP | stdio/HTTP tools/resources、代次、缺失设置、重连、关闭、OAuth、写不重放 | 配置字段、工具列表或一次成功调用 |
| Background/PTY/Schedule/Goal | owner、取消后代、重启、重复投递、无人审批与资源清理 | asyncio.Task 仍存在或 cron 配置已保存 |
| LSP | 真实语言服务器的只读导航与错误 | grep 结果冒充 LSP |
| Headless/SDK | 文本/NDJSON、退出码、resume 校验、审批拒绝、资源回收 | 进程打印正文或 HTTP 200 |
| 本地专家团 | TeamDefinition/WorkspaceTeam、多专家调用树、递归限制、父子取消、部分失败与 Workspace 共享记忆 | 复制 Conversation、团队私有长期记忆或打开 team_enabled |
| 本地交付 | 平台支持矩阵、升级、备份与全量恢复 | 目录、按钮、配置或上游 README |

## 6. 主要风险与控制

| 风险 | 控制 |
| --- | --- |
| 治理演变为长期重写 | 每批保留 facade、限定修改面、行为等价后立即验收 |
| 专家与 runtime 双事实源 | Host DB 唯一读模型，目录只存 runtime，显式映射和迁移校验 |
| Octop subagent 破坏实例隔离 | H2 使用 Host ask_expert，内核自动 subagent 未验证前禁用 |
| bwrap 看似可用实际回退 | 明确 fail-closed 测试，移除/破坏 bwrap 后断言 Host 无执行 |
| 工具链在 jail 中不可用 | ToolchainGrant、doctor 探测、锁定版本与只读挂载 |
| 安全范围过大无法交付 | Linux 首发，Windows 不开放，Docker/网络后置，不降低底线 |
| Fake 结果虚高 | 真实模型、多任务、多次采样与最终文件/命令断言单独统计 |
| spec 与代码漂移 | 每批更新共享 overview/history；新取舍先 ADR，.local 只留执行材料 |

## 7. 每批完成定义

1. 修改范围与 spec 一致，没有任务外文件。
2. 生产者、消费者、契约、迁移和生成物逐项核对。
3. 相关测试和真实验收完成，排除项写明理由。
4. 日志、错误、敏感值与 operation/request/trace/run ID 同步设计。
5. 模块 overview、直接依赖、history、必要的 ADR/changelog 已更新。
6. 完整 diff 已复核，没有通过删测试、快照覆盖或重复重跑制造通过。
7. 新团队共识已回流共享文档，.local 不是唯一事实源。
8. 跨模块或高风险需求已更新[需求追踪表](traceability.md)，目录与依赖门禁没有新增违规。
