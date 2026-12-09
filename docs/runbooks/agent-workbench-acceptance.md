# Agent 工作台换设备验收手册

> 所属模块：`agent-workbench`
> 适用环境：local
> 状态：verified
> 最后验证：2026-12-07，Linux；2026-12-06，Windows
> 对应版本或提交：4d2358f（后续文档校正不改变运行代码）

## 1. 目标与完成标准

本手册用于在另一台设备上重复验证本地 Agent 工作台，不把作者机器的通过记录当作新设备证据。完成标准是：

- 后端、CLI、公共契约、前端和浏览器检查通过。
- 真实 OpenAI-compatible Provider 能完成模型装配、流式正文与 usage。
- 人工关键场景有可复核结果，日志、数据库和截图不含真实密钥。
- 未验证平台和外部行为单独列出，不通过反复重跑或修改断言制造通过。

## 2. 前置条件

- 能读取提交 d1ed2b8 的 Git 工作区；不要只复制源码而遗漏 .git 中的提交。
- 使用 mise.toml 锁定的 Python、Node.js、uv 和 pnpm。
- 准备一个本机测试 Provider 的 base URL、模型和密钥；密钥只写入被 Git 忽略的 app/backend/.env。
- 不复制旧设备的 .venv、node_modules、数据库、日志、Agent Home 或真实备份。

## 3. 影响与风险

- 测试会使用本地数据库、临时 Workspace、浏览器和一次真实模型调用。请使用隔离测试数据，不指定生产 Workspace。
- FakeRuntime 只证明界面与状态机，本地 mock Octop 只证明真实内核装配；二者都不能替代真实外部 Provider 或真实工具副作用验收。
- 不要把真实 .env、token、备份目录或含敏感参数的 Run 记录发到 Issue、聊天或公共 CI。

## 4. 操作步骤

### 4.1 获取提交并重建环境

```bash
git switch -c feat/workbench-acceptance d1ed2b8
mise install
mise exec -- uv sync --frozen --directory app/backend
mise exec -- pnpm install --frozen-lockfile
```

复制 app/backend/.env.example 为 app/backend/.env，只在本机填写测试配置。OpenAI-compatible base URL 按客户端约定包含 /v1；模型应来自实际模型发现，不写死到源码或测试。

### 4.2 后端、CLI 与公共契约

```bash
mise exec -- uv run --directory app/backend --no-sync --frozen ruff check .
mise exec -- uv run --directory app/backend --no-sync --frozen ruff format --check .
mise exec -- uv run --directory app/backend --no-sync --frozen pytest -q
mise exec -- uv run --directory packages/contracts --group dev pytest
mise exec -- uv run --directory apps/cli --extra dev pytest
mise exec -- uv run --directory apps/cli --extra dev python ../../scripts/check_boundaries.py
```

预期结果：后端完整套件通过（平台专属用例按平台跳过；当前 Linux 200 项通过）、CLI 21 项、contracts 26 项、AST 边界检查通过。

### 4.3 前端、生成物与文档

```bash
mise exec -- pnpm --filter @syncore-ylx/web typecheck
mise exec -- pnpm --filter @syncore-ylx/web test
mise exec -- pnpm --filter @syncore-ylx/web build
mise exec -- uv run --directory apps/cli --extra dev ylx generate contracts
git diff --exit-code -- packages/contracts packages/typescript
mise exec -- python scripts/check_docs.py
```

预期结果：前端 121 项通过，TypeScript 和生产构建成功，生成物与文档检查无差异。

### 4.4 浏览器、真实三协议与 Keychain

```bash
mise exec -- pnpm --filter @syncore-ylx/web test:e2e
mise exec -- uv run --directory app/backend --no-sync python tests/live_protocol_matrix.py
mise exec -- uv run --directory app/backend --no-sync python tests/live_api_protocol_matrix.py
mise exec -- uv run --directory app/backend --no-sync python tests/live_tool_hitl_smoke.py
```

矩阵和 HITL 默认读取 `app/backend/.env`；也可用 `LIVE_ENV_FILE` 指向本机配置。预期结果：Playwright 25 项通过、1 项按设计跳过；Provider/Runtime 层和 HTTP/SSE 全链路的三协议矩阵均返回正文与 usage；真实文件工具 approve 只写一次、reject 不写。输出不包含密钥或完整敏感正文。HTTP/SSE 矩阵仍不覆盖浏览器 UI；Linux Keychain 的 set/get/delete 往返另行按 SecretStore 状态验证。Langfuse 本地栈和已知 metadata 缺口见[本地 Langfuse 手册](langfuse-local.md)。

