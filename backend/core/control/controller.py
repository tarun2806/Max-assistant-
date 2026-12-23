import errno
import hashlib
import logging
import os
import stat
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.permissions import (
    PermissionAction,
    PermissionDecision,
    PermissionManager,
    RiskLevel,
    permission_manager as default_permission_manager,
)
from core.platform import PlatformAdapter, get_platform_adapter
from core.security_manager import SecurityManager

logger = logging.getLogger("COMPUTER_CONTROL")

MAX_OUTPUT_BYTES = 64 * 1024  # 64 KB
MAX_SCROLL_AMOUNT = 50
MAX_TYPE_LENGTH = 500
MAX_COMMAND_TIMEOUT_S = 15.0

# Strictly allowlisted read-only system commands (no shells, interpreters, or mutators)
ALLOWED_TERMINAL_COMMANDS = frozenset({
    "ls", "pwd", "date", "whoami", "uname", "sw_vers", "df",
})

# Strict per-command allowed flags (no arbitrary path flags or destructive options)
ALLOWED_COMMAND_FLAGS: Dict[str, frozenset] = {
    "ls": frozenset({"-a", "-l", "-la", "-al", "-lh", "-1", "-h", "-A", "-F", "-t", "-r"}),
    "pwd": frozenset(),
    "date": frozenset({"-u"}),
    "whoami": frozenset(),
    "uname": frozenset({"-a", "-s", "-r", "-m"}),
    "sw_vers": frozenset({"-productName", "-productVersion", "-buildVersion"}),
    "df": frozenset({"-h", "-k", "-m", "-g"}),
}

COMMANDS_ALLOWING_PATHS = frozenset({"ls"})

# Strictly allowlisted safe desktop shortcuts
ALLOWED_HOTKEYS = frozenset({
    ("command", "c"),
    ("command", "v"),
    ("command", "a"),
    ("command", "z"),
    ("command", "f"),
    ("command", "tab"),
    ("escape",),
})

# Sensitive filenames blocked from automated read/move/delete
SENSITIVE_FILE_NAMES = frozenset({
    ".env",
    ".vault_key",
    "master.key",
    "id_rsa",
    "id_ed25519",
    "credentials.json",
    "owner_vector.npy",
    "owner_identity.png",
})

SENSITIVE_SUFFIXES = (".key", ".pem", ".p12", ".pfx")


@dataclass(frozen=True)
class ControlResult:
    ok: bool
    action: str
    message: str
    data: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    audit_id: Optional[str] = None
    confirmation_token: Optional[str] = None


def _is_sensitive_path(path_str: str) -> bool:
    """Checks both the requested basename and symlink-resolved target basename."""
    candidates = [path_str]
    try:
        resolved = str(Path(os.path.expanduser(path_str)).resolve(strict=False))
        candidates.append(resolved)
    except OSError:
        pass
    for candidate in candidates:
        name = os.path.basename(candidate).lower()
        if name in SENSITIVE_FILE_NAMES:
            return True
        if name.startswith(".env."):
            return True
        if name.endswith(SENSITIVE_SUFFIXES):
            return True
    return False


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _validate_command_args(binary_name: str, args: List[str], cwd: Optional[str]) -> Tuple[bool, str, str]:
    """
    Validates flags and every path argument for an allowlisted command.
    Returns (ok, error_code, message).
    """
    allowed_flags = ALLOWED_COMMAND_FLAGS.get(binary_name, frozenset())
    allows_paths = binary_name in COMMANDS_ALLOWING_PATHS
    after_double_dash = False

    for raw_arg in args[1:]:
        if raw_arg == "--" and allows_paths and not after_double_dash:
            after_double_dash = True
            continue
        if not after_double_dash and raw_arg.startswith("-"):
            if raw_arg not in allowed_flags:
                return False, "invalid_flag", f"Flag '{raw_arg}' is not allowed for '{binary_name}'."
            continue
        # Non-flag argument: only allowed for commands in COMMANDS_ALLOWING_PATHS
        if not allows_paths:
            return False, "invalid_argument", f"Unexpected argument '{raw_arg}' for '{binary_name}'."
        candidate = raw_arg
        if not os.path.isabs(candidate) and cwd:
            candidate = os.path.join(cwd, candidate)
        if _is_sensitive_path(candidate):
            return False, "sensitive_file", "Access to sensitive path denied."
        try:
            if os.path.islink(os.path.expanduser(candidate)):
                return False, "symlink_denied", "Symlink path arguments are denied."
        except OSError:
            pass
        if not SecurityManager.validate_path(candidate, operation="read"):
            return False, "access_denied", f"Path argument '{raw_arg}' is outside approved roots."
    return True, "", ""


