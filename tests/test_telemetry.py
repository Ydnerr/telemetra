import json
import threading
import time
import unittest
import urllib.error
import urllib.request

from telemetry import (
    collect_real_telemetry,
    compute_cpu_delta,
    parse_loadavg,
    parse_meminfo,
    parse_proc_stat,
    parse_uptime,
)
from server import create_server


SAMPLE_MEMINFO = """MemTotal:        7782244 kB
MemFree:          388528 kB
MemAvailable:    2266112 kB
Buffers:            1540 kB
Cached:          1949068 kB
SwapCached:        33132 kB
Active:          1819896 kB
SwapTotal:       6291452 kB
SwapFree:        2559584 kB
"""

SAMPLE_STAT_1 = """cpu  4000 0 3000 90000 200 0 100 0 0 0
cpu0 500 0 400 11000 20 0 10 0 0 0
cpu1 500 0 400 11000 20 0 10 0 0 0
cpu2 500 0 400 11000 20 0 10 0 0 0
cpu3 500 0 400 11000 20 0 10 0 0 0
cpu4 500 0 400 11000 20 0 10 0 0 0
cpu5 500 0 400 11000 20 0 10 0 0 0
cpu6 500 0 400 11000 20 0 10 0 0 0
cpu7 500 0 400 11000 20 0 10 0 0 0
"""

SAMPLE_STAT_2 = """cpu  4150 0 3050 90800 200 0 100 0 0 0
cpu0 600 0 420 11380 20 0 10 0 0 0
cpu1 550 0 430 11420 20 0 10 0 0 0
cpu2 500 0 400 11500 20 0 10 0 0 0
cpu3 500 0 400 11500 20 0 10 0 0 0
cpu4 500 0 400 11500 20 0 10 0 0 0
cpu5 500 0 400 11500 20 0 10 0 0 0
cpu6 500 0 400 11500 20 0 10 0 0 0
cpu7 500 0 400 11500 20 0 10 0 0 0
"""


