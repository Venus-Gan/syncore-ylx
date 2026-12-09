from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[3]


def load_parser() -> ModuleType:
    spec = importlib.util.spec_from_file_location("boundary_ast", ROOT / "scripts/boundary_ast.py")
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


@pytest.fixture()
def source_root(tmp_path: Path) -> Path:
    root = tmp_path / "src"
    for relative in (
        "application/__init__.py",
        "application/runs/__init__.py",
        "application/runs/ports.py",
        "application/runs/sub/__init__.py",
        "application/ports.py",
        "domain/__init__.py",
        "domain/execution.py",
        "db_models.py",
        "runtime/__init__.py",
        "runtime/octop/__init__.py",
        "runtime/octop/adapter.py",
        "flat_module.py",
    ):
        write_file(root, relative)
    return root


def test_module_for_file_handles_packages_and_namespace_dirs(source_root: Path) -> None:
    parser = load_parser()

    assert parser.module_for_file(source_root, source_root / "application/runs/admission.py") == (
        "application.runs.admission"
    )
    assert parser.module_for_file(source_root, source_root / "application/runs/__init__.py") == "application.runs"
    write_file(source_root, "namespace/deep/mod.py")
    assert parser.module_for_file(source_root, source_root / "namespace/deep/mod.py") == "namespace.deep.mod"
    assert parser.module_for_file(source_root, source_root.parent / "outside.py") is None


@pytest.mark.parametrize(
    ("source", "statement", "expected"),
    [
        ("application/runs/admission.py", "from domain.execution import RunStatus\n", ("domain.execution",)),
        ("application/runs/admission.py", "import flat_module\n", ("flat_module",)),
        ("application/runs/admission.py", "import runtime.octop.adapter as impl\n", ("runtime.octop.adapter",)),
        (
            "application/runs/admission.py",
            "from runtime.octop import adapter as impl\n",
            ("runtime.octop", "runtime.octop.adapter"),
        ),
        (
            "application/runs/admission.py",
            "from runtime.octop.adapter import OctopRuntime\n",
            ("runtime.octop.adapter",),
        ),
        ("application/runs/admission.py", "from db_models import ArtifactRecord\n", ("db_models",)),
        ("application/runs/admission.py", "from db_models import A, B\n", ("db_models",)),
        ("application/runs/admission.py", "from .ports import RuntimeAdapter\n", ("application.runs.ports",)),
        ("application/runs/admission.py", "from . import ports\n", ("application.runs", "application.runs.ports")),
        ("application/runs/sub/mod.py", "from ..ports import RuntimeAdapter\n", ("application.runs.ports",)),
        ("application/runs/sub/mod.py", "from .. import ports\n", ("application.runs", "application.runs.ports")),
        ("application/runs/sub/mod.py", "from ... import ports\n", ("application", "application.ports")),
        ("application/runs/__init__.py", "from . import ports\n", ("application.runs", "application.runs.ports")),
        ("application/runs/admission.py", "from runtime.octop import *\n", ("runtime.octop",)),
        ("application/runs/admission.py", "import fastapi, sqlalchemy\n", ()),
        ("application/runs/admission.py", "from fastapi import Request\n", ()),
    ],
)
def test_internal_targets_cover_absolute_relative_alias_and_deep_imports(
    source_root: Path,
    source: str,
    statement: str,
    expected: tuple[str, ...],
) -> None:
    parser = load_parser()
    path = write_file(source_root, source, statement)
    refs = list(parser.iter_imports(source_root, path))
    targets = [target for ref in refs for target in parser.internal_targets(source_root, ref)]

    assert tuple(sorted(set(targets))) == expected


@pytest.mark.parametrize(
    "statement",
    [
        "from ...domain import VALUE\n",
        "from ....domain import VALUE\n",
    ],
)
def test_relative_import_beyond_top_level_package_is_unresolved(
    source_root: Path,
    statement: str,
) -> None:
    parser = load_parser()
    path = write_file(source_root, "application/runs/admission.py", statement)
    ref = next(iter(parser.iter_imports(source_root, path)))

    with pytest.raises(parser.ImportResolutionError):
        parser.internal_targets(source_root, ref)


def test_prefix_matching_is_segment_aware() -> None:
    parser = load_parser()

    assert parser.matches_prefix("runtime.octop.adapter", "runtime")
    assert parser.matches_prefix("runtime", "runtime")
    assert not parser.matches_prefix("runtime_adapter", "runtime")
    assert not parser.matches_prefix("application.runs.ports_v2", "application.runs.ports")
