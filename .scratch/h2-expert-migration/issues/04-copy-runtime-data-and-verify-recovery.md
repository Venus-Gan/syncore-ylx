# 04: 复制运行数据并验证新 Home 恢复

**What to build:** 为每个新 Expert 建立 `experts/<expert-id>`，为每个 Workspace 建立 workspace runtime 目录；从旧 `agents/<profile-id>` 复制 checkpoint、memory 和必要运行状态，校验文件数、内容 hash、SQLite 完整性和可解析性。运行时解析切到新 Home/namespace，旧数据保留。每类 scope 至少一个历史 Run 用 fake runtime 恢复，验证隔离。

**Blocked by:** 03 — 重写历史所有者、Artifact 归属与 Run 运行身份

**Status:** done

- [ ] Expert 与 Workspace 新 Home 均创建在受控数据根内，旧 Home 原样保留。
- [ ] 复制前后文件数、内容 hash、checkpoint/memory SQLite 完整性一致；失败时不覆盖旧数据。
- [ ] default 沿用原 runtime_id/namespace；用户 Expert 使用新 runtime_id 和对应新 namespace。
- [ ] 普通 Workspace、Expert 直属各至少一个历史 Run 在新 Home 下可恢复/继续。
- [ ] 不同 Expert、Expert 与 Workspace 之间不能读到彼此 checkpoint/memory。
- [ ] 旧 Home 不再被新运行路径读取，但删除留到最终出口票。
- [ ] Runtime、迁移、删除回归通过；文档记录新目录与恢复边界。
