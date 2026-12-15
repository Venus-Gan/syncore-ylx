# H3-S7 阶段 A/B：私有 ChangeSet 捕获、生命周期与持久 Artifact

> 状态：阶段 A/B1 已实现；B2 RunTrace 与编码报告已实现，待 Lead 验收。真实模型与生产 Shell 仍未开放。
> 事实源：Issue #14、[H3 Spec §2.5、§7](../../specs/local-harness/h3-execution-sandbox.md)、[ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)。

## 1. 范围与接缝

阶段 A 只新增 Host 内部 ChangeSet 捕获器；阶段 B 把 Run 生命周期的 ChangeSet 终态持久化为受管 Artifact，不注册 Agent 工具、不修改生产 Shell 白名单、不自动 commit/checkout/reset/rollback。

| 接缝 | 行为 |
| --- | --- |
| [ChangeSetRecorder.begin](../../../app/backend/src/execution/change_set.py) | 审批后、首次 spawn 前抓写前当前工作树；返回不可持久化的进程内基线凭据 |
| ChangeSetRecorder.finish | 执行结束后抓写后树，生成一个 Attempt 的持久文件列表、摘要、内容 hash 与 patch |
| ChangeSetRecorder.aggregate | 用 Run 的首个 Attempt 基线与最后 after 汇总；中途失去仓库时保持不完整 |
| [ChangeSet 领域值](../../../app/backend/src/domain/change_set.py) | 只持有可持久事实；不包含 scratch tree OID、路径或 Git 进程对象 |

阶段 B 在 Run 终态消费这些值并写入 Artifact；`ChangeSetBaseline` 不能跨进程恢复。Host 重启后若已有 Shell 启动事实但没有基线，仍写 `complete=false`、`limitations=("baseline_lost",)` 的明确未完成 Artifact，不能猜测为完整。

## 2. 私有 Git 快照

- 工作根必须位于 Git 仓库内；非 Git 工作区仍可执行，但结果固定为 `baseline_kind=unavailable`、`complete=false`、`limitations=("non_git_workspace",)`，不伪造文件或 patch。
- 快照不用 `git add`、`update-index` 或任何私有 index。通过 `git ls-files --cached --stage` 枚举 tracked 路径，通过 `git ls-files --others --exclude-standard` 枚举 untracked 非 ignored 路径；随后用 dirfd + `O_NOFOLLOW` 逐级校验父目录并安全打开工作树文件，文件描述符直接作为 `git hash-object -w --no-filters --stdin` 的 stdin 流式算 OID，父进程不驻留整文件字节；再用 `git mktree -z` 逐层构造显式 tree。tracked 的 assume-unchanged/skip-worktree 标志不会影响实际文件内容读取。
- 所有新 blob/tree 写入 `runtime_home/execution_changes/<recorder-id>/objects`；仓库 objects 只作为 `GIT_ALTERNATE_OBJECT_DIRECTORIES` 读取。scratch 的 HOME/TMPDIR 在 recorder 独占目录内，`PATH` 固定为 `/usr/bin:/bin`，不继承宿主 HOME、PATH 或 secret 变量。
- Git 子进程禁用 system/global config、fsmonitor、untracked cache、split index、sparse checkout，并把 `core.hooksPath` 与 `core.attributesFile` 覆盖为 scratch 内的空对象；hash 显式使用 `--no-filters`，diff 使用 `--no-ext-diff --no-textconv`。仓库 clean/process filter 与 post-index-change hook 不会在 Host 侧执行。
- 基线是当前工作树而不是 HEAD。已有但未改的脏文件不会进入 ChangeSet；已有且被修改的文件表达 dirty-before→after。untracked 非 ignored 文件进入树；ignored 文件无法保证归因，因此所有 Git ChangeSet 都声明 `ignored_shell_writes` 且 `complete=false`。
- 快照只把 tracked 与 untracked 非 ignored 文件加入内容收集和 tree。`git ls-files --others --ignored --exclude-standard -z` 只生成 ignored 的路径存在集合，不读取内容，也不进入 tree/files/patch；该集合只用于 baseline/after 归因。新增 ignore 时路径消失不报 deleted，撤销 ignore 时已存在路径出现不报 added；RunState 累计 ignored 路径，后续 Attempt 与 aggregate 一致抑制。ignored 文件始终只归 `ignored_shell_writes` limitation，`complete=false`。
- 每次快照保留 `ls-tree -r -z` 的 SHA-256 `baseline_digest`；最终 ChangeSet 不保存 tree OID，也不要求调用方以后还能访问 scratch。
- 任一父目录组件是 symlink 时，用户态安全打开失败关闭为 `change_set_symlink_unattributed`，不会跟随到 Host 外部，也不会构造含外部内容的 tree/patch；叶子 symlink 仍只读取目标文本。
- RuntimeScope 在进入 Recorder 前已 resolve runtime_home；执行层拒绝 `execution_changes` symlink/普通文件，并把 runtime_home 自身为普通文件、对象写入失败转换为稳定 `ChangeSetError.code`。`close()` 只删除本 Recorder 的独占目录，清理失败返回 `change_set_cleanup_failed` 并保留重试状态。

