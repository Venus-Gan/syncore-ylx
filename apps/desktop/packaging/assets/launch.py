"""从可重定位 staging 启动或显式初始化 Python Host。"""

import os
import sys


def main() -> None:
    # 只用冻结模块引导；直接调用 launch.py 时，也在任何业务导入前重启到同一隔离解释器。
    data_dir = os.environ.get("SYNCore_DATA_DIR")  # noqa: SIM112 - 既有 SYNCore_ 环境契约
    if not data_dir or not os.path.isabs(data_dir):
        raise SystemExit("SYNCore_DATA_DIR 必须是显式绝对隔离数据目录")
    cache = os.path.join(data_dir, "cache", "pyc")
    os.environ["PYTHONPYCACHEPREFIX"] = cache
    if not sys.flags.isolated or sys.pycache_prefix != cache:
        os.execv(sys.executable, [sys.executable, "-I", "-X", f"pycache_prefix={cache}", *sys.argv])

    import argparse
    import site
    import tempfile
    from contextlib import chdir
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--initialize-empty", action="store_true", help="显式初始化无旧业务数据的隔离数据根")
    arguments = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    packages = root / "portable" / "packages"
    host_source = root / "host" / "src"
    web_dist = root / "web"
    for directory in (packages, host_source, web_dist):
        if not directory.is_dir():
            raise SystemExit(f"staging 资源缺失：{directory}")
    os.environ.pop("PYTHONHOME", None)
    os.environ["PYTHONPATH"] = ""
    # Settings 不区分大小写；便携模式仅接受规范拼写，防止同名别名覆盖显式数据根等配置。
    for key in list(os.environ):
        prefix, _, field = key.partition("_")
        if prefix.upper() == "SYNCORE" and key != f"SYNCore_{field.upper()}":
            del os.environ[key]
    os.environ["SYNCore_WEB_DIST"] = str(web_dist)  # noqa: SIM112 - 既有 SYNCore_ 环境契约
    data = Path(data_dir).resolve()
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.environ["HOME"] = str(data)
    database_url = f"sqlite:///{(data / 'workbench.db').as_posix()}"
    os.environ["SYNCore_DATABASE_URL"] = database_url  # noqa: SIM112 - 既有 SYNCore_ 环境契约
    # 使用每次新建的空工作目录，不读取调用方或数据根中的 .env。
    with tempfile.TemporaryDirectory(dir=data) as workdir, chdir(workdir):
        site.addsitedir(str(packages))
        sys.path.insert(0, str(host_source))
        run_host(arguments.initialize_empty, data, database_url, root / "host" / "run_desktop_host.py")


def run_host(initialize: bool, data, database_url: str, entry) -> None:
    import runpy

    if initialize:
        from contract_gate import initialize_empty_contract

        result = initialize_empty_contract(database_url, data)
        print(f"空库初始化完成：{result['mode']}")
        return
    os.environ["SYNCore_DESKTOP"] = "1"  # noqa: SIM112 - 既有 SYNCore_ 环境契约
    sys.argv = [sys.argv[0]]
    try:
        runpy.run_path(str(entry), run_name="__main__")
    except SystemExit as exc:
        raise SystemExit(exc.code) from None


if __name__ == "__main__":
    main()
