from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import yaml

ROOT = Path(__file__).resolve().parents[3]


def load_checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_boundaries", ROOT / "scripts/check_boundaries.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write_repo(root: Path, public_entries: dict[str, list[str]]) -> None:
    policy = {
        "version": 1,
        "cross_unit_imports": "public_only",
        "roots": {
            "app": {"path": "app", "may_import": ["packages"]},
            "apps": {"path": "apps", "may_import": ["packages"]},
            "services": {"path": "services", "may_import": ["services", "packages"]},
            "packages": {"path": "packages", "may_import": ["packages"]},
        },
        "source_roots": [
            "app/backend/src",
            "apps/cli/src",
            ".",
        ],
        "public_entries": public_entries,
        "exclude_dirs": [".venv", "__pycache__"],
    }
    (root / "architecture-policy.yaml").write_text(
        yaml.safe_dump(policy, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def write_file(root: Path, relative: str, content: str = "VALUE = 1\n") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_allowed_imports_and_same_unit_internals_pass(tmp_path: Path) -> None:
    checker = load_checker()
    write_repo(
        tmp_path,
        {
            "packages": ["packages"],
            "app": [],
            "apps": [],
            "services": ["services.api.app.public", "services.worker.app.public"],
        },
    )
    write_file(tmp_path, "packages/python/errors.py", "from packages.python.util import helper\n")
    write_file(tmp_path, "packages/python/util.py")
    write_file(tmp_path, "app/backend/src/app_feature.py", "from packages.python.errors import helper\n")
    write_file(tmp_path, "apps/cli/src/cli_app/main.py", "from packages.python.errors import helper\n")
    write_file(tmp_path, "services/api/app/internal.py")
    write_file(tmp_path, "services/api/app/use.py", "from services.api.app.internal import VALUE\n")
    write_file(tmp_path, "services/worker/app/public.py")
    write_file(tmp_path, "services/api/app/public_import.py", "from services.worker.app.public import VALUE\n")

    assert checker.check_repository(tmp_path) == []


def test_app_importing_service_implementation_is_rejected(tmp_path: Path, capsys) -> None:
    checker = load_checker()
    write_repo(tmp_path, {"packages": ["packages"], "app": [], "apps": [], "services": []})
    write_file(tmp_path, "services/api/app/internal.py")
    source = write_file(tmp_path, "app/backend/src/bad.py", "from services.api.app.internal import VALUE\n")

    violations = checker.check_repository(tmp_path)

    assert len(violations) == 1
    assert violations[0].path == source
    assert "app 不得依赖 services/api" in violations[0].message
    assert checker.main(["--root", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert "架构边界检查失败" in captured.err
    assert "bad.py:1" in captured.err


def test_packages_must_not_depend_on_applications(tmp_path: Path) -> None:
    checker = load_checker()
    write_repo(tmp_path, {"packages": ["packages"], "app": [], "apps": [], "services": []})
    write_file(tmp_path, "apps/cli/src/cli_app/main.py")
    source = write_file(tmp_path, "packages/python/bad.py", "from cli_app.main import VALUE\n")

    violations = checker.check_repository(tmp_path)

    assert len(violations) == 1
    assert violations[0].path == source
    assert "packages 不得依赖 apps/cli" in violations[0].message


def test_relative_and_aliased_deep_imports_are_rejected(tmp_path: Path) -> None:
    checker = load_checker()
    write_repo(
        tmp_path,
        {"packages": ["packages"], "app": [], "apps": [], "services": ["services.worker.app.public"]},
    )
    write_file(tmp_path, "services/worker/app/internal.py")
    relative = write_file(
        tmp_path,
        "services/api/app/feature/mod.py",
        "from ....worker.app.internal import VALUE\n",
    )
    aliased = write_file(
        tmp_path,
        "services/api/app/alias.py",
        "import services.worker.app.internal as hidden\n",
    )

    violations = checker.check_repository(tmp_path)

    assert {violation.path for violation in violations} == {relative, aliased}
    assert all("禁止深层导入 services/worker" in violation.message for violation in violations)


def test_declared_service_public_entry_is_allowed(tmp_path: Path) -> None:
    checker = load_checker()
    write_repo(
        tmp_path,
        {"packages": ["packages"], "app": [], "apps": [], "services": ["services.worker.app.public"]},
    )
    write_file(tmp_path, "services/worker/app/public.py")
    write_file(tmp_path, "services/api/app/use.py", "from services.worker.app import public\n")

    assert checker.check_repository(tmp_path) == []


def test_host_entries_are_granted_only_to_their_desktop_adapters(tmp_path: Path) -> None:
    checker = load_checker()
    write_file(tmp_path, "app/backend/src/main.py")
    write_file(tmp_path, "app/backend/src/contract_gate.py")
    launch = write_file(
        tmp_path,
        "apps/desktop/packaging/assets/launch.py",
        "from contract_gate import initialize_empty_contract as initialize\nimport contract_gate\nimport main\n",
    )
    host = write_file(
        tmp_path,
        "apps/desktop/packaging/assets/staging_host.py",
        "from main import app\nimport main as host\nfrom contract_gate import initialize_empty_contract\n",
    )
    cli = write_file(
        tmp_path,
        "apps/cli/src/syncore_ylx_cli/main.py",
        "import main as host\nfrom contract_gate import initialize_empty_contract\nfrom app.backend.src import main\n",
    )
    other = write_file(tmp_path, "apps/desktop/scripts/launch.py", "from main import app\n")
    sibling = write_file(tmp_path, "apps/desktop/packaging/assets/other.py", "import contract_gate\n")

    violations = checker.check_repository(tmp_path, ROOT / "architecture-policy.yaml")

    assert {(v.path, v.line) for v in violations} == {
        (launch, 3),
        (host, 3),
        (cli, 1),
        (cli, 2),
        (cli, 3),
        (other, 1),
        (sibling, 1),
    }
    assert all("不得依赖 app" in v.message for v in violations)


def test_desktop_adapter_cannot_import_host_internals(tmp_path: Path) -> None:
    checker = load_checker()
    write_file(tmp_path, "app/backend/src/main/__init__.py")
    write_file(tmp_path, "app/backend/src/main/private.py")
    write_file(tmp_path, "app/backend/src/contract_gate.py")
    write_file(tmp_path, "app/backend/src/config.py")
    host = write_file(
        tmp_path,
        "apps/desktop/packaging/assets/staging_host.py",
        "from main import app, private as hidden\n"
        "import main.private as hidden\n"
        "from main.private import VALUE\n"
        "from app.backend.src import main, config\n"
        "from config import Settings\n",
    )
    launch = write_file(
        tmp_path,
        "apps/desktop/packaging/assets/launch.py",
        "import contract_gate.internal\nfrom contract_gate.internal import VALUE\n",
    )

    violations = checker.check_repository(tmp_path, ROOT / "architecture-policy.yaml")

    assert {(v.path, v.line) for v in violations} == {
        (host, 1),
        (host, 2),
        (host, 3),
        (host, 4),
        (host, 5),
        (launch, 1),
        (launch, 2),
    }


def test_dist_staging_is_not_scanned_as_desktop_source(tmp_path: Path) -> None:
    checker = load_checker()
    write_file(tmp_path, "app/backend/src/main.py")
    forbidden = "from app.backend.src.main import VALUE\n"
    write_file(tmp_path, "apps/desktop/dist/staging/host/src/main.py", forbidden)
    write_file(tmp_path, "apps/desktop/dist/staging/linux-x86_64/host/src/main.py", forbidden)
    write_file(tmp_path, "apps/desktop/dist/verification/copy/host/src/main.py", forbidden)
    write_file(tmp_path, "app/frontend/dist/copied.py", "import services.api\n")
    cli = write_file(tmp_path, "apps/cli/src/dist/main.py", forbidden)
    desktop = write_file(tmp_path, "apps/desktop/packaging/dist/main.py", forbidden)
    app = write_file(tmp_path, "app/backend/src/dist/copied.py", "import services.api\n")

    violations = checker.check_repository(tmp_path, ROOT / "architecture-policy.yaml")

    assert {v.path for v in violations} == {cli, desktop, app}


def test_repository_policy_passes() -> None:
    checker = load_checker()

    assert checker.check_repository(ROOT) == []
