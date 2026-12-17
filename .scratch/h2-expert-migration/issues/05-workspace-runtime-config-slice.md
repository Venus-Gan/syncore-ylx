# 05: 普通 Workspace runtime-config 读写切片

**What to build:** 普通 Workspace 的默认提示词、Provider/模型、thinking/reasoning 与 revision 通过 GET/PATCH runtime-config API 读写；现有设置入口切到该 API，default 配置不再出现在专家列表，Expert API 不暴露该记录。新 Run 使用 WorkspaceRuntimeConfig，历史快照不变。

**Blocked by:** 04 — 复制运行数据并验证新 Home 恢复

**Status:** done

- [ ] GET 返回当前 Workspace 的 runtime config；PATCH 可更新允许字段并递增 revision。
- [ ] 设置页修改后新 Run 使用新配置；历史 Run 的 ExecutionSnapshot/配置不变。
- [ ] default 记录不出现在 experts 或侧栏专家列表，Expert API 不返回 Workspace runtime config。
- [ ] 活动 Run 阻止 material change；归档 Workspace 的读写按现有冲突语义拒绝。
- [ ] Provider 引用检查覆盖 WorkspaceRuntimeConfig，删除仍被引用的 Provider 被拒绝。
- [ ] 前端、API、Store、迁移回归通过；OpenAPI 与生成类型同步。
- [ ] 不保留通过 /profiles 修改普通 Workspace 配置的路径。
