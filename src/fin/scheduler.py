"""macOS launchd agents for `fin run` (every N minutes) and the scheduled briefs.

launchd runs a missed StartInterval job once on wake, and the Gmail watermark keeps a 2-day
overlap with idempotent inserts, so sleep gaps are caught up with no duplicates.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LABEL_PREFIX = "com.fin"


@dataclass
class Agent:
    label: str
    args: list[str]
    interval_seconds: int | None = None
    calendar: dict[str, int] | None = None


def fin_executable() -> str:
    exe = Path(sys.executable).parent / "fin"
    return str(exe) if exe.exists() else (shutil.which("fin") or "fin")


def agents(interval_minutes: int, with_briefs: bool = True) -> list[Agent]:
    fin = fin_executable()
    out = [Agent(f"{LABEL_PREFIX}.run", [fin, "run"], interval_seconds=interval_minutes * 60)]
    if with_briefs:
        out.append(
            Agent(
                f"{LABEL_PREFIX}.brief-daily",
                [fin, "brief", "daily"],
                calendar={"Hour": 7, "Minute": 30},
            )
        )
        out.append(
            Agent(
                f"{LABEL_PREFIX}.brief-weekly",
                [fin, "brief", "weekly"],
                calendar={"Weekday": 0, "Hour": 18, "Minute": 0},
            )
        )
    return out


def plist_for(agent: Agent, home: Path) -> dict[str, Any]:
    logs = home / "data" / "logs"
    p: dict[str, Any] = {
        "Label": agent.label,
        "ProgramArguments": agent.args,
        "WorkingDirectory": str(home),
        "EnvironmentVariables": {"FIN_HOME": str(home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
        "StandardOutPath": str(logs / f"{agent.label}.log"),
        "StandardErrorPath": str(logs / f"{agent.label}.err.log"),
        "ProcessType": "Background",
        "LowPriorityIO": True,
    }
    if agent.interval_seconds:
        p["StartInterval"] = agent.interval_seconds
        p["RunAtLoad"] = True
    if agent.calendar:
        p["StartCalendarInterval"] = agent.calendar
    return p


def launch_agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def write_plists(
    home: Path, target_dir: Path, interval_minutes: int, with_briefs: bool = True
) -> list[Path]:
    target_dir.mkdir(parents=True, exist_ok=True)
    (home / "data" / "logs").mkdir(parents=True, exist_ok=True)
    paths = []
    for a in agents(interval_minutes, with_briefs):
        path = target_dir / f"{a.label}.plist"
        path.write_bytes(plistlib.dumps(plist_for(a, home)))
        paths.append(path)
    return paths


def _launchctl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)


def load(paths: list[Path]) -> list[str]:
    domain = f"gui/{os.getuid()}"
    msgs = []
    for p in paths:
        _launchctl("bootout", domain, str(p))  # replace if already loaded
        r = _launchctl("bootstrap", domain, str(p))
        msgs.append(f"{p.name}: {'loaded' if r.returncode == 0 else r.stderr.strip()}")
    return msgs


def unload(target_dir: Path) -> list[str]:
    domain = f"gui/{os.getuid()}"
    msgs = []
    for p in sorted(target_dir.glob(f"{LABEL_PREFIX}.*.plist")):
        _launchctl("bootout", domain, str(p))
        p.unlink()
        msgs.append(f"removed {p.name}")
    return msgs
