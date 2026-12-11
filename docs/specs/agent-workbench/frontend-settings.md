# Agent 工作台前端设置与供应商改造 spec

> 状态：已实现（壳层、设置页、供应商元数据、RunTrace 与会话级 Reasoning 档位；off/low/high 已通过真实矩阵）
> 最后核对：2026-12-11
> 范围：`app/frontend`、`app/backend`、`packages/contracts`，以及 `octop-harness` 适配层
> 关联模块：`agent-workbench`、`contracts`
> 非目标：云端、用户体系、手机布局、费用计价模型、工具/MCP 设置页、权限设置页；Expert 与长期记忆的既有业务语义见 H2 spec

## 0. 实现进度（2026-12-08）

已落地：

- 云灵汐全局导航、统一 `#/settings/*` 路由、工作台顶栏与外观页。
- 顶栏移除模型 chip / 主题按钮，中央只显示当前 Run 状态；模型仍在输入区和设置页。
- 服务预设（含本地厂商图标）、预设锁定协议、自定义协议入口、模型目录图标回退。
- `ProviderModel` 的 Reasoning 档位、默认档、逐字段来源；0013 迁移；发现默认值与逐字段合并；设置页模型编辑。
- `RunTrace` 双态组件：运行中吸底、终态汇总上移；历史 trace 读取接口。
- 费用无来源时完全不渲染；不再出现假的“费用未知”占位。

仍待完成：

- 对话级 `reasoning_level` 选择与 Runtime 请求映射已由 Host 的受控 adapter 落地；不依赖 Octop 原生档位字段，off/low/high 已通过真实矩阵。详见 [ADR-0025](../../adr/0025-reasoning-level-adapter.md)。
- Provider 页面已按左侧服务列表、右侧详情/编辑器的主从布局落地；「添加 Provider」在同一个创建视图展示自定义与全部服务模板，选择模板后在右侧修改字段。
- 工具/MCP、权限、快捷键、专家/专家团不在本切片。

## 0.1 2026-12-11 云灵汐整体壳层修订

- `GlobalNav` 统一承载工作台、Expert、长期记忆、Workspace 配置、Provider 和外观；`GlobalTopbar` 提供页面标题、会话搜索、待处理提醒、检查器开关和运行状态。
- 设置页仍在统一桌面壳内，不再使用“对话/设置”一级导轨、设置二级导航或全屏设置布局；会话列表仅在工作台和 Expert 直属会话流程中呈现。
- 保留既有 hash 路由、Provider/Reasoning/RunTrace 契约和业务行为；重构不改变 Run/Attempt/Snapshot、HITL、所有权或权限语义。
- 桌面验收尺寸为 1024×768、1280×800、1440×900；不实现手机导航或 390px 手机布局。
- 设计事实源为 `design/cloud-redesign/` 的 8 个页面、共享 token 与组件；React 侧共享样式为 `app/frontend/src/redesign.css`。

下文原切片的“一级导轨、全屏设置、设置二级导航、玻璃视觉”描述仅用于解释当时改造背景；当前壳层以本节为准。

## 1. 目标

这次改造只解决五类问题，不重做产品视觉：

1. 把「设置」从对话上的 Provider 弹窗提升为独立全屏路由，进入设置后工作区、会话侧栏和检查器退出视图。
2. 左侧增加唯一的「对话 / 设置」导轨；设置固定在左下角。设置页也保留可收起二级导航的开关。
3. Provider 设置改成“服务列表 + 详情”的主从页面：预设服务只填协议、Base URL 和模型列表路径，用户只需填 Key；自定义服务才需要选择协议。
4. 模型能力下沉到模型行：8 档 Reasoning、输入模态、上下文、最大输出；一键获取上游元数据，缺失时写入默认值并标记来源，用户可改。
5. 对话内增加双态 `RunTrace`：运行中状态条贴底，开始答复后状态上移成汇总条；顶栏只显示当前 Run 状态，不显示费用。