class ComputerController:
    """
    Permission-enforced macOS-first computer-control façade.
    Reuses PermissionManager, SecurityManager, PlatformAdapter, and ScraperSkill
    URL validation. Every sensitive/destructive action requires a target-bound,
    single-use confirmation token at the execution boundary.
    """

    def __init__(
        self,
        perm_mgr: Optional[PermissionManager] = None,
        platform_adapter: Optional[PlatformAdapter] = None,
        gui_backend=None,
    ):
        self.permissions = perm_mgr or default_permission_manager
        self._platform = platform_adapter
        self._gui = gui_backend
        self._action_lock = threading.Lock()
        self._cancel_lock = threading.Lock()
        self._cancel_generation = 0
        self._cancel_event = threading.Event()
        self._proc_lock = threading.Lock()
        self._active_ops: Dict[str, Tuple[str, subprocess.Popen]] = {}
        self._cancelled_ops: set = set()
        self._session_cancel_gen: Dict[str, int] = {}

    def _get_platform(self) -> PlatformAdapter:
        if self._platform is None:
            self._platform = get_platform_adapter()
        return self._platform

    def _get_gui(self):
        if self._gui is None:
            import pyautogui
            pyautogui.FAILSAFE = True
            self._gui = pyautogui
        return self._gui

    def begin_operation(self, session_id: str = "") -> int:
        """Captures the current cancellation generation for a new operation."""
        with self._cancel_lock:
            return self._cancel_generation + self._session_cancel_gen.get(session_id or "", 0)

    def is_cancelled(self, op_generation: int, op_id: Optional[str] = None, session_id: str = "") -> bool:
        """Returns True if the global generation, session generation, or specific op_id was cancelled."""
        with self._cancel_lock:
            if op_id and op_id in self._cancelled_ops:
                return True
            current = self._cancel_generation + self._session_cancel_gen.get(session_id or "", 0)
            return current != op_generation

    def active_operation_ids(self, session_id: Optional[str] = None) -> List[str]:
        with self._proc_lock:
            return [
                oid for oid, (sid, _) in self._active_ops.items()
                if session_id is None or sid == session_id
            ]

    def cancel_operation(self, op_id: Optional[str] = None, session_id: Optional[str] = None) -> int:
        """
        Cancels only the specified op_id (scoped to session_id if supplied), or
        all active operations belonging to session_id. Unrelated concurrent ops
        continue unaffected.
        """
        targets: List[subprocess.Popen] = []
        with self._cancel_lock:
            if op_id:
                self._cancelled_ops.add(op_id)
            elif session_id is not None:
                self._session_cancel_gen[session_id] = self._session_cancel_gen.get(session_id, 0) + 1
        with self._proc_lock:
            for oid, (sid, proc) in list(self._active_ops.items()):
                if op_id and oid != op_id:
                    continue
                if session_id is not None and sid != session_id:
                    continue
                targets.append(proc)
        terminated = 0
        for proc in targets:
            if proc.poll() is None:
                try:
                    proc.terminate()
                    terminated += 1
                except OSError:
                    pass
        return terminated

    def cancel_active(self) -> int:
        """
        Bumps the global cancellation generation and terminates all active
        managed subprocesses cleanly.
        """
        with self._cancel_lock:
            self._cancel_generation += 1
            self._cancel_event.set()
            gen = self._cancel_generation
        with self._proc_lock:
            procs = [proc for _, proc in self._active_ops.values()]
        for proc in procs:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
        return gen

    def reset_cancel(self) -> None:
        """Clears the legacy sticky cancel flag (generation counter stays monotonic)."""
        with self._cancel_lock:
            self._cancel_event.clear()

    def _check(
        self,
        tool_id: str,
        action: str,
        risk: RiskLevel,
        target: str,
        confirmation_token: Optional[str] = None,
        requires_confirmation: bool = False,
        is_arbitrary_shell: bool = False,
        actor: str = "system",
        session_id: str = "",
    ) -> Tuple[bool, Optional[ControlResult]]:
        res = self.permissions.check(
            PermissionAction(
                tool_id=tool_id,
                action=action,
                risk_level=risk,
                target=target,
                requires_confirmation=requires_confirmation,
                is_arbitrary_shell=is_arbitrary_shell,
                actor=actor,
                session_id=session_id,
            ),
            confirmation_token=confirmation_token,
        )
        if res.decision == PermissionDecision.ALLOW:
            return True, None
        return False, ControlResult(
            ok=False,
            action=action,
            message=res.reason,
            error="confirmation_required" if res.decision == PermissionDecision.REQUIRE_CONFIRMATION else "permission_denied",
            audit_id=res.audit_id,
            confirmation_token=res.confirmation_token,
        )

    # --- Application Control ---

    def launch_app(self, app_name: str, confirmation_token: Optional[str] = None) -> ControlResult:
        name = (app_name or "").strip()
        if not name or len(name) > 80:
            return ControlResult(ok=False, action="launch_app", message="Invalid application name.", error="invalid_input")
        ok, denied = self._check("app", "launch_app", RiskLevel.MEDIUM, target=name, confirmation_token=confirmation_token)
        if not ok:
            return denied  # type: ignore[return-value]
        try:
            launched = self._get_platform().open_application(name)
            return ControlResult(
                ok=launched,
                action="launch_app",
                message=f"Launched {name}." if launched else f"Could not launch {name}.",
                error=None if launched else "launch_failed",
            )
        except Exception as exc:
            return ControlResult(ok=False, action="launch_app", message=f"Launch error: {type(exc).__name__}", error="launch_error")

    def close_app(self, app_name: str, confirmation_token: Optional[str] = None) -> ControlResult:
        name = (app_name or "").strip()
        if not name or len(name) > 80:
            return ControlResult(ok=False, action="close_app", message="Invalid application name.", error="invalid_input")
        ok, denied = self._check(
            "app", "close_app", RiskLevel.HIGH, target=name,
            confirmation_token=confirmation_token, requires_confirmation=True,
        )
        if not ok:
            return denied  # type: ignore[return-value]
        try:
            closed = self._get_platform().close_application(name)
            return ControlResult(
                ok=closed,
                action="close_app",
                message=f"Closed {name}." if closed else f"Could not close {name}.",
                error=None if closed else "close_failed",
            )
        except Exception as exc:
            return ControlResult(ok=False, action="close_app", message=f"Close error: {type(exc).__name__}", error="close_error")

    # --- Mouse & Keyboard Control ---

    def _validate_coordinates(self, x: int, y: int) -> Tuple[bool, str]:
        if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            return False, "Coordinates must be numeric."
        gui = self._get_gui()
        width, height = gui.size()
        if not (0 <= x < width and 0 <= y < height):
            return False, f"Coordinates ({x}, {y}) are outside screen bounds ({width}x{height})."
        return True, ""

    def click(
        self,
        x: int,
        y: int,
        button: str = "left",
        clicks: int = 1,
        confirmation_token: Optional[str] = None,
    ) -> ControlResult:
        if self._cancel_event.is_set():
            return ControlResult(ok=False, action="click", message="Action cancelled.", error="cancelled")
        if button not in ("left", "right"):
            return ControlResult(ok=False, action="click", message="Unsupported mouse button.", error="invalid_button")
        if clicks not in (1, 2):
            return ControlResult(ok=False, action="click", message="Clicks must be 1 or 2.", error="invalid_clicks")

        valid, err = self._validate_coordinates(x, y)
        if not valid:
            return ControlResult(ok=False, action="click", message=err, error="out_of_bounds")

        target = f"{int(x)},{int(y)}:{button}x{clicks}"
        ok, denied = self._check(
            "gui", "click", RiskLevel.HIGH, target=target,
            confirmation_token=confirmation_token, requires_confirmation=True,
        )
        if not ok:
            return denied  # type: ignore[return-value]

        with self._action_lock:
            try:
                self._get_gui().click(x=int(x), y=int(y), button=button, clicks=clicks)
                return ControlResult(ok=True, action="click", message=f"Clicked {target}.")
            except Exception as exc:
                return ControlResult(ok=False, action="click", message=f"Click failed: {type(exc).__name__}", error="gui_error")

    def scroll(self, amount: int, confirmation_token: Optional[str] = None) -> ControlResult:
        if not isinstance(amount, int) or abs(amount) > MAX_SCROLL_AMOUNT:
            return ControlResult(
                ok=False, action="scroll",
                message=f"Scroll amount must be an integer within ±{MAX_SCROLL_AMOUNT}.",
                error="invalid_input",
            )
        ok, denied = self._check(
            "gui", "scroll", RiskLevel.HIGH, target=str(amount),
            confirmation_token=confirmation_token, requires_confirmation=True,
        )
        if not ok:
            return denied  # type: ignore[return-value]
        with self._action_lock:
            self._get_gui().scroll(amount)
            return ControlResult(ok=True, action="scroll", message=f"Scrolled {amount}.")

    def type_text(self, text: str, confirmation_token: Optional[str] = None) -> ControlResult:
        if not text or not isinstance(text, str):
            return ControlResult(ok=False, action="type_text", message="Text is required.", error="invalid_input")
        if len(text) > MAX_TYPE_LENGTH:
            return ControlResult(
                ok=False, action="type_text",
                message=f"Text exceeds maximum length ({MAX_TYPE_LENGTH}).",
                error="input_too_long",
            )
        ok, denied = self._check(
            "gui", "type_text", RiskLevel.HIGH, target=_digest(text),
            confirmation_token=confirmation_token, requires_confirmation=True,
        )
        if not ok:
            return denied  # type: ignore[return-value]
        with self._action_lock:
            self._get_gui().write(text, interval=0.02)
            return ControlResult(ok=True, action="type_text", message="Typed text into active window.")

    def hotkey(self, keys: Tuple[str, ...], confirmation_token: Optional[str] = None) -> ControlResult:
        normalized = tuple(k.strip().lower() for k in keys if isinstance(k, str) and k.strip())
        if normalized not in ALLOWED_HOTKEYS:
            return ControlResult(
                ok=False, action="hotkey",
                message="Requested keyboard shortcut is not in the allowed list.",
                error="hotkey_forbidden",
            )
        ok, denied = self._check(
            "gui", "hotkey", RiskLevel.HIGH, target="+".join(normalized),
            confirmation_token=confirmation_token, requires_confirmation=True,
        )
        if not ok:
            return denied  # type: ignore[return-value]
        with self._action_lock:
            self._get_gui().hotkey(*normalized)
            return ControlResult(ok=True, action="hotkey", message=f"Pressed {'+'.join(normalized)}.")

    # --- Filesystem Control (symlink & TOCTOU hardened) ---

    def list_dir(self, path: str) -> ControlResult:
        expanded = os.path.expanduser(path)
        try:
            if os.path.islink(expanded):
                return ControlResult(ok=False, action="list_dir", message="Symlink directories are denied.", error="symlink_denied")
        except OSError:
            pass
        if not SecurityManager.validate_path(path, operation="read"):
            return ControlResult(ok=False, action="list_dir", message="Path denied by security policy.", error="access_denied")
        ok, denied = self._check("fs", "list_dir", RiskLevel.READ_ONLY, target=path)
        if not ok:
            return denied  # type: ignore[return-value]
        resolved = Path(expanded).resolve(strict=False)
        if not resolved.is_dir():
            return ControlResult(ok=False, action="list_dir", message="Directory not found.", error="not_found")
        entries = sorted(p.name for p in resolved.iterdir())[:200]
        return ControlResult(ok=True, action="list_dir", message="Listed directory.", data={"entries": entries})

    def read_file(self, path: str, max_bytes: int = MAX_OUTPUT_BYTES) -> ControlResult:
        if _is_sensitive_path(path):
            return ControlResult(ok=False, action="read_file", message="Access to sensitive file denied.", error="sensitive_file")
        if not SecurityManager.validate_path(path, operation="read"):
            return ControlResult(ok=False, action="read_file", message="Path denied by security policy.", error="access_denied")
        ok, denied = self._check("fs", "read_file", RiskLevel.READ_ONLY, target=path)
        if not ok:
            return denied  # type: ignore[return-value]

        expanded = os.path.expanduser(path)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(expanded, flags)
        except OSError as exc:
            if exc.errno == getattr(__import__("errno"), "ELOOP", 62):
                return ControlResult(ok=False, action="read_file", message="Symlink access denied.", error="symlink_denied")
            return ControlResult(ok=False, action="read_file", message="File not found or inaccessible.", error="not_found")
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                return ControlResult(ok=False, action="read_file", message="Target is not a regular file.", error="not_found")
            with os.fdopen(fd, "rb", closefd=False) as f:
                data = f.read(max_bytes)
            return ControlResult(
                ok=True, action="read_file", message="Read file.",
                data={"content": data.decode("utf-8", errors="replace"), "truncated": st.st_size > max_bytes},
            )
        finally:
            os.close(fd)

    def move_file(self, src: str, dst: str, confirmation_token: Optional[str] = None, session_id: str = "") -> ControlResult:
        """
        Descriptor-relative, symlink-proof, no-overwrite file move.
        Uses atomic os.rename(src_dir_fd, dst_dir_fd) when on the same filesystem,
        and verified exclusive copy + fsync + unlink on EXDEV. Never overwrites
        an existing destination file.
        """
        if _is_sensitive_path(src) or _is_sensitive_path(dst):
            return ControlResult(ok=False, action="move_file", message="Operation on sensitive file denied.", error="sensitive_file")
        src_exp = os.path.expanduser(src)
        dst_exp = os.path.expanduser(dst)
        if os.path.islink(src_exp) or os.path.islink(dst_exp):
            return ControlResult(ok=False, action="move_file", message="Symlink move denied.", error="symlink_denied")
        if not SecurityManager.validate_path_pair(src, dst):
            return ControlResult(ok=False, action="move_file", message="Source or destination path denied.", error="access_denied")
        target = f"{src}->{dst}"
        ok, denied = self._check(
            "fs", "move_file", RiskLevel.HIGH, target=target,
            confirmation_token=confirmation_token, requires_confirmation=True, session_id=session_id,
        )
        if not ok:
            return denied  # type: ignore[return-value]

        src_dir = os.path.dirname(src_exp) or "."
        src_name = os.path.basename(src_exp)
        dst_dir = os.path.dirname(dst_exp) or "."
        dst_name = os.path.basename(dst_exp)
        if not src_name or src_name in (".", "..") or not dst_name or dst_name in (".", ".."):
            return ControlResult(ok=False, action="move_file", message="Invalid source or destination filename.", error="invalid_input")

        dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            src_fd = os.open(src_dir, dir_flags)
        except OSError:
            return ControlResult(ok=False, action="move_file", message="Source directory unsafe or missing.", error="symlink_denied")

        dst_fd = None
        try:
            try:
                dst_fd = os.open(dst_dir, dir_flags)
            except OSError:
                return ControlResult(ok=False, action="move_file", message="Destination directory unsafe or missing.", error="symlink_denied")

            # Verify source is a regular non-symlink file via dir_fd
            try:
                src_st = os.lstat(src_name, dir_fd=src_fd)
            except FileNotFoundError:
                return ControlResult(ok=False, action="move_file", message="Source file not found.", error="not_found")
            if stat.S_ISLNK(src_st.st_mode):
                return ControlResult(ok=False, action="move_file", message="Symlink source denied.", error="symlink_denied")
            if not stat.S_ISREG(src_st.st_mode):
                return ControlResult(ok=False, action="move_file", message="Source is not a regular file.", error="invalid_input")

            # Never overwrite an existing destination (or symlink at destination)
            try:
                dst_st = os.lstat(dst_name, dir_fd=dst_fd)
                if stat.S_ISLNK(dst_st.st_mode):
                    return ControlResult(ok=False, action="move_file", message="Symlink destination denied.", error="symlink_denied")
                return ControlResult(ok=False, action="move_file", message="Destination file already exists; refusing to overwrite.", error="destination_exists")
            except FileNotFoundError:
                pass

            # Attempt atomic descriptor-relative rename first
            try:
                os.rename(src_name, dst_name, src_dir_fd=src_fd, dst_dir_fd=dst_fd)
                return ControlResult(ok=True, action="move_file", message=f"Moved file to {dst_name}.")
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    return ControlResult(ok=False, action="move_file", message=f"Move failed: {exc.strerror}", error="move_error")

            # Cross-filesystem fallback: verified exclusive copy + fsync + unlink
            no_follow = getattr(os, "O_NOFOLLOW", 0)
            in_fd = os.open(src_name, os.O_RDONLY | no_follow, dir_fd=src_fd)
            out_fd = None
            created_dst = False
            try:
                out_fd = os.open(dst_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | no_follow, 0o600, dir_fd=dst_fd)
                created_dst = True
                copied = 0
                while True:
                    chunk = os.read(in_fd, 65536)
                    if not chunk:
                        break
                    written = os.write(out_fd, chunk)
                    if written != len(chunk):
                        raise OSError(errno.EIO, "Short write during cross-filesystem move.")
                    copied += written
                os.fsync(out_fd)
                if copied != src_st.st_size:
                    raise OSError(errno.EIO, "Size mismatch during cross-filesystem move.")
            except Exception as copy_exc:
                if created_dst:
                    try:
                        os.unlink(dst_name, dir_fd=dst_fd)
                    except OSError:
                        pass
                return ControlResult(ok=False, action="move_file", message=f"Cross-filesystem move failed: {type(copy_exc).__name__}", error="move_error")
            finally:
                os.close(in_fd)
                if out_fd is not None:
                    os.close(out_fd)

            os.unlink(src_name, dir_fd=src_fd)
            return ControlResult(ok=True, action="move_file", message=f"Moved file to {dst_name}.")
        finally:
            os.close(src_fd)
            if dst_fd is not None:
                os.close(dst_fd)

    def delete_file(self, path: str, confirmation_token: Optional[str] = None, session_id: str = "") -> ControlResult:
        if _is_sensitive_path(path):
            return ControlResult(ok=False, action="delete_file", message="Deletion of sensitive file denied.", error="sensitive_file")
        expanded = os.path.expanduser(path)
        if os.path.islink(expanded):
            return ControlResult(ok=False, action="delete_file", message="Deletion of symlink denied.", error="symlink_denied")
        if not SecurityManager.validate_path(path, operation="write"):
            return ControlResult(ok=False, action="delete_file", message="Path denied by security policy.", error="access_denied")
        ok, denied = self._check(
            "fs", "delete_file", RiskLevel.CRITICAL, target=path,
            confirmation_token=confirmation_token, requires_confirmation=True, session_id=session_id,
        )
        if not ok:
            return denied  # type: ignore[return-value]

        parent_dir = os.path.dirname(expanded) or "."
        basename = os.path.basename(expanded)
        if not basename or basename in (".", ".."):
            return ControlResult(ok=False, action="delete_file", message="Invalid target filename.", error="invalid_input")
        dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            dir_fd = os.open(parent_dir, dir_flags)
        except OSError:
            return ControlResult(ok=False, action="delete_file", message="Parent directory unsafe or missing.", error="symlink_denied")
        try:
            st = os.lstat(basename, dir_fd=dir_fd)
            if stat.S_ISLNK(st.st_mode):
                return ControlResult(ok=False, action="delete_file", message="Symlink deletion denied.", error="symlink_denied")
            if not stat.S_ISREG(st.st_mode):
                return ControlResult(ok=False, action="delete_file", message="Target is not a regular file.", error="not_found")
            os.unlink(basename, dir_fd=dir_fd)
            return ControlResult(ok=True, action="delete_file", message=f"Deleted {basename}.")
        except FileNotFoundError:
            return ControlResult(ok=False, action="delete_file", message="Target is not an existing file.", error="not_found")
        finally:
            os.close(dir_fd)

    # --- Controlled Terminal Execution ---

    def run_command(
        self,
        args: List[str],
        cwd: Optional[str] = None,
        timeout_s: float = 5.0,
        session_id: str = "",
        op_id: Optional[str] = None,
    ) -> ControlResult:
        if not args or not isinstance(args, list) or not all(isinstance(a, str) and "\x00" not in a for a in args):
            return ControlResult(ok=False, action="run_command", message="Command must be a valid argument list.", error="invalid_command")

        binary_name = os.path.basename(args[0])
        if binary_name not in ALLOWED_TERMINAL_COMMANDS:
            ok, denied = self._check(
                "terminal", "run_command", RiskLevel.CRITICAL,
                target=binary_name, is_arbitrary_shell=True, session_id=session_id,
            )
            return denied  # type: ignore[return-value]

        if cwd is not None and not SecurityManager.validate_path(cwd, operation="read"):
            return ControlResult(ok=False, action="run_command", message="Working directory denied.", error="access_denied")

        args_ok, err_code, err_msg = _validate_command_args(binary_name, args, cwd)
        if not args_ok:
            return ControlResult(ok=False, action="run_command", message=err_msg, error=err_code)

        ok, denied = self._check("terminal", "run_command", RiskLevel.READ_ONLY, target=binary_name, session_id=session_id)
        if not ok:
            return denied  # type: ignore[return-value]

        operation_id = op_id or f"op_{uuid.uuid4().hex[:12]}"
        gen = self.begin_operation(session_id=session_id)
        bounded_timeout = min(max(0.2, float(timeout_s)), MAX_COMMAND_TIMEOUT_S)
        deadline = time.monotonic() + bounded_timeout

        try:
            proc = subprocess.Popen(
                args,
                cwd=os.path.expanduser(cwd) if cwd else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                shell=False,
            )
        except OSError as exc:
            return ControlResult(ok=False, action="run_command", message=f"Spawn failed: {type(exc).__name__}", error="spawn_error")

        with self._proc_lock:
            self._active_ops[operation_id] = (session_id, proc)

        try:
            while proc.poll() is None:
                if self.is_cancelled(gen, op_id=operation_id, session_id=session_id):
                    proc.terminate()
                    try:
                        proc.wait(timeout=0.5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=0.5)
                    return ControlResult(ok=False, action="run_command", message="Command cancelled.", data={"op_id": operation_id}, error="cancelled")
                if time.monotonic() >= deadline:
                    proc.kill()
                    proc.wait(timeout=0.5)
                    return ControlResult(ok=False, action="run_command", message="Command timed out.", data={"op_id": operation_id}, error="timeout")
                time.sleep(0.02)

            raw_out, raw_err = proc.communicate(timeout=1.0)
            stdout = (raw_out or "")[:MAX_OUTPUT_BYTES]
            stderr = (raw_err or "")[:MAX_OUTPUT_BYTES]
            return ControlResult(
                ok=(proc.returncode == 0),
                action="run_command",
                message="Command executed." if proc.returncode == 0 else f"Command exited with code {proc.returncode}.",
                data={"op_id": operation_id, "stdout": stdout, "stderr": stderr, "returncode": proc.returncode},
                error=None if proc.returncode == 0 else "nonzero_exit",
            )
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=0.5)
            return ControlResult(ok=False, action="run_command", message="Command timed out.", data={"op_id": operation_id}, error="timeout")
        finally:
            with self._proc_lock:
                self._active_ops.pop(operation_id, None)
            with self._cancel_lock:
                self._cancelled_ops.discard(operation_id)

    # --- Browser Control (fail-closed pending connection-level DNS pinning) ---

    def open_url(self, url: str, redirect_chain: Optional[List[str]] = None) -> ControlResult:
        from skills.scraper_skill import UnsafeURLError, validate_redirect_chain

        try:
            validate_redirect_chain(url, redirect_chain)
        except UnsafeURLError as exc:
            return ControlResult(ok=False, action="open_url", message=str(exc), error="unsafe_url")

        return ControlResult(
            ok=False,
            action="open_url",
            message=(
                "Automated external browser navigation is disabled until "
                "connection-level DNS-rebinding protection (pinned proxy) is implemented."
            ),
            error="browser_navigation_disabled",
        )

    def check_consequential_browser_action(
        self,
        action: str,
        target: str,
        confirmation_token: Optional[str] = None,
    ) -> ControlResult:
        """
        Gates consequential browser actions (submit, purchase, payment, upload, download)
        behind explicit target-bound user confirmation.
        """
        allowed_consequential = {"submit", "purchase", "payment", "upload", "download"}
        norm_action = (action or "").strip().lower()
        if norm_action not in allowed_consequential:
            return ControlResult(
                ok=False,
                action=norm_action or "browser_action",
                message="Unsupported consequential browser action.",
                error="invalid_action",
            )
        risk = RiskLevel.CRITICAL if norm_action in {"purchase", "payment"} else RiskLevel.HIGH
        ok, denied = self._check(
            "browser",
            norm_action,
            risk,
            target=target or "",
            confirmation_token=confirmation_token,
            requires_confirmation=True,
        )
        if not ok:
            return denied  # type: ignore[return-value]
        return ControlResult(
            ok=True,
            action=norm_action,
            message=f"Authorized browser action '{norm_action}' for target.",
            data={"target": target},
        )

    # --- Visual Feedback Loop (reuses Phase 5 observation callbacks) ---

    def execute_with_visual_verification(
        self,
        observe_fn,
        action_fn,
        verify_fn=None,
        max_attempts: int = 1,
    ) -> ControlResult:
        """
        Runs a bounded observe -> act -> re-observe -> verify loop using an
        injected Phase 5 observation callback (no duplicate vision engine).
        Stops immediately on permission denial, cancellation, or max_attempts.
        """
        bounded_attempts = min(max(1, int(max_attempts)), 3)
        last_result: Optional[ControlResult] = None

        for attempt in range(1, bounded_attempts + 1):
            if self._cancel_event.is_set():
                return ControlResult(ok=False, action="visual_loop", message="Cancelled before execution.", error="cancelled")

            before_obs = observe_fn() if callable(observe_fn) else None
            last_result = action_fn()
            if not last_result.ok:
                return last_result

            after_obs = observe_fn() if callable(observe_fn) else None
            if verify_fn is None:
                return ControlResult(
                    ok=True,
                    action=last_result.action,
                    message=last_result.message,
                    data={**last_result.data, "attempts": attempt, "verified": False},
                )
            if verify_fn(before_obs, after_obs):
                return ControlResult(
                    ok=True,
                    action=last_result.action,
                    message=last_result.message,
                    data={**last_result.data, "attempts": attempt, "verified": True},
                )

        return ControlResult(
            ok=False,
            action=last_result.action if last_result else "visual_loop",
            message="Action did not reach expected visual state within bounded retries.",
            data={"attempts": bounded_attempts, "verified": False},
            error="verification_failed",
        )


_controller_singleton: Optional[ComputerController] = None
_controller_lock = threading.Lock()


def get_computer_controller() -> ComputerController:
    """Returns the single shared ComputerController instance for the backend process."""
    global _controller_singleton
    with _controller_lock:
        if _controller_singleton is None:
            _controller_singleton = ComputerController()
        return _controller_singleton
