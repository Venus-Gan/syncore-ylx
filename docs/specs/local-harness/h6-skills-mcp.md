# H6 Spec：Skills、MCP 与统一能力依赖

> 阶段：H6  
> 状态：accepted；未实施  
> 共同规范：[模块设计](../../architecture/module-design.md)、[执行模型](execution-model.md)  
> 前置：H1–H5 的所有权、ExecutionSnapshot、执行、内容与事件契约稳定  
> 非目标：平台市场实现、自动依赖安装、模型自行扩大工具面

## 1. 对象与所有权

### 1.1 不可变包与可变绑定分离

```text
SkillPackage
  id / source / description / publisher / created_at

SkillVersion（不可变）
  skill_id / version / declaration_digest / content_digest
  immutable_root / compatibility / created_at

SkillInstallation / DependencyBinding（可变）
  owner_kind / owner_id / skill_version_id
  enabled / approved_digest / granted_policy / created_at / updated_at
```

- enabled、授权、作用域和策略不属于 SkillVersion；同一版本可被多个专家共享并分别启停。
- ExpertRevision 保存 SkillRequirement 或固定引用，不复制可变目录。
- 不同 WorkspaceExpert/Invocation 可使用不同 SkillVersion，不强制整个团队使用全局最新版本。
- 内容修改形成新 SkillVersion/digest，不在原版本上原地覆盖。

McpServerConfig 仍按 Host/Workspace/Expert 记录 owner_kind/owner_id、transport、command/args/cwd、url、env_refs/header_refs、enabled、declaration_digest 与超时。secret_ref 只在连接 adapter 内解析，DTO 不含明文。

### 1.2 依赖模型

```text
CapabilityRequirement
  id / requester / capability_kind / capability_id
  version_constraint / required / purpose / compatibility

DependencyBinding
  requirement_id / owner_kind / owner_id
  implementation_id / version / allowed_tools / policy / secret_ref?

ResolvedCapabilities
  per-participant bindings / package versions / digests / tool generation / policy

ReadinessReport
  ready | degraded | needs_setup
  missing / conflicts / unauthorized / incompatible / optional omissions
```

Requirement 是“需要什么”，Binding 是“此作用域允许用什么”，ResolvedCapabilities 是“本 Attempt 实际用什么”。三者不得合并为一个配置字段。

## 2. DependencyResolver

### 2.1 输入与输出

输入：定义与 revision、参与者、DependencyBinding、不可变包、平台兼容性、Workspace 权限上限和可选 PackageSource 的已验证元数据。

输出：每个参与者独立的 ResolvedCapabilities、ReadinessReport、可行动设置项与 dependency_generation。

调用方只提交需求并接收结果，不需要了解求解、下载、验签、存储或 MCP 工具发现细节。

### 2.2 确定性求解

1. 校验 requester、owner、包身份、digest、必需/可选和平台约束。
2. 从已固定的 Expert/Team revision 与 lock 开始，按参与者分别求解，不以全局最新版本覆盖。
3. 对依赖图拓扑排序；循环依赖返回 dependency_cycle，不能无限递归。
4. 版本范围无交集返回 dependency_conflict，并列出冲突路径。
5. 检查 Workspace 权限上限、工具 allowlist、secret 绑定和 Run opt-in；只能收紧。
6. 本地可解析时禁止访问市场。缺失、主动安装或检查更新时才调用 PackageSource。
7. 新解析结果作为不可变代次原子发布，旧代次继续服务旧 Attempt。

## 3. Readiness 与 SetupRequest

### 3.1 Readiness

- ready：全部必需依赖已安装、绑定、授权并可用。
- needs_setup：必需依赖缺失、未审查、未授权或不兼容，不能以完整能力运行。
- degraded：只缺可选能力且用户明确接受，省略项进入 RunComposition/ExecutionSnapshot。

安装定义不等于 ready，下载完成不等于已授权，授权完成也不等于外部服务一定健康。

### 3.2 SetupRequest 状态

```text
pending_review → approved → installing → ready
      │             │           ├─→ failed
      │             │           └─→ cancelled
      ├─→ rejected
      └─→ cancelled
```

- 审查卡展示包身份、版本、digest、发布者、来源、完整传递依赖、脚本/指令、进程/URL/网络、secret 和用途。
- 下载安装、作用域能力授权、secret 授权和 Run 执行授权分别处理。
- approved 只表示允许开始安装，不表示依赖已经 ready。
- 下载、验签、校验、安装和工具代次激活原子化；失败或取消不暴露半套包或工具。
- 必需依赖预检与中途设置后的 Attempt 行为遵循[执行模型](execution-model.md)。

## 4. Skills 加载、执行与删除

- catalog 只含必要名称/描述，完整指令按需加载；压缩后按保留历史恢复目录。
- 工作区声明只有 digest 匹配已授权版本才加载，修改后形成新代次并重新审查。
- 文档指令与脚本分开，脚本进入 ExecutionBackend；不因位于 SKILL.md 旁就获得 Host 权限。
- 不自动 pip/npx install。依赖使用锁定清单、ToolchainGrant 与受控安装流程，网络默认关闭。
- RunAttempt 固化 skill_id、version、declaration_digest 与内容代次。
- 卸载只解除活跃 Binding；只有无活跃引用且历史/备份保留策略允许时才 GC 内容。历史 Attempt 元数据永久保留，若内容已按策略清理，不得宣称仍可完整重放。

## 5. MCP 连接与工具代次

- 每次请求显式 mcp_servers 或受控默认列表；未 opt-in 时不暴露工具。
- 公共工具名采用稳定 mcp__<server>__<tool>，wire 调用使用 raw name；按参与者解析 allowlist。
- 工具发现失败保留已验证旧代；名称冲突回滚整个新代，不产生半套工具。
- startup/call/close/reconnect 均有超时和取消，替换前等待旧连接与 pending work 清理。
- 只有配置、digest、secret_ref、owner 与策略完全一致时才复用连接，否则隔离。
- 未配置、未安装、未授权、digest 待审查、缺少凭据、连接失败与 tool 缺失分别映射 readiness/error。
- 断线后的写操作不自动重放；401 进入 needs-auth，OAuth 使用 state/PKCE、回环回调与凭据轮换。
- resources 按需读取，instructions 标记为不可信文本；输出有大小与模态限制。

## 6. PackageSource 与市场边界

本地 DependencyResolver 不依赖远程目录或账号。PackageSource 是可选 adapter，市场详细包格式、来源信任、商业授权和错误目录见[平台暂停目标设计](../../architecture/marketplace-capability-distribution.md)。

本地至少区分：not_installed、no_compatible_version、approval_required/rejected、dependency_conflict、dependency_cycle、platform_incompatible、signature_invalid、digest_mismatch、source_unreachable、install_failed 和 cancelled。不得静默换源或把网络故障变成已有本地能力失效。

## 7. 验收与追踪

- LH-DEP-001：不可变版本与可变绑定分离，多专家共享/分版本和启停语义正确。
- LH-DEP-002：求解覆盖循环、冲突、缺失、权限、平台与原子代次。
- LH-DEP-003：必需/可选依赖、拒绝、降级、设置失败/取消和新 Attempt 行为一致。
- LH-SKILL-001：digest、按需加载、压缩恢复、脚本沙箱、卸载与保留策略通过。
- LH-MCP-001：stdio/HTTP、tools/resources、secret、重连、取消、删除、OAuth 与写不重放通过。
- LH-OFFLINE-001：市场未实现或不可达时，已有本地能力完全离线可用。
