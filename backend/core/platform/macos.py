import subprocess
from typing import Dict, List
import logging

from core.platform import PlatformAdapter

logger = logging.getLogger("PLATFORM_MACOS")


class MacOSAdapter(PlatformAdapter):
    """macOS implementation of PlatformAdapter using native system tools."""

    @property
    def name(self) -> str:
        return "macos"

    def open_application(self, app_name: str) -> bool:
        if not app_name or not app_name.strip():
            return False
        result = subprocess.run(
            ["open", "-a", app_name.strip()],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return result.returncode == 0

    def close_application(self, app_name: str) -> bool:
        if not app_name or not app_name.strip():
            return False
        # Use AppleScript quit for graceful shutdown rather than pkill -i.
        safe_name = app_name.strip().replace("\\", "\\\\").replace('"', '\\"')
        result = subprocess.run(
            ["osascript", "-e", f'tell application "{safe_name}" to quit'],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return result.returncode == 0

    def capture_screenshot(self, output_path: str) -> str:
        if not output_path or not output_path.strip():
            raise ValueError("output_path is required")
        result = subprocess.run(
            ["screencapture", "-x", output_path],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Screenshot failed: {result.stderr.strip() or result.returncode}")
        return output_path

    def send_notification(self, title: str, message: str) -> bool:
        safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
        safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')
        script = f'display notification "{safe_msg}" with title "{safe_title}"'
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return result.returncode == 0

    def list_audio_devices(self) -> List[Dict[str, str]]:
        devices: List[Dict[str, str]] = []
        try:
            import pyaudio
            pa = pyaudio.PyAudio()
            try:
                for i in range(pa.get_device_count()):
                    info = pa.get_device_info_by_index(i)
                    devices.append({
                        "index": str(i),
                        "name": str(info.get("name", "")),
                        "max_input_channels": str(info.get("maxInputChannels", 0)),
                        "max_output_channels": str(info.get("maxOutputChannels", 0)),
                    })
            finally:
                pa.terminate()
        except Exception as e:
            logger.warning("Failed to enumerate audio devices: %s", e)
        return devices
