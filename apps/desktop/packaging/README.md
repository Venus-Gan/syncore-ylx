# Linux 便携 staging

本目录是 Desktop packaging spike 的共享事实源，不是正式 H8 交付或安装器。

## 边界

- 只支持 Linux x86_64 原生构建；不生成 Tauri bundle、签名或更新包。
- `app/frontend`、`app/backend` 保持唯一前端与 Host 源码；安装布局由构建脚本映射，不镜像重排源码树。
- PBS、CPython、目标 triple 与 SHA-256 固定在 `runtime-lock.json`；镜像仅通过 `PBS_BASE_URL` 临时覆盖，摘要不变。
- [架构策略](../../../architecture-policy.yaml)仅允许 `assets/launch.py` 导入 `contract_gate`、`assets/staging_host.py` 导入 `main`。后者在构建时复制为 `host/run_desktop_host.py`。
- `apps/desktop/dist/` 保存缓存、staging 和临时验收数据，不进入 Git。

## 构建与验收

按[Linux staging 构建与验收手册](../../../docs/runbooks/desktop-linux-staging.md)从仓库根完整构建，再运行重定位验收。`--skip-frontend` 只用于已有前端产物时的脚本迭代。

## 产物布局

```text
linux-x86_64/
├── host/
│   ├── src/
│   ├── migrations/
│   └── run_desktop_host.py
├── web/
├── portable/
│   ├── runtime/
│   ├── packages/
│   ├── launch.sh
│   ├── launch.py
│   ├── verify_imports.py
│   └── requirements.txt
└── release-manifest.json
```

## 清单与安装树

重定位验收在复制完成后、初始化前调用 [verify_manifest.py](verify_manifest.py)。它核对副本 `release-manifest.json` 的格式与版本，按 [runtime-lock.json](runtime-lock.json) 核对平台、Python 和 PBS 的 release、资产名与 SHA-256，再比对仓库 `app/backend/uv.lock`、`pnpm-lock.yaml` 和副本 `portable/requirements.txt` 的 SHA-256。缺失或不匹配时验收失败。

清单检查通过后，[验收脚本](../scripts/verify_linux_staging.sh)记录该副本完整安装树，并在初始化后及 Host 退出后分别与初始快照比较。两次都要求零变化，含已有和新增的 `.pyc`。

## 便携入口

启动必须提供绝对 `SYNCore_DATA_DIR`。验收另提供 `SYNCore_WORKSPACE_DIR`、`SYNCore_DESKTOP_PORT`、`SYNCore_WEB_ORIGIN`、fake runtime 和文件 SecretStore；不使用真实用户数据或 Provider 密钥。

空库初始化使用 `portable/launch.sh --initialize-empty`，正常启动使用 `portable/launch.sh`。两条路径均在首个便携解释器启动时传入 `-I -X "pycache_prefix=$SYNCore_DATA_DIR/cache/pyc"`。不要用系统 Python 直接执行 `launch.py`。

`launch.py` 在隔离根下新建临时工作目录后加载冻结依赖和 Host，避免调用目录或数据根中的 `.env` 改变数据库选择。数据库固定到该根的 `workbench.db`。仅对全新隔离数据根执行空库初始化，沿用旧库 contract gate。
