# H2 合并前加固与集成计划

> 2026-12-14 审查记录 · 对应 [PR #6](https://github.com/Venus-Gan/syncore-ylx/pull/6) · [H2 工作区](index.md)
> 状态：已完成并关闭；PR #6 已合并，合并后 Windows E2E 竞态由 PR #7 修复。

## 接手入口

接手时先按 WP0 核对工作树，再从首个未勾选项继续。每完成一项，勾选对应任务并在文末留下验证证据和下一步。中途接手时先检查已有提交和测试，避免重复修改。计划已关闭，所有工作项均已完成；下方保留执行过程和证据。

本轮目标是让 H2 专家双作用域、云灵汐 UI/UX、Linux Desktop D0 和便携 staging 具备一起合入主线的条件。保留各自的验收范围。暂停新业务功能，H3 留到合并后另行启动。正式 H8、Tauri bundle、生产 sidecar、真实 Provider 桌面链路、跨平台安装、签名、Updater、崩溃回收和完整升级恢复均不在本轮范围内。

先读 [AGENTS.md](../../../AGENTS.md)、[贡献规范](../../../CONTRIBUTING.md)、[文档地图](../../README.md)、[项目当前状态](../../status.md) 和 [H2 验收矩阵](../../specs/local-harness/h2-expert-scopes.md#7-验收矩阵)。[原收尾结论](closeout.md)与[原验收证据](evidence/README.md)记录了当时的结果。后续审查复现了下列缺陷，合并前需要重新验证。功能 head、生产 revision 和当前阶段只在项目当前状态中维护。

## WP0　核对基线与保护工作区

审查时远端主线为 `44364c8`。PR #6 从 `feat/agent-workbench-h2-expert-migration` 合向 `main`，头提交 `3a60caf`，共 105 个提交，GitHub 显示无冲突，[7 项检查通过](https://github.com/Venus-Gan/syncore-ylx/actions/runs/48714237971)。工作分支 `feat/agent-workbench-ui-ux-redesign` 的 `b6b9ba8` 已推送，在该 PR 之上追加 5 个提交，包含 redesign、D0 和文档整理。审查时该提交没有 GitHub Checks 记录。

在仓库根目录只读复核。

```bash
git status --short --branch
git diff --cached --stat
git diff --stat HEAD
git ls-files --others --exclude-standard -- apps/desktop docs
git ls-remote origin refs/heads/main refs/heads/feat/agent-workbench-h2-expert-migration refs/heads/feat/agent-workbench-ui-ux-redesign
git rev-list --left-right --count origin/main...HEAD
git log --oneline origin/feat/agent-workbench-h2-expert-migration..HEAD
gh pr view 6 --repo Venus-Gan/syncore-ylx --json state,isDraft,headRefName,headRefOid,baseRefName,mergeable,mergeStateStatus,statusCheckRollup
```

- [x] 对照远端和本地跟踪引用，若已变化，重新确定比较范围、PR 状态及其覆盖的提交。记录本轮起始 SHA。
- [x] 清点改动。写入本计划前暂存区为空，staging 涉及 25 个已跟踪文件变更及 10 个新文件。另计本计划与索引。确认各项归属后再按逻辑选择文件，不批量暂存整个工作区，不覆盖已有改动。
- [x] 排除个人缓存、草稿、旧 Web 目录、数据库、凭据和构建产物。保留现有未跟踪内容，避免读取旧目录中的个人数据。新对话需在同一工作树接手，远端分支不含未提交的 staging 文件。
- [x] 按 [mise.toml](../../../mise.toml) 检查工具链。Rust stable 已在隔离 mise 环境恢复，实际版本见文末 WP0。
- [x] 开始跨模块修改前列出受影响契约、生产者、消费者和生成物。主要路径为 Expert 定义 → WorkspaceExpert → 主执行者及子调用，Desktop 启动器 → Host 配置、迁移和 Web dist，以及架构检查器、日志契约和测试。按实际影响补全。

## WP1　修复 WorkspaceExpert 版本固定（P1）

**复现证据。** 在单独导出的 `3a60caf` 和当前工作树上均复现。用隔离数据根和 fake runtime 创建 Expert V1，加入 Workspace 且不设置覆盖。只修改 Expert 提示词后，定义升到 V2，实例仍记录 V1，但执行视图已读到 V2 的提示词。显式同步只改变了版本号。原 [F02 测试](../../../app/backend/tests/test_h2_f02_workspace_expert_lifecycle.py) 使用覆盖提示词且只断言版本号，漏掉实际执行值。

- [x] 先增加失败回归，覆盖创建、更新定义、未同步执行、显式同步、再次执行。对比真实执行配置和版本，并验证主执行者与 `ask_expert` 两条路径。
- [x] 检查 [实例持久化](../../../app/backend/src/persistence/workspace_expert_service.py)、[执行视图](../../../app/backend/src/store.py)、[运行身份](../../../app/backend/src/persistence/runtime_identity.py) 和 [子调用](../../../app/backend/src/application/runs/ask_expert.py)。统一解析已同步的 prompt、model、provider_id、thinking、reasoning_level 和版本，再应用实例覆盖。保留归档、准入与活动 Run 守卫。
- [x] 优先评估创建和显式同步时保存执行配置快照。结合存量数据决定持久化方案。若旧实例已落后且无法还原旧配置，单独列出受影响情况和处理选项，不能将当前配置冒充旧版本。涉及不可逆数据取舍时先确认。
- [x] 若需迁移，从实际 head 向前新增，保留已发布迁移。按[迁移手册](../../runbooks/h2-expert-migration.md)在空库及受控副本上验证单 head、历史记录、备份与恢复、完整性和外键。实际生产升级另行安排。若 API 变化，同步 OpenAPI、TypeScript 产物和调用方。
- [x] 回归多 Workspace 独立同步、覆盖与取消覆盖、重复同步、并发、活动 Run 冲突、历史 Attempt 和 ExecutionSnapshot 不变。同步只影响后续组合与执行。

首轮定向测试从以下入口开始，按实际新增用例扩充。

```bash
mise exec uv@0.13.9 python@3.13 -- uv run --directory app/backend --no-sync --frozen pytest tests/test_h2_f02_workspace_expert_lifecycle.py tests/test_h2_f05_ask_expert.py tests/test_h2_f06_workspace_expert_main_switch.py
```

## WP2　修复 Linux staging 隔离与验收（P1）

先读 [ADR-0031](../../adr/0031-portable-python-staging.md)、[Desktop 总览](../../modules/desktop-local/overview.md)、[打包说明](../../../apps/desktop/packaging/README.md)和[验收手册](../../runbooks/desktop-linux-staging.md)。相关新文件在审查时仍未跟踪。

- [x] **缓存。** 独立副本仅执行空库初始化，安装树出现 1,352 个变化文件，全部为 `.pyc`，隔离数据根内为 0 个。[启动器](../../../apps/desktop/packaging/assets/launch.py)在解释器启动后设置环境变量，[验收脚本](../../../apps/desktop/scripts/verify_linux_staging.sh)比较摘要时又排除了字节码。先补反例，再让缓存策略从解释器启动时生效，覆盖初始化与正常启动。对重定位副本执行前后做完整比较，包含字节码和新增路径，要求安装树零变化。
- [x] **数据库。** 模拟工作目录的配置文件可改变 [Settings](../../../app/backend/src/config.py) 选取的数据库。上次仅验证了配置解析，未观察到真实库受影响。便携入口使用独立工作目录，隔离开发配置，验证数据库、日志、缓存及运行数据均落到本次隔离根。用临时模拟配置做反例，保留开发启动兼容性。禁止用真实用户数据根试验。
- [x] **重新构建。** 上次只复跑了已有产物的导入与重定位测试，110 个分发、7 个关键导入通过，3 个其他平台分发被排除。按[构建与验收手册](../../runbooks/desktop-linux-staging.md)完整构建，核对 PBS 摘要、Python 版本、冻结依赖、wheel-only 安装、前端 dist 和 manifest。以实际锁定目标为准。
- [x] **复验。** 在带空格的新路径清空环境，断言解释器来源、空库、静态首页、bootstrap、fake Run/SSE、SIGTERM、日志和完整安装树。验证失败时脚本返回非零，保留脱敏诊断。不能用旧摘要代替新结果。

## WP3　收紧架构边界并补齐日志验收（P1）

- [x] [边界策略](../../../architecture-policy.yaml)原先按整个 apps 根放行，导致 CLI 同样可导入 Host 入口。[检查器](../../../scripts/check_boundaries.py)按来源根判权并按目录名排除 dist。限定 Desktop 启动适配器只可导入 `main` 和 `contract_gate`，区分生成目录与源码。补充 [CLI 边界测试](../../../apps/cli/tests/test_boundaries.py)，覆盖合法入口、CLI 越界、深层导入拒绝及生成物排除。
- [x] 核对 [Rust 入口](../../../apps/desktop/src-tauri/src/lib.rs)、[D0 验收](../../../apps/desktop/scripts/verify_linux_poc.sh)及 staging 日志。此前只检查端口或文件存在。按[总体架构 §9](../../architecture/overview.md)和[测试规范 §8.1](../../testing/README.md)确定所有权，断言结构化事件、适用的关联 ID、脱敏、写入位置和保留策略，覆盖成功、失败、取消及超时。若改日志契约，先改契约源，再同步生产者、消费者和生成物。

## WP4　最终集成验证

WP1–WP3 的勾选对应[首轮证据及定向回归](evidence/integration-2026-12-14.md)。WP4 本地验证完成。[最终复验](evidence/integration-2026-12-14.md#最终复验)区分了复审后重跑的项目、首轮结果和浏览器隔离失败的原因。

- [x] 清单与日志相关改动完成后，重新完整构建 Linux staging，复验带空格路径的安装树、负例、双端日志和 D0 两种退出方式。
- [x] 参照 [H2 证据索引](evidence/README.md)、[测试策略](../../testing/README.md)和 [CI 工作流](../../../.github/workflows/checks.yml)执行后端、契约、CLI、前端单测、类型检查、构建、OpenAPI/TS 一致性和 Playwright。后端全量与 Playwright 串行，保留失败证据，不靠重复运行取得通过结果。
- [x] 执行 Ruff lint/format、文档、工具链、架构、跨平台路径和风险登记检查。复核迁移和恢复结果。执行 Rust fmt、Clippy、单测、构建，复验真实 Linux D0 窗口和 staging。记录平台、命令、退出状态、实际计数以及未执行项和原因。
- [x] 对候选版本独立复审。逐项核对 WP1–WP3 的反例已由自动化测试覆盖，未解决的 P0/P1 清零后再建议合并。

## WP5　文档、证据与提交

- [x] 按[文档维护规则](../../README.md)修正安装树、版本固定等结论。同步 [追踪表](../../specs/local-harness/traceability.md)、[工作台历史](../../history/agent-workbench/2026-12.md)、[桌面历史](../../history/desktop-local/2026-12.md)、[变更记录](../../changelog.md)、受影响的 ADR、模块总览和手册。保留原有历史，补记复现、根因与复验结果。
- [x] 复核 [H2 交付结论](closeout.md)、[证据索引](evidence/README.md)、[项目当前状态](../../status.md)、[spec 索引](../../specs/local-harness/README.md)和[路线](../../roadmap.md)。区分功能迁移 head 与实际生产 revision，按实测范围描述桌面能力。
- [x] 检查 `git diff --check`、`git diff --cached --check` 和 `git diff --check origin/main...HEAD`。完整分支曾在 [cross-platform.md](../../testing/cross-platform.md) 第 3、4 行报告行尾空格。已核对工作树修正，历史范围仍退出 2，提交后须复查，详见[终检记录](#最终复验)。
- [x] 按[提交拆分建议](#提交拆分建议)先处理 H2 和日志，再集成 Desktop，最后整理文档。有依赖的策略、锁文件、实现及测试一起提交，确保各提交可验证。逐项检查暂存差异，正常执行 hooks，记录提交哈希和剩余工作区内容。

## WP6　GitHub 集成与合并

- [x] 优先沿用 PR #6。PR #6 从 `feat/agent-workbench-h2-expert-migration` 合入，最终源分支头为 `ffa0944`，合并提交为 `239b862`。合并后未再改写历史。
- [x] 按[PR 模板](../../../.github/PULL_REQUEST_TEMPLATE.md)记录交付范围、兼容、测试证据和未验证项。PR #6 合并后 Windows E2E 暴露会话切换竞态，PR #7 修复后合并为 `c655be1`；该提交的 [main CI](https://github.com/Venus-Gan/syncore-ylx/actions/runs/49250580257) 7/7 通过。
- [x] 推送、创建或更新 PR、合并均取得用户当次明确授权。远端分支发布通过 GitHub API 完成；未提升生产数据根，0029 生产升级仍未执行。

## 执行记录

每轮保留日期、候选 SHA 或工作区差异、完成项、测试与证据链接、未验证项和下一步。正式证据整理至 [evidence](evidence/README.md)，不粘贴原始日志、数据库或敏感配置。

| 日期 | 工作包与基线 | 结果及证据 | 下一步 |
| --- | --- | --- | --- |
| 2026-12-14 | 只读审查，PR #6 与 redesign 工作树 | 复现与验证范围见 WP1–WP3，尚未执行修复 | WP0 核对基线，WP1 先补失败回归 |
| 2026-12-14 | WP0，起始 HEAD `b6b9ba8`，含未提交 staging | 按 WP0 只读命令复核，远端与本地跟踪引用一致：main `44364c8`、PR #6 源 `3a60caf`、redesign `b6b9ba8`。main 与 HEAD 左右独有提交数为 0/110，HEAD 比 PR 源多 5 个提交。PR 为 OPEN、非草稿、CLEAN、MERGEABLE；7 项 SUCCESS 只覆盖 `3a60caf` | 补验 Rust stable；最终 staging 构建须纳入 WP1、WP3 的结果 |
| 2026-12-14 | WP0–WP3 与 WP4 首轮，Linux x86_64，`b6b9ba8` 加未提交改动 | [首轮证据与复审后定向回归](evidence/integration-2026-12-14.md)记录合成恢复 5/5、安装树 18,638 条路径零变化、D0 两种退出方式及后端 535 通过、Playwright 42 通过 / 1 条件跳过 | 复审后重建与串行全量，完成文档终检和独立复审，再补最终证据 |
| 2026-12-14 | WP4 最终复验、WP5 文档与检查，`b6b9ba8` 加未提交改动 | [分轮结果](evidence/integration-2026-12-14.md#最终复验)记录独立复审 9/9 已解决、后端 540 通过、浏览器纠正环境后 42 通过和 1 条件跳过、D0 2/2 及 staging 14 项通过 | 按归属拆分提交，复查历史差异；随后取得授权完成 WP6 |
| 2026-12-14 | WP6，PR #6 `ffa0944` → `239b862` | PR #6 合并后 Windows E2E 在第二个直属会话等待 Run 时失败。[PR #7](https://github.com/Venus-Gan/syncore-ylx/pull/7) 修正会话切换等待条件，合并为 `c655be1`；[main CI](https://github.com/Venus-Gan/syncore-ylx/actions/runs/49250580257) 7/7 通过 | 清理已合并本地与远端分支，H3 另行启动 |

### 合并前审计整改

[审计复验](evidence/integration-2026-12-14.md#合并前审计整改复验)核对实例配置与句柄失效、Host 日志、路径检查和契约一致性，随后已按 WP2 重建并复验新版 Linux staging（14/14 通过、安装树零变化）并串行重跑全量 Playwright（42 passed / 1 skipped）。

### WP0 工作区与影响矩阵

- 起始暂存区为空。用户已有 staging 改动为 25 个已跟踪文件及 10 个新文件，索引与本计划另计。保留原有改动，不归并、不暂存；`.scratch/`、`.pnpm-store/` 原样保留，不读取。WP6 本轮不写远端。
- 已确认 Python 3.13.18、uv 0.13.9、Node 26.14.0、pnpm 12.21.0。起初 Rust stable 链接异常。随后通过 `source .var/h2-rust/env.sh` 恢复隔离 mise 环境，未修改全局链接。rustc 与 Cargo 均为 1.100.1，rustfmt 1.11.0，Clippy 0.1.100，`cargo fetch --locked` 成功。
- `git diff --check origin/main...HEAD` 报告跨平台清单第 3、4 行两处行尾空格（退出 2）。改用反斜杠保留硬换行后，`git diff --check "$(git merge-base origin/main HEAD)" -- docs/testing/cross-platform.md` 从 2 处错误降为 0（退出 2 → 0）。未提交修改不改变历史范围的检查结果，提交后再复核。

| 受影响契约 | 生产者 | 消费者 | 生成物与复核范围 |
| --- | --- | --- | --- |
| Expert 定义版本、WorkspaceExpert 持久化快照与存量迁移 | 实例创建、显式同步与迁移回填 | 运行身份与执行视图 → 主执行者、`ask_expert` | 迁移脚本、历史 Attempt 与 ExecutionSnapshot 不变性；若 API 变化，同步 OpenAPI 快照与 TypeScript 产物 |
| 便携包启动、Host 数据根与日志契约 | staging 构建、Python 启动器与 D0 壳 | Host 配置、空库初始化与迁移、静态服务、日志与数据库写入 | Web dist、便携包和 manifest；复核隔离根内数据库、日志、缓存及安装树零变化 |
| 源码导入边界与生成目录判定 | 架构策略、Desktop 启动适配器及 CLI 源码 | 架构检查器、CLI 边界测试与 CI | 区分真实构建产物与同名源码目录；验证入口白名单、越界和深层导入拒绝 |

### 最终复验

2026-12-14，Linux x86_64。独立复审与第三人只读核对确认 Standards 5/5、Spec 4/4 均已解决，无未决 P0/P1。复审后的命令、计数、失败记录和未覆盖项见[最终复验证据](evidence/integration-2026-12-14.md#最终复验)。本地验证对象为共享工作树，尚无本轮提交哈希。

WP5 已核对版本固定、合成恢复、安装树比较、桌面日志与模块历史。原收尾保留当时的验收边界，功能迁移与生产版本分别见[项目当前状态](../../status.md)。下表记录检查本身的结果。

| 检查 | 结果 |
| --- | --- |
| `mise exec uv@0.13.9 python@3.13 -- python -B scripts/check_docs.py` | 手册同步期间退出 1，唯一错误为 staging 手册正文与索引状态不一致。两处同步后退出 0 |
| `git diff --check` 和 `git diff --cached --check` | 均退出 0，暂存区为空。未跟踪文件另行逐份检查 |
| `git diff --check origin/main...HEAD` | 退出 2，仍报告 `docs/testing/cross-platform.md` 第 3、4 行行尾空格。此范围只比较已提交历史 |
| `git diff --check "$(git merge-base origin/main HEAD)" --` | 从合并基点 `44364c8` 到整个工作树的已跟踪差异退出 0，包含上述两处修正。提交后须复查已提交历史 |
| `git ls-files --others --exclude-standard -- app/backend apps/desktop docs scripts apps/cli`，逐份执行 `git diff --no-index --check -- /dev/null <文件>` 并检查末尾字节 | 初查复现 1 处错误，`verify_linux_staging.sh:226` 报 `new blank line at EOF`，退出 3。修正后 21/21 份均以单个 LF 结尾，无空白诊断。逐份检查时 `git diff` 退出 1 表示文件与空文件有差异 |
| `bash -n apps/desktop/scripts/verify_linux_staging.sh`，随后执行 `source .var/h2-rust/env.sh && mise exec -- bash apps/desktop/scripts/verify_linux_staging.sh` | 均退出 0。沿用已构建的包，原位复验 14/14 项通过。验收摘要已刷新，与复验前逐字节一致，SHA-256 为 `730077bd982969c92d99ef0c613075917ec4099272030ba420361720c584ebb2`。发布清单也未变化 |

[完整构建时核对的 256 项输入](evidence/integration-2026-12-14.md#最终复验)仅对应当时的工作树。逐字节比较确认，构建后本次仅从验收脚本末尾删除一个 LF，文件由 8,981 字节减至 8,980 字节，SHA-256 从 `2408887a53a0f3092bc017be51b33f68febcca9f22ed45a552269370c613cc6e` 变为 `6daaf72babde9d2bdb3e7a638d9a3a814a27c76997570265ca242eb70ef7d9f7`。本次未重建或重新核对全部 256 项输入。

06:31 UTC 只读刷新，WP0 所列三个远端引用均未变化。PR #6 的 7 项成功检查仅覆盖 `3a60caf`，`b6b9ba8` 无远端检查。本轮未暂存、提交、推送、更新 PR、合并或发布。WP5 的提交和 WP6 均保留未勾选。

#### 提交拆分建议

以下命令仅供后续操作。先用 `git status --short --branch` 和 `git diff -- <文件>` 核对归属。已跟踪文件按 `git add -p -- <文件>` 逐块选择，保留用户已有改动。对每个新文件先用 `git diff --no-index -- /dev/null <新文件>` 阅读全文，确认归属和内容后再逐个 `git add -- <新文件>`。每组复核 `git diff --cached`、`git diff --cached --check` 与工作区状态，按依赖顺序验证并正常执行 hooks。

1. H2 版本固定与迁移/备份。包含覆盖兼容、runtime 失效、备份恢复和对应回归。
2. 日志规范与关联/脱敏。包含 Host 日志实现、关联规则和后端测试，可独立验证。
3. Desktop staging 隔离、边界策略与双端验收。包含运行时锁、构建与清单、路径门禁、D0 壳日志、双端检查器、调用脚本及负例。检查器与调用方一同交付，依赖第 2 组提供的 Host 日志。
4. 文档与证据。整理集成计划、证据索引、分轮验收记录和跨模块交付说明。提交后复核完整分支差异及远端覆盖范围。
