import json
import os
import hmac
import signal
import sys
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from telemetry import collect_real_telemetry

BASE_DIR = Path(__file__).resolve().parent
PROTECTED_NAMES = {"libproot.so", "init", "sh", "bash"}
MAX_BODY_BYTES = 4096
STATIC_FILES = {"/index.html", "/style.css"}
BIND_HOST = os.environ.get("HOST", "127.0.0.1")
LOOPBACK_HOSTS = {"127.0.0.1", "::1"}
# Optional shared secret. When set, every /api/* data endpoint needs "Authorization: Bearer <token>".
AUTH_TOKEN = os.environ.get("TELEMETRA_TOKEN", "")
MIN_TOKEN_LENGTH = 16
# Set DISABLE_PROCESS_CONTROL=1 for a read-only dashboard (no pause/resume/kill).
PROCESS_CONTROL = os.environ.get("DISABLE_PROCESS_CONTROL", "0") != "1"
# Extra Host header values accepted in loopback mode, e.g. your tunnel hostname.
EXTRA_HOSTS = {h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()}


def check_exposure(host: str, token: str) -> str | None:
    """Return an error message if this host/token combination is unsafe to start with."""
    if token and len(token) < MIN_TOKEN_LENGTH:
        return f"TELEMETRA_TOKEN must be at least {MIN_TOKEN_LENGTH} characters."
    if host not in LOOPBACK_HOSTS and host != "localhost" and not token:
        return f"Refusing to listen on {host} without TELEMETRA_TOKEN (the API has no other protection)."
    return None


class TelemetryHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _host_allowed(self) -> bool:
        # Block DNS-rebinding when bound to loopback only.
        if BIND_HOST not in LOOPBACK_HOSTS:
            return True
        host = self.headers.get("Host", "").rsplit(":", 1)[0].strip("[]").lower()
        return host in LOOPBACK_HOSTS | {"localhost"} | EXTRA_HOSTS

    def _authorized(self) -> bool:
        if not AUTH_TOKEN:
            return True
        header = self.headers.get("Authorization", "")
        supplied = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if hmac.compare_digest(supplied.encode(), AUTH_TOKEN.encode()):
            return True
        time.sleep(0.5)  # slow down brute-force attempts
        self._send_json(401, {"ok": False, "error": "Unauthorized"})
        return False

    def do_GET(self) -> None:
        if self.path == "/api/telemetry":
            if not self._host_allowed():
                self._send_json(403, {"error": "Host header not allowed"})
                return
            if not self._authorized():
                return
            try:
                data = collect_real_telemetry()
                data["process_control"] = PROCESS_CONTROL
                self._send_json(200, data)
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})
            return

        if self.path == "/api/health":
            self._send_json(200, {"status": "ok", "source": "procfs"})
            return

        path = self.path.split("?", 1)[0]
        if path == "/":
            path = "/index.html"
        # Serve only the dashboard files, never the rest of the project directory.
        if path not in STATIC_FILES:
            self._send_json(404, {"error": "Not found"})
            return
        self.path = path
        super().do_GET()

    def do_HEAD(self) -> None:
        self.send_error(405)

    def _post_allowed(self) -> bool:
        # Block cross-site requests: browsers cannot send application/json
        # cross-origin without a CORS preflight, which this server never grants.
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._send_json(415, {"ok": False, "error": "Content-Type must be application/json"})
            return False
        if not self._host_allowed():
            self._send_json(403, {"ok": False, "error": "Host header not allowed"})
            return False
        return True

    def do_POST(self) -> None:
        if not self._post_allowed():
            return
        if self.path == "/api/process/signal":
            if not PROCESS_CONTROL:
                self._send_json(403, {"ok": False, "error": "Process control is disabled on this server"})
                return
            if not self._authorized():
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY_BYTES:
                self._send_json(413, {"ok": False, "error": "Request body too large"})
                return
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                req = json.loads(raw.decode("utf-8"))
                pid = int(req.get("pid", 0))
                action = str(req.get("action", "")).lower()
            except (ValueError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error": "Invalid JSON payload"})
                return

            if pid <= 1 or pid == os.getpid():
                self._send_json(403, {"ok": False, "error": f"Refusing signal on protected PID {pid}"})
                return

            try:
                with open(f"/proc/{pid}/comm", "r", encoding="utf-8") as f:
                    comm = f.read().strip()
            except OSError:
                self._send_json(404, {"ok": False, "error": f"PID {pid} not found in /proc"})
                return

            if comm in PROTECTED_NAMES:
                self._send_json(403, {"ok": False, "error": f"Protected runtime process: {comm}"})
                return

            sig = signal.SIGSTOP if action == "stop" else (signal.SIGCONT if action == "cont" else signal.SIGTERM)
            try:
                os.kill(pid, sig)
                self._send_json(200, {"ok": True, "pid": pid, "comm": comm, "signal": sig.name})
            except PermissionError:
                self._send_json(403, {"ok": False, "error": f"Permission denied for PID {pid}"})
            except ProcessLookupError:
                self._send_json(404, {"ok": False, "error": f"PID {pid} exited"})
            return

        self._send_json(404, {"error": "Not found"})

    def log_message(self, format: str, *args: Any) -> None:
        # Keep console quiet unless error
        if args and len(args) >= 2 and str(args[1]).startswith(("4", "5")):
            super().log_message(format, *args)


def create_server(host: str = "0.0.0.0", port: int = 8080) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), TelemetryHandler)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    host = BIND_HOST
    problem = check_exposure(host, AUTH_TOKEN)
    if problem:
        sys.exit(f"error: {problem}")
    server = create_server(host, port)
    print(f"Serving /proc telemetry dashboard on http://{host}:{port}")
    print(f"  auth: {'token required' if AUTH_TOKEN else 'none (localhost only)'} | process control: {'on' if PROCESS_CONTROL else 'off'}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
