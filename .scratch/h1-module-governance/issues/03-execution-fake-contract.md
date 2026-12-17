# 03: H1 执行值对象与 FakeExecutionBackend 契约

**What to build:** 定义不可变 RuntimeScope、SandboxPolicy、ExecutionSnapshot 子视图和 ExecutionBackend/ExecutionHandle 调用方 port，并用 FakeExecutionBackend 打通启动、输出、退出、取消、超时与未知结果的完整契约；真实 Shell 与 bwrap 仍不开放。

**Blocked by:** 02 H1-G2 Run 领域状态与安全策略抽离

**Status:** done

- [ ] RuntimeScope 使用稳定 Workspace/WorkspaceExpert/Expert 身份，受控解析路径并派生正确 memory namespace。
- [ ] ExecutionRequest 带 attempt_id，policy 只有一个权威来源，policy_hash 可进入 config/action hash。
- [ ] Fake 与契约测试覆盖启动、stdout/stderr、退出、取消、超时、未知结果和资源结算。
- [ ] danger_full_access 仅是显式风险模式，不能由模型提权；未新增 Host ExecutionBackend。
- [ ] bash/execute 未进入 ALLOWED_TOOL_NAMES，未实现真实 bwrap，模块文档与验证入口已同步。
