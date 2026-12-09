# 市场能力分发目标设计

> 文档性质：平台阶段目标设计  
> 当前状态：**暂停实施**  
> 适用范围：未来 services/marketplace、专家/团队/技能/连接器分发与本地安装器  
> 非目标：当前本地 Host 的市场 API、账号、支付、远程控制或自动安装能力

## 1. 定位与边界

本文记录已经确定但暂不实施的市场分发约定，避免未来平台设计反向破坏本地 Harness。当前本地依赖解析与离线不变量以[ADR-0029](../adr/0029-local-capability-dependency-resolution.md)为准，本文不是市场已实现的证明。

市场只负责包目录、来源、分发和可选商业授权。本地 DependencyResolver 负责安装后的绑定、作用域授权、readiness 和 Run 快照；本地依赖完整时不需要连接市场。

## 2. 包与版本

### 2.1 ExpertPackage

专家定义包包含：

- 不可变 package_id、版本、发布者、许可证、签名和来源；
- 名称、简介、标签、图标、示例任务与多语言展示信息；
- 系统提示词、工作方法、输出约束、开场引导和任务模板；
- 模型能力要求与默认值，不包含本地 Provider ID 或密钥；
- Host、操作系统、沙箱等兼容性要求；
- Skill、MCP/Connector 等 CapabilityRequirement；
- 可选 Eval 与展示素材。

TeamDefinition 采用同样的不可变发布原则，但保存团长、成员 ExpertRequirement、SOP、预算和团队级依赖，不复制成员 Expert 的可变定义。

### 2.2 Manifest 与 lock

- manifest 表达依赖 ID、兼容版本范围、必需或可选属性、用途和权限需求。
- lock 保存本次发布实际验证过的精确版本与 digest。
- 本地安装后生成带市场来源和 package_digest 的本地定义；后续本地修改产生新 revision。
- 既有 WorkspaceExpert/WorkspaceTeam 只有显式同步才解析新 revision 和新依赖组合。

### 2.3 薄包与离线 bundle

普通市场下载使用薄包，只包含定义、素材、需求、lock 和签名。依赖经用户审查后分别下载并进入共享不可变版本库。

离线或企业分发可以把精确依赖包组成 bundle。bundle 只是传输载体，安装后仍按 ID、版本和 digest 去重，不在每个 Expert Home 内复制 Skill 或 MCP。

专家专属 Skill 也拥有独立 skill_id、version 和 digest，可以与专家共同发布，但不失去独立审查和版本身份。

## 3. 包中不得包含的内容

- API Key、OAuth token、Cookie 或真实连接凭据；
- Expert Home、memory、checkpoint、Conversation、Run 或浏览器登录态；
- 本机绝对路径、本地 Provider 实例 ID 或本地 secret_ref；
- 未声明的自动安装脚本或可执行程序；
- WorkspaceExpert/WorkspaceTeam 的本地覆盖配置和授权结果。

需要执行代码的能力归入独立 Skill/MCP 包，不以“专家只是提示词包”为由夹带代码。

## 4. 来源与授权分层

未来 MarketSource adapter 负责目录、下载、签名、账号和许可证。以下来源或授权不得混为一个布尔值：

1. 来源授权：允许访问并信任某个市场源、发布者或签名链。
2. 下载与安装授权：用户批准具体版本及完整传递依赖。
3. 运行能力授权：允许特定 Expert/Workspace 使用指定 Skill、tool 或 resource。
4. 凭据授权：允许连接适配器使用特定 secret_ref。
5. Run 执行授权：本次 composition 的 opt-in、SandboxPolicy 和工具审批。
6. 商业授权：付费、许可证或 entitlement，与安全审查无关。

同名同版本不等于同一内容。备用源和镜像必须显式建立信任，不因主源超时静默切换。

## 5. 按需解析流程

1. 本地解析依赖；已经满足时不访问市场。
2. 缺失依赖、主动安装或检查更新时，由用户触发市场解析。
3. 检查来源是否配置、启用和可连接，再查询兼容版本与完整依赖闭包。
4. 展示包身份、发布者、签名、版本变化、权限、传递依赖、用途和商业授权要求。
5. 用户批准后执行下载、验签、digest 校验和原子安装。
6. 安装不等于授权；按作用域配置绑定后重新计算 Expert/Team readiness。
7. 原任务需要继续时，按 ADR-0028 创建新 RunAttempt。

下载失败或取消时清理临时产物，不激活部分包、部分成员或半代 MCP 工具。

## 6. 错误目录

| 稳定错误 | 语义 |
| --- | --- |
| not_installed | 本地没有依赖，可安装或导入 |
| no_compatible_version | 没有满足 Host、OS 或版本约束的包 |
| market_not_configured / market_disabled | 市场源未配置或功能被策略关闭 |
| source_unreachable | DNS、TLS、超时、网络或远端服务不可用 |
| authentication_required | 需要登录市场 |
| entitlement_required | 需要购买或有效许可证 |
| approval_required / approval_rejected | 等待审查或用户明确拒绝 |
| signature_invalid / digest_mismatch | 供应链校验失败，必须停止安装 |
| dependency_conflict | 传递依赖无法形成兼容解析 |
| platform_incompatible | 当前 OS、架构或 Host 能力不满足 |
| install_failed / cancelled | 下载或安装失败/取消，不得留下已激活半成品 |

错误映射不得暴露 token、签名私钥、secret 或内部路径。重试只针对明确的可重试来源错误，不重放外部写操作。

## 7. 离线与更新

- 已安装且已授权的本地依赖不因市场断网、停运或账号变化而自动失效。
- 付费内容的离线使用期限属于未来商业策略，必须显式定义，不能通过网络故障隐式实现。
- 更新检查由用户或明确的计划任务触发，不在每次 Run 前执行。
- 本地已有 Attempt 永久使用原依赖快照；更新只影响显式同步后的新 composition。

## 8. 当前不实施

- 不创建市场服务、数据库、HTTP API、账号、支付或远程控制面。
- 不生成市场 TypeScript/OpenAPI 契约，不开放前端市场入口作为当前功能。
- 不自动下载、安装或升级专家、团队、Skill、MCP。
- 不把本文列为 H1–H8 的完成证据；市场上线仍属于平台阶段独立评审。
