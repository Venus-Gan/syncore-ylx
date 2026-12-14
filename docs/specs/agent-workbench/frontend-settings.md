# Agent 工作台前端设置与供应商 spec

> 状态：已实现（壳层、设置页、供应商元数据、RunTrace 与会话级 Reasoning 档位；off/low/high 已通过真实矩阵）
> 最后核对：2026-12-11
> 范围：`app/frontend`、`app/backend`、`packages/contracts`，以及 `octop-harness` 适配层
> 关联模块：`agent-workbench`、`contracts`
> 非目标：云端、用户体系、手机布局、费用计价模型、工具/MCP 设置页、权限设置页；Expert 与长期记忆的既有业务语义见 H2 spec

## 0. 当前实现与边界

- `GlobalNav` 统一承载工作台、Expert、长期记忆、Workspace 配置、Provider 和外观；`GlobalTopbar` 提供页面标题、会话搜索、待处理提醒、检查器开关和运行状态。旧“对话/设置”导轨、设置二级导航、全屏设置和宣传式玻璃视觉已移除。
- Provider 使用服务列表与详情编辑器；服务预设锁定协议，自定义服务可选择协议。模型能力、Reasoning 档位和逐字段来源由 Host 与适配层落地，不依赖 Octop 原生档位字段；off/low/high 已通过真实矩阵，见 [ADR-0025](../../adr/0025-reasoning-level-adapter.md)。
- RunTrace 保留运行中吸底、终态汇总上移和历史读取；没有真实费用来源时不渲染金额。
- 保留 `#/settings/*` 路由、Provider/Reasoning/RunTrace 契约和业务行为；重构不改变 Run/Attempt/Snapshot、HITL、所有权或权限语义。
- 桌面验收尺寸为 1024×768、1280×800、1440×900，不实现手机导航。设计事实源为 `design/cloud-redesign/`；React 共享样式为 `app/frontend/src/redesign.css`。

本 spec 只描述当前稳定行为与约束，不再重复改造前的实现盘点和逐项实施顺序；历史方案见[工作台历史](../../history/agent-workbench/README.md)。

## 1. 目标

统一云灵汐的设置、供应商、模型能力和运行轨迹交互，同时保持既有业务契约：

1. 设置页在统一桌面壳内提供 Provider 与外观配置，不叠加第二套设置导航。
2. Provider 使用服务列表与详情编辑器；预设服务简化协议和端点配置，自定义服务保留协议选择。
3. 模型行提供 Reasoning 档位、输入模态、上下文和最大输出；上游缺失值可以应用有来源标记的产品默认值，用户修改不被合并覆盖。
4. 对话内 RunTrace 区分运行中与终态；顶栏只显示当前 Run 状态，没有真实费用来源时不显示金额。
5. 当前视觉采用冷灰蓝、高信息密度和克制边框，不使用宣传 hero、玻璃光斑或装饰性 ambient 背景。

## 3. 目标信息架构

```text
GlobalTopbar：页面标题 / 会话搜索 / 通知 / 检查器 / Run 状态
工作台：GlobalNav + 会话列表 + 消息流 / RunTrace + Composer + 可收起检查器
设置：GlobalNav + Provider / 外观主区（同一桌面壳）
```

只显示已实现的导航项。工具与 MCP、权限与沙箱、快捷键和关于等未实现入口不渲染为死按钮。

## 4. 前端逻辑

### 4.1 壳层与路由

- 用 hash 路由，避免为本地静态构建增加 History fallback：
  - `#/`：对话工作台
  - `#/settings/providers`：模型与供应商
  - `#/settings/appearance`：外观
- `App` 通过 hash 路由与 `popstate` 恢复工作台、设置页及当前分区，支持浏览器前进/后退。
- 进入设置时：
  - 工作区侧栏、检查器、消息流不挂载；
  - GlobalNav 保留并标记当前设置项；不叠加设置二级导航；
  - 顶栏保持页面标题、搜索和全局操作，工作台导航可返回原会话。
- `ProviderSettings` 是统一壳内的页面组件，不使用 portal drawer 或独立设置壳。
- 主题状态继续存 `localStorage`；顶栏主题按钮移除，`#/settings/appearance` 提供明亮/深色切换。

#### 助手身份与专家绑定

