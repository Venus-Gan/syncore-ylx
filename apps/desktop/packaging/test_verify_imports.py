from __future__ import annotations

import pytest
from verify_imports import applies_to_target


@pytest.mark.parametrize(
    ("marker", "expected"),
    [
        ("sys_platform == 'linux'", True),
        ("sys_platform == 'win32'", False),
        ("platform_python_implementation != 'PyPy'", True),
        ("platform_machine == 'AMD64' or platform_machine == 'x86_64'", True),
        ("platform_machine == 'aarch64' or platform_machine == 'ppc64le'", False),
        ("implementation_name != 'PyPy' and sys_platform == 'linux'", True),
        ("sys_platform not in 'win32 darwin'", True),
        ("sys_platform in 'win32 darwin'", False),
    ],
)
def test_target_markers(marker, expected):
    assert applies_to_target(marker) is expected


def test_unknown_marker_fails_closed():
    with pytest.raises(ValueError, match="不支持"):
        applies_to_target("sys_platform ~= 'linux'")
