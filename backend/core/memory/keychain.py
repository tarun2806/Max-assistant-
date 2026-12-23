import logging
import os
import platform
import subprocess
from pathlib import Path
from typing import Optional, Tuple

from cryptography.fernet import Fernet

logger = logging.getLogger("MEMORY_KEY")

KEYCHAIN_SERVICE = "com.max.assistant.memory"
KEYCHAIN_ACCOUNT = "personal_memory_key"


class MemoryKeyError(RuntimeError):
    """Raised when the personal memory encryption key cannot be loaded securely."""


def _is_valid_fernet_key(raw: bytes) -> bool:
    try:
        Fernet(raw)
        return True
    except Exception:
        return False


class MacOSKeychainBackend:
    """Thin wrapper around macOS `security` CLI for Keychain key storage."""

    @staticmethod
    def is_available() -> bool:
        return platform.system() == "Darwin"

    @staticmethod
    def get_key(service: str = KEYCHAIN_SERVICE, account: str = KEYCHAIN_ACCOUNT) -> Optional[bytes]:
        if not MacOSKeychainBackend.is_available():
            return None
        try:
            res = subprocess.run(
                ["security", "find-generic-password", "-s", service, "-a", account, "-w"],
                capture_output=True,
                text=True,
                shell=False,
                timeout=3.0,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                candidate = res.stdout.strip().encode("utf-8")
                if _is_valid_fernet_key(candidate):
                    return candidate
        except (OSError, subprocess.TimeoutExpired):
            pass
        return None

    @staticmethod
    def set_key(key: bytes, service: str = KEYCHAIN_SERVICE, account: str = KEYCHAIN_ACCOUNT) -> bool:
        """
        Stores the encryption key in macOS Keychain via `security -i` stdin so the
        secret key is never exposed in process command-line arguments (argv / ps).
        """
        if not MacOSKeychainBackend.is_available():
            return False
        if not _is_valid_fernet_key(key):
            return False
        try:
            key_str = key.decode("utf-8")
            cmd_line = f'add-generic-password -U -s "{service}" -a "{account}" -w "{key_str}"\n'
            res = subprocess.run(
                ["security", "-i"],
                input=cmd_line,
                capture_output=True,
                text=True,
                shell=False,
                timeout=3.0,
                check=False,
            )
            return res.returncode == 0
        except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError):
            return False


class MemoryKeyProvider:
    """
    Fail-closed encryption key provider for PersonalMemoryStore.
    Never logs key material and never falls back to plaintext storage.

    Resolution order:
      1. Explicit injected key (tests / host)
      2. MAX_MEMORY_KEY environment variable
      3. macOS Keychain (when available)
      4. Strict 0o600 local key file (only when allow_key_file=True)
    """

    def __init__(
        self,
        explicit_key: Optional[bytes] = None,
        key_file_path: Optional[Path] = None,
        allow_key_file: bool = True,
        keychain_backend=None,
        existing_db_path: Optional[Path] = None,
    ):
        self._explicit_key = explicit_key
        self._key_file_path = Path(key_file_path) if key_file_path else None
        self._allow_key_file = allow_key_file
        self._keychain = keychain_backend or MacOSKeychainBackend
        self._existing_db_path = Path(existing_db_path) if existing_db_path else None

    def _read_key_file_safe(self, path: Path) -> bytes:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(str(path), flags)
        except OSError as exc:
            raise MemoryKeyError("Memory key file is inaccessible or a prohibited symlink.") from exc
        try:
            with os.fdopen(fd, "rb", closefd=False) as f:
                return f.read(1024).strip()
        finally:
            os.close(fd)

    def _has_existing_db(self) -> bool:
        return bool(self._existing_db_path and self._existing_db_path.exists() and self._existing_db_path.stat().st_size > 0)

    def load_key(self, create_if_missing: bool = False) -> Tuple[bytes, str]:
        """Returns (fernet_key_bytes, source_label). Raises MemoryKeyError if unavailable."""
        # 1. Explicit key
        if self._explicit_key is not None:
            if not _is_valid_fernet_key(self._explicit_key):
                raise MemoryKeyError("Injected memory encryption key is invalid.")
            return self._explicit_key, "explicit"

        # 2. Environment variable
        env_key = os.getenv("MAX_MEMORY_KEY", "").strip()
        if env_key:
            raw = env_key.encode("utf-8")
            if not _is_valid_fernet_key(raw):
                raise MemoryKeyError("MAX_MEMORY_KEY is not a valid Fernet key.")
            return raw, "env"

        # 3. macOS Keychain
        kc_key = self._keychain.get_key()
        if kc_key is not None:
            return kc_key, "macos_keychain"

        # 4. Anchored 0o600 local key file (optional)
        if self._allow_key_file and self._key_file_path is not None:
            if self._key_file_path.exists() or os.path.islink(str(self._key_file_path)):
                raw = self._read_key_file_safe(self._key_file_path)
                if not _is_valid_fernet_key(raw):
                    raise MemoryKeyError("Stored memory key file is corrupted or invalid.")
                return raw, "key_file"

            if create_if_missing:
                if self._has_existing_db():
                    raise MemoryKeyError(
                        "Existing encrypted memory database found without its key; "
                        "refusing to generate a replacement key."
                    )
                fresh = Fernet.generate_key()
                if self._keychain.set_key(fresh):
                    logger.info("Memory encryption key provisioned in macOS Keychain.")
                    return fresh, "macos_keychain"
                self._key_file_path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(str(self._key_file_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
                try:
                    os.write(fd, fresh)
                finally:
                    os.close(fd)
                os.chmod(self._key_file_path, 0o600)
                logger.info("Memory encryption key provisioned in local 0o600 key file.")
                return fresh, "key_file"

        if create_if_missing and self._keychain.is_available():
            if self._has_existing_db():
                raise MemoryKeyError(
                    "Existing encrypted memory database found without its key; "
                    "refusing to generate a replacement key."
                )
            fresh = Fernet.generate_key()
            if self._keychain.set_key(fresh):
                logger.info("Memory encryption key provisioned in macOS Keychain.")
                return fresh, "macos_keychain"

        raise MemoryKeyError("No valid memory encryption key is available.")
