# H2 合并前加固首轮证据与最终复验

供接手[集成计划](../integration-plan.md)的开发与复审人员核对。2026-12-14，Linux x86_64，基于 `b6b9ba8` 的工作树，含用户未提交的 staging 和本轮修复。下文保留首轮实测和复审后的定向结果。交付时请对照[最终复验](#最终复验)与其后的[合并前审计整改复验](#合并前审计整改复验)，按轮次区分源码和包的验收范围。历史验收保留在[证据索引](README.md)。

## WP0 工具链

Python 3.13.18、uv 0.13.9、Node 26.14.0、pnpm 12.21.0。首轮用 `source .var/h2-rust/env.sh` 在隔离的 mise 环境恢复 stable，未改全局链接。实测 rustc 和 Cargo 均为 1.100.1，rustfmt 1.11.0，Clippy 0.1.100。在 `apps/desktop/src-tauri` 执行 `mise exec -- cargo fetch --locked` 成功。本机临时环境只用于说明本轮条件，版本依据见 [mise.toml](../../../../mise.toml)。

## WP1 版本固定与恢复

按[计划 WP1](../integration-plan.md) 的 F02、F05、F06 入口，在隔离数据根用 fake runtime 比较主执行者和 `ask_expert` 的实际请求。详细记录见[工作台历史](../../../history/agent-workbench/2026-12.md)。

| 回归 | 首次失败 | 修复后结果 |
| --- | --- | --- |
| 未同步执行 | 2 失败、27 通过。两个入口均以 V1 版本号执行 V2 提示词 | 新增两项单独复验均通过。创建和显式同步固定版本及五项配置，先读快照再应用覆盖。同步前用 V1，目标实例同步后用 V2 |
| 旧客户端覆盖 | F02、F06 加 `-k 'legacy_clients or sync_is_local'`，2 失败 | 2 通过，两次各有 23 项未选。创建和更新时显式 `null` 取消对应覆盖，`thinking: false` 保留。F02、F05、F06 合计 35 通过，覆盖多工作区、重复同步、并发准入、活动 Run 冲突与历史不变性 |
| 备份兼容 | 0028 合成副本含 WorkspaceExpert 主执行 Run，旧工具出现 1 次 `runtime_mapping_missing` | `pytest -q tests/test_h2_backup_identity.py tests/test_backup.py` 共 38 通过。v3 基线兼容三类执行身份，合成基线 5/5 校验与恢复成功 |

按[迁移手册 §21.4](../../../runbooks/h2-expert-migration.md#214-受控副本验收)，空库与两组 0028 合成副本升级到 0029 单 head。同版 2 个实例回填，落后 2 个保留原版本和覆盖，固定配置为 SQL `NULL`，无法还原时阻止新执行。4 份新基线和 1 份旧基线各含 2 个显式 checkpoint，完整性均为 `ok`，外键违规 0。4 条 Run、4 条 Attempt、4 条 ExecutionSnapshot、8 条消息、16 条事件和 4 个 checkpoint 核对一致。未读取生产或个人数据根，未做生产升级。

后端目录下 `pytest tests/test_h1_g6_api_application.py::test_generated_openapi_is_byte_identical_to_snapshot` 通过，快照逐字节一致。相关 4 份源码与 3 份测试的 `ruff check`、`ruff format --check` 通过。

## WP2 Linux staging

旧副本只初始化空库即改变 1,352 个安装树文件，全部为 `.pyc`。调用目录的模拟配置可改变数据库选择，原反例只覆盖配置解析。[桌面历史](../../../history/desktop-local/2026-12.md)记录了旧摘要遗漏字节码的原因。新入口在解释器启动时指定缓存位置，使用独立工作目录和隔离数据库。

按[构建与验收手册](../../../runbooks/desktop-linux-staging.md)从仓库根执行首轮完整构建和重定位验收，两条命令均退出 0。

```bash
mise exec uv@0.13.9 python@3.13 node@26 pnpm@12.21.0 -- python apps/desktop/scripts/build_linux_staging.py
mise exec uv@0.13.9 python@3.13 node@26 -- apps/desktop/scripts/verify_linux_staging.sh
```

- PBS 摘要与锁一致。CPython 3.13.11，冻结依赖仅安装 wheel，110 个分发、7 个关键导入通过，排除 3 个其他平台分发。核对 123 个源码文件、29 个迁移文件和 6 个 Web 文件，内容一致。
- 带空格的新路径下清空环境，14 项验收通过。覆盖解释器来源、空库、首页、bootstrap、fake Run/SSE、SIGTERM 和隔离根内的数据、日志与缓存。完整比较 18,638 条路径，含 18 个已有 `.pyc`，初始化后和退出后相对初始副本均为 0 变化。
- 字节码写入与诱饵数据库共 3 个负例，验收脚本均按预期退出 1。复审另增 11 个清单错误负例，修复前 11 项失败，修复后 11 项通过。[清单回归](../../../../apps/desktop/packaging/test_linux_staging.py)和[导入回归](../../../../apps/desktop/packaging/test_verify_imports.py)合计 21 项通过，可从仓库根用 `mise exec -- uv run --project app/backend --no-sync --frozen pytest apps/desktop/packaging` 复验。清单校验更新后仍须重新构建并验收新副本。

## WP3 导入边界、日志与窗口

[CLI 边界回归](../../../../apps/cli/tests/test_boundaries.py)修复前 3 项失败，修复后边界与共享 AST 29 项、编排 8 项通过。按适配器文件限定 Host 的 `main` 和 `contract_gate` 入口，验证 CLI 越界、深层导入与同名源码目录。范围为静态导入，详见 [CLI 历史](../../../history/cli/2026-12.md)。

首轮后端 `pytest tests/test_host_logging.py` 15 项通过，`node --test apps/desktop/scripts/test_host_logs.mjs` 5 项通过。D0 壳负责本次启动事件，Host 管理轮转日志。检查结构化事件、适用的请求与运行关联、脱敏、写入位置和保留策略。桌面验收覆盖成功、失败和普通取消，取消超时由[受控后端测试](../../../../app/backend/tests/test_host_logging.py)覆盖。

在 `apps/desktop/src-tauri` 通过 `mise exec --` 执行 `cargo fmt --check`、`cargo clippy --all-targets -- -D warnings`、`cargo test` 和 `cargo build`，均退出 0，Rust 单测 8 项通过。回到仓库根，每次执行前分别将 `ROOT` 设为新的空隔离目录的绝对路径。

| Linux D0 命令 | 脚本退出码 | Shell 退出码 | 窗口颜色数 |
| --- | --- | --- | --- |
| `CLOSE_MODE=window mise exec -- apps/desktop/scripts/verify_linux_poc.sh "$ROOT"` | 0 | 0 | 16,186 |
| `CLOSE_MODE=signal mise exec -- apps/desktop/scripts/verify_linux_poc.sh "$ROOT"` | 0 | 143 | 16,326 |

两种退出方式的双端日志和进程回收检查均通过。颜色数来自真实窗口的自动检查，未做人工目检。

## WP4 首轮串行矩阵

下表给出首轮复现入口。项目命令通过 `mise exec --` 执行，Web 命令使用 `pnpm --filter @syncore-ylx/web`。后端后台首次执行因工具会话中断，仅见 13 个通过标记，无退出码，不计入结果。前台后端结束后才启动浏览器测试。

| 范围 | 命令或检查入口 | 首轮结果 |
| --- | --- | --- |
| 后端 | `uv run --directory app/backend --no-sync --frozen pytest` | 退出 0，535 通过，9 条警告 |
| Playwright | Web 下 `exec playwright test --reporter=list,json` | 退出 0，42 通过、1 条件跳过、0 失败、0 重试。`visual-baseline.spec.ts` 需独立后端及 `F0_F2_EVIDENCE=1`，本轮沿用 CI 默认条件 |
| OpenAPI 与 TypeScript | `pnpm generate:contracts`，前后检查差异与摘要 | 退出 0，4 份产物一致 |
| 后端 Ruff | 后端环境执行 `ruff check src tests scripts migrations` 和 `ruff format --check src tests scripts migrations` | 均退出 0，格式检查 228 个文件 |
| Web | `typecheck`、`build`、`test` | 均通过，17 个文件 145 项测试。Vite 处理 2,977 个模块，2 个分块超过 500 kB |
| 契约 | `uv run --directory packages/contracts --group dev pytest` | 28 通过 |
| CLI | `uv run --directory apps/cli --extra dev --no-sync --frozen pytest` | 退出 0，102 通过、0 失败、0 跳过，版本与帮助冒烟通过 |

CLI、交付根和路径检查使用经 SHA-256 核对的 305 文件副本。以下脚本均位于 `scripts/`，首轮退出码均为 0。

- `check_boundaries.py` 覆盖 251 份 Python 源码，`check_cross_platform_paths.py` 检查 101 项。
- `check_internal_architecture.py --baseline-base-ref origin/main` 报告 16 条存量、0 新增、0 过期。`verify_cross_platform_registry.py` 核对 8 项。
- `check_docs.py` 和 `check_toolchain.py` 首轮通过。后续文档改动仍需终检。

补充 Ruff 检查借用后端 120 列配置。34 份变更 Python 文件初查有 1 条导入排序问题和 1 份待格式化文件，修正后 34 份均通过。另查 CLI 时，未改动的旧文件有 7 条 lint 诊断、4 份待格式化。该配置下的结论仅适用于上述范围，未据此改写旧文件。

## 首轮结束时的待办

- 对复审后的同一候选工作树重做完整构建、重定位、日志与窗口验收，串行执行后端全量和 Playwright，复核生成物及各项门禁。
- 补齐最终文档、差异检查及独立复审结果，再判断是否符合合并条件。首轮数字不覆盖后续改动。
- 本轮未覆盖真实 Provider、跨平台安装、正式 bundle、签名、Updater、崩溃回收和完整升级恢复。未执行提交、推送、PR 更新或合并。

## 最终复验

2026-12-14，Linux x86_64，复审后的 `b6b9ba8` 工作树含未提交改动。下表区分复审后重跑的项目和沿用的首轮证据。提交、远端检查和生产升级均未纳入本次本地验收。

### 独立复审与第三人只读核对

两轮核对一致，9 项已解决，未决 P0/P1 为 0。

| 复审维度 | 优先级 | 修复与复验依据 |
| --- | --- | --- |
| Standards 5/5 | P1 | [日志回归](../../../../app/backend/tests/test_logging.py)确认即使字段名允许，嵌套容器中的正文也不会进入日志 |
| Standards | P2 | [HTTP 事件检查](../../../../apps/desktop/scripts/check_logs.py)逐请求比对 `operation_id`、`request_id` 和 `trace_id` |
| Standards | P2 | 明确 WorkspaceExpert 覆盖字段的 `null` 契约，区分取消覆盖与布尔值 `false` |
| Standards | P3 | 修正固定配置相关注释，使其与实际执行规则一致 |
| Standards | P3 | 主执行者与 `ask_expert` 共用配置完整性判断，消除重复守卫 |
| Spec 4/4 | P1 | 旧客户端创建和更新时传入 `null` 可取消对应覆盖，保留 `thinking: false`。WP1 两项回归由失败转为通过 |
| Spec | P2 | [启动前核验 manifest](../../../../apps/desktop/packaging/verify_manifest.py) 的平台、运行时、锁文件与依赖清单摘要，WP2 的 11 个反例全部通过 |
| Spec | P2 | 等待审批时取消，[终态事件](../../../../app/backend/tests/test_host_logging.py)关联原执行请求，取消请求与超时告警另行关联 |
| Spec | P2 | D0 与 staging 退出后复扫日志，覆盖退出时追加的记录、轮转文件和 JSON 转义的敏感值 |

### 日志、Linux D0 与便携 staging

从仓库根执行日志回归。Host 两份测试先有 2 失败、17 通过，修复后 19 通过。Node 11 通过，覆盖退出复扫、控制台输出及转义敏感值。另用隔离 Host 实测 14 个 HTTP 请求、3 个 Run。

```bash
mise exec uv@0.13.9 python@3.13 -- uv run --directory app/backend --no-sync --frozen pytest tests/test_host_logging.py tests/test_logging.py
mise exec -- node --test apps/desktop/scripts/test_host_logs.mjs
```

按 WP3 的 `verify_linux_poc.sh` 两条命令分别使用新的隔离目录，2/2 通过。执行代理目检了两张 1200×800 的窗口截图。两次均在退出后复扫日志并确认进程回收。

| CLOSE_MODE | 脚本退出码 | Shell 退出码 | 窗口颜色数 | Host 日志条数 | HTTP 请求数 | Run 数 | 实际取消超时次数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `window` | 0 | 0 | 16,368 | 40 | 27 | 3 | 1 |
| `signal` | 0 | 143 | 16,324 | 40 | 27 | 3 | 1 |

按 WP2 两条命令重新完整构建、重定位并验收，均退出 0。256 项输入核对一致，123 个 Host 源文件、29 个迁移文件、6 个 Web 文件与工作树一致。最终 manifest 的 SHA-256 为 `1e034761826410615bae7c4c8944419143fa8d0bc8732aec7997c6d6e91db1c8`。带空格路径下 14 项通过，含退出后日志复扫。18,638 条路径含 18 个已有 `.pyc`，初始化后与退出后分别比较，变化均为 0。字节码和诱饵数据库的 3 个负例均按预期退出 1。

### 串行全量与静态检查

复现命令沿用 WP4 首轮表。后端全量结束后再执行 Playwright，各轮浏览器报告与输出目录分开保存。浏览器使用单 worker，重试为 0。

| 检查 | 复验结果 |
| --- | --- |
| 后端 `pytest` | 退出 0，540 通过、0 失败，9 条 `octop_harness` 弃用警告 |
| Playwright，首次 | 退出 1，40 通过、1 条件跳过、2 失败。`precontract.spec.ts` 缺少恢复会话，`sidebar.spec.ts` 匹配两个默认工作区 |
| Playwright，纠正环境后 | 退出 0，42 通过、1 条件跳过，`flaky` 和 `unexpected` 均为 0。两次均按原条件跳过 `visual-baseline.spec.ts` |
| `pnpm generate:contracts` | 退出 0，OpenAPI 和 3 份 TypeScript 产物生成前后 SHA-256 一致 |
| Ruff | 后端 228 个文件及按后端配置检查的 36 个变更 Python 文件（25 个已跟踪、11 个新文件）均通过 lint 和格式检查 |
| CLI 与检查脚本 | 306 个文件的快照新增 `verify_manifest.py`。CLI 102 通过，交付边界覆盖 252 份源码，内部架构 16 条存量、0 新增、0 过期，跨平台路径 101 项、风险登记 8 项及工具链检查通过 |

首次浏览器执行时，验收脚本额外导出了 `SYNCORE_DATABASE_URL`。恢复 Host 子进程继承该值，与普通 Host 共用数据库。只读核对确认主测试库内有两个默认工作区，分别来自恢复根和普通根。移除上层导出后，两进程各用各库，主测试库只含普通根的一个默认工作区。在新目录完整复验，两项均通过。保留首次失败报告与跟踪记录，未修改应用代码或测试。

Web 类型检查、构建与 145 项单测，契约 28 项，Rust 格式、Clippy、8 项单测与构建，以及合成基线恢复 5/5 见前文对应轮次。文档和差异检查见[计划终检记录](../integration-plan.md#最终复验)。

### 交付边界

06:31 UTC 按 WP0 只读刷新，远端引用未变。PR #6 的 7 项成功检查只覆盖 `3a60caf`，`b6b9ba8` 无远端检查，未提交工作树尚无对应的远端结果。未提交、推送、更新 PR、合并或发布。未操作生产或个人数据根，未覆盖真实 Provider 桌面链路、跨平台安装、正式 bundle、签名、Updater、崩溃回收与完整升级恢复。

## 合并前审计整改复验

2026-12-14，Linux x86_64，基于同一 `b6b9ba8` 工作树。以下结果晚于上文的桌面验收。每组先运行反例，修复前各组均退出 1。

| 反例 | 修复前 | 修复后 |
| --- | --- | --- |
| [F02](../../../../app/backend/tests/test_h2_f02_workspace_expert_lifecycle.py) 应用层与请求边界 | 五个空值及命令持久化共 6 项失败，5 项非法值校验通过。请求删键和字符串布尔值另有 2 项失败 | 按[计划 WP1](../integration-plan.md)运行 F02、F05、F06 共 51 项通过，包含下行回归 |
| 实例变更与 409 守卫 | 更新、同步、归档共 3 项失败，活动 Run 守卫 1 项通过 | 提交后的实例可读，重复请求不重复关闭，409 不关闭且状态不变，4 项通过 |
| [Host 日志](../../../../app/backend/tests/test_host_logging.py)与[格式化器](../../../../app/backend/tests/test_logging.py) | 诊断元数据、目录选择器各 1 项失败。空上下文复现 2 项失败、19 项通过 | 按前文两份日志测试命令运行，21 项通过，日志仍符合 Envelope |
| [跨平台路径](../../../../apps/cli/tests/test_cross_platform_paths.py) | 临时目录模拟 staging 和包缓存，1 项失败 | 该文件 11 项通过，保留项目测试路径反例 |

以下命令从仓库根运行，沿用 WP4 的后端和 CLI 命令。Python 命令前缀为 `mise exec uv@0.13.9 python@3.13 --`，各项退出码均为 0。定向用例已计入各自全量。

| 检查 | 结果 |
| --- | --- |
| 后端与 CLI 全量 `pytest` | 后端 558 通过、9 条 `octop_harness` 弃用警告。CLI 103 通过 |
| 后端 Ruff 及根目录补查 | 后端 228 份文件通过。用 `uv run --project app/backend --no-sync --frozen` 执行 `ruff check` 和 `ruff format --check`，另查路径脚本及其 CLI 测试 2 份文件，均通过 |
| OpenAPI 与 TypeScript | WP1 快照测试 1 项通过。在隔离目录运行[原生成器](../../../../scripts/generate-contracts.mjs)，OpenAPI 和 3 份 TypeScript 文件与仓库逐字节一致 |
| CLI 环境下的交付边界与内部架构 | 交付根检查通过。相对 `origin/main` 的内部基线 16 条，新增 0、过期 0 |
| 根目录 `python -B` 运行文档、工具链与路径检查 | 均通过，路径检查覆盖 101 个文件 |
| `mise exec node@26 -- node --test apps/desktop/scripts/test_host_logs.mjs` | 11 项通过 |
| `uv run --project app/backend --no-sync --frozen pytest apps/desktop/packaging` | 21 项通过，另有 pytest-asyncio 默认事件循环作用域弃用提示 |
| `git diff --check` 和 `git diff --cached --stat` | 无空白错误，暂存区为空 |

补查变更文件时，先在仓库根显式指定后端 Ruff 配置，出现 26 条 `I001`，退出 1。切回 `app/backend` 作为工作目录后，本地模块识别与后端全量一致，同一批 40 份变更文件的 lint 和格式检查均退出 0。另两份路径检查相关文件按各自默认配置通过。补齐 5 份文档的末尾换行后，69 份已跟踪文件和 21 份新增交付文件均以单个 LF 结尾。

审计整改后已按 WP2 重建并复验新版 Linux x86_64 staging 包，同时串行重跑全量浏览器测试：

- `build_linux_staging.py` + `verify_linux_staging.sh` 均退出 0：110 个锁定分发、3 个其他平台分发、7 个关键导入通过；新版 `release-manifest.json` SHA-256 为 `e7e266aab3a9d5824dc048b47b14de956de8cbf3422bf83e36bfe81eec057288`，重定位 14 项验收及安装树零变化通过，验收摘要 SHA-256 为 `730077bd982969c92d99ef0c613075917ec4099272030ba420361720c584ebb2`。
- 串行 Playwright 全量（`pnpm --filter @syncore-ylx/web exec playwright test --reporter=list`）退出 0：42 passed、1 skipped（`visual-baseline.spec.ts` 按条件跳过）、0 failed。
- 本轮未重跑 D0 窗口、Rust、Web 单测或真实 Provider，未操作生产数据。后续设计分别见 [H4](../../../specs/local-harness/h4-run-reliability.md) 和 [H8](../../../specs/local-harness/h8-local-delivery.md)。