### 4.5 真实用户 UI 验收

使用隔离数据根启动真实 Octop 前后端，在浏览器中完成以下路径，不能只以脚本或 fake-runtime 结果替代：

1. 通过设置页填写真实 Base URL 和 API Key，获取模型、选择模型并保存；确认出现“已保存，可返回对话并选择模型”的状态和按钮。
2. 返回对话选择模型并发送 `只回复 OK`，确认真实正文与完成状态。
3. 用错误密钥再运行一次，确认页面显示实际 `run.error`（当前实测为 401）及“检查模型服务配置”入口，点击后进入 Provider 设置。
4. 发起长输出并取消，确认 `cancelled`；刷新后历史和终态仍正确恢复。
5. 要求真实 `write_file` 创建文件，批准后确认文件和产物存在；归档会话后可在归档视图恢复。
6. 删除无活动 Run 的 Provider，确认当前绑定清除、被删服务消失且历史消息仍可读取；活动 Run 仍应返回 `provider_in_use`。
7. 未选择专家时确认对话是普通 Harness 形态：用户轻量短气泡、助手无卡片正文；LIVE 呼吸底条和 SETTLED 过程默认折叠，展开后流式更新不重新收起，答复下用量来自真实 Run。
8. 点击“添加 Provider”，确认自定义与全部预设在同一模板网格中；切换模板会重建对应草稿，密钥不回显，保存与模型选择路径不变。

当前实测以上路径均通过；随后又在同一真实 UI 中分别完成 OpenAI Responses 和 Anthropic Messages 的配置、模型发现、选择、对话与刷新恢复，三种协议主链路全部覆盖。Reasoning 的 off/low/high 九例真实矩阵均返回正确答案 391，high 档三协议均完成真实 write_file 审批；真实 UI 选档后新 Run 返回 391 且 `reasoning_level=high`。Linux 原生目录选择器已由用户实机确认，macOS/Windows 分支仍待验证；真实外部网络/浏览器工具的授权与副作用仍属未覆盖项。fake-runtime 的“模拟 Provider 401”只用于快速、确定性的错误展示回归，不替代真实错误密钥验证。

## 5. 人工验证

逐项记录实际结果，不用“与上次相同”代替证据：

| 场景 | 通过条件 |
| --- | --- |
| 两个 Workspace 与模型切换 | 文件根、Agent Home、Provider、checkpoint 不交叉；第二次真实请求使用新模型 |
| SSE 断线与 reset | 无重复、缺号、旧 draft 拼接或旧 surface；终态连接能结束 |
| 写入 approve/reject/respond | reject 不写文件，approve 只写一次，respond 到达后续模型轮次 |
| 取消与删除 | 未知工具副作用为 interrupted；checkpoint 删除失败保留 Host 记录，成功后才删除 |
| Artifact 与本地 token | 无 token 为 401；授权 Blob 下载成功，root_kind、路径和 hash 正确 |
| Workspace A2UI | 开关持久化；关闭不加载 renderer/action，非法 surface 不影响合法 surface |
| SQLite 备份恢复 | 临时副本通过完整性检查，活动 Run 只在副本变为 interrupted，源库不变 |

证据至少保留实际命令、结果、临时目录说明和相关日志。需要视觉证据时使用同场景、同 viewport、同主题的 Before/After；没有可靠 Before 时只提供 After 并注明。

## 6. 失败处理与回滚

先分类再处理：

1. **环境问题**：缺工具、依赖缓存/ACL、端口占用、浏览器缺失或临时目录不可写。记录实际错误，不改业务断言。
2. **迁移问题**：目录、生成路径、锁文件或旧数据不兼容。停止后续阶段，先修迁移与恢复。
3. **产品缺陷**：保留失败测试、日志和最小复现，先写稳定回归再修复。
4. **尚未覆盖能力**：真实外部网络/浏览器工具、macOS/Windows 原生目录选择器和 minimal/medium/xhigh/max/ultra 的具体模型实测不得标成通过；真实 Langfuse、三协议 UI、真实文件工具、进程崩溃与多进程竞争证据以模块 history 为准。

不要通过删除测试、批量接受快照、放宽断言或反复重跑直到成功来验收。真实 .env 泄漏到对话或日志后应轮换对应密钥。

## 7. 关联资料

- [Agent 工作台总览](../modules/agent-workbench/overview.md)
- [启动、配置与恢复](agent-workbench.md)
- [工作台历史](../modules/agent-workbench/history.md)
- [同类实现参考](../architecture/reference-implementations.md)
- [工具链版本治理](../architecture/toolchain-versioning.md)
