from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]


def load_checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_internal_architecture",
        ROOT / "scripts/check_internal_architecture.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write_file(root: Path, relative: str, content: str = "VALUE = 1\n") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def write_policy(root: Path, *, hard_deny: list[dict[str, list[str]]] | None = None) -> None:
    policy = {
        "version": 1,
        "source_roots": ["src"],
        "unclassified": "error",
        "baseline": "architecture-baseline.yaml",
        "layers": {
            "shared": {
                "sources": ["errors", "config", "reasoning", "artifacts", "system_open"],
                "may_import": ["shared"],
            },
            "domain": {"sources": ["domain"], "may_import": ["domain"]},
            "application": {
                "sources": ["application"],
                "may_import": ["shared", "domain", "application"],
            },
            "legacy": {
                "sources": ["legacy", "legacy_service", "providers", "coordinator"],
                "may_import": ["shared", "domain", "application", "legacy"],
            },
            "persistence": {
                "sources": ["persistence", "db_models", "store"],
                "may_import": ["shared", "domain", "persistence"],
            },
            "runtime": {
                "sources": ["runtime", "runtime_adapter"],
                "may_import": ["shared", "domain", "runtime", "application.runs.ports"],
            },
            "execution": {
                "sources": ["execution"],
                "may_import": ["shared", "domain", "execution", "application.runs.execution"],
            },
            "approval": {"sources": ["approval_actions"], "may_import": ["shared", "domain", "approval"]},
            "api": {
                "sources": ["api", "schemas"],
                "may_import": ["shared", "domain", "application", "api", "composition"],
            },
            "composition": {"sources": ["composition"], "may_import": ["*"]},
            "root": {"sources": ["main"], "may_import": ["*"]},
        },
        "hard_deny": hard_deny
        if hard_deny is not None
        else [
            {
                "source": "application",
                "targets": [
                    "persistence",
                    "store",
                    "db_models",
                    "runtime",
                    "runtime_adapter",
                    "approval_actions",
                    "api",
                    "schemas",
                    "legacy",
                    "composition",
                    "artifacts",
                    "system_open",
                ],
            },
            {
                "source": "api",
                "targets": [
                    "persistence",
                    "store",
                    "db_models",
                    "runtime",
                    "runtime_adapter",
                    "composition.adapters",
                ],
            },
            {"source": "runtime", "targets": ["persistence", "store", "db_models"]},
            {"source": "execution", "targets": ["persistence", "store", "db_models", "runtime", "runtime_adapter"]},
            {"source": "persistence", "targets": ["runtime", "runtime_adapter", "api", "schemas"]},
            {"source": "approval", "targets": ["persistence", "store", "db_models", "api", "schemas"]},
            {
                "source": "domain",
                "targets": [
                    "shared",
                    "application",
                    "legacy",
                    "persistence",
                    "runtime",
                    "execution",
                    "approval",
                ],
            },
            {
                "source": "shared",
                "targets": ["domain", "application", "legacy", "persistence", "runtime", "execution"],
            },
        ],
    }
    (root / "app/backend").mkdir(parents=True, exist_ok=True)
    (root / "app/backend/architecture-policy.yaml").write_text(
        yaml.safe_dump(policy, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    (root / "app/backend/src").mkdir(parents=True, exist_ok=True)


def write_baseline(root: Path, entries: list[dict[str, object]]) -> None:
    payload = {"version": 1, "policy": "architecture-policy.yaml", "entries": entries}
    (root / "app/backend/architecture-baseline.yaml").write_text(
        yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def entry(source: str, target: str, count: int = 1, **extra: object) -> dict[str, object]:
    data: dict[str, object] = {
        "id": "legacy-test",
        "source": source,
        "target": target,
        "count": count,
        "reason": "测试存量",
        "owner": "H1-G6b",
        "remove_by": "H2",
    }
    data.update(extra)
    return data


def setup_repo(tmp_path: Path) -> Path:
    write_policy(tmp_path)
    for relative in (
        "application/__init__.py",
        "application/runs/__init__.py",
        "application/runs/ports.py",
        "application/runs/execution.py",
        "application/use_case.py",
        "domain/__init__.py",
        "domain/execution.py",
        "domain/policy.py",
        "errors.py",
        "config.py",
        "reasoning.py",
        "artifacts.py",
        "system_open.py",
        "runtime/__init__.py",
        "runtime/octop/__init__.py",
        "runtime/octop/adapter.py",
        "runtime_adapter.py",
        "execution/__init__.py",
        "execution/fake.py",
        "persistence/__init__.py",
        "persistence/repositories/__init__.py",
        "persistence/repositories/run.py",
        "db_models.py",
        "store.py",
        "approval_actions.py",
        "api/__init__.py",
        "schemas.py",
        "composition/__init__.py",
        "composition/adapters.py",
        "composition/records.py",
        "composition/services.py",
        "legacy.py",
        "providers.py",
        "coordinator.py",
        "main.py",
    ):
        write_file(tmp_path, f"app/backend/src/{relative}")
    write_baseline(tmp_path, [])
    return tmp_path


def kinds(violations: list[object]) -> list[str]:
    return [violation.kind for violation in violations]


def test_allowed_internal_directions_pass(tmp_path: Path) -> None:
    checker = load_checker()
    root = setup_repo(tmp_path)
    write_file(
        root,
        "app/backend/src/application/use_case.py",
        "from domain.execution import RunStatus\n"
        "from errors import WorkbenchError\n"
        "from reasoning import resolve_reasoning_level\n"
        "from .runs.ports import RuntimeAdapter\n",
    )
    write_file(root, "app/backend/src/domain/execution.py", "from .policy import VALUE\n")
    write_file(
        root,
        "app/backend/src/api/route.py",
        "from application.use_case import VALUE\nfrom composition import services\nfrom schemas import Payload\n",
    )
    write_file(
        root,
        "app/backend/src/runtime/octop/adapter.py",
        "from application.runs.ports import RuntimeAdapter\nfrom domain.execution import RunStatus\n",
    )
    write_file(
        root,
        "app/backend/src/execution/fake.py",
        "from application.runs.execution import ExecutionBackend\nfrom domain.execution import RunStatus\n",
    )
    write_file(
        root,
        "app/backend/src/persistence/rest.py",
        "from db_models import Record\nfrom domain.execution import RunStatus\n",
    )
    write_file(
        root,
        "app/backend/src/main.py",
        "from api import router\nfrom runtime.octop.adapter import VALUE\n",
    )

    assert checker.check_repository(root) == []


@pytest.mark.parametrize(
    ("source", "statement", "target"),
    [
        ("application/use_case.py", "from runtime.octop.adapter import VALUE\n", "runtime.octop.adapter"),
        ("application/use_case.py", "import runtime_adapter as impl\n", "runtime_adapter"),
        ("application/use_case.py", "from db_models import Record\n", "db_models"),
        ("application/use_case.py", "from store import VALUE\n", "store"),
        ("application/use_case.py", "from providers import VALUE\n", "providers"),
        ("application/use_case.py", "from approval_actions import VALUE\n", "approval_actions"),
        ("application/use_case.py", "from schemas import Payload\n", "schemas"),
        ("application/use_case.py", "from api import router\n", "api"),
        ("application/use_case.py", "from composition.adapters import VALUE\n", "composition.adapters"),
        ("application/use_case.py", "from artifacts import resolve_artifact_path\n", "artifacts"),
        ("application/use_case.py", "from system_open import VALUE\n", "system_open"),
        ("api/route.py", "from db_models import Record as Model\n", "db_models"),
        ("api/route.py", "from store import VALUE\n", "store"),
        ("api/route.py", "from persistence.repositories import run\n", "persistence.repositories.run"),
        ("api/route.py", "import runtime.octop.adapter as impl\n", "runtime.octop.adapter"),
        ("api/route.py", "from composition import adapters\n", "composition.adapters"),
        ("runtime/octop/adapter.py", "from persistence.repositories import run\n", "persistence.repositories.run"),
        ("runtime/octop/adapter.py", "from store import VALUE\n", "store"),
        ("runtime/octop/adapter.py", "from db_models import Record\n", "db_models"),
        ("execution/fake.py", "from persistence.repositories import run\n", "persistence.repositories.run"),
        ("execution/fake.py", "from runtime_adapter import VALUE\n", "runtime_adapter"),
        ("persistence/rest.py", "from runtime.octop.adapter import VALUE\n", "runtime.octop.adapter"),
        ("persistence/rest.py", "from schemas import Payload\n", "schemas"),
        ("domain/execution.py", "from config import VALUE\n", "config"),
        ("domain/execution.py", "from application.use_case import VALUE\n", "application.use_case"),
        ("errors.py", "from domain.execution import RunStatus\n", "domain.execution"),
    ],
)
def test_hard_denied_imports_fail_without_baseline(
    tmp_path: Path,
    source: str,
    statement: str,
    target: str,
) -> None:
    checker = load_checker()
    root = setup_repo(tmp_path)
    write_file(root, f"app/backend/src/{source}", statement)

    violations = checker.check_repository(root)

    assert any(v.kind == "HARD" and v.target == target for v in violations), violations


def test_relative_beyond_top_level_and_unclassified_modules_fail(tmp_path: Path) -> None:
    checker = load_checker()
    root = setup_repo(tmp_path)
    write_file(root, "app/backend/src/application/deep.py", "from ...domain import VALUE\n")
    write_file(root, "app/backend/src/new_area/mod.py", "from domain.execution import VALUE\n")

    violations = checker.check_repository(root)

    assert "UNRESOLVED" in kinds(violations)
    assert "UNCLASSIFIED" in kinds(violations)


def test_duplicate_protocol_port_is_hard_denied(tmp_path: Path) -> None:
    checker = load_checker()
    root = setup_repo(tmp_path)
    write_file(
        root,
        "app/backend/src/application/runs/ports.py",
        "from typing import Protocol\nclass RuntimeAdapter(Protocol): ...\n",
    )
    write_file(
        root,
        "app/backend/src/runtime_adapter.py",
        "from typing import Protocol\nclass RuntimeAdapter(Protocol): ...\n",
    )

    violations = checker.check_repository(root)

    duplicate = [v for v in violations if v.kind == "DUPLICATE_PORT"]
    assert duplicate and "RuntimeAdapter" in duplicate[0].message


def test_exact_legacy_baseline_passes_and_is_reportable(tmp_path: Path) -> None:
    checker = load_checker()
    root = setup_repo(tmp_path)
    write_file(root, "app/backend/src/legacy.py", "from db_models import Record\n")
    write_baseline(root, [entry("app/backend/src/legacy.py", "db_models")])

    violations = checker.check_repository(root)

    assert violations == []
    assert checker.baseline_count(root) == 1


def test_new_import_on_same_target_fails_even_when_baseline_exists(tmp_path: Path) -> None:
    checker = load_checker()
    root = setup_repo(tmp_path)
    write_file(root, "app/backend/src/legacy.py", "from db_models import A\nfrom db_models import B\n")
    write_baseline(root, [entry("app/backend/src/legacy.py", "db_models")])

    violations = checker.check_repository(root)

    assert any(v.kind == "NEW" and v.target == "db_models" for v in violations)


def test_new_file_same_target_fails_even_when_target_is_baselined(tmp_path: Path) -> None:
    checker = load_checker()
    root = setup_repo(tmp_path)
    write_file(root, "app/backend/src/legacy.py", "from db_models import A\n")
    write_file(root, "app/backend/src/legacy_service.py", "from db_models import B\n")
    write_baseline(root, [entry("app/backend/src/legacy.py", "db_models")])

    violations = checker.check_repository(root)

    assert any(v.kind == "NEW" and v.source == "app/backend/src/legacy_service.py" for v in violations)


def test_missing_or_decreased_actual_edges_make_baseline_stale(tmp_path: Path) -> None:
    checker = load_checker()
    root = setup_repo(tmp_path)
    write_file(root, "app/backend/src/legacy.py", "from db_models import A\n")
    write_baseline(
        root,
        [
            entry("app/backend/src/legacy.py", "db_models", 2),
            entry("app/backend/src/legacy.py", "store", 1),
        ],
    )

    violations = checker.check_repository(root)

    stale = [v for v in violations if v.kind == "STALE"]
    assert {v.target for v in stale} == {"db_models", "store"}


@pytest.mark.parametrize(
    "entries",
    [
        [entry("app/backend/src/legacy.py", "db_models"), entry("app/backend/src/legacy.py", "db_models")],
        [entry("app/backend/src/legacy.py", "db_models", 0)],
        [entry("app/backend/src/legacy.py", "db_models", unknown="x")],
        [entry("app/backend/src/legacy.py", "*")],
    ],
)
def test_invalid_baseline_configuration_is_rejected(tmp_path: Path, entries: list[dict[str, object]]) -> None:
    checker = load_checker()
    root = setup_repo(tmp_path)
    write_baseline(root, entries)

    with pytest.raises(checker.BaselineError):
        checker.check_repository(root)


def test_baseline_entry_for_hard_denied_edge_is_configuration_error(tmp_path: Path) -> None:
    checker = load_checker()
    root = setup_repo(tmp_path)
    write_file(root, "app/backend/src/application/use_case.py", "from db_models import Record\n")
    write_baseline(root, [entry("app/backend/src/application/use_case.py", "db_models")])

    with pytest.raises(checker.BaselineError):
        checker.check_repository(root)


@pytest.mark.parametrize(
    ("base", "current", "expected"),
    [
        ({("a", "db_models"): 1}, {("a", "db_models"): 2}, ["edge"]),
        ({("a", "db_models"): 1}, {("a", "db_models"): 1, ("b", "store"): 1}, ["new-edge"]),
        ({("a", "db_models"): 2}, {("a", "db_models"): 1}, []),
        ({("a", "db_models"): 1, ("b", "store"): 1}, {("a", "db_models"): 1}, []),
    ],
)
def test_baseline_growth_is_compared_per_source_and_target(
    base: dict[tuple[str, str], int],
    current: dict[tuple[str, str], int],
    expected: list[str],
) -> None:
    checker = load_checker()

    failures = checker.compare_baseline_growth(base, current)

    assert [failure.code for failure in failures] == expected


def test_same_target_source_rekey_is_rejected_as_a_new_edge() -> None:
    checker = load_checker()

    failures = checker.compare_baseline_growth(
        {("app/backend/src/legacy.py", "db_models"): 1},
        {("app/backend/src/legacy_service.py", "db_models"): 1},
    )

    assert [failure.code for failure in failures] == ["new-edge"]
    assert "legacy_service.py" in failures[0].message
    assert "db_models" in failures[0].message


def test_base_ref_comparison_rejects_baseline_expansion(tmp_path: Path) -> None:
    checker = load_checker()
    root = setup_repo(tmp_path)
    write_file(root, "app/backend/src/legacy.py", "from db_models import A\n")
    write_baseline(root, [entry("app/backend/src/legacy.py", "db_models")])
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=root, check=True)
    base_ref = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()
    write_file(root, "app/backend/src/legacy_service.py", "from db_models import B\n")
    write_baseline(
        root,
        [
            entry("app/backend/src/legacy.py", "db_models"),
            entry("app/backend/src/legacy_service.py", "db_models"),
        ],
    )

    failures = checker.check_baseline_against_ref(root, base_ref)

    assert {failure.code for failure in failures} == {"new-edge"}


def test_repository_scan_is_zero_new_and_zero_stale() -> None:
    checker = load_checker()

    assert checker.check_repository(ROOT) == []
    assert checker.baseline_count(ROOT) > 0
