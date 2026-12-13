import errno
import hashlib
import hmac
import json
import os
import secrets
import signal
import sys
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from telemetry import collect_real_telemetry

BASE_DIR = Path(__file__).resolve().parent
# Never signal these, even if the account is allowed to (shells, init, remote-access daemons, the runtime itself).
PROTECTED_NAMES = {
    "libproot.so", "init", "systemd", "sh", "bash", "ash", "dash", "zsh", "fish",
    "sshd", "ssh", "dropbear", "cloudflared", "tailscaled", "login", "getty", "agetty",
    "dbus-daemon", "NetworkManager", "process_api",
}
MAX_BODY_BYTES = 4096
STATIC_FILES = {"/index.html", "/style.css"}
ALLOWED_ACTIONS = {"stop": signal.SIGSTOP, "cont": signal.SIGCONT, "term": signal.SIGTERM}
LOOPBACK_HOSTS = {"127.0.0.1", "::1"}
MIN_TOKEN_LENGTH = 16


def is_loopback(host: str) -> bool:
    return host in LOOPBACK_HOSTS or host == "localhost"


def normalize_host(value: str) -> str:
    """Reduce a Host header (or config value) to a lowercase hostname without port or trailing dot."""
    value = value.strip().lower()
    if value.startswith("["):  # [::1] or [::1]:8080
        end = value.find("]")
        host = value[1:end] if end != -1 else value[1:]
    elif value.count(":") == 1:  # name:port
        host = value.split(":", 1)[0]
    else:  # bare name, or an unbracketed IPv6 literal
        host = value
    return host.rstrip(".")


BIND_HOST = os.environ.get("HOST", "127.0.0.1")
# Optional shared secret. When set, /api/telemetry and /api/process/signal need "Authorization: Bearer <token>".
# When unset, `python3 server.py` generates a one-off token at startup (see __main__) unless TELEMETRA_NO_AUTH=1.
AUTH_TOKEN = os.environ.get("TELEMETRA_TOKEN", "")
NO_AUTH = os.environ.get("TELEMETRA_NO_AUTH", "0") == "1"
# Extra Host header values accepted in loopback mode, e.g. your tunnel hostname.
EXTRA_HOSTS = {normalize_host(h) for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()}


def default_process_control() -> bool:
    if os.environ.get("DISABLE_PROCESS_CONTROL", "0") == "1":
        return False
    remote = bool(EXTRA_HOSTS) or not is_loopback(BIND_HOST)
    # Remote/tunnel setups are read-only unless ENABLE_PROCESS_CONTROL=1 is set explicitly.
    return os.environ.get("ENABLE_PROCESS_CONTROL", "0") == "1" if remote else True


PROCESS_CONTROL = default_process_control()


