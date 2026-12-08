from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

PICKER_TITLE = "选择工作区目录"
PICKER_TIMEOUT_SECONDS = 600


def _run_picker(command: list[str], *, cancel_codes: tuple[int, ...] = ()) -> Path | None:
    """运行系统目录选择器；返回 None 表示用户取消。"""
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=PICKER_TIMEOUT_SECONDS,
            check=False,
            **kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        raise OSError("目录选择器等待超时") from exc
    except OSError as exc:
        raise OSError("无法启动系统目录选择器") from exc

    stderr = (completed.stderr or "").strip()
    if completed.returncode != 0:
        if completed.returncode in cancel_codes and (
            not stderr or "-128" in stderr or "cancel" in stderr.lower()
        ):
            return None
        raise OSError(stderr or f"目录选择器异常退出（{completed.returncode}）")

    raw = (completed.stdout or "").strip()
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute() or not path.is_dir():
        raise OSError("目录选择器返回的路径不是可用目录")
    return path


def _choose_directory_with_tk() -> Path | None:
    try:
        import tkinter as tk
        from tkinter import filedialog
    except (ImportError, OSError) as exc:
        raise OSError("当前系统没有可用的目录选择器") from exc

    root = tk.Tk()
    try:
        root.withdraw()
        with contextlib.suppress(tk.TclError):
            root.attributes("-topmost", True)
        selected = filedialog.askdirectory(parent=root, title=PICKER_TITLE, mustexist=True)
    finally:
        root.destroy()
    if not selected:
        return None
    path = Path(selected)
    if not path.is_absolute() or not path.is_dir():
        raise OSError("目录选择器返回的路径不是可用目录")
    return path


def choose_directory() -> Path | None:
    """打开宿主系统的目录选择器，用户取消时返回 None。"""
    if sys.platform == "darwin":
        return _run_picker(
            [
                "osascript",
                "-e",
                'POSIX path of (choose folder with prompt "' + PICKER_TITLE + '")',
            ],
            cancel_codes=(1,),
        )
    if sys.platform == "win32":
        script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$dialog = New-Object System.Windows.Forms.FolderBrowserDialog; "
            "$dialog.Description = '" + PICKER_TITLE + "'; "
            "$dialog.ShowNewFolderButton = $true; "
            "if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { "
            "[Console]::Out.Write($dialog.SelectedPath) }"
        )
        return _run_picker(["powershell.exe", "-NoProfile", "-STA", "-Command", script])

    zenity = shutil.which("zenity")
    if zenity:
        return _run_picker(
            [zenity, "--file-selection", "--directory", f"--title={PICKER_TITLE}"],
            cancel_codes=(1,),
        )
    kdialog = shutil.which("kdialog")
    if kdialog:
        return _run_picker(
            [kdialog, "--title", PICKER_TITLE, "--getexistingdirectory", str(Path.home())],
            cancel_codes=(1,),
        )
    return _choose_directory_with_tk()


def reveal_directory(path: Path) -> None:
    """Open a directory in the host file manager without a shell."""
    target = str(path)
    if sys.platform == "darwin":
        subprocess.Popen(["open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif sys.platform == "win32":
        os.startfile(target)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