- 普通 Workspace 会话不强制绑定专家，界面不得把“未绑定”显示为异常。
- Expert、WorkspaceExpert、RunComposition 与团队编排的所有权和执行语义遵循 [H2 spec](../local-harness/h2-expert-scopes.md)，本 spec 不另建字段或第二套规则。
- 助手普通消息统一显示「云灵汐」；专家名称只在真实的专家会话、参与者或调用关系中展示，不伪造默认专家。
- 历史 Profile 已删除，不再引入 `expert_id` / `expert_team_id` 的未来字段假设；新需求必须先更新对应业务 spec 与契约。

### 4.2 顶栏

- 保留左侧面板开关、右侧检查器开关、通知。
- 移除顶栏模型 chip 和主题按钮。
- 中央显示当前 Run 状态胶囊，不显示费用：
  - 优先活动 Run，否则最近一次终态 Run；
  - 没有 Run 时隐藏胶囊；
  - 文案：`排队中 / 执行中 / 等待确认 / 正在取消 / 已完成 / 失败 / 已取消 / 已中断`；
  - 点击胶囊滚动到对应 RunTrace；只作为定位入口，不承担取消。
- 胶囊使用 `role="status"`，状态变化 `aria-live="polite"`；不逐 token 播报。

### 4.3 会话侧栏

现有 `WorkspaceGroup` 已实现折叠，保留并补足视觉与测试：

- 全部工作区按工作区分组；
- 组头是 22px 的 chevron 命中区，箭头只折叠/展开；
- 工作区名称只切换当前工作区；
- `⋯` 只打开菜单；
- 折叠状态按工作区 ID 持久化；
- 搜索时自动展开匹配结果，但保留原折叠状态，清空搜索后恢复；
- 收起后组头仍显示工作区名、会话数，并显示「已折叠」状态。
- 左下本地信息显示 Workspace、当前对话模型和本地运行时；当前对话模型取当前会话实际选择/正在使用的模型，不取 Workspace 默认模型。

### 4.4 RunTrace 双态

#### 数据来源

- 当前活动 Run：`conversationStore.events`、`reasoning`、`draft`、`snapshot.runs`。
- 历史 Run：新增 trace 读取接口，从 `run_events` 聚合；不依赖 SSE 长连接。
- 历史 reasoning 原文不持久化；历史 trace 只展示工具、审批、产物和状态。reasoning 仅在本次页面会话内实时展示。

#### 阶段机

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Live: run active 且尚无 message.delta
    Live --> Answering: 首个 message.delta
    Answering --> Live: 运行中又出现新的 tool.started / reasoning
    Live --> Settled: run.completed
    Answering --> Settled: run.completed
    Live --> Failed: run.failed / cancelled / interrupted
    Answering --> Failed: run.failed / cancelled / interrupted
    Settled --> [*]
