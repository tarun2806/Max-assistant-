import json
import os
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_config_user_data_override_and_backward_compat(tmp_path):
    script = (
        "import sys, json; sys.path.insert(0, 'backend'); "
        "import core.config as cfg; "
        "print(json.dumps({'data': str(cfg.DATA_DIR), 'mem': str(cfg.MEMORY_DIR), 'logs': str(cfg.LOGS_DIR), 'backend': str(cfg.BACKEND_DIR)}))"
    )
    env_dev = {k: v for k, v in os.environ.items() if k not in ("MAX_USER_DATA_DIR", "MAX_LOGS_DIR")}
    out_dev = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT), env=env_dev, capture_output=True, text=True, check=True)
    dev_paths = json.loads(out_dev.stdout)
    assert dev_paths["data"] == str(Path(dev_paths["backend"]) / "data")
    assert dev_paths["mem"] == str(Path(dev_paths["backend"]) / "memory")

    support = tmp_path / "AppSupportMAX"
    logs = tmp_path / "LogsMAX"
    env_pkg = {**env_dev, "MAX_USER_DATA_DIR": str(support), "MAX_LOGS_DIR": str(logs)}
    out_pkg = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT), env=env_pkg, capture_output=True, text=True, check=True)
    pkg_paths = json.loads(out_pkg.stdout)
    assert pkg_paths["data"] == str(support / "data")
    assert pkg_paths["mem"] == str(support / "memory")
    assert pkg_paths["logs"] == str(logs)


def test_requirements_lockfile_pinned_and_excludes_dev_packages():
    lock = ROOT / "backend" / "requirements.lock.txt"
    assert lock.exists()
    lines = [ln.strip() for ln in lock.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    assert len(lines) >= 20
    for ln in lines:
        assert "==" in ln, f"Unpinned dependency: {ln}"
        pkg = ln.split("==")[0].lower()
        assert pkg not in ("pytest", "pytest-asyncio", "pytest-cov", "coverage", "mypy", "ruff", "black")


def test_info_plist_and_entitlements_valid():
    plist_path = ROOT / "native" / "macos" / "Info.plist"
    ent_path = ROOT / "native" / "macos" / "max.entitlements"
    assert plist_path.exists() and ent_path.exists()

    with plist_path.open("rb") as f:
        info = plistlib.load(f)
    assert info["CFBundleName"] == "MAX"
    assert info["CFBundleIdentifier"] == "com.maxassistant.desktop"
    assert info["CFBundleShortVersionString"] == "1.0.0"
    assert info["CFBundleIconFile"] == "MAX"
    assert info["LSMinimumSystemVersion"] == "14.0"
    assert info["LSUIElement"] is False
    for key in (
        "NSMicrophoneUsageDescription",
        "NSCameraUsageDescription",
        "NSScreenCaptureUsageDescription",
        "NSAppleEventsUsageDescription",
    ):
        assert info.get(key), f"Missing privacy string: {key}"

    with ent_path.open("rb") as f:
        ent = plistlib.load(f)
    assert ent["com.apple.security.device.audio-input"] is True
    assert ent["com.apple.security.device.camera"] is True


def test_build_script_rejects_invalid_arch_and_missing_release_runtime():
    bad_arch = subprocess.run(
        ["bash", str(ROOT / "scripts" / "build_macos_app.sh")],
        env={**os.environ, "MAX_TARGET_ARCH": "sparc64"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_arch.returncode != 0
    assert "Invalid MAX_TARGET_ARCH" in bad_arch.stderr

    no_rt = subprocess.run(
        ["bash", str(ROOT / "scripts" / "build_macos_app.sh")],
        env={**os.environ, "MAX_TARGET_ARCH": "x86_64", "MAX_RELEASE_MODE": "1", "MAX_PYTHON_RUNTIME_DIR": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert no_rt.returncode != 0
    assert "MAX_PYTHON_RUNTIME_DIR" in no_rt.stderr


def test_built_app_bundle_excludes_secrets_and_enforces_release_mode():
    candidates = [ROOT / "dist-release" / "MAX-x86_64.app", ROOT / "dist-release" / "MAX.app"]
    app_dir = next((c for c in candidates if c.exists()), None)
    if app_dir is None:
        pytest.skip("MAX app bundle not built in this environment")

    forbidden = list(app_dir.rglob("*.db")) + list(app_dir.rglob(".env")) + list(app_dir.rglob("*.vault_key"))
    assert forbidden == [], f"Sensitive or mutable files found inside bundle: {forbidden}"

    launcher = app_dir / "Contents" / "MacOS" / "MAX"
    helper = app_dir / "Contents" / "Helpers" / "MaxHost"
    assert launcher.exists() and os.access(launcher, os.X_OK)
    assert helper.exists() and os.access(helper, os.X_OK)

    # Dev mode succeeds and reports runtime status honestly (allow extra time for cold unsigned binary scan)
    dev_res = subprocess.run([str(launcher), "--check-env"], capture_output=True, text=True, timeout=30, check=False)
    assert dev_res.returncode == 0
    dev_info = json.loads(dev_res.stdout)
    assert dev_info["mode"] == "dev"

    # Release mode MUST fail closed if bundled Python is absent (no silent host fallback)
    if not (app_dir / "Contents" / "Resources" / "python" / "bin" / "python3").exists():
        rel_res = subprocess.run([str(launcher), "--check-env", "--mode=release"], capture_output=True, text=True, timeout=30, check=False)
        assert rel_res.returncode != 0
        rel_info = json.loads(rel_res.stdout)
        assert rel_info["mode"] == "release"
        assert rel_info["python_found"] is False
        assert rel_info["state"] == "FAILED"