## 3. 文件事实与 patch

`ChangeSetFile` 的字段与语义：

| 字段 | 语义 |
| --- | --- |
| `path` / `old_path` | 相对工作根的 POSIX 路径；rename 才带 `old_path` |
| `status` | `added`、`modified`、`deleted`、`renamed`、`type_changed` |
| `binary` | Git numstat 判定为二进制；不生成文本 hunk |
| `oversized` | 任一侧内容超过 `max_file_bytes`（默认 1 MiB）；只列元数据 |
| `before_hash` / `after_hash` | 内容级 Git blob OID；随仓库对象格式为 40 或 64 位十六进制 |
| `before_bytes` / `after_bytes` | blob 字节数；缺失侧为 `None` |
| `additions` / `deletions` | 文本行数；binary/oversized 固定为 0，不伪造统计 |

- 比较使用私有基线树与 after 树的 raw/numstat，并启用 rename 检测；新增、删除、修改、rename 与类型变化均有稳定状态。文件与目录互换两个方向都可用：旧子路径在父级变成普通文件后按不存在处理，子文件报 deleted、父文件报 added。
- patch 按每个 diff entry 独立生成与校验，section 只按 LF 行首真实 header 切分，不按正文子串或裸 CR 拆分；正文包含 `diff --git ...` 行或裸 CR 不会截断。文件与目录互换时，删除文件 `x` 的 patch 不会递归带入 `x/oversized.txt`；oversized 子文件只进入文件事实/摘要，不进入 patch。
- `patch` 是只包含文本、非 oversized 文件的 unified diff；binary/oversized 不出现在 patch 中。无 filter/attributes 转换的普通文本场景已用 `git apply --check --reverse` 验证；存在仓库转换时不承诺 patch 可直接回放。
- `patch_sha256` 是完整 patch 字节的 SHA-256；`ChangeSet.summary` 从文件事实确定性汇总，不使用模型说明。
- 路径必须是 UTF-8 POSIX 相对路径；工作根外路径、控制字符、反斜杠、双引号、非规范化路径、未知 diff 状态和 Git 输出异常均返回稳定 `ChangeSetError.code`，不会返回部分 ChangeSet。
- submodule gitlink 只记录 `submodule_unattributed` limitation，不递归进入 nested repo/submodule；ignored 写入同样不能被声称为完整归因。

## 4. 多 Attempt

`ChangeSetRecorder` 以一个 Run 为生命周期；每个 Attempt 调用 begin/finish，保存自己的 delta。`aggregate(run_id)` 使用首个 Attempt 的基线与最后一个 after 生成累计 ChangeSet，并保留每个 Attempt 的 ChangeSet 作为中间证据。

