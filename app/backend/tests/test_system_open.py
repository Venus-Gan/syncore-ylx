from __future__ import annotations

from types import SimpleNamespace

import pytest

import system_open


def _completed(returncode: int, stdout: str = "", stderr: str = ""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


def _linux_zenity(monkeypatch, selected: str):
    monkeypatch.setattr(system_open.sys, "platform", "linux")
    monkeypatch.setattr(system_open.shutil, "which", lambda name: "/usr/bin/zenity" if name == "zenity" else None)
    captured: list[list[str]] = []

    def run(command, **_kwargs):
        captured.append(command)
        return _completed(0, selected + "\n")

    monkeypatch.setattr(system_open.subprocess, "run", run)
    return captured


def test_choose_directory_uses_zenity_and_returns_path(tmp_path, monkeypatch):
    picked = tmp_path / "picked"
    picked.mkdir()
    captured = _linux_zenity(monkeypatch, str(picked))

    result = system_open.choose_directory()

    assert result == picked
    assert captured[0][0] == "/usr/bin/zenity"
    assert "--file-selection" in captured[0]
    assert "--directory" in captured[0]


def test_choose_directory_cancel_returns_none(monkeypatch):
    monkeypatch.setattr(system_open.sys, "platform", "linux")
    monkeypatch.setattr(system_open.shutil, "which", lambda name: "/usr/bin/zenity" if name == "zenity" else None)
    monkeypatch.setattr(system_open.subprocess, "run", lambda *_args, **_kwargs: _completed(1))

    assert system_open.choose_directory() is None


def test_choose_directory_failure_raises_oserror(monkeypatch):
    monkeypatch.setattr(system_open.sys, "platform", "linux")
    monkeypatch.setattr(system_open.shutil, "which", lambda name: "/usr/bin/zenity" if name == "zenity" else None)
    monkeypatch.setattr(
        system_open.subprocess,
        "run",
        lambda *_args, **_kwargs: _completed(1, stderr="cannot open display"),
    )

    with pytest.raises(OSError, match="cannot open display"):
        system_open.choose_directory()
