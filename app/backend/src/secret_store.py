from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from errors import WorkbenchError

SECRET_SERVICE_NAME = "syncore-ylx"
_SECRET_FILE = "secrets.json"
_SECRET_LOCK = "secrets.lock"
_SECRET_BACKUP = "secrets.json.bak"
SecretMode = Literal["auto", "keychain", "file", "env"]


class SecretStoreError(WorkbenchError):
    """SecretStore 无法安全读写；绝不降级为空结果。"""

    def __init__(self, code: str, message: str):
        super().__init__(code, message, 500)


class SecretStoreCorruptError(SecretStoreError):
    def __init__(self, message: str = "SecretStore 文件已损坏，拒绝覆盖或返回空密钥"):
        super().__init__("secret_store_corrupt", message)


class SecretStorePermissionError(SecretStoreError):
    def __init__(self, message: str = "SecretStore 文件权限不安全，拒绝读取"):
        super().__init__("secret_store_permission", message)


class SecretStoreUnavailableError(SecretStoreError):
    def __init__(self, message: str):
        super().__init__("secret_store_unavailable", message)


@dataclass(frozen=True)
class KeychainProbe:
    available: bool
    backend: str | None
    platform: str
    detail: str | None = None


@dataclass(frozen=True)
class SecretStoreStatus:
    backend: Literal["keychain", "file", "env", "unavailable"]
    secure: bool
    platform: str
    fallback: bool
    warning: str | None = None


def _load_keyring_module():
    try:
        import keyring  # type: ignore[import-not-found]
    except ImportError:
        return None
    return keyring


def _native_keychain_available(platform: str) -> tuple[bool, str | None, str | None]:
    if platform == "win32":
        try:
            import ctypes  # noqa: F401

            return True, "Windows Credential Manager", None
        except Exception as exc:
            return False, None, f"Windows Credential Manager 不可用：{type(exc).__name__}"
    if platform == "darwin":
        if os.path.exists("/usr/bin/security"):
            return True, "macOS Keychain", None
        return False, None, "未找到 macOS security 命令"
    if shutil.which("secret-tool"):
        return True, "Secret Service（secret-tool）", None
    return False, None, "未找到 secret-tool；请安装 libsecret 或显式配置受限文件回退"


def probe_keychain(*, platform_name: str | None = None, module: Any | None = None) -> KeychainProbe:
    """探测系统钥匙串；显式注入 module 时只测该后端，便于三平台能力测试。"""
    platform = platform_name or sys.platform
    if module is None:
        loaded = _load_keyring_module()
        if loaded is None:
            available, backend, detail = _native_keychain_available(platform)
            return KeychainProbe(available, backend, platform, detail)
    else:
        loaded = module
        if loaded is None:
            return KeychainProbe(False, None, platform, "未安装 keyring，无法使用系统钥匙串")
    try:
        backend = loaded.get_keyring()
    except Exception as exc:  # 第三方后端可能抛出各自异常
        return KeychainProbe(False, None, platform, f"系统钥匙串不可用：{type(exc).__name__}")
    name = str(getattr(backend, "name", None) or type(backend).__name__)
    priority = float(getattr(backend, "priority", 0) or 0)
    lowered = name.lower()
    if priority <= 0 or "fail" in lowered or "null" in lowered:
        return KeychainProbe(False, name, platform, "系统钥匙串后端不可用或未解锁")
    return KeychainProbe(True, name, platform, None)


class _KeychainBackend:
    def __init__(self, module: Any):
        self.module = module

    def get(self, ref: str) -> str | None:
        try:
            return self.module.get_password(SECRET_SERVICE_NAME, ref)
        except Exception as exc:
            if exc.__class__.__name__ in {"PasswordDeleteError", "NoKeyringError", "KeyringError"}:
                raise SecretStoreUnavailableError("系统钥匙串读取失败，请解锁后重试") from exc
            raise SecretStoreUnavailableError("系统钥匙串读取失败") from exc

    def set(self, ref: str, value: str) -> None:
        try:
            self.module.set_password(SECRET_SERVICE_NAME, ref, value)
        except Exception as exc:
            raise SecretStoreUnavailableError("系统钥匙串写入失败，请解锁后重试") from exc

    def delete(self, ref: str) -> None:
        try:
            self.module.delete_password(SECRET_SERVICE_NAME, ref)
        except Exception as exc:
            if exc.__class__.__name__ == "PasswordDeleteError":
                return
            raise SecretStoreUnavailableError("系统钥匙串删除失败") from exc


