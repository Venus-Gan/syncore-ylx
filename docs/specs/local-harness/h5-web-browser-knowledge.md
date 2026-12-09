# H5 Spec：Web、Browser、附件与本地知识

> 阶段：H5
> 状态：accepted；未实施
> 共同规范：[模块设计](../../architecture/module-design.md)、[执行模型](execution-model.md)
> 前置：H1–H4 的作用域、执行、恢复和事件契约稳定
> 目标：公开信息检索、真实网页操作和多模态/文档/知识理解
> 禁止：只改 disabled 开关、共享 BrowserProfile、无界响应、无来源回答

## 1. 当前缺口与上游边界

当前 runtime_adapter 显式设置 web_search_tools=False，并禁用 web_fetch、browser_use、browser_click/type/screenshot、desktop_screenshot 与媒体工具。RunCreate 只有 message:string，ToolEventProjector 只保留文本摘要。

Octop 已提供：多搜索 Provider、SSRF URL 检查、CDP Browser、持久 Profile、DOM/截图、MCP 媒体结果和媒体 offload。Host 必须补配置、权限、存储、流式上限、事件与生命周期，不能把这些视为现成产品能力。

## 2. 模块与 interface

```text
integration/
  search/               # SearchProvider registry、查询与来源
  fetch/                # URL/DNS/IP 策略、流式响应
  browser/              # BrowserManager、Profile、Tab、Action
  skills/               # H6
  mcp/                  # H6

content/
  attachments/          # hash/mime/size/owner/store
  documents/            # render/convert/recalculate
  knowledge/            # documents/chunks/index/query/citations
  media/                # offload 与模型能力投影
```

- integration 不拥有 Conversation/Message，只产生工具与资源结果。
- content 不拥有长期 memory，不将文档原文全部塞入模型上下文。
- api 负责 content parts 和授权下载，runtime 负责模型能力投影，persistence 负责元数据。

### 2.1 调用方 interface

| Interface | 调用方需要知道的语义 | 主要错误与生命周期 |
| --- | --- | --- |
| SearchProvider | query、scope、attempt、budget → 有界结果与来源；fallback 由 application 控制 | timeout/rate_limit/auth/empty/partial；每次调用可取消并审计 |
| FetchClient | URL、scope、attempt、policy → 流式内容/Artifact；每跳重新校验 | ssrf/timeout/too_large/unsupported/cancelled；流必须可关闭 |
| AttachmentStore | owner、parts、hash → 可恢复引用；原始 bytes 不进入 DTO/SSE | too_large/unsupported/owner_mismatch/not_found；按 owner 与引用清理 |
| DocumentEngine | 授权 Attachment 引用 → render/convert/recalculate 结果与位置引用 | engine_unavailable/queue_full/convert_failed/cancelled；临时资源有界 |
| KnowledgeBase | owner、文档代次、query → 带原文位置的 Citation | indexing_failed/stale_generation/not_found；失败保留旧代 |

这些 interface 由 application 的对应用例拥有，具体搜索引擎、HTTP client、Office 引擎与索引实现是 adapter。公共 DTO 不暴露任意 storage_path，文件路径只留在受控存储实现内。

## 3. H5a：Web Search / Fetch

### W1 搜索 Provider

- 配置显式 Provider 列表，不使用 env auto 决定生产工具面。
- ProviderConfig 保存 id、secret_ref、enabled、timeout、限额与优先级，密钥仅由 SecretStore 解析。
- SearchResult 统一 title/url/snippet/published_at/provider/raw_reference；保留来源，不要求所有 Provider 同字段。
- 多 Provider fallback 串行可控，每次调用计入 Run 工具次数与网络审计。

### W2 Fetch

- 每跳重新校验 scheme、主机、DNS 解析 IP、端口与重定向，默认拒绝私网/回环/link-local/元数据地址。
- 流式读取并设置单响应字节、总耗时、内容类型与字符集上限；超限明确 truncated，不先读完整 body。
- HTML→Markdown、纯文本、二进制下载分开；二进制进入授权 Artifact。
- 客户端不自动继承宿主代理或代理凭据；如未来支持显式代理，独立定义非敏感配置。

### W3 事件与回答

- 记录 search.started/completed/failed、fetch.started/completed/failed、run_id、attempt_id、url、耗时、大小、截断和来源。
- 工具结果给模型保留有界摘要，完整内容进入 Artifact。
- 回答引用 URL；区分搜索摘要、Fetch 原文和模型推断，不能把搜索排序当作事实证明。