```

#### 布局

- **Live / Answering**：过程默认折叠；LIVE 呼吸灯与当前动作固定在底条，展开后步骤在底条上方滚动，过程块内部最大高度约 `45vh`。流式重渲染不得把用户已展开的过程重新收起。
- 状态条内容：
  - 当前动作：`正在读取 2 个文件` / `正在执行命令` / `思考中` / `等待确认`；
  - 元信息：`9 步 · 6.1s · 3,180 tokens`；
  - 不可得字段整段省略，不补 0；
  - 右侧「过程」入口展开/收起步骤。
- **Settled**：过程默认折叠为一行摘要；状态变成答复上方的汇总条：
  - `✓ 已完成 · 9 步 · 6.1s · 3,180 tokens · 查看过程`；
  - 最终答复在汇总条下方；答复下方显示真实输入/输出 token 与耗时，不可得字段省略。
- 用户向上滚动历史时不强制回到底部；只有用户位于底部附近才跟随新步骤。离开底部后显示「回到最新」。
- 过程文本和状态条使用 `role="status"` 时只播报步骤变更，不播报每个 token。

#### 前端步骤归一化

新增纯函数 `buildRunTrace(events, run, reasoning, draft)`，输出：

```ts
type RunTracePhase = 'idle' | 'live' | 'answering' | 'settled' | 'failed';
type RunTraceStep = {
  id: string;
  kind: 'reasoning' | 'tool' | 'approval' | 'artifact';
  title: string;
  status: 'running' | 'done' | 'failed' | 'waiting';
  detail?: string;
  durationMs?: number;
  seq: number;
};
```

事件映射：

| 事件 | 归一化 |
| --- | --- |
| `message.reasoning` | 合并为 live reasoning 步骤，只保留当前会话 |
| `tool.started` | 新建 running 工具步骤，以 `tool_call_id` 为 key |
| `tool.completed` | 按 `tool_call_id` 完成为 done，写 duration |
| `tool.failed` | 按 `tool_call_id` 完成为 failed，写 error_code/duration |
| `approval.required` | 插入 waiting 审批步骤 |
| `artifact.available` | 插入 done 产物步骤 |
| 终态 Run 事件 | 不再新增步骤，只切 phase |

## 5. Provider 设置页面

### 5.1 页面结构

- 主从布局：左侧服务列表，右侧服务详情；不再是一张长表单。
- 左侧保留已连接服务和唯一「添加 Provider」按钮；预设与自定义不再拆成两个添加入口。
- 详情：
  - 服务头：图标、名称、协议、Base URL、启用开关、更多菜单；
  - 连接卡：API Key 状态、测试连接、更换密钥；
  - 模型区：获取模型与能力、添加模型、模型表；
  - 模型行展开：上下文、最大输出、8 档 Reasoning、输入模态、来源标记。
- 图标必须来自本地资产，不能热链；加载失败回退到首字母块。首批图标：DeepSeek、MiniMax、Kimi、阿里云百炼、智谱、火山方舟、硅基流动；后续服务沿用同一 `icon` key。

### 5.2 预设与协议

- 协议是请求格式，只有三种：`OpenAI Chat Completions`、`OpenAI Responses`、`Anthropic Messages`。
- 服务预设是厂商入口，负责预填：
  - 显示名；
  - 协议；
  - Base URL；
  - 模型列表路径。
- 点击「添加 Provider」后，创建视图顶部以模板网格同时展示「自定义服务」与全部服务预设；切换模板只重建草稿，不保存服务。
- 选择预设后，用户只需填 API Key；协议字段只读并显示 `PRESET` 标记；Base URL 仍可编辑。
- 选择「自定义」后，协议解锁为三选一，URL 与 Key 均由用户填写。
- 预设不得替用户写入 Key；预设不得把服务名当成协议。

### 5.3 模型能力编辑

- 标准 Reasoning 枚举，顺序固定，UI 使用英文：
  `Off / Minimal / Low / Medium / High / XHigh / Max / Ultra`
- 每个模型独立勾选支持档位；默认档必须属于已勾选档位；未勾选任何档位表示该模型不支持 reasoning。
- 输入模态：`Text / Image / Audio / Video`；文本必选。
- 上下文和最大输出允许为空/未知；一旦套用默认值，必须显示 `Default` 来源。
- 来源标记：
  - `Upstream`：上游模型目录返回；
  - `Default`：产品默认值；
  - `Manual`：用户手动修改；
  - `Preset`：服务预设声明（仅限预设能确定的值）。
- 修改任一字段只把该字段来源改成 `Manual`，不把整个模型的其他字段一起改掉。

### 5.4 一键获取模型与能力

点击「获取模型与能力」后：

1. 后端调用现有模型列表端点；
2. 解析模型 ID、显示名、上下文、最大输出、Reasoning 档位、默认档、输入模态；
3. 缺失字段写入产品默认值，并记录来源为 `Default`；
4. 已有模型按字段合并：`Manual` 字段优先，`Discovered/Default` 字段可被新结果更新；
5. 返回每个模型的逐字段来源和 warning；
6. 用户保存前可逐项修改。

建议默认值（集中常量，前端/后端同一份语义）：

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `context_window` | `512000` | 仅缺失时使用，标记 Default |
| `max_output_tokens` | `128000` | 仅缺失时使用，标记 Default |
| `input_modalities` | `["text"]` | 不默认开启图片/音频/视频 |
| `reasoning_levels` | 8 档完整枚举 | 标记 Default，用户可关掉不支持档 |
| `default_reasoning_level` | `medium` | 必须在已选档位内 |

> 说明：默认值是产品兜底，不是上游事实。保存时不得把 `Default` 冒充 `Upstream`。历史 0/空值迁移不自动改成默认值，必须在编辑或重新获取时应用，避免静默改变旧模型预算。

## 6. 后端与契约改造

### 6.1 服务预设

`GET /api/workbench/providers/presets` 返回服务预设：

```json
{
  "id": "deepseek",
  "name": "DeepSeek",
  "protocol": "openai-chat",
  "base_url": "https://api.deepseek.com",
  "models_path": "/models",
  "icon": "deepseek"
}
```

- `ProviderPresetDTO` 包含 `icon: str`；协议枚举固定为上述三种。
- 首批服务预设：DeepSeek、MiniMax、Kimi、阿里云百炼、智谱 GLM、火山方舟、硅基流动。
- 每个 Base URL 必须在实现时用真实端点验证；未验证的厂商不进入预设表，避免“看起来能选、实际不可用”。
- 自定义服务仍走 `ProviderCreate`，协议由用户选择。

### 6.2 ProviderModel 契约

`ProviderModelDTO` 包含：

```ts
reasoning_levels: string[];            // ordered, unique
default_reasoning_level: string | null;
metadata_sources: Record<string, 'preset' | 'discovered' | 'default' | 'manual'>;
```

`thinking: boolean | null` 仅作兼容字段，UI 以 `reasoning_levels` 为准。

数据库迁移 `0013`：

- `provider_models.reasoning_levels` JSON，默认 `[]`；
- `provider_models.default_reasoning_level` String，nullable；
- `provider_models.metadata_sources` JSON，默认 `{}`；
- `agent_profiles.reasoning_level` String，nullable（0015 历史字段；09 已随旧表删除，当前 Expert 使用 `experts.reasoning_level`）；
- `conversations.reasoning_level` String，nullable；
- `runs.reasoning_level` String，nullable；
- 保留 `thinking` 列，旧数据不删除。

校验：

- `reasoning_levels` 只接受标准枚举，保持固定排序并去重；
- `default_reasoning_level` 必须属于 `reasoning_levels`；
- 空数组表示该模型不支持 reasoning；
- 旧 `thinking=true/false` 与新的 levels 同时存在时，以 `reasoning_level` 优先；没有 `reasoning_level` 时继续使用旧 `thinking`。

### 6.3 发现与合并

模型发现与合并遵循以下规则：

- Reasoning 档位读取顺序：`reasoning_levels` → `reasoning_efforts`（数组或对象 key 集）→ `capabilities.reasoning_levels` → `thinking.levels`；
- 默认档读取：`default_reasoning_level` → `default_reasoning_effort` → `reasoning.default`；
- 模态读取 `input_modalities` / `capabilities.input_modalities` / `modalities.input`；
- 缺失字段统一写入默认值并记录 `metadata_sources`；
- `merge_discovered_models()` 逐字段合并，不能因任意一处 manual 就整行冻结。

保存模型时：

- 用户未改字段保持原来源；
- 用户改字段写 `Manual`；
- 清除字段时写 `null`/空并保留来源语义，不自动回填默认值，除非用户点“使用默认值”。

### 6.4 会话/运行级 reasoning

- `PATCH /api/workbench/conversations/{id}/model` 增加 `reasoning_level: string | null`；
- `ConversationDTO`、`ExpertDTO`、`RunDTO` 增加 `reasoning_level`；
- 活动 Run 中禁止改 level，保持现有 409 语义；
- 空值回退模型默认档，再回退到旧 `thinking`；
- 运行快照和 `RuntimeRequest` 增加 `reasoning_level`。

### 6.5 运行时 Reasoning 映射

Octop 1.0.14 原生只接受 `thinking: bool | None`。当前由 Host 的受控 adapter 完成三协议 Reasoning 映射与独立 Runtime 配置，不使用全局 monkey patch；决策和实测范围见 [ADR-0025](../../adr/0025-reasoning-level-adapter.md)。

- OpenAI Chat / Responses：映射 reasoning effort 的 wire 字段。
- Anthropic Messages：映射 thinking budget / effort。
- DeepSeek 等 OpenAI 兼容服务：按协议映射 thinking type 与 reasoning effort。
- 对话只展示模型声明支持的档位；未知档位明确拒绝，不静默降级为布尔值。

### 6.6 RunTrace 读取

历史轨迹接口：

```http
GET /api/workbench/runs/{run_id}/trace
```

响应：

```ts
type RunTraceDTO = {
  run_id: string;
  status: RunStatus;
  usage: UsageDTO | null;
  started_at: string;
  ended_at: string | null;
  steps: Array<{
    id: string;
    seq: number;
    kind: 'tool' | 'approval' | 'artifact' | 'run';
    title: string;
    status: 'running' | 'done' | 'failed' | 'waiting';
    tool_call_id?: string;
    duration_ms?: number;
    detail?: string;
  }>;
};
```

- 数据来自 `run_events`，按 seq 排序；
- 工具事件按 `tool_call_id` 合并 started/completed/failed；
- `message.delta` / `message.reasoning` 不入库，不返回；
- 不存在的 Run 返回 404，历史 Run 不允许伪造实时步骤；
- 前端在选中会话或刷新快照后，对最近 Run 拉取 trace；活动 Run 优先使用实时 events。

### 6.7 费用

当前 `UsageDTO` 只有 token，没有价格表或 cost 字段。本切片不实现费用：

- 顶栏胶囊只显示状态；
- 检查器只有在拿到真实费用字段时才展示金额；拿不到或无法计算时，费用行整行不渲染，不显示“费用未知”占位；
- 不得用 token 乘一个猜测单价生成费用。
- 设计稿和实现中的用量行只显示真实 token；没有真实费用字段时，费用部分整段不渲染，也不出现“费用未知”占位。

## 7. API 与生成物变更

| 接口/契约 | 变更 | 兼容性 |
| --- | --- | --- |
| `GET /providers/presets` | 返回服务预设，新增 `icon` | 语义变化；本地单用户，前后端同版发布 |
| `ProviderModelDTO` | 增加 `reasoning_levels`、`default_reasoning_level`、`metadata_sources` | 可选增量，旧客户端忽略 |
| `GET /providers` / `POST` / `PATCH` | 按新字段读写 | OpenAPI/TS 重生成 |
| `POST /providers/discover-models` | 返回默认值与逐字段来源 | 可选增量 |
| `PATCH /conversations/{id}/model` | 增加 `reasoning_level` | 可选增量；旧字段保留 |
| `ConversationDTO` / `ExpertDTO` / `RunDTO` | 增加 `reasoning_level` | 可选增量 |
| `GET /runs/{id}/trace` | 新增 | additive |
| `RunEvent` | 不改事件类型 | 无变化 |

必须运行：

- `cd app/backend && uv run python scripts/export_openapi.py` 或项目约定的快照生成命令；
- `pnpm generate:contracts`；
- OpenAPI 与 TS 生成物 diff 审查。

## 8. 失败与兜底矩阵

| 场景 | UI 行为 |
| --- | --- |
| 模型列表请求失败 | 保留已保存模型，显示后端错误；允许手动添加模型 ID |
| 上游不返回 context/max | 写入默认值，标记 Default，显示“请确认” |
| 上游不返回 Reasoning | 默认 8 档 + Medium，标记 Default |
| 上游不返回模态 | 仅 Text，标记 Default；不默认开启图片 |
| 用户手动改字段 | 该字段标记 Manual，其他字段保持原来源 |
| 模型能力未知 | 不显示虚假徽标；显示“未标注”，输入区按 Text 处理 |
| 当前 level 不在模型支持列表 | 回退模型默认档；活动 Run 保持原快照，不串改 |
| RunTrace 读取失败/无历史 | 显示状态胶囊与最终答复，过程折叠为“过程不可用” |
| 历史 reasoning 不存在 | 历史 trace 不伪造思考文本；只展示工具/审批/产物 |
| 费用无数据 | 不显示金额，不估算 |
| 图标加载失败 | 显示首字母块，不影响选择与保存 |

## 9. 测试

### 前端

- 路由：`#/settings/providers` 在统一桌面壳内显示 Provider 页面；全局导航保持可用，浏览器后退恢复。
- 侧栏：全部工作区分组、chevron 折叠、持久化、搜索自动展开后恢复。
- 顶栏：无模型 chip/主题图标；状态胶囊随运行状态切换；无 Run 时隐藏。
- Provider：服务预设锁定协议并填 URL；自定义解锁协议；图标回退。
- 模型：8 档英文枚举、默认档必须合法、逐字段 Manual/Default/Upstream 标记、默认值填充、手动修改不被 merge 覆盖。
- RunTrace：live/answering/settled/failed 阶段；状态条贴底；开始答复后汇总条上移；无 tokens/时长时省略；历史 trace 读取。
- 主题：外观页切换并持久化；顶栏不再有重复入口。

