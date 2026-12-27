import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_approved_command_blocks_shells_destructive_git_and_escapes(tmp_path):
    from core.control.dev_tools import ApprovedCommand, validate_approved_command

    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / "escape_link"
    link.symlink_to(outside)

    # Disallowed shell executable
    ok, err = validate_approved_command(ApprovedCommand("bash", ("-c", "id"), str(root)), allowed_roots=[root])
    assert ok is False and "executable_not_allowed" in err

    # Destructive Git subcommands & force flags blocked
    for sub in ("commit", "push", "reset", "clean", "stash", "rebase", "switch", "checkout"):
        ok, err = validate_approved_command(ApprovedCommand("git", (sub,), str(root)), allowed_roots=[root])
        assert ok is False and "destructive_git_blocked" in err

    ok, err = validate_approved_command(ApprovedCommand("git", ("branch", "-D", "old"), str(root)), allowed_roots=[root])
    assert ok is False and "forbidden_git_flag" in err

    # Outside allowed root & symlink escape rejected
    ok, err = validate_approved_command(ApprovedCommand("git", ("status",), str(outside)), allowed_roots=[root])
    assert ok is False and err == "working_directory_outside_allowed_roots"

    ok, err = validate_approved_command(ApprovedCommand("git", ("status",), str(link)), allowed_roots=[root])
    assert ok is False and err == "symlink_working_directory_rejected"


