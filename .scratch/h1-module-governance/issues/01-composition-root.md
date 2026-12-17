# 01: H1-G1 显式 composition root 与 Runtime 依赖方向

**What to build:** RunCoordinator 只依赖调用方拥有的 Runtime port；OctopRuntime 的 Provider、观测等协作者全部由进程入口显式装配，构造缺少依赖会明确失败，不再隐式创建 Store、SecretStore 或执行数据库迁移，现有 Run 行为保持不变。

**Blocked by:** None (can start immediately)

**Status:** done

- [ ] Coordinator 不再导入具体 RuntimeAdapter，既有 fake 与 Octop 集成路径均通过。
- [ ] OctopRuntime 构造依赖全部由 composition root 注入，缺失依赖时给出明确错误。
- [ ] 构造 Runtime 不会隐式修改数据库或创建凭据存储，并有稳定回归测试。
- [ ] 后端全量、真实 mock Octop、Runtime 隔离、Ruff、现有边界与生成一致性检查通过。
- [ ] 模块 overview 的直接依赖与验证入口已同步，未改 API、DB、工具白名单或专家模型。