验收：公开搜索成功、空结果、限流、错误 key、部分失败、HTTP 错误、重定向、私网拒绝、超限和取消；日志无 secret。

## 4. H5b：Browser

### B1 BrowserManager

```python
class BrowserManager(Protocol):
    async def open_session(self, scope: RuntimeScope) -> BrowserSession: ...
    async def close_session(self, handle: BrowserSessionHandle, *, kill: bool) -> None: ...
```

- profile_id 从 scope 稳定派生，不能使用全局 default。
- BrowserProfile 记录 owner、存储目录、created_at、last_used_at，登录态按敏感数据处理。
- BrowserSessionHandle 包含 profile_id、session_id 与 generation；关闭和动作必须同时校验 owner 与 generation，不能用 profile_id 误关新 session。
- BrowserSession 管理进程、tabs、动作和关闭，旧 session 失效后动作不得落到新页面。

### B2 动作分级

| 类别 | 动作 | 默认策略 |
| --- | --- | --- |
| 只读 | list_tabs/dom_tree/screenshot/当前 URL | 在网络策略允许时开放 |
| 导航 | navigate/new_tab/reload/go_back/go_forward | 每跳 URL 校验，可要求审批 |
| 页面输入 | click/type/scroll/hover/submit | 精确动作审批与页面地址快照 |
| 下载 | 文件/大附件 | 默认关闭，授权目录、类型、大小与 hash |
| 脚本 | eval_js | 首版禁用，后续独立高风险评审 |
| 生命周期 | close_tab/close_session/kill | 仅 owner，等待资源清理 |

### B3 截图与页面内容

- 页面 DOM、文本、脚本、下载均视为不可信数据，不能提升 SandboxPolicy。
- 截图先写授权 Artifact，再按模型 input_modalities 决定 inline；不支持图片时返回路径与文本摘要。
- 大 DOM 和 full_page 截图有尺寸/字节/节点限制，不能无界进入上下文。
- 动作历史只保留有界诊断，不将 Cookie/localStorage/完整表单写入日志。

验收：真实公开页面 navigate/dom/click/type/screenshot、重定向、重复点击、标签切换、取消、Chrome 缺失/崩溃、Profile 隔离与登录态清理；eval_js 默认拒绝。

## 5. H5c：附件、Office 与知识

### A1 附件契约

```text
Attachment
  id / owner_kind / owner_id / conversation_id?
  mime / size / sha256 / storage_path
  original_name / created_at / deleted_at
```

- RunCreate 支持 text + image/file 等受控 parts，旧 message:string 保留兼容映射。
- 上传校验大小、类型、hash 与路径，原始 base64 不进入 Host Message/SSE/日志。
- 消息保存 attachment refs，历史恢复可下载；Run 保存请求 parts，RunAttempt 的 ExecutionSnapshot 固化实际模型投影与内容代次。
- 删除 Conversation 时附件按引用计数与所有权清理，不能误删共享资料。

### D1 Office adapter

- render/convert/recalculate 使用统一授权 bytes 和有界队列，不直接读取任意路径。
- PDF 保留 page，Workbook 保留 sheet/range，错误包含引擎与阶段但不含敏感正文。
- 引擎进程、临时目录、输出文件与缓存有界，关闭时可取消并清理。

### K1 本地知识

```text
KnowledgeDocument → KnowledgeChunk → IndexGeneration → Query → Citation
```

- KnowledgeBase 按 Workspace 或 Expert 隔离，文档变更创建新 index generation，失败不破坏旧索引。
- 首版可用结构化附件检索；只有真实需求证明关键词/元数据不足后再引入 embedding/向量库。
- 引用包含 document_id、chunk_id、page/sheet/range 与内容 hash，回答可回到授权原文。
- 删除文档同步删除 chunks/index/派生缓存，长期 memory 不复制原文。

## 6. 总验收矩阵

| 能力 | 成功路径 | 失败/安全路径 |
| --- | --- | --- |
| Search | 真实结果与链接、fallback | 错误 key、限流、空结果、部分失败、secret 脱敏 |
| Fetch | HTML/文本/下载、重定向 | 私网、超大、超时、非法类型、取消 |
| Browser | DOM/点击/输入/截图、标签管理 | eval_js 拒绝、Chrome 失败、Profile 串用、旧页面动作 |
| Attachment | 上传、后续轮次、下载、删除 | 不支持模态、超大、base64 泄漏、越权路径 |
| Office | PDF/表格渲染与转换 | 引擎失败、队列满、取消与临时清理 |
| Knowledge | 文档索引、引用、更新 | 索引失败保留旧代、删除派生物、跨作用域拒绝 |
