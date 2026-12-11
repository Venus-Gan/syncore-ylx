# Issue tracker

当前共享 Issue 事实源是 GitHub Issues，使用 `gh` CLI；创建前先确认目标是 `Venus-Gan/syncore-ylx`。`.scratch/` 只保留历史和个人执行材料，不作为新 Issue 入口。

## 基本操作

- 创建：`gh issue create --title "..." --body "..."`
- 读取：`gh issue view <number> --json number,title,body,labels,comments`
- 列表：`gh issue list --state open`
- 评论：`gh issue comment <number> --body "..."`
- 关闭：先评论说明结果，再 `gh issue close <number>`

Pull Request 不默认纳入分诊队列。技能要求发布或读取 ticket 时都使用上述 GitHub Issue。

## GitLab 迁移约定

未来迁移 GitLab 时先更新本文件为 `glab` 命令，并同步 `agent.local.md` 的个人提示；不要在业务代码或各技能中分别硬编码 GitHub/GitLab。迁移 checklist 必须包含：仓库 URL 验证、既有 Issue 映射、标签映射、分诊启用检查和旧入口关闭。

## Triage 引入提醒

当前不启用 triage、不预建标签。首次满足任一条件时由用户或代理手动引入：

- 第一批真实外部 Issue 需要分诊；
- 未分诊 Issue 累积到 5 个；
- 开始 GitHub → GitLab 迁移；
- 开始接收其他贡献者的 Issue。

启用时检查 `docs/agents/triage-labels.md` 是否存在，再采用默认五类 `needs-triage`、`needs-info`、`ready-for-agent`、`ready-for-human`、`wontfix`；同时更新 AGENTS 的 Agent skills 块和对应平台 labels。创建或迁移 Issue 时对照本节检查是否需要启用，避免依赖记忆。
