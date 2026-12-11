# 项目当前状态

> 更新日期：2026-12-11
> 当前阶段：Desktop D0 Linux PoC 已验证，Windows 待推进
> FUNCTIONAL_HEAD：`0028_h2_snapshot_prompt`
> 生产数据根 revision：`0028_h2_snapshot_prompt`
> 活动业务工作：Desktop D0 Windows 准备；文档只清理过度冗长、重复和过时内容

本文件是项目当前阶段、功能迁移 head、生产 revision、已验证/未验证边界和活动工作的唯一事实源。其他文档只链接本文件，不重复维护这些值；按时间记录的历史见[项目变更记录](changelog.md)与[模块历史](history/README.md)，H2 的执行材料见[H2 工作区](work/h2/index.md)。

## 1. 当前阶段

| 阶段 | 状态 | 说明 |
| --- | --- | --- |
| H1 存量治理与公共内核 | 已完成 | 代码边界、执行值对象与回归基线已建立，见[路线](roadmap.md) |
| H2 专家双作用域 | 已完成 | F01–F10 全部落地，交付结论见[H2 收尾](work/h2/closeout.md) |
| 云灵汐 UI/UX redesign | 已完成 | 专业科技桌面壳层落地并全量验证（`68c014d`）；Desktop D0 为下一阶段 |
| H3 安全 Shell 与编码验证闭环 | 未开始 | 目标见[路线](roadmap.md)，未进入当前实现或验收 |
| H4–H8 与平台阶段 | 未开始 | 只保留未来方向，不构成本阶段完成声明 |

云灵汐整体 UI/UX redesign 已完成并验证；Desktop D0 只有 Linux X11 开发态 PoC 通过，Windows/macOS 与生产打包仍未验证。

## 2. 版本与生产事实

| 项 | 值 | 说明 |
| --- | --- | --- |
| 功能迁移 head | `0028_h2_snapshot_prompt` | 与 `app/backend/src/migration_revisions.py` 的 `FUNCTIONAL_HEAD` 一致，由文档检查校验 |
| 生产数据根 revision | `0028_h2_snapshot_prompt` | 2026-12-10 完成受控升级 |
| 0018 contract 闸门 | 保留 | 0017 及更早的普通启动停在闸门；0018 必须由显式受控命令校验证据后应用 |
| 生产数据快照 | 3 Workspace / 4 Conversation / 1 Run / 1 Message；0 用户 Expert / 0 Artifact | 升级后正常 Host/API 冒烟；3 个 WorkspaceRuntimeConfig |

生产升级先对数据根整根备份，再执行 `0018→0028` 冷迁移；升级后创建整根备份和带 checkpoint 的数据库基线。生产数据库 integrity 检查通过、外键违规为 0，历史 ExecutionSnapshot 的 `system_prompt` 已回填（35405 字符，hash 64）。迁移细节和恢复入口以[H2 迁移手册](runbooks/h2-expert-migration.md)为准。

## 3. 已验证

| 范围 | 结果 |
| --- | --- |
| H2 功能 | F01–F10 完成；Expert CRUD、直属多 Conversation、WorkspaceExpert、RunAttempt/Snapshot/Invocation、参与者与请求级 RunComposition、主执行者切换、MemoryCommit 与 `ask_expert` 已接通 |
| 后端与前端 | 后端 499 项、前端 145 项、公共契约 28 项、CLI 99 项通过 |
| 浏览器 | Playwright 42 passed / 1 skipped（视觉快照按设计跳过）；其中 H2 验收 11 条，auto fixture 断言无 `/profiles` 请求和 console/page error |
| 迁移与恢复 | 0018 空库与真实生产只读副本升级到 0028；旧 0022/0024 补表、单 head、迁移前后备份与恢复演练通过 |
| 生产冒烟 | 正常 Host/API 冒烟通过；生产数据库 integrity 通过、外键违规 0 |
| 真实外部 Provider | 2026-12-10 在 0028 隔离数据根补跑通过：Workspace/Expert 真实 Run、HITL、Artifact、checkpoint 与 Snapshot prompt/hash |
| CI 独立复核 | PR #6 运行 48707127593 全绿；Windows 删除失败经 Handle 证据确认为 Vite watcher 目录句柄，修复后全量通过 |
| 删除生命周期复核 | 关闭顺序、关闭失败保留、两类 quarantine 启动重试、SQLite 门禁反例与历史 fake 泄漏均通过；本地后端 499、CLI 99、契约 28、前端 145、Playwright 42 passed / 1 skipped；PR #6 运行 48712743491 全绿，Windows 后端 487 passed / 12 skipped、E2E 42 passed |
| Desktop D0 Linux PoC | Rust 5 项、fmt/Clippy/build 通过；真实 X11 窗口、token/bootstrap、fake Run/SSE、窗口关闭和 SIGTERM 回收通过；不含生产打包或真实 Provider |

证据摘要、可复现命令和边界见[H2 证据索引](work/h2/evidence/README.md)，完整过程记录见[工作台历史](history/agent-workbench/2026-12.md)。

## 4. 未验证与已知风险

- macOS 未验证；Linux 与 Windows CI 已在 PR #6 运行 48707127593 通过，生产验证仍在 Linux。
- Desktop Shell 仅 Linux X11 开发态通过；Wayland、Windows/macOS、生产 Python sidecar、强杀/崩溃回收、原生权限、安装包和签名未验证。
- 删除前关闭顺序已通过 HTTP 与 fake runtime port 及 Windows CI 验证，但真实 Octop `aremove_agent` 的内部资源释放仍未单独做 Windows 真实 Octop 验收。
- 团队编排不属于 H2，未实现也未验收。
- 后端全量与 Playwright 串行执行时通过；此前二者并行时出现过一次 `expert_runtime_init_failed`，串行矩阵未复现，保留为环境并发风险。

除上述范围外，不把规划能力、上游 README、空 DTO、导航或 Fake 结果当作已完成事实。

## 5. 活动工作

云灵汐整体 UI/UX redesign 已完成：工作流与术语基线、真实 UI 审计、设计系统与核心交互验证均收口。Desktop D0 Linux X11 PoC 已通过，下一步为 Windows；随后处理 macOS 与生产打包前置。文档阶段只清理过度冗长、重复和过时内容，不做严格篇幅验收或 A/B/C 消融。

## 6. 维护规则

- 阶段、功能 head、生产 revision、验证结论或活动工作变化时，只更新本文件及其直接证据链接。
- 根 README、roadmap、模块 overview、spec、ADR 和 Runbook 不复制当前 head 或生产 revision；历史切片使用“该切片完成时”表述。
- 修改迁移链后同步更新 `app/backend/src/migration_revisions.py` 与本文件的 `FUNCTIONAL_HEAD`，并运行 `python3 scripts/check_docs.py`。
- 模块功能明细、历史过程与发布记录分别由模块 overview、`docs/history/` 和 `docs/changelog.md` 承担。
