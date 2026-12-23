from __future__ import annotations

import logging
import os
import platform
import re
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import psutil

logger = logging.getLogger("SYSTEM_INTEL_HARDWARE")

_PRESSURE_MAP = {
    1: "normal",
    2: "warning",
    4: "critical",
}


def _default_run_cmd(args: List[str], timeout: float = 3.0) -> Optional[str]:
    try:
        res = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if res.returncode == 0:
            return res.stdout
    except Exception as exc:
        logger.debug("Command %s failed: %s", args[0], type(exc).__name__)
    return None


def parse_pmset_batt(output: Optional[str]) -> Dict[str, Any]:
    """Parses `pmset -g batt` output without fabricating missing values."""
    if not output or not output.strip():
        return {
            "available": False,
            "percent": None,
            "charging": None,
            "power_source": None,
            "state": None,
            "reason": "pmset battery output unavailable.",
        }

    power_source: Optional[str] = None
    first_line = output.splitlines()[0].lower()
    if "ac power" in first_line:
        power_source = "AC"
    elif "battery power" in first_line:
        power_source = "Battery"

    pct_match = re.search(r"(\d{1,3})%", output)
    if not pct_match:
        return {
            "available": False,
            "percent": None,
            "charging": None,
            "power_source": power_source,
            "state": "no_battery",
            "reason": "No battery detected on this Mac.",
        }

    percent = max(0, min(100, int(pct_match.group(1))))
    low = output.lower()
    charging: Optional[bool] = None
    state: Optional[str] = None
    if "discharging" in low:
        charging = False
        state = "discharging"
    elif "not charging" in low:
        charging = False
        state = "not_charging"
    elif "charged" in low and "charging" not in low.replace("charged", ""):
        charging = False
        state = "charged"
    elif "charging" in low:
        charging = True
        state = "charging"

    return {
        "available": True,
        "percent": percent,
        "charging": charging,
        "power_source": power_source,
        "state": state,
        "reason": None,
    }


def parse_pmset_therm(output: Optional[str]) -> Dict[str, Any]:
    """Parses `pmset -g therm` output; marks unsupported Macs as unavailable."""
    if not output or not output.strip():
        return {"available": False, "warning_level": None, "cpu_speed_limit": None, "reason": "Thermal output unavailable."}

    low = output.lower()
    if "no thermal warning level has been recorded" in low:
        warning_level = "normal"
    else:
        wl_match = re.search(r"warning\s*level\s*[:=]\s*(\w+)", output, re.IGNORECASE)
        warning_level = wl_match.group(1).lower() if wl_match else None

    speed_match = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", output)
    cpu_speed_limit = int(speed_match.group(1)) if speed_match else None

    available = (warning_level is not None) or (cpu_speed_limit is not None)
    return {
        "available": available,
        "warning_level": warning_level,
        "cpu_speed_limit": cpu_speed_limit,
        "reason": None if available else "Thermal metrics not exposed on this hardware.",
    }


def parse_battery_health(output: Optional[str]) -> Dict[str, Any]:
    """Parses cycle count and condition from `system_profiler SPPowerDataType`."""
    if not output or not output.strip():
        return {"available": False, "cycle_count": None, "condition": None}
    cycle_match = re.search(r"Cycle Count:\s*(\d+)", output)
    cond_match = re.search(r"Condition:\s*([^\n\r]+)", output)
    cycle_count = int(cycle_match.group(1)) if cycle_match else None
    condition = cond_match.group(1).strip() if cond_match else None
    return {
        "available": cycle_count is not None or condition is not None,
        "cycle_count": cycle_count,
        "condition": condition,
    }


def parse_memory_pressure_level(raw: Optional[str]) -> Optional[str]:
    if not raw or not raw.strip():
        return None
    try:
        level = int(raw.strip())
    except ValueError:
        return None
    return _PRESSURE_MAP.get(level, f"level_{level}")


