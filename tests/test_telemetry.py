import json
import threading
import time
import unittest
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

    def test_http_terminal_exec_endpoint_runs_safe_command(self):
        srv = create_server("localhost", 0)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            req = urllib.request.Request(
                f"http://localhost:{port}/api/terminal/exec",
                data=json.dumps({"cmd": "echo hello_telemetra"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                body = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(body["ok"])
                self.assertIn("hello_telemetra", body["output"])
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
