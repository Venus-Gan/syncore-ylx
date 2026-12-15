from __future__ import annotations

import importlib.util
from pathlib import Path

CHECKER = Path(__file__).resolve().parents[3] / "scripts" / "check_docs.py"


def load_check_docs():
    spec = importlib.util.spec_from_file_location("check_docs", CHECKER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_phase_docs(root: Path, *, implemented: str, detail: str) -> None:
    (root / "docs/specs/local-harness").mkdir(parents=True)
    (root / "docs/status.md").write_text(
        "# 状态\n\n## 1. 当前阶段\n\n"
        "| 阶段 | 状态 | 说明 |\n| --- | --- | --- |\n"
        "| H3 安全 Shell 与编码验证闭环 | 已完成（PR #16 已合并） | 测试 |\n\n"
        "## 2. 版本\n",
        encoding="utf-8",
    )
    (root / "docs/specs/local-harness/README.md").write_text(
        "| 阶段 | 文档 | 目标内容 | 当前实现 |\n| --- | --- | --- | --- |\n"
        f"| H3 | [执行沙箱](h3-execution-sandbox.md) | 目标 | {implemented} |\n",
        encoding="utf-8",
    )
    (root / "docs/specs/local-harness/h3-execution-sandbox.md").write_text(
        f"# H3 Spec\n\n> 状态：{detail}\n", encoding="utf-8"
    )


def bind_paths(module, root: Path, monkeypatch) -> None:
    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "STATUS_FILE", root / "docs/status.md")
    monkeypatch.setattr(module, "PHASE_INDEX", root / "docs/specs/local-harness/README.md")


def test_completed_phase_rejects_unstarted_spec_index_and_unimplemented_spec(tmp_path, monkeypatch):
    write_phase_docs(tmp_path, implemented="未开始", detail="accepted；未实施")
    module = load_check_docs()
    bind_paths(module, tmp_path, monkeypatch)
    failures: list[str] = []
    module.check_phase_spec_consistency(failures)
    assert any("H3 当前实现为未开始" in failure for failure in failures)
    assert any("状态仍含未实施" in failure for failure in failures)


def test_completed_phase_accepts_consistent_spec_state(tmp_path, monkeypatch):
    write_phase_docs(tmp_path, implemented="已实现并集成验收（PR #16 已合并）", detail="accepted；已实现并集成验收")
    module = load_check_docs()
    bind_paths(module, tmp_path, monkeypatch)
    failures: list[str] = []
    module.check_phase_spec_consistency(failures)
    assert failures == []