class _NativeKeychainBackend:
    """系统钥匙串原生适配；keyring 已安装时优先使用 keyring。"""

    def __init__(self, platform: str):
        self.platform = platform

    def _run(self, command: list[str], *, input_text: str | None = None) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                command,
                input=input_text,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except OSError as exc:
            raise SecretStoreUnavailableError("系统钥匙串命令无法执行") from exc

    def _windows(self):
        import ctypes
        from ctypes import wintypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        class CREDENTIALW(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        return ctypes, wintypes, CREDENTIALW, ctypes.WinDLL("advapi32", use_last_error=True)

    def get(self, ref: str) -> str | None:
        if self.platform == "win32":
            ctypes, _wintypes, credential, advapi = self._windows()
            pointer = ctypes.POINTER(credential)()
            if not advapi.CredReadW(ref, 1, 0, ctypes.byref(pointer)):
                if ctypes.get_last_error() == 1168:
                    return None
                raise SecretStoreUnavailableError("Windows Credential Manager 读取失败")
            try:
                item = pointer.contents
                raw = ctypes.string_at(item.CredentialBlob, item.CredentialBlobSize)
                return raw.decode("utf-16-le")
            finally:
                advapi.CredFree(pointer)
        if self.platform == "darwin":
            result = self._run(["security", "find-generic-password", "-s", SECRET_SERVICE_NAME, "-a", ref, "-w"])
            if result.returncode != 0:
                return None
            return result.stdout.rstrip("\n")
        result = self._run(["secret-tool", "lookup", "service", SECRET_SERVICE_NAME, "ref", ref])
        if result.returncode != 0:
            return None
        return result.stdout.rstrip("\n")

    def set(self, ref: str, value: str) -> None:
        if self.platform == "win32":
            ctypes, _wintypes, credential, advapi = self._windows()
            blob = value.encode("utf-16-le")
            buffer = (ctypes.c_byte * len(blob)).from_buffer_copy(blob)
            item = credential(
                Type=1,
                TargetName=ref,
                Comment="syncore-ylx Provider secret",
                CredentialBlobSize=len(blob),
                CredentialBlob=ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)),
                Persist=2,
                UserName=SECRET_SERVICE_NAME,
            )
            if not advapi.CredWriteW(ctypes.byref(item), 0):
                raise SecretStoreUnavailableError("Windows Credential Manager 写入失败")
            return
        if self.platform == "darwin":
            result = self._run(
                [
                    "security",
                    "add-generic-password",
                    "-U",
                    "-s",
                    SECRET_SERVICE_NAME,
                    "-a",
                    ref,
                    "-w",
                    value,
                ]
            )
        else:
            result = self._run(
                [
                    "secret-tool",
                    "store",
                    "--label",
                    "syncore-ylx Provider secret",
                    "service",
                    SECRET_SERVICE_NAME,
                    "ref",
                    ref,
                ],
                input_text=value,
            )
        if result.returncode != 0:
            raise SecretStoreUnavailableError("系统钥匙串写入失败")

    def delete(self, ref: str) -> None:
        if self.platform == "win32":
            ctypes, _wintypes, _credential, advapi = self._windows()
            if not advapi.CredDeleteW(ref, 1, 0) and ctypes.get_last_error() != 1168:
                raise SecretStoreUnavailableError("Windows Credential Manager 删除失败")
            return
        if self.platform == "darwin":
            result = self._run(["security", "delete-generic-password", "-s", SECRET_SERVICE_NAME, "-a", ref])
        else:
            result = self._run(["secret-tool", "clear", "service", SECRET_SERVICE_NAME, "ref", ref])
        if result.returncode not in {0, 44}:
            raise SecretStoreUnavailableError("系统钥匙串删除失败")


class _FileBackend:
    """权限受限的显式回退；锁、原子替换、备份，损坏或权限异常直接报错。"""

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.path = data_dir / _SECRET_FILE
        self.lock_path = data_dir / _SECRET_LOCK
        self.backup_path = data_dir / _SECRET_BACKUP
        self._thread_lock = threading.RLock()

    def _ensure_dir(self) -> None:
        self.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(self.data_dir, 0o700)

    @contextmanager
    def _locked(self):
        self._ensure_dir()
        with self._thread_lock:
            descriptor = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                if os.name == "nt":
                    import msvcrt

                    if os.fstat(descriptor).st_size == 0:
                        os.write(descriptor, b"\0")
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
                else:
                    import fcntl

                    fcntl.flock(descriptor, fcntl.LOCK_EX)
                yield
            finally:
                try:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(descriptor, 0, os.SEEK_SET)
                        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(descriptor, fcntl.LOCK_UN)
                finally:
                    os.close(descriptor)

    def _read_unlocked(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        if os.name != "nt" and (self.path.stat().st_mode & 0o077):
            raise SecretStorePermissionError()
        try:
            raw = self.path.read_text(encoding="utf-8")
        except PermissionError as exc:
            raise SecretStorePermissionError("SecretStore 文件不可读或权限不足") from exc
        except (OSError, UnicodeDecodeError) as exc:
            raise SecretStoreCorruptError() from exc
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SecretStoreCorruptError() from exc
        if not isinstance(payload, dict) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in payload.items()
        ):
            raise SecretStoreCorruptError("SecretStore 结构无效，拒绝覆盖或返回空密钥")
        return dict(payload)

    def _write_unlocked(self, payload: dict[str, str]) -> None:
        self._ensure_dir()
        if self.path.exists():
            shutil.copy2(self.path, self.backup_path)
            if os.name != "nt":
                os.chmod(self.backup_path, 0o600)
        descriptor, temporary_name = tempfile.mkstemp(prefix=".secrets-", suffix=".tmp", dir=self.data_dir)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            if os.name != "nt":
                os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
            if os.name != "nt":
                os.chmod(self.path, 0o600)
        finally:
            if temporary.exists():
                temporary.unlink(missing_ok=True)

    def get(self, ref: str) -> str | None:
        with self._locked():
            return self._read_unlocked().get(ref)

    def set(self, ref: str, value: str) -> None:
        with self._locked():
            payload = self._read_unlocked()
            payload[ref] = value
            self._write_unlocked(payload)

    def delete(self, ref: str) -> None:
        with self._locked():
            if not self.path.exists():
                return
            payload = self._read_unlocked()
            if ref in payload:
                payload.pop(ref)
                self._write_unlocked(payload)


