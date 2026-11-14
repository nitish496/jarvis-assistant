"""System stats, time, mute. get_stats() is also called by the dashboard server every 2 seconds."""
from __future__ import annotations

import re
import subprocess
from datetime import datetime
from typing import Optional

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, register, schema

try:
    import psutil
    psutil.cpu_percent(interval=None)   # prime so the next call is a real reading
except Exception:  # pragma: no cover
    psutil = None


def _battery() -> tuple[Optional[float], Optional[bool]]:
    try:
        b = psutil.sensors_battery() if psutil else None
        if b is not None:
            return round(float(b.percent), 1), bool(b.power_plugged)
    except Exception:
        pass
    try:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=2).stdout
        m = re.search(r"(\d+)%", out)
        if m:
            low = out.lower()
            return float(m[1]), ("charging" in low and "discharging" not in low) or "ac power" in low
    except Exception:
        pass
    return None, None


def get_stats() -> dict:
    """Fast and never raises."""
    stats = {"cpu_percent": 0.0, "memory_percent": 0.0, "memory_used_gb": 0.0, "memory_total_gb": 0.0,
             "battery_percent": None, "battery_charging": None, "disk_percent": 0.0, "disk_free_gb": 0.0}
    try:
        stats["cpu_percent"] = float(psutil.cpu_percent(interval=None))
        vm = psutil.virtual_memory()
        stats["memory_percent"] = float(vm.percent)
        stats["memory_used_gb"] = round((vm.total - vm.available) / 1e9, 1)
        stats["memory_total_gb"] = round(vm.total / 1e9, 1)
    except Exception:
        pass
    try:
        du = psutil.disk_usage("/")
        stats["disk_percent"] = float(du.percent)
        stats["disk_free_gb"] = round(du.free / 1e9, 1)
    except Exception:
        pass
    stats["battery_percent"], stats["battery_charging"] = _battery()
    return stats


async def system_stats() -> str:
    s = get_stats()
    parts = [f"CPU {s['cpu_percent']:.0f} percent",
             f"memory {s['memory_percent']:.0f} percent ({s['memory_used_gb']} of {s['memory_total_gb']} GB)",
             f"disk {s['disk_percent']:.0f} percent full, {s['disk_free_gb']} GB free"]
    if s["battery_percent"] is not None:
        parts.append(f"battery {s['battery_percent']:.0f} percent" +
                     (", charging" if s["battery_charging"] else ""))
    return "; ".join(parts) + "."


async def get_time() -> str:
    return datetime.now().astimezone().strftime("It is %A %d %B %Y, %I:%M %p (%Z).")


async def set_mute(muted: bool = True) -> str:
    code, out = await registry.osa(f"set volume output muted {'true' if muted else 'false'}")
    if code != 0:
        raise ToolError(f"Could not change mute: {out}")
    return "Muted." if muted else "Unmuted."


register(Tool("system_stats", "Report CPU, memory, disk and battery.", schema(), "System", 1, system_stats,
              lambda i: "Checked system stats"))
register(Tool("get_time", "Get the current date and time.", schema(), "System", 1, get_time,
              lambda i: "Checked the time"))
register(Tool("set_mute", "Mute or unmute the Mac's sound.", schema({"muted": {"type": "boolean"}}, ["muted"]),
              "System", 2, set_mute, lambda i: "Muting sound" if i.get("muted", True) else "Unmuting sound"))
