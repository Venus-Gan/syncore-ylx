# 07: Expert API 硬切并移除 /profiles

**What to build:** 上线 /api/workbench/experts 的列表/读取/更新能力，Bootstrap、Conversation、Artifact 的 DTO 与前端改用 Workspace/Expert 所有权；删除 /api/workbench/profiles，不保留兼容别名。OpenAPI、TypeScript 生成物、前端调用和测试同批切换；完整 Expert CRUD、WorkspaceExpert 生命周期、RunComposition 和专家团仍不在本 spec 内。

**Blocked by:** 04 — 复制运行数据并验证新 Home 恢复；05 — 普通 Workspace runtime-config 读写切片；06 — 切换备份白名单与恢复链路

**Status:** done

- [ ] /experts 能按新 Expert ID 返回旧用户 Expert，default 配置不在其中；update 保持活动 Run 冲突语义。
- [ ] Bootstrap/Conversation/Artifact 明确返回 Workspace 或 Expert 所有者，不再用 profile_id 推导 Workspace。
- [ ] 旧 /api/workbench/profiles 的所有方法和前端调用均消失，请求返回 404。
- [ ] 普通 Workspace 设置仍走 runtime-config；专家入口不再依赖 /profiles。
- [ ] 工作区归档/删除和 Provider 引用检查使用新所有权，不 JOIN agent_profiles。
- [ ] OpenAPI、TypeScript 生成物一致，前后端测试与浏览器回归通过。
- [ ] 旧表、旧 Home 和旧映射仍保留，删除只在最终出口票执行。
