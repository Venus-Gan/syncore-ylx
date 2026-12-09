# ADR-0012：本地工作台使用 ~/.syncore-ylx 作为应用数据根

> ID：ADR-0012  
> 状态：superseded
> 范围：agent-workbench  
> 日期：2026-12-04  
> Supersedes：无  
> Superseded by：[ADR-0018](0018-workspace-runtime-data-layout.md)

## 背景与问题

本地工作台当前在 [config.py](../../app/backend/src/config.py) 中用 `Path(__file__).resolve().parents[4]` 推导仓库内的 `.var/agent` 作为数据目录。这种方式只适用于源码工作区：PyInstaller 解包目录、安装目录和 Tauri 资源目录都可能只读或随进程退出而消失，不能作为发布形态的数据落点。

产品已确定采用与 Codex、Claude、DSH 类似的用户主目录约定，数据根固定为 `~/.syncore-ylx`。同时需要区分两类目录：

- **Workspace**：用户选择的本地项目目录，是文件工具读写根；
- **Agent Home**：应用管理的 runtime 私有状态目录，保存 checkpoint、memory、session 和产物元数据。

如果两者混在一起，用户项目里会出现 `.octop` 等应用内部文件，难以备份和迁移。

## 决策

1. 应用数据根固定为 `Path.home() / ".syncore-ylx"`，不在运行时推导仓库路径，也不使用 platformdirs 的平台默认目录。
2. `SYNCore_DATA_DIR` 作为显式覆盖，值指向完整数据根；测试、嵌入式宿主和便携部署使用该变量。相对路径按启动进程的 cwd 解析并记录实际路径，发布形态应注入绝对路径。
3. `SYNCore_DATABASE_URL` 只作为高级覆盖。未设置时数据库为 `sqlite:///<data_root>/workbench.db`；设置后数据库可以与数据根分离，搬迁时必须分别处理，文档不得把两者视为同一对象。
4. 数据目录不可创建或不可写时启动失败并报告路径，不回退到仓库、cwd 或临时目录。
5. `.env` 的读取由启动入口显式控制，库代码不依赖启动 cwd 自动寻找仓库文件。

### 目录布局

```text
~/.syncore-ylx/
├── workbench.db              # Profile、Workspace、Conversation、Run 与读模型
├── providers.yaml            # Provider 和模型配置，不含明文密钥
├── settings.json             # 本地应用设置
├── agents/
│   └── <profile-id>/         # 每个专家的 Agent Home
│       ├── .octop/           # checkpoint、memory、session
│       └── artifacts/
├── logs/
└── cache/
```

用户 Workspace 不在应用数据根下：

```text
~/Projects/my-project/        # Workspace 的真实目录
```

### 路径与权限

- 数据根权限为 `0700`；数据库、配置和回退凭据文件为 `0600`。
- Provider 密钥不写入 `providers.yaml`、SQLite、日志或普通 API 响应。首选系统凭据库，回退文件必须限制权限并在界面说明。
- 默认专家的文件工具根是用户 Workspace；Agent Home 只保存 runtime 私有状态。专家的受管目录可以作为其 Workspace 和 Agent Home，但两者仍是不同语义。
- 数据根中的绝对路径不得成为 Workspace 或 Agent Home 的唯一事实源；Workspace 使用单独记录，Agent Home 由 Profile 标识派生。

### 旧数据迁移

当前仅存在开发期 `.var/agent` 数据。实施时提供一次性迁移，顺序为：

1. 停止后端；
2. 备份数据库和 Agent Home；
3. 复制到 `~/.syncore-ylx`；
4. 将 Profile 的绝对 workspace 转换为 Workspace 记录和相对归属；
5. 校验 SQLite 完整性和 Artifact 可读性；
6. 记录迁移结果。

应用启动不得自动扫描仓库中的旧目录，也不得在目标目录非空时静默覆盖。迁移工具的具体命令在 Runbook 中补充。

## 备选方案

- **继续使用仓库 `.var/agent`**：开发和测试方便，但发布后路径失效，且把应用状态与仓库生命周期绑定，否决。
- **使用 platformdirs 的平台数据目录**：符合各平台惯例，但与已确定的 Codex/Claude/DSH 风格不一致，且 Windows 下 LocalAppData 与用户预期的主目录不统一，否决。
- **全部放进用户 Workspace**：迁移直观，但会污染项目目录，并把应用私有状态暴露给文件工具，否决。
- **只改默认路径、不迁移旧数据**：实现成本最低，但会表现为历史数据丢失，否决。

## 后果

- 本地工作台不再依赖仓库路径，后续 PyInstaller/Tauri 外壳只需注入数据根。
- 数据备份需要同时覆盖数据库、Workspace 和 Agent Home；只备份 `workbench.db` 不完整。
- 旧数据需要一次迁移，迁移期间必须停止写入。
- 自定义数据库 URL 会让数据库与数据根分离，部署和排障文档必须明确提示。
- 需要新增数据路径诊断入口，例如 `ylx data path` 或健康检查字段。

## 当前架构落点

- [config.py](../../app/backend/src/config.py) 已使用 `Path.home() / ".syncore-ylx"`，并支持 `SYNCore_DATA_DIR` 覆盖与 `0700/0600` 权限。
- [main.py](../../app/backend/src/main.py) 已装配数据根、Workspace/Expert 运行 Home 与旧 Home 清理；不再创建仓库内 `.var/agent`，也不再写旧 default Profile 镜像。
- [store.py](../../app/backend/src/store.py) 以 WorkspaceRuntimeConfig/Expert 的所有权与运行 Home 替代 Profile 绝对 workspace；具体身份迁移见 ADR-0030。
- [迁移脚本](../../scripts/migrate_legacy_workbench.py) 只做只读检查与备份恢复指引；09 后不再自动导入旧表或复制旧目录。
- Workspace、专家和 Agent Home 的关系由 [ADR-0013](0013-workspace-profile-agent-home.md) 定义。
- 总体架构见[总体架构](../architecture/overview.md)，模块状态见[Agent 工作台总览](../modules/agent-workbench/overview.md)。

## 验证与复审

实施后至少验证：

- 全新启动在 `~/.syncore-ylx` 创建数据库和 Agent Home，仓库内不产生运行数据；
- `SYNCore_DATA_DIR` 指向临时目录时所有路径随之变化；
- 搬迁数据根后历史、产物和 runtime 状态仍可读；
- 只读目录启动失败并给出可操作错误；
- WAL 模式下的备份与恢复可重复执行；
- 旧 `.var/agent` 迁移成功且不重复执行。

出现新的平台安装约定、便携模式或用户要求改变固定目录时，复审本决策并新建 ADR，不直接改写本记录。