class HardwareMonitor:
    """
    Centralized, cached macOS hardware intelligence collector.
    Distinguishes unavailable measurements (None / available=False) from numeric zero.
    """

    def __init__(
        self,
        cache_ttl_s: float = 5.0,
        static_ttl_s: float = 300.0,
        cmd_runner: Optional[Callable[[List[str], float], Optional[str]]] = None,
    ):
        self._lock = threading.Lock()
        self._cache_ttl_s = max(0.5, float(cache_ttl_s))
        self._static_ttl_s = max(10.0, float(static_ttl_s))
        self._run_cmd = cmd_runner or _default_run_cmd

        self._last_snapshot: Optional[Dict[str, Any]] = None
        self._last_snapshot_ts: float = 0.0
        self._static_info: Optional[Dict[str, Any]] = None
        self._static_ts: float = 0.0
        self._battery_health: Optional[Dict[str, Any]] = None
        self._battery_health_ts: float = 0.0

    def snapshot(self, force: bool = False) -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            if not force and self._last_snapshot is not None and (now - self._last_snapshot_ts) < self._cache_ttl_s:
                return dict(self._last_snapshot)

        data = {
            "timestamp": now,
            "cpu": self._collect_cpu(),
            "memory": self._collect_memory(),
            "storage": self._collect_storage(),
            "battery": self._collect_battery(now),
            "thermal": self._collect_thermal(),
            "network": self._collect_network(),
            "system": self._collect_system_info(now),
        }

        with self._lock:
            self._last_snapshot = data
            self._last_snapshot_ts = now
        return dict(data)

    def _collect_cpu(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "available": False,
            "percent": None,
            "user_percent": None,
            "system_percent": None,
            "idle_percent": None,
            "physical_cores": None,
            "logical_cores": None,
            "load_avg_1m": None,
            "load_avg_5m": None,
            "load_avg_15m": None,
        }
        try:
            out["percent"] = psutil.cpu_percent(interval=None)
            times = psutil.cpu_times_percent(interval=None)
            out["user_percent"] = getattr(times, "user", None)
            out["system_percent"] = getattr(times, "system", None)
            out["idle_percent"] = getattr(times, "idle", None)
            out["physical_cores"] = psutil.cpu_count(logical=False)
            out["logical_cores"] = psutil.cpu_count(logical=True)
            out["available"] = out["percent"] is not None
        except Exception as exc:
            out["error"] = f"cpu_unavailable:{type(exc).__name__}"

        try:
            l1, l5, l15 = os.getloadavg()
            out["load_avg_1m"] = round(l1, 2)
            out["load_avg_5m"] = round(l5, 2)
            out["load_avg_15m"] = round(l15, 2)
        except Exception:
            pass
        return out

    def _collect_memory(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "available": False,
            "total_bytes": None,
            "used_bytes": None,
            "available_bytes": None,
            "percent": None,
            "pressure": None,
            "swap_total_bytes": None,
            "swap_used_bytes": None,
            "swap_percent": None,
        }
        try:
            vm = psutil.virtual_memory()
            out["total_bytes"] = vm.total
            out["used_bytes"] = vm.used
            out["available_bytes"] = vm.available
            out["percent"] = vm.percent
            out["available"] = True
        except Exception as exc:
            out["error"] = f"memory_unavailable:{type(exc).__name__}"

        try:
            sw = psutil.swap_memory()
            out["swap_total_bytes"] = sw.total
            out["swap_used_bytes"] = sw.used
            out["swap_percent"] = sw.percent
        except Exception:
            pass

        if platform.system() == "Darwin":
            raw_pressure = self._run_cmd(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"], 2.0)
            out["pressure"] = parse_memory_pressure_level(raw_pressure)
        return out

    def _collect_storage(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "available": False,
            "mount": "/",
            "total_bytes": None,
            "used_bytes": None,
            "free_bytes": None,
            "used_percent": None,
            "free_percent": None,
            "low_warning": None,
        }
        try:
            target = "/System/Volumes/Data" if os.path.exists("/System/Volumes/Data") else "/"
            du = psutil.disk_usage(target)
            free_pct = round((du.free / du.total) * 100.0, 2) if du.total > 0 else None
            out.update({
                "available": True,
                "mount": target,
                "total_bytes": du.total,
                "used_bytes": du.used,
                "free_bytes": du.free,
                "used_percent": du.percent,
                "free_percent": free_pct,
                "low_warning": (free_pct is not None and free_pct < 15.0),
            })
        except Exception as exc:
            out["error"] = f"storage_unavailable:{type(exc).__name__}"
        return out

    def _collect_battery(self, now: float) -> Dict[str, Any]:
        batt: Dict[str, Any] = {
            "available": False,
            "percent": None,
            "charging": None,
            "power_source": None,
            "state": None,
            "cycle_count": None,
            "condition": None,
            "reason": None,
        }
        if platform.system() == "Darwin":
            parsed = parse_pmset_batt(self._run_cmd(["pmset", "-g", "batt"], 2.5))
            batt.update(parsed)
            if batt.get("available"):
                with self._lock:
                    stale = self._battery_health is None or (now - self._battery_health_ts) > self._static_ttl_s
                if stale:
                    health = parse_battery_health(self._run_cmd(["system_profiler", "SPPowerDataType"], 5.0))
                    with self._lock:
                        self._battery_health = health
                        self._battery_health_ts = now
                with self._lock:
                    if self._battery_health:
                        batt["cycle_count"] = self._battery_health.get("cycle_count")
                        batt["condition"] = self._battery_health.get("condition")
        else:
            try:
                ps_batt = psutil.sensors_battery()
                if ps_batt is not None:
                    batt.update({
                        "available": True,
                        "percent": round(ps_batt.percent, 1),
                        "charging": bool(ps_batt.power_plugged),
                        "power_source": "AC" if ps_batt.power_plugged else "Battery",
                        "state": "charging" if ps_batt.power_plugged else "discharging",
                    })
                else:
                    batt["reason"] = "No battery detected."
            except Exception:
                batt["reason"] = "Battery sensor unavailable."
        return batt

    def _collect_thermal(self) -> Dict[str, Any]:
        if platform.system() != "Darwin":
            return {"available": False, "warning_level": None, "cpu_speed_limit": None, "reason": "macOS thermal API only."}
        return parse_pmset_therm(self._run_cmd(["pmset", "-g", "therm"], 2.5))

    def _collect_network(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "available": False,
            "connected": None,
            "active_interfaces": [],
            "interfaces": [],
        }
        try:
            stats = psutil.net_if_stats()
            ifaces: List[Dict[str, Any]] = []
            active: List[str] = []
            for name, st in sorted(stats.items()):
                if name == "lo0" or name.startswith("lo"):
                    continue
                is_up = bool(st.isup)
                if is_up:
                    active.append(name)
                ifaces.append({
                    "name": name,
                    "is_up": is_up,
                    "speed_mbps": st.speed if st.speed > 0 else None,
                })
            out["available"] = True
            out["connected"] = len(active) > 0
            out["active_interfaces"] = active
            out["interfaces"] = ifaces
        except Exception as exc:
            out["error"] = f"network_unavailable:{type(exc).__name__}"
        return out

    def _collect_system_info(self, now: float) -> Dict[str, Any]:
        with self._lock:
            cached = self._static_info
            fresh = cached is not None and (now - self._static_ts) < self._static_ttl_s

        if not fresh:
            os_version: Optional[str] = platform.mac_ver()[0] or platform.release()
            os_build: Optional[str] = None
            hw_model: Optional[str] = None
            if platform.system() == "Darwin":
                sw_out = self._run_cmd(["sw_vers"], 2.0)
                if sw_out:
                    ver_m = re.search(r"ProductVersion:\s*([^\n\r]+)", sw_out)
                    bld_m = re.search(r"BuildVersion:\s*([^\n\r]+)", sw_out)
                    if ver_m:
                        os_version = ver_m.group(1).strip()
                    if bld_m:
                        os_build = bld_m.group(1).strip()
                model_out = self._run_cmd(["sysctl", "-n", "hw.model"], 2.0)
                if model_out and model_out.strip():
                    hw_model = model_out.strip()

            cached = {
                "os_name": "macOS" if platform.system() == "Darwin" else platform.system(),
                "os_version": os_version,
                "os_build": os_build,
                "hardware_model": hw_model,
                "architecture": platform.machine() or None,
            }
            with self._lock:
                self._static_info = cached
                self._static_ts = now

        uptime_s: Optional[int] = None
        try:
            uptime_s = max(0, int(now - psutil.boot_time()))
        except Exception:
            pass

        return {**cached, "uptime_s": uptime_s}