class TestProcTelemetry(unittest.TestCase):
    def test_parse_meminfo_extracts_mb_values(self):
        mem = parse_meminfo(SAMPLE_MEMINFO)
        self.assertEqual(mem["total_mb"], 7600)
        self.assertEqual(mem["available_mb"], 2213)
        self.assertEqual(mem["used_mb"], 7600 - 2213)
        self.assertEqual(mem["cached_mb"], 1905)
        self.assertEqual(mem["active_mb"], 1777)
        self.assertEqual(mem["swap_total_mb"], 6144)
        self.assertEqual(mem["swap_used_mb"], 3644)

    def test_compute_cpu_delta_normalizes_by_num_cores_in_proot_fallback(self):
        s1 = parse_proc_stat(SAMPLE_STAT_1)
        s2 = parse_proc_stat(SAMPLE_STAT_2)
        res = compute_cpu_delta(s1, s2, fallback_proc_cpu=0.0)
        self.assertAlmostEqual(res["total_pct"], 20.0, places=1)
        self.assertEqual(len(res["cores"]), 8)
        self.assertAlmostEqual(res["cores"][0], 24.0, places=1)

        # In 8-core proot fallback, 80% single-thread sum = 10.0% system-wide CPU
        static_res = compute_cpu_delta(s1, s1, fallback_proc_cpu=80.0)
        self.assertAlmostEqual(static_res["total_pct"], 10.0, places=1)
        self.assertEqual(len(static_res["cores"]), 8)
        self.assertAlmostEqual(sum(static_res["cores"]) / 8.0, 10.0, places=1)

    def test_parse_loadavg_and_uptime(self):
        load = parse_loadavg("0.42 0.38 0.31 1/128 4242\n")
        self.assertEqual(load["l1"], "0.42")
        self.assertEqual(load["l5"], "0.38")
        self.assertEqual(load["l15"], "0.31")
        self.assertEqual(parse_uptime("5400.75 20000.00\n"), 5400)

    def test_collect_real_telemetry_from_live_proc(self):
        data = collect_real_telemetry()
        self.assertEqual(data["source"], "procfs")
        self.assertGreater(data["memory"]["total_mb"], 1000)
        self.assertGreaterEqual(len(data["cpu"]["cores"]), 1)
        self.assertGreater(data["disk"]["total_gb"], 1.0)
        self.assertIsInstance(data["processes"], list)

    def test_http_api_telemetry_endpoint(self):
        srv = create_server("localhost", 0)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://localhost:{port}/api/telemetry"
            with urllib.request.urlopen(url, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                payload = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(payload["source"], "procfs")
                self.assertIn("memory", payload)
                self.assertIn("cpu", payload)
                self.assertIn("processes", payload)
        finally:
            srv.shutdown()
            srv.server_close()

    def _serve(self):
        srv = create_server("localhost", 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, srv.server_address[1]

    def test_terminal_endpoint_is_removed(self):
        srv, port = self._serve()
        try:
            req = urllib.request.Request(
                f"http://localhost:{port}/api/terminal/exec",
                data=b'{"cmd": "id"}',
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=3)
            self.assertEqual(ctx.exception.code, 404)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_only_dashboard_files_are_served(self):
        srv, port = self._serve()
        try:
            for path, code in (("/", 200), ("/style.css", 200), ("/server.py", 404), ("/.git/config", 404), ("/tests/", 404)):
                try:
                    status = urllib.request.urlopen(f"http://localhost:{port}{path}", timeout=3).status
                except urllib.error.HTTPError as exc:
                    status = exc.code
                self.assertEqual(status, code, path)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_oversized_post_is_rejected(self):
        srv, port = self._serve()
        try:
            req = urllib.request.Request(
                f"http://localhost:{port}/api/process/signal",
                data=b"x" * 10000,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=3)
            self.assertEqual(ctx.exception.code, 413)
        finally:
            srv.shutdown()
            srv.server_close()


    def test_sha256sums_are_current(self):
        import hashlib
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        lines = (root / "SHA256SUMS").read_text().splitlines()
        self.assertTrue(lines)
        for line in lines:
            digest, name = line.split(None, 1)
            actual = hashlib.sha256((root / name.strip().lstrip("*")).read_bytes()).hexdigest()
            self.assertEqual(digest, actual, f"{name} changed; run: sha256sum server.py telemetry.py index.html style.css > SHA256SUMS")


    def _get(self, port, path, headers=None):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        return resp.status

    def test_check_exposure_rules(self):
        import server as s
        self.assertIsNone(s.check_exposure("127.0.0.1", ""))
        self.assertIsNone(s.check_exposure("0.0.0.0", "x" * 16))
        self.assertIn("Refusing", s.check_exposure("0.0.0.0", ""))
        self.assertIn("at least", s.check_exposure("127.0.0.1", "short"))

    def test_token_auth_protects_api(self):
        import server as s
        from unittest import mock
        token = "t" * 20
        with mock.patch.object(s, "AUTH_TOKEN", token):
            srv, port = self._serve()
            try:
                self.assertEqual(self._get(port, "/api/telemetry"), 401)
                self.assertEqual(self._get(port, "/api/telemetry", {"Authorization": "Bearer wrong"}), 401)
                self.assertEqual(self._get(port, "/api/telemetry", {"Authorization": f"Bearer {token}"}), 200)
                self.assertEqual(self._get(port, "/api/health"), 200)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_process_control_can_be_disabled(self):
        import server as s
        from unittest import mock
        with mock.patch.object(s, "PROCESS_CONTROL", False):
            srv, port = self._serve()
            try:
                req = urllib.request.Request(
                    f"http://localhost:{port}/api/process/signal",
                    data=b'{"pid": 99999, "action": "stop"}',
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=3)
                self.assertEqual(ctx.exception.code, 403)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_host_header_allowlist(self):
        import server as s
        from unittest import mock
        srv, port = self._serve()
        try:
            self.assertEqual(self._get(port, "/api/telemetry", {"Host": "evil.example"}), 403)
            with mock.patch.object(s, "EXTRA_HOSTS", {"telemetra.example.com"}):
                self.assertEqual(self._get(port, "/api/telemetry", {"Host": "telemetra.example.com"}), 200)
        finally:
            srv.shutdown()
            srv.server_close()


    def _post_signal(self, port, body):
        req = urllib.request.Request(
            f"http://localhost:{port}/api/process/signal",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status
        except urllib.error.HTTPError as exc:
            return exc.code

    def test_normalize_host(self):
        import server as s
        self.assertEqual(s.normalize_host("LocalHost:8080"), "localhost")
        self.assertEqual(s.normalize_host("localhost."), "localhost")
        self.assertEqual(s.normalize_host("[::1]:8080"), "::1")
        self.assertEqual(s.normalize_host("[::1]"), "::1")
        self.assertEqual(s.normalize_host("Telemetra.Example.com."), "telemetra.example.com")
        self.assertEqual(s.normalize_host(""), "")

    def test_api_routing_ignores_query_string(self):
        srv, port = self._serve()
        try:
            self.assertEqual(self._get(port, "/api/telemetry?x=1"), 200)
            self.assertEqual(self._get(port, "/index.html/"), 404)
            self.assertEqual(self._get(port, "/%2e%2e/server.py"), 404)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_tunnel_mode_requires_loopback_and_token(self):
        import server as s
        hosts = {"telemetra.example.com"}
        self.assertIsNone(s.check_exposure("127.0.0.1", "x" * 16, hosts))
        self.assertIn("requires a token", s.check_exposure("127.0.0.1", "", hosts))
        self.assertIn("127.0.0.1", s.check_exposure("0.0.0.0", "x" * 16, hosts))

    def test_signal_validation_and_pid_check(self):
        import subprocess
        import server as s
        from unittest import mock
        victim = subprocess.Popen(["sleep", "60"])
        srv, port = self._serve()
        try:
            with mock.patch.object(s, "PROCESS_CONTROL", True):
                pid = victim.pid
                self.assertEqual(self._post_signal(port, {"pid": pid, "action": "explode"}), 400)
                self.assertEqual(self._post_signal(port, {"pid": True, "action": "stop"}), 400)
                self.assertEqual(self._post_signal(port, {"pid": str(pid), "action": "stop"}), 400)
                self.assertEqual(self._post_signal(port, {"pid": 1, "action": "term"}), 403)
                # Stale name (PID reuse) is rejected without signalling.
                self.assertEqual(self._post_signal(port, {"pid": pid, "action": "stop", "name": "nginx"}), 409)
                self.assertEqual(self._post_signal(port, {"pid": pid, "action": "stop", "name": "sleep"}), 200)
                with open(f"/proc/{pid}/status") as f:
                    self.assertIn("stopped", f.read())
                self.assertEqual(self._post_signal(port, {"pid": pid, "action": "term", "name": "sleep"}), 200)
        finally:
            victim.kill()
            victim.wait()
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
