import json
import os
import signal
import subprocess
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from telemetry import collect_real_telemetry

BASE_DIR = Path(__file__).resolve().parent
PROTECTED_NAMES = {"libproot.so", "init", "sh", "bash"}
TERMINAL_CWD = os.environ.get("TERMINAL_CWD", "/")
BIND_HOST = os.environ.get("HOST", "127.0.0.1")
LOOPBACK_HOSTS = {"127.0.0.1", "::1"}
TERMINAL_ENABLED = os.environ.get("DISABLE_TERMINAL", "0") != "1"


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

    def do_GET(self) -> None:
        if self.path == "/api/telemetry":
            try:
                data = collect_real_telemetry()
                self._send_json(200, data)
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})
            return

        if self.path == "/api/health":
            self._send_json(200, {"status": "ok", "source": "procfs"})
            return

        if self.path == "/":
            self.path = "/index.html"
        super().do_GET()

    def _post_allowed(self) -> bool:
        # Block cross-site requests: browsers cannot send application/json
        # cross-origin without a CORS preflight, which this server never grants.
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._send_json(415, {"ok": False, "error": "Content-Type must be application/json"})
            return False
        # Block DNS-rebinding when bound to loopback only.
        if BIND_HOST in LOOPBACK_HOSTS:
            host = self.headers.get("Host", "").rsplit(":", 1)[0].strip("[]").lower()
            if host not in LOOPBACK_HOSTS | {"localhost"}:
                self._send_json(403, {"ok": False, "error": "Host header not allowed"})
                return False
        return True

    def do_POST(self) -> None:
        if not self._post_allowed():
            return
        if self.path == "/api/process/signal":
            length = int(self.headers.get("Content-Length", "0"))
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

        if self.path == "/api/terminal/exec":
            if not TERMINAL_ENABLED:
                self._send_json(403, {"ok": False, "error": "Terminal is disabled (DISABLE_TERMINAL=1)"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                req = json.loads(raw.decode("utf-8"))
                cmd = str(req.get("cmd", "")).strip()
            except (ValueError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error": "Invalid JSON payload"})
                return

            if not cmd:
                self._send_json(400, {"ok": False, "error": "Command cannot be empty"})
                return

            try:
                proc = subprocess.run(
                    ["/bin/sh", "-c", cmd],
                    cwd=TERMINAL_CWD,
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                combined = (proc.stdout or "") + (proc.stderr or "")
                self._send_json(
                    200,
                    {
                        "ok": proc.returncode == 0,
                        "returncode": proc.returncode,
                        "output": combined[-8000:],
                    },
                )
            except subprocess.TimeoutExpired:
                self._send_json(408, {"ok": False, "error": "Command timed out after 8s"})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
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
    server = create_server(host, port)
    print(f"Serving /proc telemetry dashboard on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
