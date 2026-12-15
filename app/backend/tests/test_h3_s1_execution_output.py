from __future__ import annotations

import pytest
from test_h1_execution_fake import _request


@pytest.mark.parametrize(
    ("size", "expected_omitted"),
    [(23, 0), (24, 0), (25, 18)],
)
async def test_preview_byte_boundaries_preserve_head_tail_and_omitted(tmp_path, size, expected_omitted):
    from domain.policy import ExecutionLimits
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    backend = FakeExecutionBackend(FakeExecutionScenario(stdout="A" * size))
    handle = await backend.start(_request(tmp_path, limits=ExecutionLimits(output_bytes=24)))

    result = await handle.wait()

    assert result.stdout_omitted_bytes == expected_omitted
    assert result.output_truncated is (expected_omitted > 0)
    assert len(result.stdout_preview.encode("utf-8")) <= 24
    if expected_omitted:
        assert result.stdout_preview.startswith("A")
        assert result.stdout_preview.endswith("A")
        assert "truncated" in result.stdout_preview
    else:
        assert result.stdout_preview == "A" * size


async def test_events_carry_identity_and_backend_close_is_idempotent(tmp_path):
    import pytest

    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    backend = FakeExecutionBackend(FakeExecutionScenario(stdout="tick", delay_seconds=30))
    request = _request(tmp_path)
    handle = await backend.start(request)

    await backend.close()
    await backend.close()

    result = await handle.wait()
    events = [event async for event in handle.events()]
    assert result.cancelled is True
    assert len([event for event in events if event.type == "exited"]) == 1
    assert all(
        (event.execution_id, event.tool_call_id) == (request.execution_id, request.tool_call_id) for event in events
    )
    assert backend.active_execution_count == 0
    with pytest.raises(RuntimeError, match="closed"):
        await backend.start(request)


@pytest.mark.parametrize("on_limit", ["truncate", "terminate"])
async def test_spool_limit_has_distinct_continue_and_terminate_results(tmp_path, on_limit):
    import hashlib

    from domain.execution import OutputPolicy
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    policy = OutputPolicy(
        preview_bytes_per_stream=64,
        preview_bytes_total=64,
        spool_bytes_per_stream=4,
        spool_bytes_total_per_attempt=4,
        on_spool_limit=on_limit,
    )
    backend = FakeExecutionBackend(FakeExecutionScenario(stdout=b"abcdef", exit_code=9, output_policy=policy))
    handle = await backend.start(_request(tmp_path))

    result = await handle.wait()

    assert result.stdout_spool.observed_bytes == 6
    assert result.stdout_spool.stored_bytes == 4
    assert result.stdout_spool.artifact_truncated is True
    assert result.stdout_spool.sha256 == hashlib.sha256(b"abcd").hexdigest()
    assert result.output_truncated is True
    assert result.output_limit_reached is (on_limit == "terminate")
    assert result.cancelled is (on_limit == "terminate")
    assert result.exit_code == (None if on_limit == "terminate" else 9)


async def test_utf8_boundary_bytes_are_counted_as_omitted(tmp_path):
    from domain.execution import OutputPolicy
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    raw = ("A" * 3 + "界" * 10 + "B" * 3).encode()
    policy = OutputPolicy(preview_bytes_per_stream=24, preview_bytes_total=24)
    backend = FakeExecutionBackend(FakeExecutionScenario(stdout=raw, output_policy=policy, chunk_size_bytes=1))
    handle = await backend.start(_request(tmp_path))

    result = await handle.wait()

    assert result.stdout_preview.startswith("AAA")
    assert result.stdout_preview.endswith("BBB")
    assert result.stdout_omitted_bytes == 30


