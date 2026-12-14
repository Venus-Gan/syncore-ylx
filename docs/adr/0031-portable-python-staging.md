# ADR-0031：采用目录型便携 Python staging 验证桌面交付

> ID：ADR-0031
> 状态：accepted
> 范围：desktop
> 日期：2026-12-14
> Supersedes：无
> Superseded by：无

## 背景与问题

ADR-0021 已确定 Desktop Shell 复用前端与 Python Host sidecar，但 D0 仍依赖仓库相对路径、开发虚拟环境和开发初始化脚本。需要以有限成本验证独立运行时的可行性，同时避免提前承诺完整 H8 的安装、升级和跨平台交付。

## 决策

1. 采用 python-build-standalone、uv 冻结导出和 `--target` 依赖目录组成可重定位 staging，不使用 PyInstaller 或单文件 externalBin。
2. 保留 `app/frontend`、`app/backend` 与 `apps/desktop` 的源码边界；构建脚本负责映射 Host、Web 和 portable 资源，不另建业务前端或后端。
3. Host 的 Web 构建目录通过显式配置注入，开发默认路径保持兼容。初始化和正常启动统一经 `portable/launch.sh`，首个解释器使用 `-I -X "pycache_prefix=$SYNCore_DATA_DIR/cache/pyc"`。进入 Python 后才设置缓存变量会漏掉启动期导入。引导程序在隔离根内创建独立工作目录并指定数据库，避免调用目录的 `.env` 改写数据库选择。
4. [架构策略](../../architecture-policy.yaml)按文件精确授权。仅 `assets/launch.py` 可导入 `contract_gate`，`assets/staging_host.py` 可导入 `main`。授权不扩展到 CLI 或入口子模块。仅排除已登记的 `apps/desktop/dist` 和 `app/frontend/dist` 构建路径，源码中的同名目录仍参与扫描。
5. 本决策只覆盖 Linux x86_64 staging spike。Tauri bundle、正式安装器、Windows/macOS、签名、Updater、升级回滚和完整恢复仍按 H8 独立评审。
6. 运行时锁固定 PBS release、CPython patch、目标 triple 和 SHA-256；同 minor 的开发版本规则不自动等于生产验证版本。

## 备选方案

- PyInstaller 单文件：会改变运行时资源与扩展加载边界，当前没有必要。
- 直接做完整 Tauri 安装包：会同时引入安装布局、进程生命周期和发布验证，超出本 spike 范围。
- 继续依赖系统 Python 或开发 `.venv`：不能证明用户环境可独立运行。

## 后果

- 正面收益：可用可重定位真实 Host 验证依赖闭包和路径设计，后续 H3–H7 的依赖变化有明确复验入口。
- 实施成本：需要维护 PBS 锁、wheel-only 安装、目标依赖版本校验和 staging 资产清单。
- 本 spike 不证明生产 sidecar、真实 Provider、Tauri 生命周期或跨平台可用；这些事项不得由 staging 结果外推。

## 当前架构落点

打包入口见 `apps/desktop/packaging` 和 `apps/desktop/scripts/build_linux_staging.py`；稳定边界见[desktop-local 总览](../modules/desktop-local/overview.md)，操作与验证见[Linux staging 手册](../runbooks/desktop-linux-staging.md)。

## 验证与复审

重定位、清空环境、空库初始化、首页、bootstrap、fake Run/SSE、SIGTERM 和安装树不变是本 spike 的必要检查。初始化后与正常退出后分别对照同一重定位副本的初始快照，包含 `.pyc` 和新增路径。旧摘要遗漏字节码，原因和复现见[桌面历史](../history/desktop-local/2026-12.md)。进入正式 Tauri 打包、支持新平台或 H3 改变执行/依赖闭包时，重新评审并扩大验收。
