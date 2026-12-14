# H3-S7 阶段 A：私有 ChangeSet 捕获与 unified diff

> 状态：阶段 A 已实现；尚未接入 RunTrace、Artifact、API 或最终编码报告。
> 事实源：Issue #14、[H3 Spec §2.5、§7](../../specs/local-harness/h3-execution-sandbox.md)、[ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)。

## 1. 范围与接缝

本阶段只新增 Host 内部 ChangeSet 捕获器，不注册 Agent 工具、不修改生产 Shell 白名单、不写数据库/RunEvent，也不自动 commit、checkout、reset 或 rollback。

| 接缝 | 行为 |
| --- | --- |
| [ChangeSetRecorder.begin](../../../app/backend/src/execution/change_set.py) | 审批后、首次 spawn 前抓写前当前工作树；返回不可持久化的进程内基线凭据 |
| ChangeSetRecorder.finish | 执行结束后抓写后树，生成一个 Attempt 的持久文件列表、摘要、内容 hash 与 patch |
| ChangeSetRecorder.aggregate | 用 Run 的首个 Attempt 基线对比最后 after，同时保留每个 Attempt 的 delta |
| [ChangeSet 领域值](../../../app/backend/src/domain/change_set.py) | 只持有可持久事实；不包含 scratch tree OID、路径或 Git 进程对象 |

阶段 B 才负责在 RunTrace/Artifact 层消费这些值；本阶段返回的 `ChangeSetBaseline` 不能跨进程恢复，Host 崩溃时没有 ChangeSet 结果属于明确未完成，不能猜测为完整。

## 2. 私有 Git 快照

- 工作根必须位于 Git 仓库内；非 Git 工作区仍可执行，但结果固定为 `baseline_kind=unavailable`、`complete=false`、`limitations=("non_git_workspace",)`，不伪造文件或 patch。
- 仅复制用户 index 内容到 `runtime_home/execution_changes/<recorder-id>/seed-index`，再为每棵树使用独占 `GIT_INDEX_FILE`。所有新 blob/tree 写入同一 scratch 下的私有 `GIT_OBJECT_DIRECTORY`；仓库 objects 只作为 `GIT_ALTERNATE_OBJECT_DIRECTORIES` 读取。
- Git 子进程不继承宿主环境：只给最小 `HOME`、`PATH`、locale 和只读选项，并禁用 fsmonitor、untracked cache、split index、sparse checkout。用户 index、objects、refs、HEAD 与工作树均不由 ChangeSet 写入。
- 基线是当前工作树而不是 HEAD。已有但未改的脏文件不会进入 ChangeSet；已有且被修改的文件表达 dirty-before→after。untracked 非 ignored 文件进入树；ignored 文件无法通过 Git 树归因，因此所有 Git ChangeSet 都声明 `ignored_shell_writes`。
- 使用 `git add --all` 把 tracked 与 untracked（非 ignored）写入私有 index，再 `write-tree`。如果 runtime_home 位于工作根内，整个 runtime_home 以字面量 pathspec 排除，避免 scratch 自身污染快照。
- 每次快照保留 `ls-tree -r -z` 的 SHA-256 `baseline_digest`；最终 ChangeSet 不保存 tree OID，也不要求调用方以后还能访问 scratch。
- scratch 目录必须为 Host 私有；runtime_home 或 `execution_changes` 的 symlink、非目录和索引复制失败均失败关闭。`close()` 只删除本 Recorder 的独占目录。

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

- 比较使用私有基线树与 after 树的 raw/numstat，并启用 rename 检测；新增、删除、修改、rename 与类型变化均有稳定状态。
- `patch` 是只包含文本、非 oversized 文件的 unified diff；binary/oversized 不出现在 patch 中，避免把二进制处理成伪文本。patch 可对 after 工作树执行 `git apply --check --reverse`。
- `patch_sha256` 是完整 patch 字节的 SHA-256；`ChangeSet.summary` 从文件事实确定性汇总，不使用模型说明。
- 非 UTF-8 路径、工作根外路径、反斜杠/非规范化路径、未知 diff 状态和 Git 输出异常均返回稳定 `ChangeSetError.code`，不会返回部分 ChangeSet。
- submodule gitlink 只记录 `submodule_unattributed` limitation，不递归进入 nested repo/submodule；ignored 写入同样不能被声称为完整归因。

## 4. 多 Attempt

`ChangeSetRecorder` 以一个 Run 为生命周期；每个 Attempt 调用 begin/finish，保存自己的 delta。`aggregate(run_id)` 使用首个 Attempt 的基线与最后一个 after 生成累计 ChangeSet，并保留每个 Attempt 的 ChangeSet 作为中间证据。首个基线缺失/非 Git 时累计结果也保持 `complete=false` 和 `non_git_workspace`。

当前不持久化 Recorder 状态，也不做跨重启恢复；这属于阶段 B 的 Run/Artifact 生命周期。

## 5. 验证证据

[真实临时仓库测试](../../../app/backend/tests/test_h3_change_set.py) 覆盖：

- staged 与 unstaged 脏基线、untracked、ignored、rename、binary、oversized、类型变化与 symlink 内容不跟随。
- 用户在测试前后 index、objects、refs 与工作树内容/mtime 不变；patch 可反向校验；scratch 0700 且 close 后清空。
- 非 Git 结果不创建 scratch；多 Attempt 的独立 delta 与首基线累计；重复 finish 失败关闭。
- runtime_home 位于工作根时的排除；scratch symlink、非 UTF-8 路径的稳定错误码。

~~~bash
(cd app/backend && mise exec -- uv run --no-sync pytest -o addopts= -q tests/test_h3_change_set.py --tb=short)
(cd app/backend && mise exec -- uv run --no-sync ruff check src/domain/change_set.py src/execution/change_set.py tests/test_h3_change_set.py)
mise exec -- python scripts/verify_cross_platform_registry.py
~~~

未验证：Windows 实机、submodule 内容归因、Git filter/hook 对快照的影响、跨重启基线恢复、超大仓库的 Git 输出上限。忽略文件只声明 limitation，不声称覆盖。

## 6. 阶段 B 接缝

1. Run 准入后创建 Recorder；审批通过、首次 spawn 前调用 `begin(run_id, attempt_id, execution_id)`。
2. 执行终止并拿到真实退出事实后调用 `finish(baseline)`。失败要作为明确 ChangeSet 错误处理，不能以空结果冒充没有变化。
3. 把 `files`、`summary`、`patch`、`patch_sha256`、`baseline_digest`、`complete`、`limitations` 持久化为 Host 受管 `change_set_patch` Artifact，再在 RunTrace 关联同一 run/attempt/execution/tool_call；模型只拿摘要、限制和 ID，不拿 scratch 路径。
4. Run 结束时调用 `aggregate` 生成累计证据，随后 `close()` 清理 scratch；删除生命周期沿用 Artifact/Run 的既有授权与清理，不在本阶段实现全局 GC。
5. 生产 Shell 白名单、真实模型报告和跨平台准入仍属于后续票，不能以本阶段测试替代。