# 本地 Harness 实施 Spec 索引

> 文档性质：H1–H8 的共享目标 spec  
> 状态：跨阶段骨架已接受；实现状态以[模块索引](../../modules/README.md)为准  
> 设计规范：[模块设计、目录与 spec 闭环规范](../../architecture/module-design.md)  
> 非目标：平台市场、云同步、多用户、Kafka/Worker 与远程控制面

## 1. 阅读顺序

1. 先读[模块设计规范](../../architecture/module-design.md)和[执行模型](execution-model.md)，理解跨阶段不变量。
2. 再读对应阶段 spec、相关 ADR 和[需求追踪表](traceability.md)。
3. 修改公共字段或事件时进入 packages/contracts 的事实源与生成物，不在 spec 复制 Schema。
4. 实施前按[交付计划](delivery-plan.md)核对工作包、直接调用方和阶段门禁。

## 2. 阶段文档

| 阶段 | 文档 | 目标内容 | 当前实现 |
| --- | --- | --- | --- |
| 跨阶段 | [执行模型](execution-model.md) | Composition、Run、Attempt、Snapshot、状态与关联 ID | RunAttempt/Snapshot/Invocation 基础已由 0021、next_composition 已由 0022、WorkspaceExpert 下一 Attempt 主执行者切换已由 F06/0026、请求级 RunComposition 与 Snapshot 参与者投影已由 F09/0027 实现；SetupRequest 未实现 |
| H1 | [模块治理](h1-module-governance.md) | 分层、调用方 ports、facade 迁移、目录与 AST | 已实现（PR #4） |
| H2 | [专家作用域](h2-expert-scopes.md) | Expert/Workspace、切换、MemoryCommit、迁移与删除 | 进行中；Expert CRUD、直属多 Conversation、WorkspaceExpert 生命周期、0019/0020 功能迁移、0021 RunAttempt/Snapshot/Invocation、F03 参与者、F05 ask_expert、0024 MemoryCommit、0025 双父 merge、F06 WorkspaceExpert 主执行者切换（0026）、F09 请求级 RunComposition（0027）、F10 Snapshot prompt 冻结与 Expert 生命周期加固（0028）与 F08 前端/最终验收已实现；F08 的 11 条 H2 Playwright 用例使用 auto fixture 统一断言无 `/profiles`/console error，并覆盖组合冻结、活动 Run 409、config sync、多 Workspace checkpoint、删除清理与 390px；0018 空库/真实副本升级 0028 已通过；团队编排未完成 |
| H3 | [执行沙箱](h3-execution-sandbox.md) | Execution、Output、bubblewrap、进程与编码验证 | 未开始 |
| H4 | [运行可靠性](h4-run-reliability.md) | Attempt 恢复、副作用、Steering、预算与真实 Eval | 未开始 |
| H5 | [Web/Browser/内容](h5-web-browser-knowledge.md) | Search/Fetch、Browser、附件、Office 与知识 | 未开始 |
| H6 | [Skills/MCP/依赖](h6-skills-mcp.md) | 不可变包、依赖解析、SetupRequest、Skills 与 MCP | 未开始 |
| H7 | [自动化/Headless](h7-automation-headless.md) | Job、PTY、ScheduledTask、Goal、LSP、CLI/SDK | 未开始 |
| H7 | [本地专家团](h7-expert-teams.md) | TeamDefinition、WorkspaceTeam、成员同步与调用树 | 未开始 |
| H8 | [本地交付](h8-local-delivery.md) | 桌面/sidecar、安装、升级、恢复与支持矩阵 | 未开始 |
| 全部 | [交付计划](delivery-plan.md) | 工作包顺序、依赖、迁移与验收矩阵 | 持续维护 |
| 全部 | [需求追踪](traceability.md) | 需求到模块、契约、迁移和测试的链接 | 目标追踪 |

## 3. 阶段门禁

采用“跨阶段骨架优先、阶段 spec 在实施前闭环”的方式，不要求一次性冻结所有未来字段。

- 跨阶段对象、状态、ID、目录或依赖规则变化时，必须同时审查所有阶段消费者。
- 阶段内部新增细节不得违反执行模型与模块设计规范。
- spec 的 accepted 不代表实现或验证完成；实现状态只在根 README 与模块索引登记。
- 任何阶段若出现未定义的所有权、状态、失败或迁移分支，先补 spec 再实施，不用代码反推并掩盖缺口。