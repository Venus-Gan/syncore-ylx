# Agent 工作台使用手册

> 所属模块：`agent-workbench`  
> 适用环境：local  
> 状态：verified
> 最后验证：2026-12-07，Linux Provider/Runtime 三协议与 Keychain；2026-12-06，Windows 后端/前端/浏览器
> 对应版本或提交：当前 feature 分支（合并基线 e9b1f9f，2026-12-07）

## 1. 当前范围

本地单用户工作台覆盖 Workspace/Conversation/Run、Provider SQLite 与 SecretStore、请求级模型、真实 HITL/respond、tool/usage/Workspace Artifact、run.reset、条件化 A2UI、取消删除、本地 token、在线备份和默认关闭的 Langfuse。OpenAI Chat、OpenAI Responses、Anthropic Messages 已通过 Provider/Runtime 层和 HTTP/SSE 全链路真实矩阵；Linux Secret Service 已通过实机往返；本地 Docker Langfuse 成功 Run、HITL、失败 Run 与不可用隔离已验证，取消上报仍未完成，见[本地 Langfuse 手册](langfuse-local.md)。真实文件工具 HITL、OS 进程崩溃恢复和多进程删除竞争已验证；真实外部网络/浏览器工具、云端、多用户、ACP、安装器和 Tauri 仍未验收或不在当前范围。

## 2. 工具链与依赖

通过 `mise.toml` 中锁定的版本准备 Python 3.13（minor 固定、patch 由 mise 选择）、Node 26（Active LTS）、uv 0.13.9 和 pnpm 12.21.0。根 `packageManager` 与 `mise.toml` 中的 pnpm 版本必须一致。

```bash
mise install
mise exec -- uv run --directory apps/cli --extra dev ylx setup
```

`mise exec` 只影响当前命令及子进程，不需要全局切换 Node 或 Python。锁文件之外的 mise、uv、pnpm、浏览器和测试缓存不是环境事实源；沙箱需要重定向时只在当次进程中使用 `.local/cache`，不复制为跨机器安装包。

依赖下载镜像不受项目限制，按当前网络自行选择即可，例如通过环境变量临时指定，不需要修改仓库文件：

```bash
# 仅为示例：任选可用的 PyPI 镜像；npm 侧可用 --registry 或 npmrc 指定
UV_DEFAULT_INDEX=<镜像地址> mise exec -- uv sync --frozen --directory app/backend
```

镜像只改变下载通道，不得改变锁定版本或 hash。网络较慢时提高超时并降低并发下载，避免 uv 并发连接超时：

```bash
UV_HTTP_TIMEOUT=300 UV_CONCURRENT_DOWNLOADS=1 mise exec -- uv sync --frozen --directory app/backend
```

`uv sync` 采用“全部下载完成后再安装”，任一包超时都会导致 `.venv` 保持原状，需要按上面的方式重试直到整体成功。

Python 项目依赖进入 `app/backend/.venv`，前端依赖进入工作区 `node_modules`。虚拟环境、工具缓存和运行数据不进入 Git，也不直接在 Windows/Linux 间复制。

## 3. OpenAI 兼容模型配置

复制 `app/backend/.env.example` 为同目录 `.env`，只在本机填写：

```dotenv
SYNCore_RUNTIME=octop
SYNCore_DATA_DIR=
SYNCore_WORKSPACE_DIR=
OPENAI_BASE_URL=https://api.deepseek.com
OPENAI_MODEL_NAME=deepseek-chat
OPENAI_API_KEY=
```

`SYNCore_DATA_DIR` 缺省为 `~/.syncore-ylx`，覆盖值必须指向完整数据根；`SYNCore_WORKSPACE_DIR` 缺省为 `~/syncore-workspace`，是首次启动时创建的默认用户 Workspace。测试和嵌入式宿主应显式指向临时目录。`.env` 已被 Git 忽略。密钥不写入 Agent workspace、SQLite、前端、日志或文档。开发和 CI 的功能测试使用显式 `SYNCore_RUNTIME=fake`，不会静默替代真实模型 Smoke。

### 3.1 可选 Toolchain manifest

`SYNCore_TOOLCHAIN_MANIFEST` 未配置时保持无 grant 的既有配置，Shell 继续关闭。需要冻结 Host 工具链时，把它设为 manifest 的字面绝对路径；配置不支持 `~`、相对路径或 symlink，必须使用仓库外的受控绝对路径，且 manifest 中的工具与 root 不能位于 workspace/writable root、敏感目录或 world-writable 目录。