def test_git_status_diff_and_registry_e2e_on_temp_repo(tmp_path):
    from core.control.dev_tools import git_diff_safe, git_status_safe
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.registry import build_default_tool_registry
    from core.tasks.store import TaskStore

    repo = tmp_path / "demo_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    f = repo / "app.py"
    f.write_text("print('v1')\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    f.write_text("print('v2')\n", encoding="utf-8")

    st = git_status_safe(str(repo), allowed_roots=[tmp_path])
    assert st["ok"] is True
    assert st["data"]["branch"] == "main"
    assert any("app.py" in line for line in st["data"]["changes"])

    df = git_diff_safe(str(repo), stat_only=False, max_bytes=4096, allowed_roots=[tmp_path])
    assert df["ok"] is True and "+print('v2')" in df["data"]["diff"]

    # Execute through real AutonomousTaskEngine + ToolRegistry
    reg = build_default_tool_registry()
    assert reg.get("dev.git_status").risk_level == RiskLevel.READ_ONLY
    assert reg.get("dev.git_diff").risk_level == RiskLevel.READ_ONLY
    engine = AutonomousTaskEngine(registry=reg, store=TaskStore(db_path=tmp_path / "t.db"), perm_mgr=PermissionManager())
    rec = engine.plan_request(
        "check git status",
        session_id="sess-dev-1",
        explicit_steps=[{"step_id": "s1", "tool_id": "dev.git_status", "params": {"repo_dir": str(repo)}}],
    )
    rec = engine.run_task(rec.task_id, session_id="sess-dev-1")
    assert rec.status.value == "completed"
    assert rec.steps[0].result["data"]["branch"] == "main"


def test_phase9_closure_git_override_bypass_and_sanitized_env(tmp_path, monkeypatch):
    from core.control.dev_tools import ApprovedCommand, run_approved_command, validate_approved_command

    root = tmp_path / "proj"
    root.mkdir()

    # Indirect Git config/path override bypasses rejected
    for bad_args in (
        ("diff", "--output=/tmp/evil"),
        ("diff", "-c", "core.pager=sh"),
        ("status", "--exec-path=/tmp/evil"),
        ("status", "--git-dir=/tmp/other"),
        ("diff", "--ext-diff"),
    ):
        ok, err = validate_approved_command(ApprovedCommand("git", bad_args, str(root)), allowed_roots=[root])
        assert ok is False and "forbidden_git_override" in err

    # Restricted env never leaks secret environment variables to child process
    monkeypatch.setenv("MAX_ACCESS_TOKEN", "super-secret-token-value")
    monkeypatch.setenv("MAX_MEMORY_KEY", "super-secret-memory-key")
    res = run_approved_command(
        ApprovedCommand("python3", ("-c", "import os; print(os.getenv('MAX_ACCESS_TOKEN', 'ABSENT'), os.getenv('MAX_MEMORY_KEY', 'ABSENT'))"), str(root)),
        allowed_roots=[root],
    )
    assert res["ok"] is True
    assert "super-secret" not in res["stdout"]
    assert "ABSENT ABSENT" in res["stdout"]

    # Nonzero exit propagated accurately
    nz = run_approved_command(
        ApprovedCommand("python3", ("-c", "import sys; sys.exit(7)"), str(root)),
        allowed_roots=[root],
    )
    assert nz["ok"] is False and nz["exit_code"] == 7 and nz["error"] == "nonzero_exit"


def test_phase9_bounded_streaming_and_timeout_kill(tmp_path):
    from core.control.dev_tools import ApprovedCommand, run_approved_command

    root = tmp_path / "stream_proj"
    root.mkdir()

    # Output strictly bounded during streaming collection
    big = run_approved_command(
        ApprovedCommand("python3", ("-c", "print('A' * 50000)"), str(root), timeout_seconds=5, max_output_bytes=512),
        allowed_roots=[root],
    )
    assert big["ok"] is True
    assert big["truncated"] is True
    assert len(big["stdout"].encode("utf-8")) <= 512

    # Timeout terminates process group cleanly
    to = run_approved_command(
        ApprovedCommand("python3", ("-c", "import time; time.sleep(10)"), str(root), timeout_seconds=1, max_output_bytes=512),
        allowed_roots=[root],
    )
    assert to["ok"] is False
    assert to["error"] == "command_timeout"
    assert to["exit_code"] is None


def test_phase9_signoff_heavy_stdout_stderr_no_deadlock(tmp_path):
    from core.control.dev_tools import ApprovedCommand, run_approved_command

    root = tmp_path / "pipe_proj"
    root.mkdir()

    # Write 200 KB to BOTH stdout and stderr (> typical 64 KB OS pipe buffer)
    script = (
        "import sys; "
        "sys.stdout.write('O' * 200000); sys.stdout.flush(); "
        "sys.stderr.write('E' * 200000); sys.stderr.flush(); "
        "print('DONE')"
    )
    res = run_approved_command(
        ApprovedCommand("python3", ("-c", script), str(root), timeout_seconds=10, max_output_bytes=512),
        allowed_roots=[root],
    )
    assert res["ok"] is True
    assert res["truncated"] is True
    assert len(res["stdout"].encode("utf-8")) <= 512
    assert len(res["stderr"].encode("utf-8")) <= 512


def test_phase9_signoff_timeout_kills_parent_and_child_process_group(tmp_path):
    import os
    import signal
    import time
    from core.control.dev_tools import ApprovedCommand, run_approved_command

    root = tmp_path / "pg_proj"
    root.mkdir()
    pid_file = root / "child.pid"

    script = (
        f"import subprocess, sys, time; "
        f"c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        f"open({str(pid_file)!r}, 'w').write(str(c.pid)); "
        f"time.sleep(30)"
    )
    child_pid = None
    try:
        res = run_approved_command(
            ApprovedCommand("python3", ("-c", script), str(root), timeout_seconds=1, max_output_bytes=512),
            allowed_roots=[root],
        )
        assert res["ok"] is False and res["error"] == "command_timeout"
        assert pid_file.exists(), "Child process did not start before timeout"
        child_pid = int(pid_file.read_text(encoding="utf-8").strip())

        # Bounded poll confirming child PID is gone (terminated with process group)
        alive = True
        for _ in range(20):
            try:
                os.kill(child_pid, 0)
                time.sleep(0.05)
            except ProcessLookupError:
                alive = False
                break
        assert alive is False, f"Grandchild PID {child_pid} survived process-group kill"
    finally:
        if child_pid is not None:
            try:
                os.kill(child_pid, signal.SIGKILL)
            except OSError:
                pass