如果中途工作根不再是 Git（或先非 Git 后恢复 Git），累计结果显式 `complete=false`、`limitations=("non_git_workspace",)`，不会伪造跨缺口累计，也不会因首摘要不一致抛异常。Recorder 状态不跨进程恢复；阶段 B 在 Run 终态统一 `finish`、`aggregate` 和写 Artifact；Recorder 不随 Run 终态关闭，只在 Host 关闭且活动 Run 结算完成后 close。同一 Attempt 的多条 standing 命令只复用一次基线；显式重试创建新 Attempt 和新基线，并生成独立 Artifact。

## 5. 验证证据

[真实临时仓库测试](../../../app/backend/tests/test_h3_change_set.py) 与 [生命周期/Artifact 测试](../../../app/backend/tests/test_h3_change_set_lifecycle.py) 覆盖：

- staged 与 unstaged 脏基线、untracked、ignored 路径归因、rename、binary、oversized、类型变化与 symlink 内容不跟随；文件与目录互换及 oversized 子文件不进入父 entry patch。
- 恶意 clean/process filter 与 `post-index-change` hook 的 marker 均未产生；Git 子进程使用固定安全 PATH 与私有 HOME。
- assume-unchanged/skip-worktree 的实际工作树修改仍进入 ChangeSet；新增/撤销 `.gitignore` 不把预存文件误报 deleted/added。`.env`、`ignored.log`、`node_modules/` 的内容探针确认从未调用内容读取器，tree/files/patch 不含敏感内容。
- 测试前后用户 index、objects、refs 不变，工作树全部文件内容与 mtime 不变；普通 patch 可反向校验；scratch 0700 且 close 后清空。
- 父目录 symlink 指向外部目录时返回 `change_set_symlink_unattributed`，外部 `SECRET_OUTSIDE` 不进入 patch；目录→文件与文本子文件→目录均能生成正确事实并通过 `git apply --check --reverse`。文件→目录且子文件 oversized 时 patch 有意不包含该子文件，只保留文件事实，不能反向还原完整目录。
- 32 MiB oversized 文件快照使用流式 hash（stdin fd），断言父进程 maxrss 增量小于 16 MiB 且 fd 数不增加超过 2；新增与撤销 ignore 规则的两轮及 aggregate 都不会改变预存文件事实，也不会读取 ignored 内容。
- 非 Git、Git→非 Git、Git→非 Git→Git 的 aggregate 不崩溃且保持不完整；子目录工作根使用 workspace-relative tree；close 失败可诊断并可重试；runtime_home/execution_changes 普通文件返回稳定错误。
- 同一 Attempt 多条 standing 命令只建立一次基线；重试生成独立 Attempt/Artifact；跨重启无基线写 `baseline_lost` incomplete；非 Git 与 patch 上限写明确 limitation。
- `change_set_patch` Artifact 保存文件事实、摘要、baseline、limitations 和 patch hash/size；下载校验会话归属与 hash/size，错误会话/缺失会话拒绝；会话删除清理受管 patch 文件。
- Shell `tool.started` 持久化脱敏 `command_display`；执行关联与退出事实仍由既有 `execution_id`/`tool_call_id`/`execution.exited` 提供。

~~~bash
(cd app/backend && mise exec -- uv run --no-sync pytest -o addopts= -q tests/test_h3_change_set.py tests/test_h3_change_set_lifecycle.py tests/test_h1_execution_values.py --tb=short)
(cd app/backend && mise exec -- uv run --no-sync ruff check src/domain/change_set.py src/execution/change_set.py tests/test_h3_change_set.py tests/test_h1_execution_values.py)
(cd app/backend && mise exec -- uv run --no-sync pytest -o addopts= -q)
mise exec -- python scripts/verify_cross_platform_registry.py
mise exec -- python scripts/check_cross_platform_paths.py
mise exec -- uv run --directory apps/cli --locked --extra dev python ../../scripts/check_internal_architecture.py
mise exec -- python scripts/check_docs.py
~~~

