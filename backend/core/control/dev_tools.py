"""
Structured, allowlisted developer-productivity helpers (Phase 9).

Guarantees:
- Never executes via a shell (shell=False always).
- Blocks destructive Git operations (commit, push, reset, clean, stash, rebase, switch, checkout, etc.).
- Enforces working-directory containment and symlink-escape rejection when allowed_roots is provided.
- Bounds execution timeout and stdout/stderr byte counts.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_SAFE_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

_FORBIDDEN_GIT_PREFIXES = (
    "-c",
    "--config",
    "--exec-path",
    "--work-tree",
    "--git-dir",
    "--output",
    "--ext-diff",
)

ALLOWED_EXECUTABLES = frozenset({
    "git",
    "python3",
    "pytest",
    "npm",
    "node",
    "ls",
    "wc",
})

ALLOWED_GIT_SUBCOMMANDS = frozenset({
    "status",
    "diff",
    "log",
    "branch",
    "rev-parse",
    "show",
})

FORBIDDEN_GIT_SUBCOMMANDS = frozenset({
    "commit",
    "push",
    "reset",
    "clean",
    "stash",
    "rebase",
    "checkout",
    "switch",
    "merge",
    "cherry-pick",
    "revert",
    "apply",
    "am",
    "filter-branch",
})

FORBIDDEN_GIT_FLAGS = frozenset({
    "--hard",
    "--force",
    "-f",
    "-D",
    "--delete",
})

DEFAULT_TIMEOUT_S = 120
MAX_TIMEOUT_S = 300
DEFAULT_MAX_OUTPUT_BYTES = 64_000
MAX_OUTPUT_BYTES_CAP = 256_000


@dataclass(frozen=True)
class ApprovedCommand:
    executable: str
    arguments: Tuple[str, ...]
    working_directory: str
    timeout_seconds: int = DEFAULT_TIMEOUT_S
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES


def validate_approved_command(
    cmd: ApprovedCommand,
    allowed_roots: Optional[Sequence[Path]] = None,
) -> Tuple[bool, str]:
    exe = (cmd.executable or "").strip()
    if not exe or "/" in exe or "\\" in exe:
        return False, "executable_must_be_bare_allowlisted_name"
    if exe not in ALLOWED_EXECUTABLES:
        return False, f"executable_not_allowed:{exe}"

    if not isinstance(cmd.arguments, tuple) or any(not isinstance(a, str) or "\x00" in a for a in cmd.arguments):
        return False, "invalid_arguments"

    if exe == "git":
        if not cmd.arguments:
            return False, "git_subcommand_required"
        sub = cmd.arguments[0].strip().lower()
        if sub in FORBIDDEN_GIT_SUBCOMMANDS:
            return False, f"destructive_git_blocked:{sub}"
        if sub not in ALLOWED_GIT_SUBCOMMANDS:
            return False, f"git_subcommand_not_allowed:{sub}"
        for arg in cmd.arguments[1:]:
            if arg in FORBIDDEN_GIT_FLAGS:
                return False, f"forbidden_git_flag:{arg}"
            if arg.startswith(_FORBIDDEN_GIT_PREFIXES):
                return False, f"forbidden_git_override:{arg}"

    if cmd.timeout_seconds <= 0 or cmd.timeout_seconds > MAX_TIMEOUT_S:
        return False, "invalid_timeout"
    if cmd.max_output_bytes <= 0 or cmd.max_output_bytes > MAX_OUTPUT_BYTES_CAP:
        return False, "invalid_output_limit"

    if not cmd.working_directory:
        return False, "missing_working_directory"
    wd_raw = Path(cmd.working_directory)
    if wd_raw.is_symlink():
        return False, "symlink_working_directory_rejected"
    try:
        wd_resolved = wd_raw.resolve(strict=True)
    except OSError:
        return False, "working_directory_not_found"
    if not wd_resolved.is_dir():
        return False, "working_directory_not_a_dir"

    if allowed_roots is not None:
        roots = [Path(r).resolve() for r in allowed_roots]
        inside = any(wd_resolved == r or r in wd_resolved.parents for r in roots)
        if not inside:
            return False, "working_directory_outside_allowed_roots"

    return True, ""


def run_approved_command(
    cmd: ApprovedCommand,
    allowed_roots: Optional[Sequence[Path]] = None,
) -> Dict[str, Any]:
    ok, err = validate_approved_command(cmd, allowed_roots=allowed_roots)
    if not ok:
        return {"ok": False, "error": err, "exit_code": None, "stdout": "", "stderr": "", "truncated": False}

    resolved_exe = shutil.which(cmd.executable, path=_SAFE_PATH)
    if not resolved_exe:
        return {"ok": False, "error": f"executable_not_found:{cmd.executable}", "exit_code": None, "stdout": "", "stderr": "", "truncated": False}

    argv: List[str] = [resolved_exe, *cmd.arguments]
    restricted_env = {
        "PATH": _SAFE_PATH,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_PAGER": "cat",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
    }
    limit = int(cmd.max_output_bytes)
    out_buf = bytearray()
    err_buf = bytearray()
    trunc_flag = [False]

    def _drain(stream, buf: bytearray) -> None:
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                remaining = limit - len(buf)
                if remaining > 0:
                    buf.extend(chunk[:remaining])
                    if len(chunk) > remaining:
                        trunc_flag[0] = True
                else:
                    trunc_flag[0] = True
        except Exception:
            pass

    proc: Optional[subprocess.Popen] = None
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(Path(cmd.working_directory).resolve()),
            env=restricted_env,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            close_fds=True,
            start_new_session=True,
        )
        t_out = threading.Thread(target=_drain, args=(proc.stdout, out_buf), daemon=True)
        t_err = threading.Thread(target=_drain, args=(proc.stderr, err_buf), daemon=True)
        t_out.start()
        t_err.start()
        try:
            exit_code = proc.wait(timeout=int(cmd.timeout_seconds))
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=2.0)
            except Exception:
                pass
            t_out.join(timeout=1.0)
            t_err.join(timeout=1.0)
            return {
                "ok": False,
                "error": "command_timeout",
                "exit_code": None,
                "stdout": out_buf.decode("utf-8", errors="replace"),
                "stderr": f"Command timed out after {cmd.timeout_seconds}s.",
                "truncated": trunc_flag[0],
            }
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
    except OSError as exc:
        return {
            "ok": False,
            "error": f"os_error:{type(exc).__name__}",
            "exit_code": None,
            "stdout": "",
            "stderr": "",
            "truncated": False,
        }
    finally:
        if proc is not None:
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass

    return {
        "ok": exit_code == 0,
        "exit_code": exit_code,
        "stdout": out_buf.decode("utf-8", errors="replace"),
        "stderr": err_buf.decode("utf-8", errors="replace"),
        "truncated": trunc_flag[0],
        "error": None if exit_code == 0 else "nonzero_exit",
    }


def git_status_safe(
    repo_dir: str,
    allowed_roots: Optional[Sequence[Path]] = None,
    timeout_seconds: int = 5,
) -> Dict[str, Any]:
    br = run_approved_command(
        ApprovedCommand("git", ("branch", "--show-current"), repo_dir, timeout_seconds=timeout_seconds, max_output_bytes=4096),
        allowed_roots=allowed_roots,
    )
    if not br["ok"]:
        return {"ok": False, "error": br["error"], "message": br["stderr"] or br["error"]}
    hd = run_approved_command(
        ApprovedCommand("git", ("rev-parse", "--short", "HEAD"), repo_dir, timeout_seconds=timeout_seconds, max_output_bytes=4096),
        allowed_roots=allowed_roots,
    )
    st = run_approved_command(
        ApprovedCommand("git", ("status", "-s"), repo_dir, timeout_seconds=timeout_seconds, max_output_bytes=16384),
        allowed_roots=allowed_roots,
    )
    return {
        "ok": st["ok"],
        "message": "Git status retrieved.",
        "data": {
            "branch": br["stdout"].strip(),
            "head": hd["stdout"].strip() if hd["ok"] else None,
            "changes": [line for line in st["stdout"].splitlines() if line.strip()],
            "truncated": bool(st["truncated"]),
        },
        "error": st["error"],
    }


def git_diff_safe(
    repo_dir: str,
    stat_only: bool = True,
    max_bytes: int = 16_000,
    allowed_roots: Optional[Sequence[Path]] = None,
    timeout_seconds: int = 5,
) -> Dict[str, Any]:
    args = ("diff", "--stat") if stat_only else ("diff",)
    res = run_approved_command(
        ApprovedCommand("git", args, repo_dir, timeout_seconds=timeout_seconds, max_output_bytes=min(max(256, int(max_bytes)), 64_000)),
        allowed_roots=allowed_roots,
    )
    return {
        "ok": res["ok"],
        "message": "Git diff retrieved." if res["ok"] else (res["stderr"] or res["error"] or "Git diff failed."),
        "data": {
            "diff": res["stdout"],
            "stat_only": bool(stat_only),
            "truncated": bool(res["truncated"]),
        },
        "error": res["error"],
    }
