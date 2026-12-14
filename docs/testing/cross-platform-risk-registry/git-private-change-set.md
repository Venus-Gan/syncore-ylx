# Git 私有 ChangeSet 快照

ChangeSet 在 Linux Host 上调用真实 Git，复制用户 index 到 runtime Home，使用 `GIT_INDEX_FILE`、`GIT_OBJECT_DIRECTORY` 和只读 alternate 对象库；不写用户 index、objects、refs 或工作树。测试使用临时真实仓库验证 staged/unstaged 脏基线、untracked、rename、binary、oversized、symlink 目标文本、非 Git、多 Attempt 和 runtime_home 内嵌排除，并检查快照前后仓库状态与文件 mtime 不变。路径必须为 UTF-8 POSIX 相对路径；非 UTF-8、越界、反斜杠和 scratch symlink 失败关闭。Windows 的 Git 路径、权限位和 symlink 语义尚未实机验证；nested repo/submodule 只记 limitation，不递归归因。参见 [H3 规范](../../specs/local-harness/h3-execution-sandbox.md)。
