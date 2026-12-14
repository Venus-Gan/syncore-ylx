from __future__ import annotations

import platform
import shutil
from dataclasses import replace

import pytest
from execution_contract import ExecutionContractExpectation, assert_execution_contract
from test_h3_execution_bwrap import _request

from execution.fake import FakeExecutionBackend, FakeExecutionScenario


async def test_fake_backend_honours_request_level_short_timeout(tmp_path):
    request = replace(_request(tmp_path), timeout_seconds=0.05)
    await assert_execution_contract(
        FakeExecutionBackend(FakeExecutionScenario(delay_seconds=5)),
        request,
        ExecutionContractExpectation(exit_code=None, timed_out=True),
    )


@pytest.mark.skipif(platform.system() != "Linux" or shutil.which("bwrap") is None, reason="需要 Linux bwrap")
async def test_bwrap_honours_request_level_short_timeout(tmp_path):
    from execution.bwrap import BwrapExecutionBackend

    request = replace(_request(tmp_path, command=("/bin/sh", "-c", "sleep 5")), timeout_seconds=0.05)
    await assert_execution_contract(
        BwrapExecutionBackend(),
        request,
        ExecutionContractExpectation(exit_code=None, timed_out=True),
    )
