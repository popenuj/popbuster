from __future__ import annotations

import json
from pathlib import Path
import secrets
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

from popbuster.ports import WifiSetupView
from popbuster.wifi import WifiStatus


SETUP_SSID = "PopBuster Setup"
SETUP_URL = "http://10.42.0.1:8080"


class WifiSetupLauncher:
    """Own the phone setup process for the lifetime of the appliance UI."""

    def __init__(self, project_root: Path, *, demo: bool | None = None) -> None:
        self.project_root = project_root
        self.demo = sys.platform == "darwin" if demo is None else demo
        self._process: subprocess.Popen[bytes] | None = None
        self._view: WifiSetupView | None = None

    def start(self) -> WifiSetupView:
        if self._process is not None and self._process.poll() is None and self._view is not None:
            return self._view

        view = WifiSetupView(
            ssid=f"{SETUP_SSID} {_setup_token()}",
            password=_setup_password(),
            url=SETUP_URL,
        )
        command = [
            sys.executable,
            "-m",
            "popbuster.wifi_setup",
            "--start-setup-network",
            "--setup-ssid",
            view.ssid,
            "--setup-password",
            view.password,
        ]
        if self.demo:
            command.append("--demo")

        self._process = subprocess.Popen(
            command,
            cwd=self.project_root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        time.sleep(0.25)
        if self._process.poll() is not None:
            error = self._process.stderr.read().decode("utf-8", errors="replace").strip()
            self._process = None
            raise OSError(error or "Could not start the Wi-Fi setup service.")
        self._view = view
        return view

    def stop(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=3)
        self._process = None
        self._view = None

    def status(self) -> WifiStatus | None:
        if self._process is None or self._process.poll() is not None:
            return None
        try:
            with urlopen(f"{SETUP_URL}/api/status", timeout=0.25) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (OSError, URLError, ValueError):
            return None
        if bool(payload.get("connecting")):
            return WifiStatus(False, detail="Connecting...")
        return WifiStatus(
            bool(payload.get("connected")),
            str(payload["ssid"]) if payload.get("ssid") else None,
            str(payload.get("detail", "")),
        )


def _setup_password() -> str:
    """Generate a short, screen-readable WPA2 password with no ambiguous glyphs."""
    groups = ("".join(secrets.choice(_SETUP_ALPHABET) for _ in range(4)) for _ in range(2))
    return "PB-" + "-".join(groups)


_SETUP_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _setup_token() -> str:
    """Avoid colliding with a phone's saved credentials from an earlier setup session."""
    return "".join(secrets.choice(_SETUP_ALPHABET) for _ in range(4))
