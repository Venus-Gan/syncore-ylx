# ADR-0014：模型服务采用预设、发现与手工元数据三层配置

> ID：ADR-0014  
> 状态：superseded
> 范围：agent-workbench  
> 日期：2026-12-04  
> Supersedes：无  
> Superseded by：[ADR-0019](0019-provider-sqlite-secret-reference.md)

## 背景与问题

当前工作台只从 `OPENAI_BASE_URL`、`OPENAI_MODEL_NAME` 和 `OPENAI_API_KEY` 读取模型配置，启动时还会用环境变量覆盖数据库中的 `AgentProfile.model`。这无法满足本地工作台的产品需求：

- 用户应能在应用内配置模型服务；
- 常见厂商应尽量做到只填 API Key；
- 必须支持自定义模型服务；
- 填入 Key 和 URL 后应能获取上游模型列表；
- 上游通常只返回模型 ID，不一定返回上下文窗口、最大输出或思考等级，必须允许手工补全；
- 密钥不能进入数据库、普通配置、前端响应或日志。

DSH 已提供 OpenAI Chat、OpenAI Responses 和 Anthropic Messages 三类协议适配，以及模型发现和元数据接口；ZCode 提供了手工模型元数据与推理等级配置。本文借用的是协议边界和配置模型，不复制其具体实现。

## 决策

### 1. Provider 目录

Provider 配置是全局资源，不放在每个 AgentProfile 内。配置文件位于数据根，例如 `~/.syncore-ylx/providers.yaml`，内置预设随应用分发，用户配置覆盖预设。

Provider 记录至少包含：

```text
id, display_name, protocol
base_url, models_path
auth_type, auth_header
default_headers
enabled
```

`protocol` 只允许以下三项：

```text
openai-chat          OpenAI Chat Completions，兼容 OpenAI-compatible 服务
openai-responses     OpenAI Responses
anthropic-messages   Anthropic Messages
```

“OpenAI-compatible”不是独立协议，而是使用 `openai-chat` 的一类服务。自定义 Provider 必须明确选择三项协议之一，不做自动探测。

三项协议分别定义：

| 协议 | 请求形态 | 默认模型列表 | 认证 |
|---|---|---|---|
| `openai-chat` | Chat Completions | `/v1/models` | Bearer |
| `openai-responses` | Responses | `/v1/models` | Bearer |
| `anthropic-messages` | Messages | `/v1/models` | `x-api-key` + `anthropic-version` |

协议差异由 Provider 预设和适配器处理，不把厂商名写进业务分支。

### 2. 模型元数据

模型属于 Provider，AgentProfile 只保存 `provider_id + model_id`。模型记录至少包含：

```text
id, display_name
context_window
max_output_tokens
input_modalities
reasoning (supported, levels, default, mapping)
metadata_source (preset | discovered | manual)
fetched_at
```

合并优先级固定为：

```text
手工覆盖 > 上游发现 > Provider 预设默认值
```

重新获取模型时必须保留用户的手工覆盖，不能用发现结果覆盖人工修正。

### 3. 模型发现

模型发现由后端发起，不让浏览器直接请求上游：

```text
POST /api/providers/discover-models
```

请求包含 Base URL、协议、一次性 API Key、模型列表路径和额外 Header；响应返回候选模型和警告。发现请求只在用户点击“获取模型”时执行，不能自动保存，也不能把 Key 回显给前端。

发现逻辑按协议选择路径和认证方式；如果某个上游不支持 `/models`，返回可见的“需要手工填写”提示，而不是伪造空列表。

安全约束：

- 只允许 `http` 和 `https`；
- 限制超时、响应大小和重定向；
- 错误信息必须脱敏，不包含 Key；
- 自定义 URL 允许访问本机服务，但必须在界面说明其风险；
- 发现失败时允许手工输入模型 ID 和元数据。

### 4. 密钥存储

优先级为：

1. 系统凭据库（Windows Credential Manager、macOS Keychain、Linux Secret Service）；
2. 不可用时的 `~/.syncore-ylx/credentials`，权限 `0600`，并在界面明确提示；
3. 开发期 `.env`，仅用于本地开发。

密钥不写入 `providers.yaml`、SQLite、Agent workspace、日志、SSE 或普通 API 响应。Provider 配置只保存密钥引用，不保存密钥值。

### 5. v1 边界

v1 的协议范围固定为上述三项：

- DeepSeek 预设使用 `openai-chat`；
- OpenAI 提供 `openai-chat` 和 `openai-responses` 两个预设；
- Anthropic 使用 `anthropic-messages`；
- 自定义 Provider 可以选择三项协议之一；
- 获取模型列表；
- 手工补全上下文窗口、最大输出和输入模态；
- Profile 选择 Provider + 模型；
- 启动时不再用环境变量覆盖已有数据库配置。