2026-12-11 整体 redesign 后，视觉采用冷灰蓝、高信息密度、明确主操作和克制边框；不再使用宣传 hero、玻璃光斑或装饰性 ambient 背景。

## 2. 当前实现盘点

### 2.1 改造前前端盘点（2026-12-08）

- [App.tsx](../../../app/frontend/src/app/App.tsx) 没有路由，使用 `providerSettingsOpen: boolean` 控制 Provider 弹窗；设置不是独立页面。
- [ProviderSettings.tsx](../../../app/frontend/src/features/provider/ProviderSettings.tsx) 通过 portal 渲染抽屉，背后工作区仍然可见。
- [ProviderForm.tsx](../../../app/frontend/src/features/provider/ProviderForm.tsx) 已经有协议选择、Base URL、API Key、模型发现和模型目录，但预设是协议预设且没有服务品牌图标。
- [ModelEditor.tsx](../../../app/frontend/src/features/provider/ModelEditor.tsx) 已有 `context_window`、`max_output_tokens`、`thinking: boolean` 和 `input_modalities`；没有 8 档 Reasoning，也没有逐字段来源。
- [GlobalTopbar.tsx](../../../app/frontend/src/app/GlobalTopbar.tsx) 仍显示模型 chip 和主题按钮，中央是运行时标语。
- [ConversationStream.tsx](../../../app/frontend/src/features/conversation/ConversationStream.tsx) 只渲染 reasoning 文本、正文和等待模型响应；没有步骤、当前动作、耗时/tokens 状态条。
- [Sidebar.tsx](../../../app/frontend/src/app/Sidebar.tsx) 与 [WorkspaceGroup.tsx](../../../app/frontend/src/features/workspace/WorkspaceGroup.tsx) 已支持按工作区分组、chevron 折叠、折叠持久化和搜索时自动展开；当前缺口主要是 affordance 不够明显。
- `events` 只保存在 [conversationStore.ts](../../../app/frontend/src/app/conversationStore.ts) 的当前会话内存中；快照恢复不会重新加载历史 trace。
- 样式已有明确的玻璃 token：`--glass-strong`、`--glass-light`、`--glass-blur: 22px`、`--shadow`。

### 2.2 后端与契约

- [providers.py](../../../app/backend/src/providers.py) 的 `PRESETS` 只有 DeepSeek、OpenAI Chat、OpenAI Responses、Anthropic 四项，其中后三项本质是协议；它不能表达“MiniMax / Kimi / 通义 / 智谱”等服务预设。
- [schemas.py](../../../app/backend/src/schemas.py) 的 `ProviderModelDTO` 只有 `thinking: bool | None`；`metadata_source` 是模型级单值（`preset | discovered | manual`）。
- [db_models.py](../../../app/backend/src/db_models.py) 的 `provider_models` 明确注释“0/null/空列表表示上游未提供，不使用伪造默认值”；这与本次“缺失时给默认值并标记来源”的要求冲突，需要显式改政策。
- `_discovered_model()` 只解析上下文、最大输出、模态和 bool thinking；没有 Reasoning 档位，也没有逐字段来源。
- [runtime_adapter.py](../../../app/backend/src/runtime_adapter.py) 的 `_model_config()` 把 `thinking` 传给 Octop；`RuntimeRequest`、`ConversationRecord`、`RunRecord` 也仍是 bool。
- `octop-harness==1.0.14` 的 `ModelConfig` 只有 `thinking: bool | None`，没有 reasoning level / effort 字段。**这是 8 档 Reasoning 的硬阻塞**，不能只改 UI 和数据库就假装生效。
- [schemas.py](../../../app/backend/src/schemas.py) 的 `UsageDTO` 只有 token 字段，`RunDTO` 没有 cost。当前后端没有可用计价来源；费用不能在没有价格表的情况下伪造。
- `run_events` 表已持久化，[coordinator.py](../../../app/backend/src/coordinator.py) 只排除 `message.delta` 和 `message.reasoning`；工具、审批、产物和 Run 生命周期事件可回读。前端目前没有 trace 读取接口。
- `GET /api/workbench/runs/{run_id}/events` 是 SSE 长连接，不是给历史 trace 读取的稳定快照接口。