### 后端

- 0013 迁移：空库、旧库升级、重复执行、回滚；旧 `thinking` 保留。
- 服务预设接口：语义、图标 key、协议枚举、URL 校验。
- 发现：字段别名、默认值、来源标记、逐字段 merge、manual 保护。
- 校验：非法 level、default 不在 levels、空 levels。
- 会话模型更新：reasoning_level 合法性、活动 Run 409。
- trace：run_events 聚合、工具 started/completed 合并、历史不返回 reasoning/delta、404。
- 运行时（gate 通过后）：三协议按 level 生成请求字段，未知 level 拒绝而不是静默降级。

### 契约与 E2E

- OpenAPI 快照与 TS 生成物一致。
- Playwright：统一设置路由与全局导航、预设填 Key、获取并保存模型、输入区显示可用 level、RunTrace live→settled、刷新后 trace 仍在、侧栏折叠。
- 不测费用，除非价格来源落地。

## 10. 维护与变更要求

- 修改 Reasoning 映射时，先更新 ADR-0025 对应约束，并重跑三协议针对性测试与真实矩阵。
- 修改 Provider、Conversation 或 Run DTO 时，以 FastAPI/Pydantic 为事实源，更新 OpenAPI 和 TypeScript 生成物。
- 修改壳层、设置路由或 RunTrace 时，保持全局导航和桌面窗口行为，按 §9 选择回归；不得以旧导轨、全屏设置或玻璃视觉作为当前设计依据。
- 模块历史记录具体变更；当前实现与未验证范围以[项目当前状态](../../status.md)为准。

