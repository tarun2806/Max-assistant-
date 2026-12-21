import os
import logging
import subprocess
from pathlib import Path
from typing import List, Union

from core.config import PROJECT_ROOT, SECURE_DIR
from core.kernel_state import kernel_state, SystemState

logger = logging.getLogger("SECURITY_SHIELD")


def _canonicalize_path(raw_path: str) -> Path:
    """Expands ~ and resolves symlinks safely, including for nonexistent targets."""
    expanded = os.path.expanduser(raw_path)
    return Path(expanded).resolve(strict=False)


def _is_within_root(target: Path, root: Path) -> bool:
    """Checks containment using canonical commonpath (prevents prefix-confusion bypasses)."""
    try:
        return os.path.commonpath([str(target), str(root)]) == str(root)
    except ValueError:
        return False


class SecurityManager:
    """
    MAX OS Security Sandbox
    Enforces strict path containment and argument-array command validation.
    """

    ALLOWED_WRITE_ROOTS = [
        _canonicalize_path("~/Documents"),
        _canonicalize_path("~/Desktop"),
        _canonicalize_path("~/Downloads"),
        _canonicalize_path("~/Music"),
        _canonicalize_path("~/Pictures"),
        # Project root is intentionally excluded from writes.
    ]

    ALLOWED_READ_ROOTS = ALLOWED_WRITE_ROOTS + [
        PROJECT_ROOT.resolve(strict=False),
    ]

    # Restricted safe binaries allowed for internal deterministic calls only.
    ALLOWED_BINARIES = {
        "open", "mdfind", "lp", "pkill", "ls", "grep", "cat", "echo"
    }

    # Explicitly prohibited interpreters / shells.
    FORBIDDEN_BINARIES = {
        "sh", "bash", "zsh", "fish", "csh", "ksh",
        "python", "python3", "perl", "ruby", "node", "osascript",
        "curl", "wget", "rm", "sudo", "chmod", "chown",
    }

    @staticmethod
    def validate_path(path: str, operation: str = "read") -> bool:
        """
        Validates that a path resolves inside allowed roots for the requested operation.
        Uses canonical path resolution (symlink-safe) and commonpath containment.
        """
        if not path or not isinstance(path, str) or "\x00" in path:
            return False

        # DIAGNOSTIC GUARD: Block all non-read operations
        if operation != "read" and kernel_state.get_state() == SystemState.DIAGNOSTIC:
            logger.warning("DIAGNOSTIC LOCK: Blocked %s operation.", operation)
            return False

        try:
            target = _canonicalize_path(path)
            allowed_roots = (
                SecurityManager.ALLOWED_READ_ROOTS
                if operation == "read"
                else SecurityManager.ALLOWED_WRITE_ROOTS
            )

            for allowed_root in allowed_roots:
                if _is_within_root(target, allowed_root):
                    return True

            logger.warning("Security Block: Denied %s access to %s", operation, target)
            return False
        except Exception as e:
            logger.error("Security Check Error: %s", e)
            return False

    @staticmethod
    def validate_path_pair(src: str, dst: str) -> bool:
        """Validates both source (read) and destination (write) paths for move/copy/rename."""
        return (
            SecurityManager.validate_path(src, operation="read")
            and SecurityManager.validate_path(dst, operation="write")
        )

    @staticmethod
    def validate_command(args: Union[List[str], str]) -> bool:
        """
        Validates a subprocess command argument array.
        Rejects raw command strings to prevent shell-splitting/injection bugs.
        """
        if not args or not isinstance(args, list):
            logger.warning("Security Block: Command must be a non-empty argument list.")
            return False

        if any(not isinstance(a, str) or "\x00" in a for a in args):
            logger.warning("Security Block: Invalid command argument type.")
            return False

        binary = args[0]
        binary_name = os.path.basename(binary)

        if binary_name in SecurityManager.FORBIDDEN_BINARIES:
            logger.warning("Security Block: Forbidden executable '%s'.", binary_name)
            return False

        # DIAGNOSTIC GUARD: Restricted read-only execution
        if kernel_state.get_state() == SystemState.DIAGNOSTIC:
            safe_binaries = {"ls", "grep", "mdfind", "cat", "echo"}
            if binary_name not in safe_binaries:
                logger.warning("DIAGNOSTIC LOCK: Blocked execution of '%s'.", binary_name)
                return False

        if binary_name not in SecurityManager.ALLOWED_BINARIES:
            logger.warning("Security Block: Denied execution of '%s'.", binary_name)
            return False

        # Reject shell metacharacters only as a defense-in-depth note; shell=False is enforced.
        return True

    @staticmethod
    def execute_safe(
        cmd_args: List[str],
        check: bool = True,
        capture_output: bool = True,
        text: bool = True,
        timeout: float = 15.0,
    ):
        """Wrapper for subprocess.run enforcing argument list validation and shell=False."""
        if not SecurityManager.validate_command(cmd_args):
            raise PermissionError(
                f"Command '{cmd_args[0] if isinstance(cmd_args, list) and cmd_args else '<invalid>'}' "
                "is restricted by MAX OS Security Policy."
            )

        return subprocess.run(
            cmd_args,
            check=check,
            capture_output=capture_output,
            text=text,
            shell=False,
            timeout=timeout,
        )


# ENCRYPTION LAYER
try:
    from cryptography.fernet import Fernet
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False
    logging.getLogger("SECURITY_SHIELD").warning("'cryptography' lib missing. Encryption disabled.")


class EncryptionManager:
    """
    Manages At-Rest Encryption Keys anchored to SECURE_DIR (never cwd-relative).
    Does not overwrite or migrate existing key files automatically.
    """
    KEY_DIR = str(SECURE_DIR)
    KEY_FILE = str(SECURE_DIR / "master.key")

    def __init__(self):
        self.fernet = None
        if HAS_CRYPTO:
            self._init_storage()
            self._load_key()

    def _init_storage(self):
        if not os.path.exists(self.KEY_DIR):
            os.makedirs(self.KEY_DIR, mode=0o700)

    def _load_key(self):
        if not os.path.exists(self.KEY_FILE):
            self._generate_new_key()

        try:
            with open(self.KEY_FILE, "rb") as f:
                key = f.read()
            self.fernet = Fernet(key)
        except Exception as e:
            logger.critical("CRITICAL: Encryption Key Corrupt: %s", e)
            self.fernet = None

    def _generate_new_key(self):
        logger.info("Security: Generating new Master Key...")
        key = Fernet.generate_key()
        with open(self.KEY_FILE, "wb") as f:
            f.write(key)
        os.chmod(self.KEY_FILE, 0o600)

    def encrypt(self, data: str) -> str:
        if not self.fernet:
            return data
        try:
            return self.fernet.encrypt(data.encode()).decode()
        except Exception as e:
            logger.error("Encryption Failed: %s", e)
            return data

    def decrypt(self, token: str) -> str:
        if not self.fernet:
            return token
        try:
            return self.fernet.decrypt(token.encode()).decode()
        except Exception as e:
            logger.error("Decryption Failed: %s", e)
            return "[ENCRYPTED_DATA_ERROR]"

    def rotate_key(self):
        """Rotates key while backing up the previous key."""
        if not HAS_CRYPTO:
            return None

        if os.path.exists(self.KEY_FILE):
            os.rename(self.KEY_FILE, self.KEY_FILE + ".bak")

        self._generate_new_key()
        self._load_key()
        logger.info("Security: Master Key Rotated. Old key backed up.")


encryption_manager = EncryptionManager()