未验证：Windows 实机、submodule 内容归因、跨重启基线的文件内容恢复、所有 Git 转换下的 patch 回放；ignored 路径只做存在性归因，不发生产出。当前实现每次快照对每个 tracked/untracked 非 ignored 文件启动一个 `hash-object`、每个目录构造一次 `mktree`、每个文本变更 entry 执行一次 `diff-tree -p`，成本随工作树/变更数线性增长。最终 patch 有 8 MiB 上限；ls-files/diff 的中间输出仍未单独设置总字节上限。固定 PATH 是 POSIX `/usr/bin:/bin`，Windows 需单独设计。Git filter/hook 已用真实恶意配置验证不被执行。

## 6. 阶段 B 实现

1. `HostChangeSetManager` 在 `HostShellExecutor` 首次 spawn 前调用 `begin`；同一 Run/Attempt 的后续命令复用基线。Run 终态由 `ExecutionLoop` 调用 `finish`、`aggregate` 和持久化；Recorder 只在 Host 关闭且活动 Run 结算完成后由 Coordinator 关闭。
2. 成功、失败、取消、审批拒绝和异常均走同一终态结算；`finish`/持久化失败写 `finalize_failed`，跨重启无基线写 `baseline_lost`，不以空结果冒充没有变化。
3. patch 写入 `runtime_home/change_set_patch/<artifact-id>.patch`（0700 owner 目录、0600 单链接文件）；Artifact 元数据保存 `files`、`summary`、`baseline_kind/digest`、`complete`、`limitations`、`patch_sha256`、`patch_size`、Run/Attempt/Execution/tool_call 关联和逐 Attempt 摘要。下载使用独立授权链，核对 Conversation owner、Run/Attempt/历史 Snapshot、runtime_home 精确映射和 metadata 关联；支持完整与 offset/limit 1–65536 分页，offset=size 返回空页，超出 416，不暴露 scratch tree OID。
4. 读取、分页和删除统一 `dirfd + O_NOFOLLOW`；校验目录/文件 owner、mode、单链接、打开前后身份及 hash/size。Conversation/Workspace 清理复用该安全删除，不直接 unlink；失败保留记录供重试，本阶段不实现全局 GC、自动 commit/rollback、最终 RunTrace 报告视图或前端。
5. 0033 只新增可空 `change_set_metadata`，旧行保持 NULL；[迁移 Runbook](../../runbooks/0033-change-set-patch.md)记录重复升级、部分 DDL、备份恢复与有行降级守卫。生产 revision 仍为 0028。
6. 生产 Shell 白名单、真实模型报告和跨平台准入仍属于后续票，不能以本阶段测试替代。

## 7. 阶段 B2 RunTrace 与编码报告

- RunTrace 的 `commands` 来自 durable `tool.started/completed/failed`，按 run/attempt/execution/tool_call 关联；只使用已持久化的脱敏 `command_display`、退出码与超时/取消/未知/输出限制标志，不重新执行或猜测。
- `change_sets` 来自 `change_set_metadata` 与受管 Artifact，提供可下载 patch artifact_id、complete/limitations、files/summary、patch hash/size、outcome、attempts/history_limitations；不返回临时 tree OID 或 patch 正文。
- 报告仅将明确识别的 pytest、`uv run pytest`、`pnpm/npm test`、vitest、ruff 等测试命令且 `exit_code=0` 列为 verified；失败、非测试、unknown、ChangeSet 不完整、baseline_lost、非 Git、ignored 和无测试证据进入 unverified/limitations。
- 前端只在现有 RunTrace 折叠区增加修改文件、命令退出码、patch 授权链接和 verified/unverified 报告，不改变整体布局或样式系统；模型仍只看到摘要与 ID。


## 8. UI 证据

![H3-S7 B2 RunTrace 编码报告](s7-run-trace.png)

固定场景：1440×1000、light theme、RunTrace 终态折叠区展开；展示修改文件、命令退出码、ChangeSet/patch 的 Attempt/complete/limitations、已验证测试与未验证限制。该报告区是 B2 新增区域，没有可靠的 Before 截图；未用旧页面或伪造数据替代 Before。验证结果：后端全量 893 passed、公共契约 30 passed、前端 Vitest 150 passed、TypeScript typecheck、Ruff、OpenAPI 一致性、文档、跨平台路径和内部架构检查通过。