## 11. 验收标准

- 从任意对话进入任一设置页，全局导航保持可用且当前项明确；返回对话后恢复原会话，不出现重复设置导航。
- 顶栏提供页面标题、会话搜索、通知、检查器开关和运行状态；没有模型 chip、没有重复主题图标。
- 助手不显示具名专家；未绑定专家/专家团的会话是一等状态，界面不提示“请选择专家”。
- 全部工作区下可按工作区折叠；折叠状态刷新后保留；搜索时匹配结果自动展开。
- 选择服务预设后只填 API Key 即可保存；协议只读；URL 可改；自定义服务才出现协议选择。
- 一键获取后，缺失元数据有默认值且标记 Default；用户改一个字段只改该字段来源。
- 模型支持 8 档 Reasoning 的完整枚举；对话只展示该模型勾选的档位；默认档合法。
- 运行中状态条贴底且始终可见；开始答复后状态汇总条在答复上方；历史 Run 可读 trace，reasoning 不伪造。
- 后端不存在“UI 显示 8 档、运行时仍发 bool”的假实现；gate 未通过时明确阻塞而非静默降级。
- 全局导航只显示已实现的工作台、Expert、长期记忆、Workspace 配置、模型与供应商、外观与交互，不出现未实现的空白入口。
- 左下本地信息显示当前对话模型；检查器无真实费用来源时整行不展示费用，不出现假金额或“费用未知”占位。

## 12. 待决与风险

- Reasoning 映射由 Host 受控 adapter 实现，不等待 Octop 原生档位字段，也不使用全局 monkey patch；剩余实测范围见 [ADR-0025](../../adr/0025-reasoning-level-adapter.md)。
- 默认 512K/128K 是产品兜底，不是上游事实；需确认它不会绕过现有 `application_*` 安全预算。建议运行时只用已确认或 Manual 值，Default 仅作为 UI 元数据；若要参与运行时，必须单独评审。
- 历史 reasoning 不持久化；如果要求刷新后仍看到思考原文，需要新增持久化与敏感内容策略，目前不在本 spec。
- 费用没有价格表；不实现金额，避免猜测。
- 服务预设的官方 Base URL 与图标授权必须在实现时逐项核对；未验证的厂商不进入预设表。