class _EnvBackend:
    """开发期显式 Env 读取；生产环境禁止写和读缺失引用。"""

    def __init__(self, environment: str):
        self.environment = environment

    @staticmethod
    def key(ref: str) -> str:
        normalized = "".join(character if character.isalnum() else "_" for character in ref.upper())
        return f"SYNCORE_SECRET_{normalized}"

    def _ensure_allowed(self) -> None:
        if self.environment != "development":
            raise SecretStoreUnavailableError("Env SecretStore 仅在 development 环境可用")

    def get(self, ref: str) -> str | None:
        self._ensure_allowed()
        return os.environ.get(self.key(ref))

    def set(self, ref: str, value: str) -> None:
        self._ensure_allowed()
        raise SecretStoreUnavailableError("Env SecretStore 只读，不能写入密钥")

    def delete(self, ref: str) -> None:
        self._ensure_allowed()
        raise SecretStoreUnavailableError("Env SecretStore 只读，不能删除密钥")


def _select_keychain_backend(module: Any | None, platform: str):
    if module is not None:
        return _KeychainBackend(module)
    loaded = _load_keyring_module()
    if loaded is not None:
        return _KeychainBackend(loaded)
    return _NativeKeychainBackend(platform)


class SecretStore:
    """按 secret_ref 获取密钥；任何损坏/权限/后端错误都必须向上抛出。"""

    def __init__(
        self,
        data_dir: Path,
        *,
        mode: SecretMode = "auto",
        environment: str = "production",
        module: Any | None = None,
        platform_name: str | None = None,
    ):
        if mode not in {"auto", "keychain", "file", "env"}:
            raise ValueError("未知 SecretStore 模式")
        self.data_dir = Path(data_dir).resolve()
        self.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.mode = mode
        self.environment = environment
        self._platform = platform_name or sys.platform
        probe = probe_keychain(platform_name=self._platform, module=module)
        fallback = False
        warning: str | None = None
        if mode == "env":
            self._backend: Any = _EnvBackend(environment)
            backend_name: Literal["keychain", "file", "env", "unavailable"] = "env"
            secure = environment == "development"
            warning = None if secure else "Env SecretStore 仅在 development 环境可用"
        elif mode == "keychain":
            if not probe.available:
                self._backend = _KeychainBackend(module) if module is not None else None
                backend_name = "unavailable"
                secure = False
                warning = probe.detail or "系统钥匙串不可用"
            else:
                self._backend = _select_keychain_backend(module, self._platform)
                backend_name = "keychain"
                secure = True
        elif mode == "file":
            self._backend = _FileBackend(self.data_dir)
            backend_name = "file"
            secure = True
        elif mode == "auto" and probe.available:
            self._backend = _select_keychain_backend(module, self._platform)
            backend_name = "keychain"
            secure = True
        else:
            self._backend = _FileBackend(self.data_dir)
            backend_name = "file"
            secure = False
            fallback = True
            warning = f"{probe.detail or '系统钥匙串不可用'}；已回退到受限文件 SecretStore"
        self.status = SecretStoreStatus(
            backend=backend_name,
            secure=secure,
            platform=self._platform,
            fallback=fallback,
            warning=warning,
        )

    @property
    def path(self) -> Path:
        """仅用于诊断和测试；钥匙串/Env 模式不暴露文件路径。"""
        backend_path = getattr(self._backend, "path", None)
        if backend_path is None:
            raise SecretStoreUnavailableError("当前 SecretStore 后端没有文件路径")
        return backend_path

    def _require_backend(self):
        if self._backend is None:
            raise SecretStoreUnavailableError(self.status.warning or "SecretStore 不可用")
        return self._backend

    def get(self, ref: str) -> str | None:
        if not ref:
            return None
        return self._require_backend().get(ref)

    def has(self, ref: str | None) -> bool:
        return bool(ref) and self.get(str(ref)) is not None

    def set(self, ref: str, value: str) -> None:
        if not ref or not value:
            raise SecretStoreUnavailableError("secret_ref 和密钥值不能为空")
        self._require_backend().set(ref, value)

    def delete(self, ref: str | None) -> None:
        if not ref:
            return
        self._require_backend().delete(ref)
