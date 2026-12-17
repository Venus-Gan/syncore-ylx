# 模块地图索引

本索引登记模块的稳定 ID、代码归属、模块可用性和文档入口。模块 ID 用于文档目录与交叉引用，代码路径调整时保留 ID 并更新路径。项目当前阶段、FUNCTIONAL_HEAD、生产 revision 和验证边界统一见[项目当前状态](../status.md)，本索引不重复维护。

地图只负责导航与现状，不代替目标设计。模块 interface、目录和 spec 闭环统一遵循[模块设计规范](../architecture/module-design.md)，阶段目标见[本地 Harness 正式 spec](../specs/local-harness/README.md)。

## 当前模块

“骨架”仅表示目录已经创建，不表示应用已初始化、功能已实现或服务可运行。

| 模块 ID | 模块 | 代码路径 | 当前状态 | 总览 | 历史 |
| --- | --- | --- | --- | --- | --- |
| `cli` | ylx 项目 CLI | `apps/cli` | 开发中；版本、帮助、环境诊断与测试门禁已实现 | [总览](cli/overview.md) | [历史](../history/cli/README.md) |
| `agent-workbench` | 本地 Agent 工作台 | `app/frontend` + `app/backend` + `app/scripts` | 可用；支持离线所有者备份与隔离只读恢复、按 Attempt 中断与取消、幂等控制回执、持久 Queue 与队首确认、Steer 能力预读及不可用回执、中断后的显式 Resume、主子调用恢复、Shell 和文件写逐项放行与对账、WorkspaceExpert 版本固定与实例覆盖、统一实例准入与活动执行身份、有界 SQLite 写 worker、提交后取消结算与 SSE 等待语义，以及 Linux 受管输出的会话授权读取、脱敏摘录与 patch 摘要。M1 核心与浏览器验收已完成（Windows 2026-12-06，Linux 2026-12-07）；真实外部行为和平台能力见路线图与工作台历史 | [总览](agent-workbench/overview.md) | [历史](../history/agent-workbench/README.md) |
| `web` | 浏览器端 | `app/frontend` | 开发中；React、双主题、SSE 与 A2UI 已实现 | 待创建 | 待创建 |
| `desktop-local` | 桌面本地壳 | `apps/desktop` | 开发中，Linux X11 D0 与 x86_64 便携 staging 分别验收 | [总览](desktop-local/overview.md) | [历史](../history/desktop-local/README.md) |
| `api` | FastAPI 主服务 | `services/api` | 骨架；Python 工程未初始化 | 待创建 | 待创建 |
| `marketplace` | 市场/资产中心 | `services/marketplace` | 骨架；服务未初始化 | 待创建 | 待创建 |
| `worker` | 异步任务与消费者 | `services/worker` | 骨架；Python 工程未初始化 | 待创建 | 待创建 |
| `contracts` | 公共契约 | `packages/contracts` | 开发中；技术 Envelope、Run 中断、取消及条件重试回执、会话控制输入及能力预读与队首确认、显式 Resume、Shell 副作用 HTTP 接口与错误类型、工作台 RunEvent 脱敏摘录及受管输出二进制下载契约已有校验测试 | [总览](contracts/overview.md) | [历史](../history/contracts/README.md) |
| `typescript-shared` | TypeScript 共享包 | `packages/typescript` | 开发中；P0 契约生成链已建立，共享构建配置待配置 | 待创建 | 待创建 |
| `python-shared` | Python 共享包 | `packages/python` | 骨架；公共包未初始化 | 待创建 | 待创建 |
| `infra` | 基础设施 | `infra` | 骨架；运行配置未编写 | 待创建 | 待创建 |

## 领域模块的粒度

`marketplace` 内部的 `experts`、`skills`、`connectors`、`assets` 先作为服务总览中的领域章节维护。某个领域出现独立接口、状态流转、存储归属或发布节奏后，再建立独立模块地图，并在本索引登记。

## 新增模块地图

1. 在 `docs/modules/<module-id>/` 创建 `overview.md`；在 `docs/history/<module-id>/` 创建 `README.md` 和首个 `YYYY-MM.md`。
2. 复制[总览模板](../templates/module-overview.md)和[历史条目模板](../templates/module-history.md)，删除不适用章节时保留“不适用”及原因。
3. 在本索引登记模块 ID、代码路径、模块可用性、总览和历史索引链接；阶段与生产状态只链接 `docs/status.md`。
4. 在模块代码入口添加指向 overview 的链接；跨模块关系同步更新相关模块地图。
5. 模块尚未实现时使用“规划”状态，并明确目标设计与现实能力的差异。
6. 如为兼容旧外链保留 `docs/modules/<module-id>/history.md`，它只能是 3 行指针，不得继续承载历史内容。

## 依赖登记规则

- 只登记直接依赖，区分运行时依赖、构建时依赖和契约依赖。
- 每条依赖注明方向、用途、接口或契约，以及可选/必需属性。
- “依赖哪个模块”与“被哪个模块依赖”在变更时双向核对，但各模块只维护自己的直接关系。
- 删除依赖时保留历史记录，并说明替代路径及兼容影响。
