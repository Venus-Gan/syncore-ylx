# 本地 Langfuse 部署、验证与排障

> 所属模块：`agent-workbench`
> 适用环境：local
> 状态：verified
> 最后验证：2026-12-08，Linux
> 对应版本或提交：Langfuse 4.94.0，compose 基线 e9b1f9f

## 1. 目标与完成标准

本手册在开发机上启动一套仅绑定回环地址的 Langfuse，用于验证工作台的真实 trace/session/run 上报。完成标准：

- `langfuse-web`、worker 和四个基础设施容器健康。
- 浏览器可登录本地 Langfuse，初始化项目 API key 可用。
- 工作台开启 Langfuse 后能上报成功、失败、取消和 HITL Run。
- 默认关闭时零上报；Langfuse 不可达不改变本地 Run 终态。
- 不把真实 secret、生产 trace 或 `.env` 提交到 Git。

当前已验证的边界：本地栈健康，真实 Chat 请求已经进入 Langfuse，v2 observations 能查到 trace 和 session。root observation 的 run metadata 存在于 ClickHouse 的 `events_full`，但 v2 observations API 不返回 metadata；成功 Run、HITL approve/reject、真实失败 Run、取消 Run 和 Langfuse 不可用隔离均已验证。成功与取消 smoke 使用唯一 session，并断言 `observability_enabled=true`，避免漏装可选依赖时误用历史 trace。

这是一套开发/验收栈，不是生产部署方案；没有 TLS、HA、备份和公网访问配置。

## 2. 资源与安全边界

- Docker Engine 和 Compose 插件。
- 建议至少 4 CPU、8 GB 可用内存、20 GB 可用磁盘；当前栈含 Postgres、ClickHouse、MinIO、Redis、Web 和 Worker。
- Web 只绑定 `127.0.0.1:3000`，Postgres/ClickHouse/MinIO 也只绑定回环端口。
- `.env` 由本机生成并忽略；不要复用生产项目的 key。

## 3. 首次部署

```bash
cd infra/compose/langfuse
cp .env.example .env
chmod 600 .env
```

编辑 `.env`，至少替换：

- `POSTGRES_PASSWORD`
- `CLICKHOUSE_PASSWORD`
- `REDIS_AUTH`
- `MINIO_ROOT_PASSWORD`
- `NEXTAUTH_SECRET`
- `SALT`
- `ENCRYPTION_KEY`
- `LANGFUSE_INIT_PROJECT_PUBLIC_KEY`
- `LANGFUSE_INIT_PROJECT_SECRET_KEY`
- `LANGFUSE_INIT_USER_PASSWORD`

可用以下命令生成随机值：

```bash
openssl rand -hex 32
openssl rand -base64 32
```

`LANGFUSE_INIT_*` 会在首次启动时创建本地组织、项目、API key 和登录账号，不需要手工进后台建项目。值不要加引号。

启动并等待健康检查：

```bash
docker compose --env-file .env up -d
docker compose --env-file .env ps
```

打开：

```text
http://127.0.0.1:3000
```

使用 `.env` 中的 `LANGFUSE_INIT_USER_EMAIL` 和 `LANGFUSE_INIT_USER_PASSWORD` 登录。项目 key 已由初始化变量创建。

## 4. 镜像下载与高速源

默认镜像来自：

```text
docker.io/langfuse/langfuse:4
docker.io/langfuse/langfuse-worker:4
docker.io/postgres:17
docker.io/clickhouse/clickhouse-server:26.3.62.3
docker.io/redis:7
cgr.dev/chainguard/minio:latest
```

网络较慢时按本机环境选择镜像加速，不要把镜像地址写死到共享 compose：

```bash
# 示例：本机 Docker daemon 已配置 registry mirror
docker pull langfuse/langfuse:4
docker pull langfuse/langfuse-worker:4
docker pull postgres:17
docker pull clickhouse/clickhouse-server:26.3.62.3
docker pull redis:7
```

也可以在**本地** `.env` 中覆盖：

```text
LANGFUSE_WEB_IMAGE=<mirror>/langfuse/langfuse:4
LANGFUSE_WORKER_IMAGE=<mirror>/langfuse/langfuse-worker:4
POSTGRES_IMAGE=<mirror>/library/postgres:17
CLICKHOUSE_IMAGE=<mirror>/clickhouse/clickhouse-server:26.3.62.3
REDIS_IMAGE=<mirror>/library/redis:7
```

镜像加速只改变下载通道，不得改变 Langfuse、Postgres、ClickHouse、Redis 的版本。使用第三方镜像时，首次拉取后核对 digest 或官方发布说明；不要在生产使用未核验镜像。

## 5. 工作台接入

在 `app/backend/.env` 或启动进程的环境中设置：