```dotenv
SYNCore_TOOLCHAIN_MANIFEST=/srv/syncore/toolchain.json
```

最小 manifest 示例（路径和版本必须替换为已在 Host 上逐项核验的事实，不能从 `PATH` 或登录 profile 推导）：

```json
{
  "toolchain_version": "host-2026-12",
  "requirements": [
    {
      "name": "python",
      "executable": "/srv/syncore/toolchain/python/3.13.18/bin/python",
      "root": "/srv/syncore/toolchain/python/3.13.18",
      "declared_version": "3.13.18"
    }
  ]
}
```

`requirements` 至少一项，工具名不得重复；可选 `version_args`、`mount_path`、`root_mount_path` 和 `env`。manifest 路径不是字面绝对路径、经过 symlink，或无法在 Host 启动期构造 resolver 时，Host 启动失败，不开始接收 Run。文件缺失/不可读、JSON 无效、声明越界或 doctor 校验发现的工具版本/内容不符，才在 Run 准入时失败关闭，HTTP 返回 `503` 与 `toolchain_unavailable`，不会回退到系统 Shell 或宿主默认工具链。完整 grant 只保存在 Host SQLite，API 只暴露 manifest hash。

也可以在左栏“本地运行信息”底部打开“模型与密钥”配置 Provider：支持内置预设和自定义服务、`openai-chat`/`openai-responses`/`anthropic-messages` 三种请求格式、模型发现、手工模型元数据；模型选择和思考开关在主对话输入区并按会话保存，Provider 设置不再显示专家身份。上游 `/models` 不返回 token 元数据时，上下文、最大输出、thinking 和输入能力保持未知；应用安全预算独立，不伪装成模型真实上限。Provider 权威配置位于 Host SQLite 的 `provider_accounts/provider_models`，0012 启动迁移会校验、去重并备份旧 `providers.yaml`，验证所有引用后写成功标记，YAML/JSON 仅作导入导出。密钥由独立 SecretStore 管理：优先 OS Keychain，显式选择时使用 `0600`、加锁、原子替换和备份的受限文件回退，开发期可用 Env；SQLite 只保存 `secret_ref`，界面只显示 `secret_configured`，不回显密钥或末四位。敏感 header 同样只保存引用。

左栏工作区旁的文件夹加号不再打开手填路径弹窗，而是直接调用宿主系统目录选择器。确认目录后按目录名创建并切换工作区，取消不产生记录；重命名、打开目录、查看路径和删除仍在工作区“更多操作”菜单中。Windows、macOS 和 Linux 分别使用系统对话框或平台目录选择器，Linux 无 Zenity/KDialog 时回退 Tk。

## 4. 启动与构建

```bash
mise exec -- uv run --directory apps/cli --extra dev ylx dev
```

- Web：`http://127.0.0.1:5173`
- 后端：`http://127.0.0.1:8000/api/health`
- OpenAPI：`http://127.0.0.1:8000/api/openapi.json`

脚本只调用 PATH 中的 uv、pnpm、Node 和 Python，由 mise 提供一致的进程环境，不包含个人 shim 或机器绝对路径。

需要单独调试时，可分别启动前后端（`uv run --directory app/backend` 会把工作目录切到该目录，故 `--app-dir` 用相对的 `src`）：

```bash
# 仅前端（Vite 开发服务器，5173）
mise exec -- pnpm --filter @syncore-ylx/web dev

# 仅后端（FastAPI，8000）
mise exec -- uv run --directory app/backend --no-sync uvicorn main:app --app-dir src --host 127.0.0.1 --port 8000
```

生产构建：

```bash
mise exec -- pnpm --filter @syncore-ylx/web build
mise exec -- uv run --directory app/backend --no-sync uvicorn main:app --app-dir src --host 127.0.0.1 --port 8000
```

后端检测到 `app/frontend/dist` 时会在 `/` 提供静态页面。

## 5. 契约生成

```bash
pnpm generate:contracts
```

- FastAPI/Pydantic 生成 `packages/contracts/openapi/workbench-openapi.json`。
- OpenAPI 生成 `packages/typescript/types/workbench-api.ts`。
- SSE JSON Schema 生成 `packages/typescript/types/workbench-events.ts`。

生成物不接受手改；修改事实源后重新生成并审查差异。

