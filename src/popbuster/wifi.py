from __future__ import annotations

from dataclasses import dataclass
import subprocess
from typing import Protocol


@dataclass(frozen=True)
class WifiNetwork:
    """A nearby wireless network suitable for the phone setup page."""

    ssid: str
    signal_percent: int | None = None
    security: str = ""


@dataclass(frozen=True)
class WifiStatus:
    connected: bool
    ssid: str | None = None
    detail: str = ""


class WifiPort(Protocol):
    def scan(self) -> tuple[WifiNetwork, ...]: ...

    def status(self) -> WifiStatus: ...

    def connect(self, ssid: str, password: str, *, hidden: bool = False) -> WifiStatus: ...

    def start_setup_network(self, ssid: str, password: str) -> str: ...

    def stop_setup_network(self) -> None: ...


class NetworkManagerWifi:
    """NetworkManager-backed Wi-Fi operations for Raspberry Pi OS Bookworm."""

    def __init__(self, interface: str = "wlan0") -> None:
        self.interface = interface
        self._setup_connection_name: str | None = None

    def scan(self) -> tuple[WifiNetwork, ...]:
        result = self._run(
            "-t",
            "--escape",
            "yes",
            "-f",
            "SSID,SIGNAL,SECURITY",
            "device",
            "wifi",
            "list",
            "ifname",
            self.interface,
            "--rescan",
            "yes",
        )
        networks: dict[str, WifiNetwork] = {}
        for line in result.stdout.splitlines():
            parts = _split_nmcli_fields(line)
            if len(parts) != 3:
                continue
            ssid, signal, security = parts
            if not ssid:
                continue
            try:
                signal_percent = int(signal)
            except ValueError:
                signal_percent = None
            candidate = WifiNetwork(ssid, signal_percent, security)
            current = networks.get(ssid)
            if current is None or (candidate.signal_percent or -1) > (current.signal_percent or -1):
                networks[ssid] = candidate
        return tuple(
            sorted(
                networks.values(),
                key=lambda network: (-(network.signal_percent or -1), network.ssid.casefold()),
            )
        )

    def status(self) -> WifiStatus:
        result = self._run(
            "-t",
            "-f",
            "GENERAL.STATE,GENERAL.CONNECTION",
            "device",
            "show",
            self.interface,
            check=False,
        )
        if result.returncode != 0:
            return WifiStatus(False, detail=result.stderr.strip() or "Wi-Fi unavailable")

        values = dict(
            line.split(":", 1)
            for line in result.stdout.splitlines()
            if ":" in line
        )
        state = values.get("GENERAL.STATE", "")
        connection = values.get("GENERAL.CONNECTION", "")
        connected = state.startswith("100") and connection not in {"", "--"}
        return WifiStatus(connected, connection if connected else None, state)

    def connect(self, ssid: str, password: str, *, hidden: bool = False) -> WifiStatus:
        if not ssid.strip():
            raise ValueError("A Wi-Fi network name is required.")

        self.stop_setup_network()

        command = [
            "--wait",
            "30",
            "device",
            "wifi",
            "connect",
            ssid,
            "ifname",
            self.interface,
        ]
        if password:
            command.extend(("password", password))
        if hidden:
            command.extend(("hidden", "yes"))

        result = self._run(*command, check=False)
        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip() or "Could not connect to that network."
            return WifiStatus(False, detail=detail)
        return self.status()

    def start_setup_network(self, ssid: str, password: str) -> str:
        """Create a temporary WPA2 access point and return its local setup URL."""
        if len(password) < 8 or len(password) > 63:
            raise ValueError("The setup Wi-Fi password must be 8 to 63 characters.")

        self.stop_setup_network()
        connection_name = "popbuster-setup"
        self._run("connection", "delete", connection_name, check=False)
        self._run(
            "connection",
            "add",
            "type",
            "wifi",
            "ifname",
            self.interface,
            "con-name",
            connection_name,
            "autoconnect",
            "no",
            "ssid",
            ssid,
        )
        self._run(
            "connection",
            "modify",
            connection_name,
            "802-11-wireless.mode",
            "ap",
            "802-11-wireless.band",
            "bg",
            "ipv4.method",
            "shared",
            "ipv6.method",
            "disabled",
            "wifi-sec.key-mgmt",
            "wpa-psk",
            "wifi-sec.psk",
            password,
        )
        self._run("connection", "up", connection_name)
        self._setup_connection_name = connection_name
        return "http://10.42.0.1:8080"

    def stop_setup_network(self) -> None:
        if self._setup_connection_name is None:
            return
        self._run("connection", "down", self._setup_connection_name, check=False)
        self._run("connection", "delete", self._setup_connection_name, check=False)
        self._setup_connection_name = None

    @staticmethod
    def _run(*arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ("nmcli", *arguments),
            check=check,
            text=True,
            capture_output=True,
        )


class DemoWifi:
    """Deterministic Mac-friendly backend for developing the setup page."""

    def __init__(self) -> None:
        self._networks = (
            WifiNetwork("Popenuck Home", 93, "WPA2"),
            WifiNetwork("Lake House", 69, "WPA2"),
            WifiNetwork("Guest Network", 42, "WPA2"),
        )
        self._status = WifiStatus(False, detail="Not connected")
        self._setup_network_active = False

    def scan(self) -> tuple[WifiNetwork, ...]:
        return self._networks

    def status(self) -> WifiStatus:
        return self._status

    def connect(self, ssid: str, password: str, *, hidden: bool = False) -> WifiStatus:
        if not ssid.strip():
            raise ValueError("A Wi-Fi network name is required.")
        self.stop_setup_network()
        if ssid != "Guest Network" and not password:
            return WifiStatus(False, detail="Password required")
        self._status = WifiStatus(True, ssid=ssid, detail="Connected")
        return self._status

    def start_setup_network(self, ssid: str, password: str) -> str:
        if len(password) < 8 or len(password) > 63:
            raise ValueError("The setup Wi-Fi password must be 8 to 63 characters.")
        self._setup_network_active = True
        return "http://10.42.0.1:8080"

    def stop_setup_network(self) -> None:
        self._setup_network_active = False


def _split_nmcli_fields(value: str) -> list[str]:
    """Split terse nmcli output while preserving escaped colons and backslashes."""

    fields: list[str] = []
    current: list[str] = []
    escaped = False
    for character in value:
        if escaped:
            current.append(character)
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(character)
    if escaped:
        current.append("\\")
    fields.append("".join(current))
    return fields
