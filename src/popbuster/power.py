"""Platform-safe power control for the Popbuster appliance."""

from __future__ import annotations

import subprocess


class SystemPowerControl:
    """Ask logind to shut down the active Linux appliance session."""

    def __init__(self, *, enabled: bool) -> None:
        self.enabled = enabled

    def power_off(self) -> bool:
        return self._request("power-off", "poweroff")

    def restart(self) -> bool:
        return self._request("restart", "reboot")

    def _request(self, label: str, action: str) -> bool:
        if not self.enabled:
            return False
        commands = (
            ("loginctl", action),
            ("sudo", "-n", "/usr/bin/systemctl", action),
        )
        for command in commands:
            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
            except OSError as error:
                print(f"popbuster: {label} request failed ({error})", flush=True)
                continue
            except subprocess.TimeoutExpired:
                print(f"popbuster: {label} request timed out", flush=True)
                continue
            if result.returncode == 0:
                return True
            detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
            print(f"popbuster: {label} request failed ({detail})", flush=True)
        return False
