from __future__ import annotations

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import signal
import threading
import time
from typing import Any

from popbuster.wifi import DemoWifi, NetworkManagerWifi, WifiPort, WifiStatus


class WifiSetupServer:
    """A small, dependency-free phone setup page served from the Pi."""

    def __init__(self, wifi: WifiPort, *, networks: tuple | None = None) -> None:
        self.wifi = wifi
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._connect_thread: threading.Thread | None = None
        self._connect_lock = threading.Lock()
        self._last_result = wifi.status()
        self._networks = wifi.scan() if networks is None else networks

    @property
    def port(self) -> int | None:
        if self._server is None:
            return None
        return self._server.server_address[1]

    def start(self, host: str = "0.0.0.0", port: int = 8080) -> None:
        if self._server is not None:
            return
        server = ThreadingHTTPServer((host, port), self._handler_class())
        server.daemon_threads = True
        self._server = server
        self._thread = threading.Thread(target=server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server is None:
            return
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._server = None
        self._thread = None

    def connect_async(self, ssid: str, password: str, *, hidden: bool) -> bool:
        """Acknowledge the phone before taking down its temporary network."""
        with self._connect_lock:
            if self._connect_thread is not None and self._connect_thread.is_alive():
                return False
            self._last_result = WifiStatus(False, detail="Connecting...")
            self._connect_thread = threading.Thread(
                target=self._connect,
                args=(ssid, password, hidden),
                daemon=True,
            )
            self._connect_thread.start()
        return True

    def _connect(self, ssid: str, password: str, hidden: bool) -> None:
        # Let the phone receive the HTTP acknowledgement before its hotspot goes away.
        time.sleep(0.25)
        try:
            self._last_result = self.wifi.connect(ssid, password, hidden=hidden)
        except (OSError, ValueError) as error:
            self._last_result = WifiStatus(False, detail=str(error))

    def connection_in_progress(self) -> bool:
        with self._connect_lock:
            return self._connect_thread is not None and self._connect_thread.is_alive()

    def _handler_class(self) -> type[BaseHTTPRequestHandler]:
        setup = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/":
                    self._send_html(_PAGE)
                elif self.path == "/api/networks":
                    self._send_json(
                        {
                            "networks": [
                                {
                                    "ssid": network.ssid,
                                    "signal_percent": network.signal_percent,
                                    "security": network.security,
                                }
                                for network in setup._networks
                            ]
                        }
                    )
                elif self.path == "/api/status":
                    self._send_json(
                        _status_payload(
                            setup._last_result,
                            connecting=setup.connection_in_progress(),
                        )
                    )
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)

            def do_POST(self) -> None:  # noqa: N802
                if self.path != "/api/connect":
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                try:
                    payload = _read_json(self)
                    started = setup.connect_async(
                        str(payload.get("ssid", "")),
                        str(payload.get("password", "")),
                        hidden=bool(payload.get("hidden", False)),
                    )
                    if not started:
                        self._send_json(
                            {"detail": "A connection is already in progress."},
                            HTTPStatus.CONFLICT,
                        )
                        return
                    self._send_json(
                        {
                            "detail": (
                                "Connecting PopBuster. This phone will leave "
                                "PopBuster Setup; return to the TV."
                            )
                        }
                    )
                except (ValueError, json.JSONDecodeError) as error:
                    self._send_json({"connected": False, "detail": str(error)}, HTTPStatus.BAD_REQUEST)

            def _send_html(self, body: str) -> None:
                encoded = body.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def _send_json(self, body: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
                encoded = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, format: str, *args: object) -> None:
                del format, args

        return Handler


