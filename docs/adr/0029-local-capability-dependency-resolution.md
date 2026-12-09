# ADR-0029：本地能力依赖统一解析并保持市场外置

> ID：ADR-0029  
> 状态：accepted  
> 范围：agent-workbench、integration、未来 marketplace  
> 日期：2026-12-09  
> Supersedes：无  
> Superseded by：无

## 背景与问题

Expert 和 Team 不只是提示词，还可能依赖 Skill、MCP、Connector 与其他 Expert。若只针对 MCP 设计缺失处理，后续仍会出现 Skill 未安装、团队成员未就绪、依赖版本冲突和市场不可达等平行机制。

同时，Skill 若按专家复制可变目录，会造成版本升级、删除和历史重放困难；若每次运行都连接市场，则会把本地 Harness 的可用性绑定到网络和平台服务。需要把本地依赖解析与未来的包分发渠道分开。

## 决策

### 1. 统一依赖声明、绑定、解析与 readiness

1. CapabilityRequirement 声明 Expert、Team 或 Skill 所需的逻辑能力、版本约束、必需或可选属性及用途。
2. DependencyBinding 把需求绑定到某个作用域内的具体 SkillVersion、MCP server/tool 子集、Expert 或其他实现。
3. DependencyResolver 只根据本地定义、绑定、授权和策略生成 ReadinessReport 与 ResolvedRunCapabilities。
4. 专家或团队定义可以先安装，但区分为 ready、degraded 和 needs_setup。必需依赖未满足时不得以完整能力运行。
5. 可选降级必须由用户明确确认，并记录到 RunComposition；不得静默忽略成员、Skill、MCP 或 tool。

### 2. Skill 使用共享不可变版本

1. SkillPackage 是稳定身份，SkillVersion 是不可变内容版本，至少具有 ID、version、declaration_digest、来源和内容校验信息。
2. ExpertRevision 保存 SkillRequirement 或解析后的版本引用，不复制一份可变 Skill 目录。
3. 多个 Expert 可以共享同一 SkillVersion；不同 WorkspaceExpert 或 Invocation 可以使用不同版本，不把团队摊平为全局最新工具集。
4. 只有显式同步才升级已有实例的依赖引用。digest 改变表示需要重新审查的内容代次。
5. Skill 指令和脚本分别审查；脚本与依赖仍进入统一 ExecutionBackend 和 SandboxPolicy，不自动安装依赖。

### 3. 设置流程与执行快照分离

1. 必需依赖在 Run 前预检；可选依赖可以延迟到实际使用时显示设置请求。
2. 设置卡展示包身份、版本、digest、发布者、来源、传递依赖、权限和用途。MCP 还需展示进程、URL、网络和凭据范围。
3. 下载安装、作用域能力授权、secret 授权和本次 Run 执行授权是不同决定，不能合并为一个“已信任”开关。
4. 设置期间保留原任务；完成后按 ADR-0028 创建新 RunAttempt，原 Attempt 与工具代次不变。
5. 不自动 pip/npx install，不在失败时静默换源，不激活半套依赖或半代工具。

### 4. 包来源是可选 adapter，不是本地运行条件

1. 本地 DependencyResolver 不依赖远程目录、账号或市场 API。
2. 本地依赖完整且具有已验证版本与授权时，可以直接离线运行，不在每次 Run 前检查市场。
3. 只有缺失依赖、主动安装或检查更新时，才调用可选 PackageSource/MarketSource adapter。
4. 来源授权、下载审查和商业 entitlement 分属未来分发层；本地核心只接收已经验证和授权的不可变包及绑定。
5. 市场未配置、不可用或平台阶段未开放时，本地已有能力不受影响；缺失依赖则以明确的 needs_setup 或 unavailable 呈现。
6. 平台市场的包格式、来源信任和错误目录见[平台能力分发目标设计](../architecture/marketplace-capability-distribution.md)，该文档暂停实施，不属于当前 Host 能力承诺。

## 备选方案

- **每个 Expert 持有独立可变 Skill 副本**：浪费存储且无法稳定升级和重放，因此放弃。
- **分别为 Skill、MCP、Team 编写缺失处理**：会产生不一致的 UI、错误和恢复语义，因此统一依赖模型。
- **安装市场专家时无条件自动安装全部依赖**：扩大网络和代码执行风险，因此必须显式审查。
- **每次 Run 连接市场验证依赖**：破坏离线可用性并增加延迟，因此放弃。
- **把团队所有成员依赖合并为一套版本**：会造成不必要的版本冲突和权限扩大，因此按参与者解析。

## 后果

- H6 需要先交付本地 SkillVersion、依赖解析、readiness、设置和授权矩阵，而不是仅打开 Octop 的目录扫描或 MCP 开关。
- 未来 marketplace 可以实现薄包、依赖锁和离线 bundle，但不得反向改变本地 Run 的离线语义。
- 包存储、签名验证、下载和市场账号不属于当前本地实现；当前只保留清晰 port 和错误边界。
- 工具、权限、secret、日志和 RunTrace 都需要携带解析代次与依赖来源，便于审计。
- 当前没有 Skills/MCP/市场实现，本决策不表示这些能力已经可用。

## 当前架构落点

- 本地执行组合见[ADR-0028](0028-workspace-run-composition-and-memory.md)。
- Skills、MCP 与专家团阶段见[项目路线图](../roadmap.md)。
- 平台分发目标见[市场能力分发设计](../architecture/marketplace-capability-distribution.md)，当前暂停。
- 当前模块与信任边界见[本地 Harness 架构](../architecture/local-harness.md)。

## 验证与复审

1. 本地缺失必需或可选 Skill/MCP 时，readiness、设置卡、拒绝和降级行为可区分。
2. 多 Expert 引用同一 SkillVersion 时不复制内容，不同成员使用不同版本时不串工具或权限。
3. digest 改变、依赖冲突、安装取消和失败不会激活部分内容或改变旧 Attempt。
4. 市场未实现、未配置或不可达时，已有本地 Expert、Team、Skill 和 MCP 仍可离线执行。
5. 设置完成后的新 Attempt 能继续原用户意图，并保留完整审查与授权证据。
6. 平台市场上线前复审包签名、来源信任、商业授权与迁移契约，但不修改本地离线不变量。
