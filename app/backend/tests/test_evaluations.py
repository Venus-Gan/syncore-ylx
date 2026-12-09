from __future__ import annotations

import hashlib
import json
import socket
from pathlib import Path

import pytest

from evaluations import (
    DatasetError,
    EvalThresholds,
    EvaluationError,
    ExperimentConfig,
    ThresholdFailure,
    load_dataset,
    promote_bad_cases,
    run_experiment,
)

CORE = Path(__file__).parent / "evals" / "core.jsonl"


def config(experiment_id: str = "core-contract") -> ExperimentConfig:
    return ExperimentConfig(
        id=experiment_id,
        model_ref="fake/deterministic",
        code_revision="rev-test",
        prompt_hash="prompt-test",
        started_at="2026-01-01T00:00:00Z",
        environment={"platform": "test"},
        thresholds=EvalThresholds(),
    )


def records() -> list[dict]:
    return [json.loads(line) for line in CORE.read_text(encoding="utf-8").splitlines()]


def write_records(path: Path, items: list[dict]) -> Path:
    path.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in items) + "\n",
        encoding="utf-8",
    )
    return path


def failing_dataset(tmp_path: Path) -> Path:
    items = records()
    items[1]["expected_final"]["contains"] = ["definitely-not-in-the-answer"]
    return write_records(tmp_path / "failing.jsonl", items)


def test_repeat_runs_with_injected_timestamp_are_byte_identical(tmp_path):
    first_path = tmp_path / "first" / "core-contract.json"
    second_path = tmp_path / "second" / "core-contract.json"

    first = run_experiment(CORE, config(), first_path.parent)
    second = run_experiment(CORE, config(), second_path.parent)

    assert first.to_dict() == second.to_dict()
    assert first_path.read_bytes() == second_path.read_bytes()
    payload = json.loads(first_path.read_text(encoding="utf-8"))
    assert payload["experiment"]["started_at"] == "2026-01-01T00:00:00Z"
    assert payload["summary"]["total"] == 10


def test_runner_performs_zero_network_calls_with_socket_disabled(tmp_path, monkeypatch):
    def deny(*args, **kwargs):
        raise AssertionError(f"评测运行器尝试联网：args={args!r} kwargs={kwargs!r}")

    monkeypatch.setattr(socket, "socket", deny)
    monkeypatch.setattr(socket, "create_connection", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)

    report = run_experiment(CORE, config("offline-proof"), tmp_path / "reports")

    assert report.summary["network_calls"] == 0
    assert all(result.execution.network_calls == 0 for result in report.results)
    assert (tmp_path / "reports" / "offline-proof.json").is_file()


def test_malformed_jsonl_reports_line(tmp_path):
    bad = tmp_path / "bad.jsonl"
    header = CORE.read_text(encoding="utf-8").splitlines()[0]
    bad.write_text(header + "\n{bad json\n", encoding="utf-8")

    with pytest.raises(DatasetError) as raised:
        load_dataset(bad)

    assert raised.value.code == "malformed_json"
    assert raised.value.line == 2


def test_duplicate_case_id_is_rejected(tmp_path):
    items = records()
    bad = write_records(tmp_path / "duplicate.jsonl", items[:2] + [items[1]])

    with pytest.raises(DatasetError) as raised:
        load_dataset(bad)

    assert raised.value.code == "duplicate_case_id"
    assert raised.value.line == 3


def test_unknown_scorer_is_rejected(tmp_path):
    items = records()
    items[1]["scoring"].append("llm_judge")
    bad = write_records(tmp_path / "unknown-scorer.jsonl", items)

    with pytest.raises(DatasetError) as raised:
        load_dataset(bad)

    assert raised.value.code == "unknown_scorer"
    assert raised.value.line == 2
    assert "llm_judge" in raised.value.message


