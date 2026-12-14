import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CHECKER = ROOT / "scripts" / "check_cross_platform_paths.py"


def run_checker(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER), str(root)],
        check=False,
        capture_output=True,
        text=True,
    )


def test_hardcoded_posix_absolute_path_is_rejected(tmp_path: Path):
    (tmp_path / "test_bad.py").write_text(
        'from pathlib import Path\n\nPath("/workspace")\n',
        encoding="utf-8",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 1
    assert "test_bad.py:3" in result.stderr
    assert "tmp_path" in result.stderr


def test_local_staging_and_package_store_are_excluded_but_project_tests_are_checked(
    tmp_path: Path,
):
    source = 'from pathlib import Path\nPath("/workspace")\n'
    for directory in (".var", ".pnpm-store"):
        dependency = tmp_path / directory / "package" / "tests" / "smoke.py"
        dependency.parent.mkdir(parents=True)
        dependency.write_text(source, encoding="utf-8")

    result = run_checker(tmp_path)
    assert result.returncode == 0, result.stderr

    project = tmp_path / "app" / "backend" / "tests" / "test_project.py"
    project.parent.mkdir(parents=True)
    project.write_text(source, encoding="utf-8")
    result = run_checker(tmp_path)
    assert result.returncode == 1
    assert "test_project.py:2" in result.stderr
    assert "smoke.py" not in result.stderr


def test_platform_neutral_paths_are_accepted(tmp_path: Path):
    (tmp_path / "test_ok.py").write_text(
        "from pathlib import Path\n\n"
        'Path("relative")\n'
        "Path.cwd()\n"
        'Path(Path.cwd().anchor, "workspace")\n',
        encoding="utf-8",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 0
    assert "跨平台路径检查通过" in result.stdout


def test_unclosed_runtime_sqlite_connection_is_rejected(tmp_path: Path):
    """runtime Home 的 SQLite 在 Windows 上被删除前必须关闭，with 不会关闭连接。"""
    (tmp_path / "test_leak.py").write_text(
        "import sqlite3\n"
        "from pathlib import Path\n"
        "home = Path('x') / '.octop'\n"
        "with sqlite3.connect(home / 'memory.sqlite') as connection:\n"
        "    connection.execute('select 1')\n",
        encoding="utf-8",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 1
    assert "WinError 32" in result.stderr


def test_explicitly_closed_runtime_sqlite_is_accepted(tmp_path: Path):
    (tmp_path / "test_closed.py").write_text(
        "import sqlite3\n"
        "from pathlib import Path\n"
        "home = Path('x') / '.octop'\n"
        "connection = sqlite3.connect(home / 'memory.sqlite')\n"
        "try:\n"
        "    connection.execute('select 1')\n"
        "finally:\n"
        "    connection.close()\n",
        encoding="utf-8",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 0, result.stderr


def test_indirect_runtime_sqlite_path_is_rejected(tmp_path: Path):
    (tmp_path / "test_indirect.py").write_text(
        "import sqlite3\n"
        "from pathlib import Path\n"
        "home = Path('x')\n"
        "database_path = home / '.octop' / 'checkpoints.sqlite'\n"
        "with sqlite3.connect(database_path) as connection:\n"
        "    connection.execute('select 1')\n",
        encoding="utf-8",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 1
    assert "with sqlite3.connect(...) as connection 不会关闭连接" in result.stderr


def test_close_comment_does_not_count_as_explicit_close(tmp_path: Path):
    (tmp_path / "test_comment.py").write_text(
        "import sqlite3\n"
        "from pathlib import Path\n"
        "home = Path('x')\n"
        "with sqlite3.connect(home / '.octop' / 'checkpoints.sqlite') as connection:\n"
        "    connection.execute('select 1')\n"
        "# connection.close()\n",
        encoding="utf-8",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 1
    assert "test_comment.py" in result.stderr


def test_contextlib_closing_runtime_sqlite_is_accepted(tmp_path: Path):
    (tmp_path / "test_closing.py").write_text(
        "import sqlite3\n"
        "from contextlib import closing\n"
        "from pathlib import Path\n"
        "home = Path('x')\n"
        "with closing(sqlite3.connect(home / '.octop' / 'checkpoints.sqlite')) as connection:\n"
        "    connection.execute('select 1')\n",
        encoding="utf-8",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 0, result.stderr


def test_workbench_db_read_is_not_treated_as_runtime_home(tmp_path: Path):
    """普通 workbench.db 查询不牵涉 runtime Home 删除，不应被门禁要求关闭。"""
    (tmp_path / "test_workbench.py").write_text(
        "import sqlite3\n"
        "with sqlite3.connect('workbench.db') as connection:\n"
        "    connection.execute('select 1')\n",
        encoding="utf-8",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 0, result.stderr


def test_hardcoded_posix_venv_path_in_ts_test_is_rejected(tmp_path: Path):
    """TS E2E 里写死 .venv/bin 会在 Windows 上 ENOENT。"""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "bad.spec.ts").write_text(
        "const p = join(root, '.venv', 'bin', 'python');\n",
        encoding="utf-8",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 1
    assert "Scripts/python.exe" in result.stderr


def test_platform_aware_venv_path_in_ts_test_is_accepted(tmp_path: Path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "good.spec.ts").write_text(
        "const p = join(root, '.venv', process.platform === 'win32' ? 'Scripts' : 'bin');\n",
        encoding="utf-8",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 0, result.stderr