def _read_json(handler: BaseHTTPRequestHandler) -> dict[str, object]:
    content_length = int(handler.headers.get("Content-Length", "0"))
    if content_length <= 0 or content_length > 8_192:
        raise ValueError("Invalid setup request.")
    payload = json.loads(handler.rfile.read(content_length).decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Invalid setup request.")
    return payload


def _status_payload(status: WifiStatus, *, connecting: bool = False) -> dict[str, object]:
    return {
        "connected": status.connected,
        "ssid": status.ssid,
        "detail": status.detail,
        "connecting": connecting,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve the PopBuster phone Wi-Fi setup page.")
    parser.add_argument("--demo", action="store_true", help="Use simulated networks for Mac development.")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--interface", default="wlan0")
    parser.add_argument(
        "--start-setup-network",
        action="store_true",
        help="Start a temporary PopBuster Setup Wi-Fi network before serving the page.",
    )
    parser.add_argument("--setup-ssid", default="PopBuster Setup")
    parser.add_argument("--setup-password")
    args = parser.parse_args()

    wifi: WifiPort = DemoWifi() if args.demo else NetworkManagerWifi(args.interface)
    networks = wifi.scan()
    if args.start_setup_network:
        if not args.setup_password:
            parser.error("--setup-password is required with --start-setup-network")
        setup_url = wifi.start_setup_network(args.setup_ssid, args.setup_password)
    else:
        setup_url = None
    server = WifiSetupServer(wifi, networks=networks)
    server.start(args.host, args.port)
    if setup_url is not None:
        print(f"Join {args.setup_ssid!r}, then open {setup_url}", flush=True)
    else:
        print(f"PopBuster Wi-Fi setup available at http://{args.host}:{server.port}", flush=True)
    stopped = threading.Event()

    def stop_handler(signum: int, frame: object) -> None:
        del signum, frame
        stopped.set()

    previous_sigterm_handler = signal.signal(signal.SIGTERM, stop_handler)
    try:
        stopped.wait()
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, previous_sigterm_handler)
        server.stop()
        wifi.stop_setup_network()
    return 0


_PAGE = """<!doctype html>
<html lang=\"en\">
<meta charset=\"utf-8\">
<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>PopBuster Setup</title>
<style>
  :root { color-scheme: dark; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
  body { max-width: 36rem; margin: 0 auto; padding: 2rem 1.25rem; background: #000; color: #d8d8d0; }
  h1 { color: #1f4fc2; font-size: 1.75rem; letter-spacing: 0; }
  label { display: block; margin-top: 1.25rem; }
  select, input, button { box-sizing: border-box; width: 100%; margin-top: .4rem; padding: .75rem; font: inherit; }
  button { background: #1f4fc2; border: 0; color: #fff; font-weight: 700; }
  #status { min-height: 1.5rem; color: #9d9d95; }
  .hidden { display: none; }
</style>
<h1>PopBuster Setup</h1>
<p>Choose the Wi-Fi network for this TV.</p>
<form id=\"setup\">
  <label>Network<select id=\"ssid\" required></select></label>
  <label id=\"custom-label\" class=\"hidden\">Network name<input id=\"custom-ssid\" autocomplete=\"off\"></label>
  <label>Password<input id=\"password\" type=\"password\" autocomplete=\"current-password\"></label>
  <button>Connect PopBuster</button>
</form>
<p id=\"status\" role=\"status\"></p>
<script>
const form = document.querySelector('#setup');
const select = document.querySelector('#ssid');
const customLabel = document.querySelector('#custom-label');
const customSsid = document.querySelector('#custom-ssid');
const status = document.querySelector('#status');
fetch('/api/networks').then(r => r.json()).then(({networks}) => {
  for (const network of networks) {
    const option = new Option(`${network.ssid} (${network.signal_percent ?? '?'}%)`, network.ssid);
    select.add(option);
  }
  select.add(new Option('Other network…', '__other__'));
}).catch(() => status.textContent = 'Could not scan nearby networks. Enter one manually.');
select.addEventListener('change', () => customLabel.classList.toggle('hidden', select.value !== '__other__'));
form.addEventListener('submit', async event => {
  event.preventDefault();
  const ssid = select.value === '__other__' ? customSsid.value : select.value;
  status.textContent = 'Sending Wi-Fi details…';
  const response = await fetch('/api/connect', {method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ssid, password: password.value, hidden: select.value === '__other__'})});
  const result = await response.json();
  status.textContent = result.detail + ' This page cannot confirm the final result after PopBuster leaves its setup network. Return to the TV.';
});
</script>
</html>"""


if __name__ == "__main__":
    raise SystemExit(main())
