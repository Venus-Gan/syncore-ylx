# H8 Spec：本地交付、升级与完整支持矩阵

> 阶段：H8  
> 状态：accepted；未实施  
> 共同规范：[模块设计](../../architecture/module-design.md)、[执行模型](execution-model.md)  
> 目标：用户可安装、启动、升级、恢复并诊断完整本地 Harness  
> 非目标：市场、账号、云同步、Kafka/Worker、远程控制面或第二套业务模型

## 1. 交付形态与进程所有权

桌面交付由 Tauri 壳、复用的前端构建产物和 Python Host sidecar 组成。Web、Desktop、Headless 复用同一 application、Host SQLite、Run/Attempt 和权限模型，不各自实现业务逻辑。

```text
Desktop shell
  ├─ 启动/探测/停止 Python Host sidecar
  ├─ 展示前端与本地系统能力
  └─ 收集壳诊断

Python Host
  ├─ 持有 FastAPI、SQLite、SecretStore 与 runtime
  ├─ 管理 Agent/工具/子进程生命周期
  └─ 提供本地 API、备份与迁移
```

- sidecar 的启动、就绪、端口/回环认证、异常退出、重启、关闭和版本兼容均由明确 ProcessSupervisor 管理。
- 正式 sidecar 须消除 Rust `TcpListener::bind(0)` 选端口后释放监听、子进程再绑定的 TOCTOU 窗口。初始化与正常启动子进程须使用同一环境变量隔离策略。
- 只允许回环或受控 IPC，不继承宿主代理/凭据，不开放未认证端口。
- Desktop 关闭、Host 崩溃和升级必须先结算活动 Attempt、Job、PTY、Browser、MCP 与未知副作用。
- 前端静态资源由交付物内置，用户无需另装 Python、uv 或 pnpm。
- Linux x86_64 已完成独立 staging 技术 spike，只证明目录型便携 Host 的可重定位与基础运行；未启动本阶段，具体边界见[Desktop staging 手册](../../runbooks/desktop-linux-staging.md)。

## 2. 安装与目录

安装包至少声明产品版本、Host 版本、前端版本、runtime/依赖锁定、目标 OS/架构、最低系统版本、签名和升级兼容范围。

- 生产交付清单除锁文件摘要外，须记录 `host/src`、`migrations` 和 `web` 构建产物各自的文件树摘要。验收前分别与本次构建输入和包内实际内容核对，拒绝锁文件相同但代码或资源过期的包。
- 应用二进制、用户 Workspace、应用数据根、日志、缓存和临时目录分离。
- 数据根保持 ~/.syncore-ylx 或对应平台等价受管目录，不写死开发机路径。
- 安装、升级和卸载不得删除用户 Workspace；卸载是否删除应用数据必须单独显式选择。
- 迁移、备份、密钥和私有 runtime 的权限遵循各 OS 最小权限与 SecretStore 规则。

## 3. 升级、回滚与迁移

1. 升级前检测活动执行并要求结算，创建带版本和所有权清单的备份。
2. 验证安装包签名、digest、目标平台和磁盘空间。
3. 按 Expand/Contract 执行数据库与目录迁移，记录来源版本、目标版本和迁移 hash。
4. 启动新版本执行健康检查和关键读模型/Provider/Conversation/Artifact 校验。
5. 失败时保留旧数据与旧应用，可回滚应用；已经不可向后兼容的迁移必须提供恢复备份路径，不原地强行降级。
6. 更新下载和安装可重入，不使用半写包，不因网络重试重复执行非幂等迁移。

自动更新策略如需开放必须独立评审；首版只要求显式下载、安装和回滚，不在后台静默替换运行中的 Host。

## 4. 离线依赖与恢复

- 本地依赖完整时，安装后的核心对话、已有 Expert/Team/Skill/MCP 配置不因市场不可用而失效。
- 离线 bundle 只作为传输载体，安装后按不可变包与 digest 去重并显式审查。
- 备份覆盖 Host DB 以及声明的 Expert/Workspace memory、checkpoint、Artifact 和必要 runtime 状态；secret 不进入普通备份。
- 恢复必须到新目录，先验证 integrity、所有权、外键、hash 和版本兼容，再允许替换正式数据。
- 恢复副本默认只读，原目录不可访问时仍须可读；原目录可访问时必须证明零写入。重新绑定 Workspace、策略与工具链后才允许新 Attempt。
- H8 不另建恢复状态机；按[执行模型](execution-model.md) 的能力等级复用 H4/H7 语义，并验证各目标平台的 Host 崩溃、sidecar 异常、升级中断和适用的掉电/持久性场景。
- 未覆盖项明确列出，不能把 Host DB 备份宣称为完整灾难恢复。

## 5. 支持矩阵

| 能力 | Linux | Windows | macOS |
| --- | --- | --- | --- |
| Web/Host 核心 | 按实测登记 | 按实测登记 | 按实测登记 |
| Desktop/sidecar | 打包与崩溃/关闭验收 | 打包与崩溃/关闭验收 | 打包与崩溃/关闭验收 |
| SecretStore | Secret Service/受限文件回退 | Windows 凭据/受限文件回退 | Keychain/受限文件回退 |
| Shell 沙箱 | bubblewrap 失败关闭 | 无等价隔离前禁用 | 无等价隔离前禁用 |
| Browser/MCP/Office | 按 adapter 与真实依赖登记 | 按 adapter 与真实依赖登记 | 按 adapter 与真实依赖登记 |
| 显式恢复与故障注入 | 按实测能力等级登记 | 按实测能力等级登记 | 按实测能力等级登记 |
| 安装/升级/恢复 | 每目标包验证 | 每目标包验证 | 每目标包验证 |

未验证能力显示 unsupported/unverified，不静默降低安全级。支持矩阵记录实际版本、依赖和测试证据，不以“代码存在”标记支持。

## 6. 错误与诊断

至少区分 package_corrupted、signature_invalid、unsupported_platform、sidecar_start_failed、sidecar_crashed、port_unavailable、migration_failed、backup_failed、restore_failed、dependency_missing 和 upgrade_required。

- 诊断包包含版本、支持矩阵、脱敏日志、迁移与进程终态，不包含 secret、完整对话、浏览器登录态或私有正文。
- 错误提供用户可执行动作：重试、查看日志、恢复备份、使用旧版本或导出诊断。
- 日志继续遵循 operation/request/trace/run/attempt/invocation 关联与所有权规则。

## 7. 验收与追踪

- LH-DELIVERY-001：各目标安装包可安装、启动、关闭，sidecar 崩溃与端口冲突有确定行为。
- LH-DELIVERY-002：升级、迁移失败、应用回滚、备份恢复和重复安装不破坏数据；隔离副本不访问或写回原根。
- LH-DELIVERY-003：Web/Desktop/Headless 使用同一业务事实，无第二套 Run/Attempt 模型。
- LH-DELIVERY-004：支持矩阵、离线运行、secret、日志与未验证降级真实可检查。
- LH-DELIVERY-005：卸载和删除不误伤用户 Workspace，应用数据处理需要显式选择。
