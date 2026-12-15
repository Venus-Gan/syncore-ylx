# H3-S5：Host 磁盘输出、Artifact 登记与执行事件

> 状态：已集成验收；基线 632e697。

[Issue #12](https://github.com/Venus-Gan/syncore-ylx/issues/12) · [H3 规范 §2.3、§6](../../specs/local-harness/h3-execution-sandbox.md) · [S4 进程生命周期](s4-process-lifecycle.md)

## 阶段 A：范围和接缝

- [Linux bwrap](../../../app/backend/src/execution/bwrap.py) 将 stdout、stderr 的原始字节分别交给 [ExecutionSpool](../../../app/backend/src/execution/spool.py)。Host 可传入绝对目录 `spool_root`，默认使用 `scope.runtime_home/execution_spool`；父目录应已存在。同一 Attempt 的所有调用须使用同一受管根和配额。根不能与工作树或系统目录挂载重叠。
- 按 Attempt ID 摘要隔离目录。目录 0700，文件 0600，逐层通过目录 fd 打开并拒绝跟随 symlink；不接受多硬链接或非私有常规文件。按 Attempt 目录加锁，在检查已存文件大小后写入，避免不同 handle 抢占同一份余额。默认每流 8 MiB、每 Attempt 共 16 MiB，不预先平分；保留文件前缀和已存内容的 SHA-256。没有保存字节的流不发布 ID。
- 每流独立保留有限的首尾预览窗口。达到 spool 上限后默认继续读至 EOF，保留真实退出码和观察字节数。仅显式 `terminate` 走 S4 取消路径并标记 `output_limit_reached`。若取消或超时先发生，TERM 处理器追加的超额输出不改变终止原因；强杀等情况独立标记未知副作用。
- 创建或写入失败后停止写该流，清除本流残片，继续 drain。结果按未存储结算，不以磁盘故障伪造输出超限。终态前按流发一次 `ProcessEvent.failed`，数据为 `spool_no_space:stdout` 等固定码和流名，其他码为 `spool_io_error`、`spool_cleanup_failed`、`spool_incomplete`。若磁盘操作超过 S4 drain 期限，不发布该文件，标记未知副作用；待在途写入结束后尽力清理。Host 沿用 S4 日志所有权、关联 ID 与单条终态，不记录文件路径、原始错误、命令或输出。
- 阶段 B 可沿用 `SpoolMetadata.artifact_id` 建立 Artifact 关联。调用方必须先按 Conversation owner、Run 和 Attempt 授权，再由 Host 构造 `ExecutionSpool(root, attempt_id)`，调用 `read_page(artifact_id, offset=..., limit=...)` 读取原始字节（页长 1–65536，EOF 为空），或 `delete(artifact_id)` 删除指定文件。文件 ID 不是授权凭据。本阶段不写数据库、RunEvent，不提供下载、Workspace/Run 删除编排或全局 GC，不开放生产 Shell。

## 阶段 B1：持久化与三层事件

- 已准入的 Host 可通过 [execute_tool](../../../app/backend/src/application/runs/record_execution.py) 注入同一 Run 的 EventJournal 与 ExecutionBackend。启动前校验 Operation、活动 Attempt、Snapshot、scope、工作根、运行目录和策略指纹；登记时重新核对，迟到输出不能落到新 Attempt。此入口不注册生产 Shell。
- [0030 迁移计划与恢复演练](../../runbooks/0030-execution-spool.md)涵盖版本、独占窗口、备份与降级约束。[0030 迁移](../../../app/backend/migrations/versions/0030_h3_execution_spool.py) 为 Artifact 加可空扩展列，既有行不回填。两个流的非空文件同事务登记；沿用已有 size 和 content_hash 表示已存字节和 SHA-256，完整性由存储截断标记派生，与模型预览截断无关。归属只读 Conversation，不以 Expert 的来源 Workspace 代替 owner。已有执行产物时拒绝降级；普通 Artifact 只插入原有公共列。
- 工具和执行生命周期持久化；stdout/stderr 只进有界 live buffer，共用 Run 序号，断线缺口沿用 run.reset。工具摘要仅含脱敏命令种类、相对位置类别、沙箱类型、预览字节数、流统计、ID 和结算事实，不把命令、原始输出、异常文本或本机路径写入 durable 事件。详见 [RunEvent 契约](../../contracts/README.md)。
- `tool.started` 与 Run 序号在同一 SQLite 写事务中占用 execution_id；相同 ID 在并发、重启或上次启动未结算时均返回 `execution_already_started`，不重放命令。旧的无执行 ID 事件不参与占用。
- 取消时保留同一事件消费者，在后端结算后限时收齐磁盘故障诊断；登记失败只撤回文件 ID，保留每流统计与实际退出事实。启动失败不捏造进程；错关联流会触发取消并标记未知副作用。文件存在但元数据登记失败时不发布 ID，也不在错误处理器删除来源未确认的文件。数据库与磁盘不是一个事务，遗留文件可能继续占用配额。B2 需先授权再解析文件、处理删除与遗留文件；B1 不提供下载接口，不执行清理编排或全局 GC。

## 阶段 B2a：按会话读取受管输出

- [Artifact GET](../../../app/backend/src/api/routes/artifacts.py) 沿用本地令牌；普通文件的旧请求不变。受管输出必须显式带所属会话；完整下载与分页使用同一授权和字节校验。[查询与响应约定](../../contracts/README.md#受管输出下载)由 FastAPI 生成。
- [授权查询](../../../app/backend/src/persistence/repositories/spool.py)从已登记 Artifact 反查 Run、唯一会话 owner 和原 Attempt 的快照，不选择当前 Attempt。核对 operation、execution、tool_call 和退出、工具终态双方发布的 ID，复核流统计与摘要。只有登记而尚未发布的文件不会被下载。WorkspaceExpert 使用实例 Home；Expert 不按来源 Workspace 授权。
- 由受控数据根派生的 Home、运行身份和历史快照必须一致。只在该 Home 下的受管目录用 Attempt 摘要和严格文件 ID 定位；不读取数据库中的自由路径，不把受管路径交给 FileResponse。普通入口不能把受管文件当作普通附件。
- [文件读取](../../../app/backend/src/execution/spool.py)逐级拒绝符号链接，验证私有权限、常规文件与单链接，在同一描述符分块校验存储长度、SHA-256 并截取返回字节，结束时核对目录项与变更时间。即使读取一页也校验整流；分页只缓冲目标页，完整下载缓冲已登记的限额内文件。跨重启依据内容与元数据验证，不持久化 inode。错误不回显本机路径；原始字节只经授权 HTTP 交给用户，不回流模型。
## 阶段 B2b：Workspace/Run 删除生命周期

- Conversation 永久删除顺序为活动/归档检查 → 受管 spool 清理 → runtime checkpoint → DB；Workspace 永久删除在 DB/Home 清理前遍历其会话。删除专用 root 解析只信任历史 Snapshot 与当前 Conversation/Run/Attempt owner 的确定性映射，不要求已删除的 WorkspaceExpert 实例仍存在；B2a 下载仍保留当前运行身份校验。清理只遍历受管 Attempt 目录中的精确 32hex spool 文件，覆盖已发布记录和未登记孤儿，不触碰其他 Attempt、Expert、Workspace 或普通附件。
- 复用 [ExecutionSpool.delete_attempt](../../../app/backend/src/execution/spool.py) 的受管目录/文件校验；文件或归属校验失败返回 artifact_spool_delete_failed（409），保留 checkpoint、数据库和 Home 供幂等重试，回复不泄露路径。非 Linux 且目标 Attempt 实际存在受管文件时失败关闭，没有文件时沿用原删除流程。已有登记输出但 runtime_home 为空时拒绝删除；无全局 GC。活动 Run 保护与归档要求不变。

## 验证证据

[B2a 下载测试](../../../app/backend/tests/test_h3_spool_download.py)覆盖真实 bwrap 成功和非零退出、二进制 65535/65536/65537 字节、截断、重启、令牌和三种身份、越权、普通产物兼容、合法硬链接、受管输出及未登记孤儿的硬链接拒绝、symlink spool 不跟随、打开前替换、文件与数据库篡改；普通 Home 的精确受管布局与非受管同名目录兼容见[Artifact 回归](../../../app/backend/tests/test_g2b_tools_artifacts_a2ui.py)，响应描述符关闭见[响应回归](../../../app/backend/tests/test_h3_artifact_file_response.py)。另见 [Web 客户端测试](../../../app/frontend/src/api/client.test.ts)和[公共契约测试](../../../packages/contracts/tests/test_workbench_contracts.py)。

[B2b 删除测试](../../../app/backend/tests/test_h3_spool_deletion.py)覆盖已发布与孤儿 spool、失败 Run、跨会话/跨 Workspace 隔离、普通文件保留、失败注入后重试、重启删除、非 Linux 无文件/有文件分支、空 runtime_home 反例，以及 Expert/WorkspaceExpert 历史 scope；无全局 GC。

[B1 持久化测试](../../../app/backend/tests/test_h3_spool_persistence.py) 覆盖旧库升级与降级保护、Workspace/Expert 归属、双流事务回滚、无效事件及关联、启动失败及取消、重启读取。Linux 真实 bwrap 测试用 2 MiB stdout 和独立 stderr 验证原始页、退出码、JSON Schema 与持久事件体积。

[Linux 实机与故障测试](../../../app/backend/tests/test_h3_spool_linux.py) 覆盖双流各 8 MiB 的 N−1/N/N+1、独立摘要、真实尾部与退出码 23；跨 backend 并发共享小额 Attempt 配额；创建失败、短写后零写或通过 Linux `/dev/full` 返回真实 ENOSPC 后仍排空 2 MiB 并保留退出码 13。另测迟到写入清理、超时/取消/显式输出终止竞争、私有权限、非法页范围、跨 Attempt 访问及链接替换。未模拟整块文件系统耗尽，未验证非 Linux 平台。

~~~bash
(cd app/backend && mise exec -- uv run --no-sync pytest -o addopts= -q tests/test_h1_execution*.py tests/test_h3*.py tests/test_host_logging.py tests/test_logging.py --tb=short)
(cd app/backend && mise exec -- uv run --no-sync ruff check src/execution/{spool,bwrap}.py tests/{test_h1_execution_values,test_h3_spool_linux}.py)
(cd app/backend && mise exec -- uv run --no-sync ruff format --check src/execution/{spool,bwrap}.py tests/{test_h1_execution_values,test_h3_spool_linux}.py)
mise exec -- uv run --directory apps/cli --locked --extra dev python ../../scripts/check_internal_architecture.py
mise exec -- python scripts/check_cross_platform_paths.py
mise exec -- python scripts/verify_cross_platform_registry.py
mise exec -- uv run --directory app/backend --no-sync pytest -o addopts= -q --tb=short
mise exec -- uv run --directory packages/contracts --no-sync pytest -o addopts= -q
mise exec -- pnpm generate:contracts
mise exec -- pnpm typecheck
mise exec -- pnpm --filter @syncore-ylx/web test src/api/client.test.ts
mise exec -- python scripts/check_docs.py
~~~
