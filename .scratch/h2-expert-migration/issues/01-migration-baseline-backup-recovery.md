# 01: 建立迁移前基线、备份与恢复闸门

**What to build:** 在停写窗口内，运维者可按 Runbook 记录迁移前 schema、各表行数、Profile/Workspace/Conversation/Run/Artifact 关系和 Agent Home 目录 hash，使用现有备份 seam 备份 Host DB 与显式 checkpoint DB，并在临时目录完成恢复验证。任何缺表、缺映射、hash 不一致或恢复失败都必须阻止迁移，不自动回滚。

**Blocked by:** None (can start immediately)

**Status:** done

- [ ] 基线报告覆盖 Workspace、Profile（含 kind）、Conversation、Run、Artifact、消息/A2UI 与 Agent Home 的文件数/hash。
- [ ] 备份 manifest 记录 schema 版本、必需表计数、runtime_id 映射与 checkpoint 覆盖边界。
- [ ] 备份能在临时目录恢复，integrity_check、foreign_key_check 通过，历史消息/Run/Artifact 可读。
- [ ] 缺表、hash 不符、伪造 manifest 或恢复失败时明确失败并保留原库。
- [ ] Runbook 写明停写、活动 Run 处理、失败停止、人工恢复入口和不可自动回滚。
- [ ] 本票不改变运行行为、HTTP 契约、数据库 schema 或前端。