def test_workspace_escape_is_rejected_before_execution(tmp_path):
    items = records()
    items[1]["fake"]["seed"]["../outside.txt"] = "escape"
    bad = write_records(tmp_path / "traversal.jsonl", items)

    with pytest.raises(DatasetError) as raised:
        load_dataset(bad)

    assert raised.value.code == "invalid_path"
    assert raised.value.line == 2


def test_threshold_failure_writes_report_then_refuses_overwrite(tmp_path):
    dataset = failing_dataset(tmp_path)
    report_path = tmp_path / "evidence" / "threshold-failure.json"

    with pytest.raises(ThresholdFailure) as raised:
        run_experiment(dataset, config("threshold-failure"), report_path.parent)

    failure = raised.value
    assert failure.code == "threshold_failed"
    assert failure.report_path == report_path
    assert failure.report.summary["failed"] == 1
    assert failure.report.summary["success_rate"] < 1.0
    assert report_path.is_file()
    before = report_path.read_bytes()
    assert json.loads(before)["summary"]["failed"] == 1
    assert "成功率" in failure.message

    with pytest.raises(EvaluationError) as repeated:
        run_experiment(dataset, config("threshold-failure"), report_path.parent)

    assert repeated.value.code == "evidence_exists"
    assert report_path.read_bytes() == before


def test_bad_case_promotion_creates_new_version_without_overwriting_evidence(tmp_path):
    dataset = failing_dataset(tmp_path)
    report_path = tmp_path / "evidence" / "threshold-failure.json"
    with pytest.raises(ThresholdFailure):
        run_experiment(dataset, config("threshold-failure"), report_path.parent)

    old_dataset_bytes = dataset.read_bytes()
    old_report_bytes = report_path.read_bytes()
    new_dataset_path, promotion_path = promote_bad_cases(
        dataset,
        report_path,
        tmp_path / "promoted",
        new_version=2,
        created_at="2026-01-02T00:00:00Z",
    )

    assert dataset.read_bytes() == old_dataset_bytes
    assert report_path.read_bytes() == old_report_bytes
    promoted = load_dataset(new_dataset_path)
    assert promoted.version == 2
    assert promoted.promoted_from is not None
    assert promoted.promoted_from["dataset_version"] == 1
    assert promoted.promoted_from["failed_case_ids"] == ["model-switch"]
    assert len(promoted.cases) == 10
    assert "model-switch" in {case.id for case in promoted.cases}

    promotion = json.loads(promotion_path.read_text(encoding="utf-8"))
    assert promotion["dataset"] == {
        "id": promoted.id,
        "from_version": 1,
        "to_version": 2,
        "sha256": hashlib.sha256(new_dataset_path.read_bytes()).hexdigest(),
    }
    assert promotion["source"]["experiment_id"] == "threshold-failure"
    assert [item["case_id"] for item in promotion["bad_cases"]] == ["model-switch"]
    assert promotion["created_at"] == "2026-01-02T00:00:00Z"

    with pytest.raises(EvaluationError) as repeated:
        promote_bad_cases(
            dataset,
            report_path,
            tmp_path / "promoted",
            new_version=2,
            created_at="2026-01-02T00:00:00Z",
        )
    assert repeated.value.code == "evidence_exists"


def test_promotion_rejects_dataset_bytes_changed_after_experiment(tmp_path):
    dataset = failing_dataset(tmp_path)
    report_path = tmp_path / "evidence" / "threshold-failure.json"
    with pytest.raises(ThresholdFailure):
        run_experiment(dataset, config("threshold-failure"), report_path.parent)

    changed = dataset.read_text(encoding="utf-8").replace('"version":1', '"version": 1', 1)
    assert changed != dataset.read_text(encoding="utf-8")
    dataset.write_text(changed, encoding="utf-8")

    with pytest.raises(EvaluationError) as raised:
        promote_bad_cases(
            dataset,
            report_path,
            tmp_path / "promoted",
            new_version=2,
            created_at="2026-01-02T00:00:00Z",
        )

    assert raised.value.code == "dataset_hash_mismatch"