当前 Octop 运行时已经有 `openai` 和 `anthropic` 的基础适配；`openai-responses` 需要单独验证或补充适配器。**协议支持是运行时能力，不是 UI 选项**：在适配器没有完成前，不得把 Responses 显示成可用协议。

v1 不开放温度、Top P、最大输出等运行时参数；思考只开放 octop-harness 能证明生效的布尔 `thinking`（自动/开启/关闭），不伪造 low/medium/high 强度。

## 备选方案

- **只支持 OpenAI-compatible**：实现最省事，但无法覆盖 Anthropic Messages 和 OpenAI Responses，也浪费 DSH 已验证的协议能力，否决。
- **继续只使用环境变量**：用户无法在应用内配置，且启动覆盖数据库，否决。
- **把 Provider 配置放进 AgentProfile**：会导致同一服务被重复配置，密钥和模型元数据难以复用，否决。
- **浏览器直接请求上游模型列表**：受 CORS 影响，且 Key 会经过前端网络层，否决。
- **发现后自动保存全部模型**：会把上游的临时、不可用或重复模型写入配置，否决。
- **把密钥和 Provider 一起存进 JSON**：简单但违反最小暴露原则，否决。
- **自动探测协议**：错误率和安全边界都不可控，改为用户显式选择协议，否决自动探测。

## 后果

- 用户可以用同一个 Provider 服务多个专家，模型元数据只需维护一份。
- 需要新增 Provider/模型配置 API、前端设置页、后端发现代理和元数据合并逻辑。
- 需要为三种协议分别建立请求适配、模型发现和安全测试；OpenAI Responses 的实现成本高于前两项。
- 上游发现不完整会成为常态，手工元数据是正式能力，不是降级补丁。
- 需要决定系统凭据库依赖和 Linux 无 Secret Service 时的回退体验。

## 当前架构落点

- 当前 [config.py](../../app/backend/src/config.py) 只有 `OPENAI_*` 环境变量；目标改为 Provider/模型配置。
- 当前 [runtime_adapter.py](../../app/backend/src/runtime_adapter.py) 固定 Provider ID 和默认模型；目标改为从 `AgentRuntimeSpec` 读取，并按协议选择适配器。
- [providers.py](../../app/backend/src/providers.py) 已实现 Provider 配置仓储、模型发现、凭据引用与专家绑定校验。
- [Provider 路由](../../app/backend/src/api/routes/providers.py) 已提供 Provider CRUD、密钥只写、模型发现和 Profile 绑定接口；配置写 `providers.yaml`，密钥写权限为 `0600` 的 `credentials.json`。
- [runtime_adapter.py](../../app/backend/src/runtime_adapter.py) 已按三协议映射到 octop-harness `ProviderConfig`。
- [ProviderSettings.tsx](../../app/frontend/src/features/provider/ProviderSettings.tsx) 已接入 Provider 列表、表单、模型目录和密钥只写，不再展示或绑定默认专家。
- [ModelPicker.tsx](../../app/frontend/src/features/provider/ModelPicker.tsx) 在主对话输入区消费全局 Provider/模型表，并写入隐藏默认专家的模型与 thinking；专家级模型子集留给后续专家管理。
- Bootstrap 已返回全局 Provider/模型表，主对话无需先进入设置页即可切换模型。
- [store.py](../../app/backend/src/store.py) 创建默认专家时播种 `model`，启动不再覆盖已有值。
- 专家与 Profile 的关系见 [ADR-0013](0013-workspace-profile-agent-home.md)。
- 数据根与凭据位置见 [ADR-0012](0012-local-data-root.md)。

## 验证与复审

实施后至少验证：

- 三种协议各自能完成一次真实调用和一次模型发现；
- `openai-chat` 覆盖 DeepSeek 和至少一个自定义兼容服务；
- `openai-responses` 在适配器未完成时不可选，完成后通过同一组回归测试；
- `anthropic-messages` 的认证头和版本头正确，模型发现失败可手工补全；
- 空库启动时从预设/环境播种一次，重启不覆盖用户配置；
- 填 Key 和 URL 后能获取模型列表，401、404、超时、非 JSON 响应有可见错误；
- 重新获取模型不会覆盖手工元数据；
- 密钥不出现在 API 响应、SSE、日志、SQLite 和普通配置文件；
- 自定义 URL 的协议、重定向、超时和响应大小限制生效。

当新的 Provider 协议、模型发现标准或推理参数进入运行时后，复审本决策并补充兼容性测试。