async def test_binary_and_utf8_chunks_keep_preview_bounded_and_spool_exact(tmp_path):
    import hashlib

    from domain.execution import OutputPolicy
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    raw = b"\xff" + "界".encode() + b"\x00"
    policy = OutputPolicy(
        preview_bytes_per_stream=len(raw),
        preview_bytes_total=len(raw),
        spool_bytes_per_stream=len(raw),
        spool_bytes_total_per_attempt=len(raw),
    )
    backend = FakeExecutionBackend(FakeExecutionScenario(stdout=raw, output_policy=policy, chunk_size_bytes=1))
    handle = await backend.start(_request(tmp_path))

    result = await handle.wait()

    assert "界" in result.stdout_preview
    assert len(result.stdout_preview.encode("utf-8")) <= len(raw)
    assert result.stdout_spool.observed_bytes == len(raw)
    assert result.stdout_spool.stored_bytes == len(raw)
    assert result.stdout_spool.sha256 == hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize(
    ("size", "stored", "truncated"),
    [(3, 3, False), (4, 4, False), (5, 4, True)],
)
async def test_spool_byte_boundaries(tmp_path, size, stored, truncated):
    from domain.execution import OutputPolicy
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    policy = OutputPolicy(
        preview_bytes_per_stream=64,
        preview_bytes_total=64,
        spool_bytes_per_stream=4,
        spool_bytes_total_per_attempt=4,
    )
    backend = FakeExecutionBackend(FakeExecutionScenario(stdout=b"A" * size, output_policy=policy))
    handle = await backend.start(_request(tmp_path))

    result = await handle.wait()

    assert result.exit_code == 0
    assert result.output_limit_reached is False
    assert result.stdout_spool.observed_bytes == size
    assert result.stdout_spool.stored_bytes == stored
    assert result.stdout_spool.artifact_truncated is truncated


def test_output_policy_defaults_keep_preview_and_spool_budgets_separate():
    from domain.execution import OutputPolicy

    policy = OutputPolicy.from_legacy_limit(24)

    assert policy.preview_bytes_per_stream == 24
    assert policy.preview_bytes_total == 24
    assert policy.spool_bytes_per_stream == 8 * 1024 * 1024
    assert policy.spool_bytes_total_per_attempt == 16 * 1024 * 1024
    assert policy.on_spool_limit == "truncate"
    assert policy.preview_strategy == "head_tail"


@pytest.mark.parametrize("delta", [-1, 0, 1])
async def test_total_preview_budget_counts_both_streams_without_charging_a_separator(tmp_path, delta):
    from domain.execution import OutputPolicy
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    policy = OutputPolicy(preview_bytes_per_stream=48, preview_bytes_total=48)
    backend = FakeExecutionBackend(
        FakeExecutionScenario(stdout="a" * 24, stderr="b" * (24 + delta), output_policy=policy)
    )
    handle = await backend.start(_request(tmp_path))
    result = await handle.wait()
    assert len(result.stdout_preview.encode()) + len(result.stderr_preview.encode()) == min(48, 48 + delta)
    assert len(result.output_preview.encode()) <= 48
    assert result.stdout_preview == "a" * 24 and result.stdout_omitted_bytes == 0
    assert result.stderr_preview.startswith("b") and result.stderr_preview.endswith("b")
    assert result.stderr_omitted_bytes == (18 if delta == 1 else 0)
    assert result.output_truncated is (delta == 1)
    assert [e.data async for e in handle.events() if e.type == "truncated"] == (["stderr"] if delta == 1 else [])
    assert result.stderr_spool.observed_bytes == result.stderr_spool.stored_bytes == 24 + delta
    assert not result.stderr_spool.artifact_truncated


async def test_preview_redistributes_short_stream_share_and_counts_invalid_bytes(tmp_path):
    from domain.execution import OutputPolicy
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    policy = OutputPolicy(preview_bytes_per_stream=32, preview_bytes_total=32)
    backend = FakeExecutionBackend(
        FakeExecutionScenario(stdout=b"OK\xff", stderr="始" + "x" * 32 + "终", output_policy=policy)
    )
    result = await (await backend.start(_request(tmp_path))).wait()
    assert result.stdout_preview == "OK" and result.stdout_omitted_bytes == 1
    assert result.stderr_preview == "始xxx...[truncated]...xxx终"
    assert result.stderr_omitted_bytes == 26
    assert result.stdout_spool.stored_bytes == 3 and result.stderr_spool.stored_bytes == 38
