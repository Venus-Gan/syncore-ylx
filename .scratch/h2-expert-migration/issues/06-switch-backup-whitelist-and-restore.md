# 06: 切换备份白名单与恢复链路

**What to build:** 备份工具的必需表白名单从 agent_profiles 切到 experts、workspace_runtime_configs 及新的所有权/映射表，manifest 统计新表和历史 Run 状态；恢复演练覆盖迁移后的 Conversation/Run/Artifact 和 runtime_id。旧表即使仍在库中只作为普通随库文件保留，不再被白名单要求。

**Blocked by:** 04 — 复制运行数据并验证新 Home 恢复

**Status:** done

- [ ] 新库备份要求 experts、workspace_runtime_configs、conversations、runs、messages、run_events 等新表存在。
- [ ] manifest 记录新表计数、所有权/runtime_id 映射摘要和 checkpoint 覆盖边界。
- [ ] 在迁移后的旧库上备份并在临时目录恢复，历史消息/Run/Artifact 与所有者可读。
- [ ] 缺少新表、manifest/hash 不一致、外键错误时失败关闭。
- [ ] 备份和恢复不再查询或依赖 agent_profiles 作为必需表。
- [ ] 备份、恢复、迁移测试和 Runbook 更新；覆盖 memory/Artifact 限制保持不变。