## 6. 验证

```bash
mise exec -- uv run --directory apps/cli --extra dev ylx test
mise exec -- uv run --directory apps/cli --extra dev python ../../scripts/check_internal_architecture.py
mise exec -- pnpm --filter @syncore-ylx/web build
mise exec -- python scripts/check_ui.py
mise exec -- python scripts/check_docs.py
```

`ylx test` 已包含交付根与后端内部 AST 检查；单独运行内部检查用于定位 layer、hard deny、重复 port 或 legacy baseline 漂移。CI 在有 PR base / push before 时追加 `--baseline-base-ref`，禁止通过新增 source+target 或增加计数扩大基线；同 target rekey 仍按新增拒绝。

当前验证结论、未验证边界和生产 revision 统一见[项目当前状态](../status.md)；H2 的数字、证据索引和复现命令见[H2 收尾](../work/h2/closeout.md)与[H2 证据](../work/h2/evidence/README.md)。本节命令用于重放验证，不代表每次文档维护都要执行全量业务测试。

浏览器 E2E 首次需要安装 Chromium：

```bash
mise exec -- pnpm --filter @syncore-ylx/web exec playwright install chromium
mise exec -- pnpm --filter @syncore-ylx/web test:e2e
```

E2E 默认使用 5173/8000，并以 fake runtime 启动临时数据根。手动开发服务占用这两个端口时，可改用隔离端口，不会连接手动后端或真实 Provider：

```bash
SYNCore_E2E_BACKEND_PORT=8001 SYNCore_E2E_FRONTEND_PORT=5174 \
  mise exec -- pnpm --filter @syncore-ylx/web test:e2e
```

真实模型 Smoke 必须使用 `SYNCore_RUNTIME=octop` 和本机 `.env`，不得将 fake runtime 结果登记为真实模型通过。日志级别可用 `SYNCore_LOG_LEVEL=DEBUG|INFO|WARNING|ERROR` 覆盖；octop-harness 的日志会进入同一个 `logs/workbench.jsonl`，不再单独写 `~/.octop-harness/logs`。

`ylx setup` 已在正常命令编排和 uv/pnpm 分项中验证；当前 DSH 沙箱内，pnpm 12 的 Windows operation lock 固定写入用户目录且官方不支持重定向，因此该完整命令不在此沙箱登记为通过。可直接执行本节的 `uv sync` 与 `pnpm install` 分项。

## 7. 数据与恢复

默认数据根目录是 `~/.syncore-ylx/`，权限 `0700`；数据库文件权限 `0600`：

- `workbench.db`：Workspace、默认专家、Conversation、Run、最终消息、A2UI 和 Artifact 元数据。
- `agents/<profile-id>/`：默认专家的 Agent Home，保存 runtime 私有状态和 `artifacts/`。
- `providers.yaml`：Provider 身份、协议、端点与模型元数据；不含明文密钥。
- `logs/workbench.jsonl`：结构化 JSONL 应用日志，10 MB 轮转保留 5 份，权限 `0600`；记录 `request_id`、`trace_id`、`operation_id`、`run_id`、`conversation_id` 和错误摘要，不记录密钥或完整请求体。`run.first_delta` 记录首个 reasoning/text 增量的耗时，用于区分上游首 token 延迟与后端缓冲。
- SecretStore：Provider 与 Langfuse 密钥独立管理，优先 OS Keychain；显式受限文件回退使用 `0600`、加锁、原子替换和备份，开发期可用 Env。SQLite 只保存 secret_ref，不进入 API 响应或日志。
- `local-api-token`：本地 API 随机授权文件，权限 `0600`，通过 `GET /api/workbench/local-token` 获取，仅内存使用，不进入 URL 或 localStorage。
- Langfuse：默认 `SYNCore_LANGFUSE_ENABLED=false`，不构造客户端且零上报。显式开启时安装 `observability` dependency group，配置 `LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY`、`LANGFUSE_HOST` 或对应 secret_ref；运行 metadata 包含 operation/run/conversation/workspace/config hash。初始化、上报和 flush 失败只降级，不改变本地 Run 终态。
- `migration-legacy.json`：仅由旧数据迁移脚本生成，记录迁移来源、目标与告警。

默认用户 Workspace 位于 `~/syncore-workspace/`，与数据根和 Agent Home 分离；仓库内不再创建运行数据。一个 Workspace 恰好有一个 WorkspaceRuntimeConfig；Conversation 直接保存 `workspace_id` 或 `expert_owner_id`，09 后不再有 `profile_id`。

