from abc import ABC, abstractmethod
from typing import Dict, List
import sys


class PlatformAdapter(ABC):
    """
    Interface isolating OS-specific desktop operations.
    macOS is the initial supported implementation.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Short identifier for the active OS platform."""

    @abstractmethod
    def open_application(self, app_name: str) -> bool:
        """Launches or focuses an application by name."""

    @abstractmethod
    def close_application(self, app_name: str) -> bool:
        """Requests graceful closure of an application by name."""

    @abstractmethod
    def capture_screenshot(self, output_path: str) -> str:
        """Captures the current screen to output_path and returns the path."""

    @abstractmethod
    def send_notification(self, title: str, message: str) -> bool:
        """Displays a native desktop notification."""

    @abstractmethod
    def list_audio_devices(self) -> List[Dict[str, str]]:
        """Returns available audio input/output devices."""


def get_platform_adapter() -> PlatformAdapter:
    """Factory returning the adapter for the current operating system."""
    if sys.platform == "darwin":
        from core.platform.macos import MacOSAdapter
        return MacOSAdapter()
    raise NotImplementedError(
        f"Platform '{sys.platform}' is not yet supported. macOS is the initial target."
    )