def check_exposure(host: str, token: str, allowed_hosts: Any = ()) -> str | None:
    """Return an error message if this host/token combination is unsafe to start with."""
    if token and len(token) < MIN_TOKEN_LENGTH:
        return f"TELEMETRA_TOKEN must be at least {MIN_TOKEN_LENGTH} characters."
    if not is_loopback(host) and not token:
        return f"Refusing to listen on {host} without a token (the API has no other protection)."
    if allowed_hosts:
        if not is_loopback(host):
            return "ALLOWED_HOSTS (tunnel mode) requires HOST to be 127.0.0.1 so the origin cannot be reached around the tunnel."
        if not token:
            return "ALLOWED_HOSTS (tunnel mode) requires a token; do not combine it with TELEMETRA_NO_AUTH=1."
    return None


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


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
        if not is_loopback(BIND_HOST):
            return True
        host = normalize_host(self.headers.get("Host", ""))
        return host in LOOPBACK_HOSTS or host == "localhost" or host in EXTRA_HOSTS

    def _authorized(self) -> bool:
        if not AUTH_TOKEN:
            return True
        header = self.headers.get("Authorization", "")
        supplied = header[7:].strip() if header.lower().startswith("bearer ") else ""
        # Compare fixed-length digests in constant time (hides both content and length).
        if hmac.compare_digest(_digest(supplied), _digest(AUTH_TOKEN)):
            return True
        time.sleep(0.5)  # slow down brute-force attempts
        self._send_json(401, {"ok": False, "error": "Unauthorized"})
        return False

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/api/telemetry":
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

        if path == "/api/health":
            self._send_json(200, {"status": "ok", "source": "procfs"})
            return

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

    def _handle_signal(self) -> None:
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
        except (ValueError, UnicodeDecodeError):
            self._send_json(400, {"ok": False, "error": "Invalid JSON payload"})
            return
        pid, action, expected = (req.get("pid"), req.get("action"), req.get("name")) if isinstance(req, dict) else (None, None, None)
        if type(pid) is not int or pid <= 0:
            self._send_json(400, {"ok": False, "error": "pid must be a positive integer"})
            return
        if action not in ALLOWED_ACTIONS:
            self._send_json(400, {"ok": False, "error": "action must be one of: stop, cont, term"})
            return
        if expected is not None and not isinstance(expected, str):
            self._send_json(400, {"ok": False, "error": "name must be a string"})
            return
        if pid <= 1 or pid in (os.getpid(), os.getppid()):
            self._send_json(403, {"ok": False, "error": f"Refusing signal on protected PID {pid}"})
            return

        sig = ALLOWED_ACTIONS[action]
        # A pidfd pins the process, so the PID cannot be reused between the checks below and the signal.
        pidfd = None
        try:
            pidfd = os.pidfd_open(pid)
        except ProcessLookupError:
            self._send_json(404, {"ok": False, "error": f"PID {pid} not found"})
            return
        except (AttributeError, OSError):
            pidfd = None  # kernel/sandbox without pidfd support: fall back to os.kill
        try:
            try:
                with open(f"/proc/{pid}/comm", "r", encoding="utf-8") as f:
                    comm = f.read().strip()
            except OSError:
                self._send_json(404, {"ok": False, "error": f"PID {pid} not found in /proc"})
                return
            if comm in PROTECTED_NAMES:
                self._send_json(403, {"ok": False, "error": f"Protected runtime process: {comm}"})
                return
            if expected is not None and expected[:15] != comm[:15]:
                self._send_json(409, {"ok": False, "error": f"PID {pid} is now '{comm}', not '{expected}'. Refresh and retry."})
                return
            try:
                try:
                    if pidfd is not None:
                        signal.pidfd_send_signal(pidfd, sig)
                    else:
                        os.kill(pid, sig)
                except OSError as exc:
                    if pidfd is not None and exc.errno == errno.ENOSYS:
                        os.kill(pid, sig)
                    else:
                        raise
                self._send_json(200, {"ok": True, "pid": pid, "comm": comm, "signal": sig.name})
            except PermissionError:
                self._send_json(403, {"ok": False, "error": f"Permission denied for PID {pid}"})
            except ProcessLookupError:
                self._send_json(404, {"ok": False, "error": f"PID {pid} exited"})
        finally:
            if pidfd is not None:
                os.close(pidfd)

    def do_POST(self) -> None:
        if not self._post_allowed():
            return
        if self.path.split("?", 1)[0] == "/api/process/signal":
            self._handle_signal()
            return
        self._send_json(404, {"error": "Not found"})

    def log_message(self, format: str, *args: Any) -> None:
        # Keep console quiet unless error
        if args and len(args) >= 2 and str(args[1]).startswith(("4", "5")):
            super().log_message(format, *args)


def create_server(host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), TelemetryHandler)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    host = BIND_HOST
    generated = False
    if not AUTH_TOKEN and not NO_AUTH:
        AUTH_TOKEN = secrets.token_urlsafe(24)
        generated = True
    problem = check_exposure(host, AUTH_TOKEN, EXTRA_HOSTS)
    if problem:
        sys.exit(f"error: {problem}")
    server = create_server(host, port)
    print(f"Serving /proc telemetry dashboard on http://{host}:{port}")
    if generated:
        print(f"  Open: http://{host}:{port}/#token={AUTH_TOKEN}")
        print("  (one-off token for this run; set TELEMETRA_TOKEN to keep a fixed one)")
    print(f"  auth: {'token required' if AUTH_TOKEN else 'DISABLED (TELEMETRA_NO_AUTH=1)'} | process control: {'on' if PROCESS_CONTROL else 'off'}")
    if not is_loopback(host):
        print("  warning: traffic is plain HTTP; put TLS (tunnel or reverse proxy) in front before using a token over a network.", file=sys.stderr)
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("  warning: running as root. Prefer an unprivileged user.", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
