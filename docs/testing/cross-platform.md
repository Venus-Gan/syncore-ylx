# 跨平台兼容前置清单

> 适用：任何新模块、新测试、新 E2E 脚本或新构建脚本。  
> 目的：把 Windows/Linux 差异在提交前想完，而不是等 CI 变红。  
> 自动门禁：`scripts/check_cross_platform_paths.py`（`ylx test`、CI、提交前钩子三处生效）。

## 1. 写代码前先问这 6 个问题

1. 这个路径能用 `tmp_path` 或 `Path.cwd().anchor` 派生吗？绝对不能写 `Path("/...")`。
2. 我要启动 Python/Node/浏览器时，解释器路径在两个平台分别是什么？
3. 我断言了文件权限、所有权或可执行位吗？Windows 没有 POSIX mode。
4. 我打开了文件/数据库/子进程，所有分支都会关闭或等待它吗？
5. 我依赖 `fork`、`SIGTERM`、shell 重定向或默认编码吗？
6. 我删除或重命名目录时，Windows 上还有别的句柄占着它吗？

## 2. 已知雷区与正确写法

| 类别 | 错误写法（Windows 会红） | 正确写法 |
| --- | --- | --- |
| POSIX 绝对路径 | `Path("/workspace")` | `tmp_path / "workspace"`、`Path.cwd().anchor` |
| venv 解释器 | `.venv/bin/python` | `sys.executable`；必须定位项目 venv 时按 `os.name == "nt"` 取 `Scripts/python.exe` |
| 权限位断言 | `stat.S_IMODE(...) == 0o700` | `POSIX_ONLY` 跳过，或统一走 `assert_private_mode` / `assert_mode` |
| SQLite 句柄 | `with sqlite3.connect(p) as c:` | `c = sqlite3.connect(p)` + `finally: c.close()`；`with` 只提交事务、不关闭连接 |
| 删除 runtime Home | 直接 `shutil.rmtree`，失败即 500 | 先隔离重命名 + 有限重试；仍占用返回可重试错误（如 `409 runtime_busy`） |
| 子进程输出 | 依赖系统默认编码（Windows 为 cp936） | `encoding="utf-8"`，必要时 `PYTHONIOENCODING=utf-8` |
| 进程控制 | `os.fork`、假设 `SIGTERM` 立即终止 | `subprocess`/spawn，按平台处理终止与等待 |
| 路径比较 | 直接字符串比较 `/` 拼接结果 | `Path.resolve()` / `os.path.normcase`；两端都 `realpathSync` 后再比 |
| Windows 短路径 | 直接比较临时目录返回值 | Windows 可能返回 `RUNNER~1`；Node 必须用 `realpathSync.native`，普通 `realpathSync` 不会展开 8.3 名 |
| 删除被占用 | 一次失败就 500 | 有限重试（`SYNCORE_DELETE_RETRY_SECONDS`），仍失败返回可重试 409，调用方轮询重试 |
| 换行 | 手写 `\r\n` 或按字节断言换行 | 文本模式由平台处理，断言用解析后的值 |
| 端口/网络 | 假定端口立即可用 | 随机高位端口 + 就绪轮询 |

## 3. 自动化门禁覆盖范围

| 检查 | 覆盖 | 说明 |
| --- | --- | --- |
| 硬编码 POSIX 绝对路径 | Python 测试 | `Path("/...")` |
| runtime Home SQLite 未关闭 | Python 测试 + `runtime_fake.py` | AST 识别 `finally close`/`closing()`，追踪简单变量赋值路径；注释不算关闭 |
| TS 硬编码 `.venv/bin` | TypeScript 测试 | 应按 `process.platform` 取 `Scripts`/`bin` |
| 直接断言 `st_mode` | Python 测试 | 函数内有 `sys.platform`/`os.name`/`POSIX_ONLY`/`assert_private_mode` 守卫时放行 |

未覆盖但需人工检查：子进程编码、fork/signal、路径大小写、Windows 短路径、换行、端口与就绪。

## 4. 使用方式

```bash
# 一次性启用提交前检查（仓库内 .githooks）
uv run --directory apps/cli ylx install-hooks

# 手动运行完整门禁
python3 scripts/check_cross_platform_paths.py
```

提交前钩子只跑这一个快速静态检查（秒级），不替代 `ylx test`、CI 的 Windows 作业和 E2E；它负责把最容易复发的路径/句柄/权限问题挡在本地。