## 3. 目标信息架构

```text
Topbar
├── 左栏开关（常驻）
├── 品牌 / 面包屑
├── 当前 Run 状态胶囊（只显示状态）
└── 检查器开关 / 通知

工作台
├── 56px 一级导轨：对话 / 设置（设置贴底）
├── 会话侧栏：全部工作区 → 按工作区分组 → 可折叠
├── 主对话：消息流 + RunTrace + Composer
└── 检查器：产物 / 文件 / 运行 / 计划

设置（全屏路由）
├── 一级导轨：设置 active
├── 设置导航：模型与供应商 / 外观（本切片启用）
└── 主区：Provider 主从页面
```

本切片只启用 `模型与供应商` 和 `外观`。工具与 MCP、权限与沙箱、快捷键、关于等入口在未实现前不渲染，避免死按钮。

## 4. 前端逻辑

### 4.1 壳层与路由

- 用 hash 路由，避免为本地静态构建增加 History fallback：
  - `#/`：对话工作台
  - `#/settings/providers`：模型与供应商
  - `#/settings/appearance`：外观
- `App` 新增 `activeView: 'workbench' | 'settings'` 和 `settingsSection`；监听 `hashchange` 和 `popstate`，浏览器前进/后退可恢复。
- 进入设置时：
  - 工作区侧栏、检查器、消息流不挂载；
  - 一级导轨保留，设置项 active；
  - 设置二级导航显示；左栏开关控制设置导航的显隐；
  - 顶栏显示「返回对话」。
- 删除 `providerSettingsOpen` 弹窗路径；`ProviderSettings` 从 portal drawer 重构为页面组件。
- 主题状态继续存 `localStorage`；顶栏主题按钮移除，`#/settings/appearance` 提供明亮/深色切换。

#### 助手身份与专家绑定

- 本切片不实现专家、专家团及其管理页面；设计稿不得出现具名专家、专家头像、专家 chip 或专家选择器。
- 助手消息统一显示「云灵汐」，Composer 明示本地 Harness 普通对话；不显示具名专家、专家角色或模型名片。会话侧栏只显示状态、时间和 token，不显示专家名。
- 普通 Workspace 的运行时配置不是用户可选择或管理的 Expert；不得把 WRC 当作专家功能展示。
- 对话的专家绑定从模型层开始就是可选的，未来使用 `expert_id` / `expert_team_id` 两个 nullable 字段：
  - 两者都为 null：不绑定专家，正常对话；
  - 只设置 `expert_id`：绑定单个专家；
  - 只设置 `expert_team_id`：绑定专家团；
  - 两者不能同时设置。
- 本切片不新增这两个字段和选择器，只固定语义与 UI 约束，避免后续把“不绑定”当成异常状态。
- 专家/专家团落地后，入口应放在会话级，可随时清空；未绑定时不得自动回填默认专家。
- Composer 占位、空状态和错误文案不得出现“专家”作为默认路径；当前输入区只展示普通对话提示。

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

保留 `GET /api/workbench/providers/presets`，但语义从“协议预设”改为“服务预设”：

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

- `ProviderPresetDTO` 增加 `icon: str`；协议枚举不变。
- 首批服务预设：DeepSeek、MiniMax、Kimi、阿里云百炼、智谱 GLM、火山方舟、硅基流动。
- 每个 Base URL 必须在实现时用真实端点验证；未验证的厂商不进入预设表，避免“看起来能选、实际不可用”。
- 自定义服务仍走 `ProviderCreate`，协议由用户选择。

