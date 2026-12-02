#!/usr/bin/env python3
"""Install launchd agent for Autonomous Daily Zero-Anchoring RSI Engine (hu.belavarga.betting-rsi-daily)."""
from pathlib import Path
import os
import plistlib
import subprocess


def build_plist_config(root: Path) -> dict:
    label = "hu.belavarga.betting-rsi-daily"
    log_path = root / "data" / "logs" / "rsi-daily.log"
    return {
        "Label": label,
        "ProgramArguments": [
            str(root / ".venv" / "bin" / "python"),
            "-m",
            "betting_engine.autonomous_rsi_engine",
            "--run-if-due",
        ],
        "WorkingDirectory": str(root),
        "EnvironmentVariables": {
            "PYTHONPATH": str(root / "src"),
            "PATH": "/Users/belavarga/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": str(Path.home()),
        },
        "RunAtLoad": True,
        "StartCalendarInterval": {"Hour": 4, "Minute": 15},
        "StartInterval": 3600,
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
        "ProcessType": "Background",
        "Nice": 10,
    }


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    config = build_plist_config(root)
    label = config["Label"]
    (root / "data" / "logs").mkdir(parents=True, exist_ok=True)
    plist = Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps(config))
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", domain, str(plist)], capture_output=True)
    subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True)


if __name__ == "__main__":
    main()
