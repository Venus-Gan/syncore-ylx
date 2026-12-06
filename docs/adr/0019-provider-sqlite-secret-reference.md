# ADR-0019：Provider 配置进入 Host SQLite

> ID：ADR-0019
> 状态：accepted
> 范围：agent-workbench
> 日期：2026-12-06
> Supersedes：ADR-0014
> Superseded by：无

## 背景与问题

ADR-0014 建立了三协议、模型发现与手工覆盖机制，但以 providers.yaml 为权威源，使 Provider 与 Conversation 引用缺少同事务约束。需要保留配置能力并把权威数据迁入 Host SQLite。

## 决策

1. ProviderAccount 与模型元数据的权威存储为 Host SQLite；YAML/JSON 仅作为显式导入导出格式。
2. 保留 openai-chat、openai-responses、anthropic-messages 三协议模型；协议可用性以 octop 实测为准，不把 UI 选项当作能力证明。
3. 元数据合并优先级仍为手工覆盖 > 上游发现 > 预设；未知 context、max_output 或 capability 显示 unknown。
4. 应用安全预算可以保守限制上下文/输出，但不得冒充模型真实上限。
5. Provider 仅保存 secret_ref；密钥使用 OS Keychain、显式受限文件回退或开发期 Env，不进入 DB、导出、普通 DTO、日志或事件。
6. 模型选择属于 Conversation/Run；Provider 是独立全局资源，不并入 Workspace RuntimeConfig。
7. 迁移先校验与备份 YAML、去重并建立外键/引用，再切换读取；验证所有 Provider/Conversation 后才停止读取旧文件。

## 备选方案

- 继续 YAML 权威源：人类可读，但事务、外键和并发更新较弱。
- 每 Provider 独立 JSON：便于单文件导入，却使列表、引用与并发管理分散。
- 仅静态预设或仅上游发现：分别无法覆盖自定义服务或可靠能力元数据。

## 后果

- 需要数据库迁移、导入导出兼容、引用检查、脱敏与密钥回退测试。
- 模型发现和连接测试必须限制超时、响应大小、重定向和错误内容。
- 0012 已完成 SQLite 权威迁移、一次性 YAML 导入和 SecretStore 分离；YAML/JSON 仅保留导入导出角色。

## 当前架构落点

当前 providers.py 使用 Host SQLite 权威表，secret_store.py 提供 OS Keychain、显式受限文件回退与开发 Env；runtime_adapter.py 经 SecretStore 解析实际密钥。数据根见 ADR-0018，领域关系见 ADR-0017。

## 验证与复审

覆盖三协议 mock/Octop 集成、旧配置迁移、外键引用、未知元数据、密钥序列化扫描和失败脱敏。新增协议或上游标准时复审兼容组。