09 的 0018 只能由显式 contract 命令应用：普通 Host 启动检测到旧 Profile/映射数据时会停在 0017 并失败，不自动迁移、不删除旧 Home。先按 [H2 迁移手册](h2-expert-migration.md) 执行 `scripts/h2_contract_apply.py --prepare`、创建 E0 备份与 E4/恢复演练报告，再用 `--apply` 完成受控删除。旧开发数据不再提供自动导入；`scripts/migrate_legacy_workbench.py` 只做只读检查并输出恢复指引，不会写目标库或复制旧目录。

后端重启不会自动续跑，历史非终态 Run 会标记为 `interrupted`。页面重连先获取含 draft 和 last_seq 的快照，再续订 SSE；token delta 不进入数据库。

不要执行会删除未跟踪本地数据的 `git clean -xfd`。备份和恢复操作前同时考虑应用 SQLite 与 Agent Home，不用 Git 回滚替代数据恢复。

H2 Expert 迁移前必须在停写窗口建立基线：备份 Host DB 和显式 checkpoint DB，记录 schema、表计数、关系与 runtime_id 映射、Agent Home 文件 hash，并在新目录完成恢复验证。06 起备份 manifest 为 v3，只接受迁移后 WRC/Expert 新表与新所有权，v2 迁移前备份需用旧版本代码复核。步骤、失败停止和人工恢复入口见[H2 Expert 迁移与恢复手册](h2-expert-migration.md)。

### 显式恢复与重试

1. 重启后先读取 Run 和逐项副作用。保持 `interrupted`，有未对账的调用时先核对实际影响。
2. 用户选择继续同一意图时，向 [Resume 接口](../contracts/README.md#工作台显式恢复)提交当前中断的 `attempt_id`。202 表示已经创建新 Attempt。重新读取审批卡，确认目标、参数和风险后再作答或批准。
3. 409 时核对后续意图、活动执行、配置、工具链、图位置和事件水位。缺失或不可信的断点不能从历史记录推测，不自动退回 Retry。
4. 用户单独选择 Retry 时按原输入重新开始。即使已对账，重复文件写或 Shell 命令仍可能因缺少幂等和独立确认而被拒绝。

### Shell 副作用对账

文件写也使用以下流程。对 `write_file`、`edit_file`、`delete` 核实目标文件与实际变更，同一审批中的多次调用要分别核对。迟到结果只补充历史证据，已有对账结论会保留。

1. 从已授权的工作台客户端读取 `GET /api/workbench/runs/{run_id}/side-effects`。按 Attempt、tool call、动作摘要和执行引用核实工作区、进程与外部系统。`accepted` 只说明已受理，`started` 只证明已放行，失败也可能已写入文件。
2. 对终态 Run 中每条 `status=unknown` 且 `settlement=null` 的调用，确认影响后向 `POST /api/workbench/runs/{run_id}/side-effects/{effect_id}/settle` 提交，例如 `{"actor":"本地用户","result":"handled","note":"已核对并恢复文件"}`。`no_effect` 表示确认无效果，`abandoned` 表示接受未消除的风险。未核实前保持待对账，备注中避免敏感信息。
3. 重新查询明细和 Run。原状态与未知原因会保留，结论只记入该行。若没有待对账明细但 Attempt 仍有未知标志，单独核实历史或其他工具影响后使用旧 `settle-unknown`。对账不会启动进程，Retry 需要另行发起。参见[接口及错误处理](../contracts/README.md#shell-逐项对账)。

## 8. 排障

- **后端无法启动**：检查 Python 3.13、`uv sync --frozen` 和 8000 端口。
- **真实模型失败**：检查 `.env` 的 base URL、模型和密钥；不要把密钥贴入日志或 Issue。
- **获取模型与能力失败**：模型发现固定直连上游，不继承 `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`；先确认本机能直连 Base URL，再检查模型列表路径和密钥。
- **页面提示事件中断**：保持后端运行，Web 会重新获取快照并续订；持续失败时检查代理和 SSE 响应。
- **A2UI 被降级**：消息未通过协议或受信 Catalog 校验，不允许通过放宽校验隐藏问题。
- **Artifact 不可读取**：确认文件仍位于隔离 workspace，且路径不含越界、`.octop` 或敏感环境文件。