```text
LANGFUSE_ENABLED=true
LANGFUSE_HOST=http://127.0.0.1:3000
LANGFUSE_PUBLIC_KEY=<compose 中的 LANGFUSE_INIT_PROJECT_PUBLIC_KEY>
LANGFUSE_SECRET_KEY=<compose 中的 LANGFUSE_INIT_PROJECT_SECRET_KEY>
```

也可以通过 SecretStore 引用 key；两类配置只保留一种，不要重复写入。

验证上报：

```bash
mise exec -- uv run --directory app/backend --group observability \
  python tests/live_langfuse_smoke.py
```

脚本会使用临时数据根执行一次真实模型请求，等待 flush，再通过 Langfuse API 检查 trace。真实文件工具 HITL 可额外验证：

```bash
LANGFUSE_ENV_FILE="$(pwd)/infra/compose/langfuse/.env" \
LIVE_ENV_FILE="$(pwd)/app/backend/.env" \
mise exec -- uv run --directory app/backend --group observability \
  python tests/live_tool_hitl_smoke.py
```

预期 approve/reject 都输出 `trace_found: true`，且 `trace_session` 等于对应 conversation id。

Langfuse 不可用与 Provider 失败隔离：

```bash
LANGFUSE_ENV_FILE="$(pwd)/infra/compose/langfuse/.env" \
LIVE_ENV_FILE="$(pwd)/app/backend/.env" \
mise exec -- uv run --directory app/backend --group observability \
  python tests/live_langfuse_resilience.py
```

预期：Langfuse host 不可达时本地 Run 仍 `succeeded`；Provider 不可达时本地 Run 为 `failed`。SDK 可能向 stderr 打印短暂的 OTLP 重试日志，这是观测降级，不是 Run 失败。

取消 Run 的真实 trace：

```bash
LANGFUSE_ENV_FILE="$(pwd)/infra/compose/langfuse/.env" \
LIVE_ENV_FILE="$(pwd)/app/backend/.env" \
mise exec -- uv run --directory app/backend --group observability \
  python tests/live_langfuse_cancel.py
```

预期本地 Run 为 `cancelled`，`observability_enabled=true`、`trace_found=true`，且 `trace_session` 等于本次 conversation id。`--group observability` 用于同步锁定的可选依赖；缺少该依赖时 Host 会按设计降级为零上报，不能用历史同名 trace 代替本次验收。

测试结束后在 Langfuse 项目里确认：

- trace 的 session 与本次 conversation 一致；
- run metadata 含 operation/run/conversation/workspace；
- 日志和 API key 不出现在 trace 输入输出中。

Langfuse v4 默认是 `events_only` 模式，旧的 `GET /api/public/traces`、`/sessions`、`/observations` 已返回 404。查询用 `GET /api/public/v2/observations`；当前 smoke 通过 `isRootObservation` 定位本次 trace。v2 observations 只返回 session，不返回 root metadata；metadata 用 ClickHouse 查询确认：

```bash
cd infra/compose/langfuse
PASS=$(grep '^CLICKHOUSE_PASSWORD=' .env | cut -d= -f2-)
docker compose --env-file .env exec -T clickhouse \
  clickhouse-client --user clickhouse --password "$PASS" \
  --query "SELECT trace_id, session_id, metadata_names, metadata_values \
  FROM events_full WHERE is_app_root=1 ORDER BY start_time DESC LIMIT 1 FORMAT JSONEachRow"
```

## 6. 故障与恢复

| 现象 | 检查 |
| --- | --- |
| Web 启动失败 | `docker compose logs langfuse-web`，先看 Postgres/ClickHouse/MinIO/Redis 健康 |
| 3000 端口占用 | 修改 `.env` 的 `LANGFUSE_PORT`，同步修改 `LANGFUSE_NEXTAUTH_URL` |
| 镜像拉取超时 | 使用镜像加速或本地 `.env` 的 `*_IMAGE` 覆盖，保持版本不变 |
| 页面能开但无 trace | 检查 `LANGFUSE_ENABLED`、host、public/secret key 和 worker 日志 |
| 查询 `/api/public/traces` 返回 404 | v4 events_only 正常行为，改用 `/api/public/v2/observations` |
| v2 observations 的 metadata 为 null | v2 API 不返回 root metadata；用上面的 ClickHouse 查询或 UI 确认 |
| ClickHouse 启动慢 | 等待 healthcheck，不要立即反复重启；检查磁盘权限 |
| 想清空本地数据 | `docker compose down -v` 会删除所有本地 trace 和账号，执行前确认 |

停止但保留数据：

```bash
docker compose --env-file .env down
```

不要在生产或共享主机上直接暴露 3000；本手册只覆盖 local 验收。

## 7. 关联资料

- [工作台验收手册](agent-workbench-acceptance.md)
- [本地工作台使用手册](agent-workbench.md)
- [ADR-0022 本地 JSONL/Langfuse/OTel](../adr/0022-local-jsonl-langfuse-otel.md)
- [项目路线图](../roadmap.md)