### 6.2 ProviderModel 契约

`ProviderModelDTO` 增加：

```ts
reasoning_levels: string[];            // ordered, unique
default_reasoning_level: string | null;
metadata_sources: Record<string, 'preset' | 'discovered' | 'default' | 'manual'>;
```

保留 `thinking: boolean | null` 作为兼容字段，但新 UI 以 `reasoning_levels` 为准。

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

扩展 `_discovered_model()`：

- Reasoning 档位读取顺序：`reasoning_levels` → `reasoning_efforts`（数组或对象 key 集）→ `capabilities.reasoning_levels` → `thinking.levels`；
- 默认档读取：`default_reasoning_level` → `default_reasoning_effort` → `reasoning.default`；
- 模态读取 `input_modalities` / `capabilities.input_modalities` / `modalities.input`；
- 缺失字段统一写入默认值并记录 `metadata_sources`；
- `merge_discovered_models()` 改为逐字段合并，不能因为任意一处 manual 就整行冻结。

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

### 6.5 运行时阻塞项（P0）

**当前 `octop-harness==1.0.14` 只接受 `thinking: bool | None`，无法把 8 档 Reasoning 下发到模型请求。**

实现前必须先完成一个运行时 spike，三选一：

1. 升级 `octop-harness` 到提供 reasoning level/effort 的版本；
2. 在本地适配层扩展 `ModelConfig` 和 Provider 请求映射（需要上游代码或可注入的 provider options）；
3. 在 Octop 上游增加字段与三协议映射。

三协议至少要有明确映射：

- OpenAI Chat / Responses：reasoning effort 的 wire 字段；
- Anthropic Messages：thinking budget / effort；
- DeepSeek 等 OpenAI 兼容服务：thinking type 与 reasoning effort 的组合。

**在 spike 通过前，不允许把 8 档选择器接到真实对话。** 可以先把 Provider 元数据与设置页做好，但对话级 level 选择必须 gated。

### 6.6 RunTrace 读取

新增：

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

## 10. 实施顺序

1. **S0 运行时 gate**：验证/扩展 `octop-harness` 的 reasoning level 支持；产出结论和 ADR/升级说明。未通过前不做对话级 8 档选择。
2. **S1 契约与数据**：0013 迁移、DTO、服务预设、发现默认值与来源、OpenAPI/TS 生成。
3. **S2 壳层与设置路由**：导轨、`#/settings/*`、全屏设置、外观页、顶栏清理、侧栏 affordance。
4. **S3 Provider 页面**：主从列表/详情、预设/自定义、图标资产、模型表。
5. **S4 模型能力**：8 档编辑、模态、默认/Manual/Upstream、保存校验。
6. **S5 会话级 level**：Composer 选择器、Expert/Conversation/Run 快照、Runtime 请求。（依赖 S0/S1）
7. **S6 RunTrace 与顶栏状态**：trace 接口、双态组件、历史回读。
8. **S7 验证与文档**：单测、契约、E2E、模块 overview/history、变更记录。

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

- **已解决**：Octop 1.0.14 缺少原生档位字段，已改由 Host 的受控 adapter 完成三协议映射和独立 Runtime 配置，不再等待上游；不采用全局 monkey patch。决策与剩余实测范围见 [ADR-0025](../../adr/0025-reasoning-level-adapter.md)。
- 默认 512K/128K 是产品兜底，不是上游事实；需确认它不会绕过现有 `application_*` 安全预算。建议运行时只用已确认或 Manual 值，Default 仅作为 UI 元数据；若要参与运行时，必须单独评审。
- 历史 reasoning 不持久化；如果要求刷新后仍看到思考原文，需要新增持久化与敏感内容策略，目前不在本 spec。
- 费用没有价格表；不实现金额，避免猜测。
- 服务预设的官方 Base URL 与图标授权必须在实现时逐项核对；未验证的厂商不进入预设表。
