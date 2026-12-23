import importlib
import os
import plistlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_config_user_data_override_and_backward_compat(tmp_path):
    # Verify in fresh subprocesses so core.config class identity is never reloaded in-process
    script = (
        "import sys, json; sys.path.insert(0, 'backend'); "
        "import core.config as cfg; "
        "print(json.dumps({'data': str(cfg.DATA_DIR), 'mem': str(cfg.MEMORY_DIR), 'logs': str(cfg.LOGS_DIR), 'backend': str(cfg.BACKEND_DIR)}))"
    )
    import json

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


def test_info_plist_and_entitlements_valid():
    plist_path = ROOT / "native" / "macos" / "Info.plist"
    ent_path = ROOT / "native" / "macos" / "max.entitlements"
    assert plist_path.exists() and ent_path.exists()

    with plist_path.open("rb") as f:
        info = plistlib.load(f)
    assert info["CFBundleName"] == "MAX"
    assert info["CFBundleIdentifier"] == "com.maxassistant.desktop"
    assert info["CFBundleShortVersionString"] == "1.0.0"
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


def test_built_app_bundle_excludes_secrets_and_dbs():
    app_dir = ROOT / "dist-release" / "MAX.app"
    if not app_dir.exists():
        import pytest
        pytest.skip("MAX.app not built in this environment")

    forbidden = list(app_dir.rglob("*.db")) + list(app_dir.rglob(".env")) + list(app_dir.rglob("*.vault_key"))
    assert forbidden == [], f"Sensitive or mutable files found inside bundle: {forbidden}"

    launcher = app_dir / "Contents" / "MacOS" / "MAX"
    helper = app_dir / "Contents" / "Helpers" / "MaxHost"
    assert launcher.exists() and os.access(launcher, os.X_OK)
    assert helper.exists() and os.access(helper, os.X_OK)

    res = subprocess.run([str(launcher), "--check-env"], capture_output=True, text=True, timeout=10, check=False)
    assert res.returncode == 0
    assert '"ok":true' in res.stdout or '"ok": true' in res.stdout
