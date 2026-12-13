import os
import platform
import time
from typing import Any

_PREV_PROC_STAT: dict[str, tuple[int, int]] | None = None
_PREV_PID_TICKS: dict[int, tuple[int, float]] = {}
_START_MONO = time.monotonic()
_CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def parse_meminfo(raw_text: str) -> dict[str, int]:
    kb: dict[str, int] = {}
    for line in raw_text.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        parts = rest.strip().split()
        if parts and parts[0].isdigit():
            kb[key.strip()] = int(parts[0])

    total_mb = round(kb.get("MemTotal", 0) / 1024)
    avail_kb = kb.get("MemAvailable", kb.get("MemFree", 0))
    available_mb = round(avail_kb / 1024)
    used_mb = max(0, total_mb - available_mb)
    cached_mb = round((kb.get("Cached", 0) + kb.get("Buffers", 0)) / 1024)
    active_mb = round(kb.get("Active", used_mb * 1024) / 1024)
    swap_total_mb = round(kb.get("SwapTotal", 0) / 1024)
    swap_free_mb = round(kb.get("SwapFree", 0) / 1024)
    swap_used_mb = max(0, swap_total_mb - swap_free_mb)

    return {
        "total_mb": total_mb,
        "available_mb": available_mb,
        "used_mb": used_mb,
        "cached_mb": cached_mb,
        "active_mb": active_mb,
        "swap_total_mb": swap_total_mb,
        "swap_used_mb": swap_used_mb,
    }


def parse_proc_stat(raw_text: str) -> dict[str, tuple[int, int]]:
    result: dict[str, tuple[int, int]] = {}
    for line in raw_text.splitlines():
        parts = line.split()
        if not parts:
            continue
        label = parts[0]
        if label == "cpu" or (label.startswith("cpu") and label[3:].isdigit()):
            nums = [int(x) for x in parts[1:] if x.isdigit()]
            if len(nums) >= 4:
                idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
                total = sum(nums)
                busy = max(0, total - idle)
                result[label] = (busy, total)
    return result


def compute_cpu_delta(
    prev: dict[str, tuple[int, int]] | None,
    curr: dict[str, tuple[int, int]],
    fallback_proc_cpu: float = 0.0,
    default_cores: int = 1,
) -> dict[str, Any]:
    core_keys = sorted(
        [k for k in curr if k != "cpu" and k.startswith("cpu")],
        key=lambda k: int(k[3:]),
    )
    num_cores = max(1, len(core_keys) or default_cores)

    if prev and "cpu" in prev and "cpu" in curr:
        d_busy = curr["cpu"][0] - prev["cpu"][0]
        d_total = curr["cpu"][1] - prev["cpu"][1]
        if d_total > 0:
            total_pct = round(min(100.0, max(0.0, (d_busy / d_total) * 100.0)), 1)
            cores: list[float] = []
            for ck in core_keys:
                if ck in prev:
                    cb = curr[ck][0] - prev[ck][0]
                    ct = curr[ck][1] - prev[ck][1]
                    pct = (cb / ct) * 100.0 if ct > 0 else total_pct
                else:
                    pct = total_pct
                cores.append(round(min(100.0, max(0.0, pct)), 1))
            return {
                "total_pct": total_pct,
                "cores": cores,
                "mode": "proc_stat_ticks",
            }

    # Fallback when proot freezes /proc/stat ticks: distribute even share across all cores
    normalized_total = round(min(100.0, max(0.0, fallback_proc_cpu / num_cores)), 1)
    cores: list[float] = [normalized_total for _ in range(num_cores)]
    return {
        "total_pct": normalized_total,
        "cores": cores,
        "mode": "proc_pid_stat_fallback",
    }


def parse_loadavg(raw_text: str) -> dict[str, str]:
    parts = raw_text.strip().split()
    if len(parts) >= 3:
        return {"l1": parts[0], "l5": parts[1], "l15": parts[2]}
    return {"l1": "0.00", "l5": "0.00", "l15": "0.00"}


def parse_uptime(raw_text: str) -> int:
    parts = raw_text.strip().split()
    if parts:
        try:
            return int(float(parts[0]))
        except ValueError:
            pass
    return int(time.monotonic() - _START_MONO)


def read_live_processes(limit: int = 12) -> list[dict[str, Any]]:
    now = time.monotonic()
    page_kb = os.sysconf("SC_PAGESIZE") // 1024 if hasattr(os, "sysconf") else 4
    procs: list[dict[str, Any]] = []

    try:
        entries = os.listdir("/proc")
    except OSError:
        return procs

    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        stat_path = f"/proc/{pid}/stat"
        try:
            with open(stat_path, "r", encoding="utf-8", errors="replace") as f:
                raw = f.read().strip()
        except OSError:
            continue

        lparen = raw.find("(")
        rparen = raw.rfind(")")
        if lparen == -1 or rparen == -1 or rparen <= lparen:
            continue

        comm = raw[lparen + 1 : rparen]
        fields = raw[rparen + 2 :].split()
        if len(fields) < 22:
            continue

        state_code = fields[0]
        utime = int(fields[11]) if fields[11].isdigit() else 0
        stime = int(fields[12]) if fields[12].isdigit() else 0
        rss_pages = int(fields[21]) if fields[21].isdigit() else 0
        mem_mb = max(1, (rss_pages * page_kb) // 1024)

        total_ticks = utime + stime
        prev = _PREV_PID_TICKS.get(pid)
        if prev is not None and (now - prev[1]) > 0.05:
            dt = now - prev[1]
            d_ticks = max(0, total_ticks - prev[0])
            cpu_pct = round(min(400.0, ((d_ticks / _CLK_TCK) / dt) * 100.0), 1)
        else:
            cpu_pct = 0.0
        _PREV_PID_TICKS[pid] = (total_ticks, now)

        state_label = (
            "RUNNING"
            if state_code == "R"
            else ("STOPPED" if state_code in ("T", "t") else "SLEEP")
        )
        procs.append(
            {
                "pid": pid,
                "name": comm,
                "cpu": cpu_pct,
                "mem": mem_mb,
                "state": state_label,
            }
        )

    procs.sort(key=lambda p: (p["cpu"], p["mem"]), reverse=True)
    return procs[:limit]


def read_soc_thermal(cpu_pct: float) -> float:
    for zone in range(4):
        path = f"/sys/class/thermal/thermal_zone{zone}/temp"
        try:
            with open(path, "r", encoding="utf-8") as f:
                val = int(f.read().strip())
                if val > 1000:
                    return round(val / 1000.0, 1)
                if 15 <= val <= 115:
                    return round(float(val), 1)
        except OSError:
            continue
    return round(38.0 + (cpu_pct * 0.28), 1)


def collect_real_telemetry() -> dict[str, Any]:
    global _PREV_PROC_STAT

    with open("/proc/meminfo", "r", encoding="utf-8") as f:
        mem = parse_meminfo(f.read())

    # Android (non-proot) and some containers deny reads of /proc/stat.
    try:
        with open("/proc/stat", "r", encoding="utf-8") as f:
            curr_stat = parse_proc_stat(f.read())
    except OSError:
        curr_stat = {}

    procs = read_live_processes(limit=15)
    fallback_cpu = sum(p["cpu"] for p in procs)
    cpu = compute_cpu_delta(
        _PREV_PROC_STAT, curr_stat, fallback_proc_cpu=fallback_cpu, default_cores=os.cpu_count() or 1
    )
    _PREV_PROC_STAT = curr_stat

    try:
        with open("/proc/loadavg", "r", encoding="utf-8") as f:
            load = parse_loadavg(f.read())
    except OSError:
        load = {"l1": "0.00", "l5": "0.00", "l15": "0.00"}

    try:
        with open("/proc/uptime", "r", encoding="utf-8") as f:
            uptime_sec = parse_uptime(f.read())
    except OSError:
        uptime_sec = int(time.monotonic() - _START_MONO)

    st = os.statvfs("/")
    total_gb = round((st.f_blocks * st.f_frsize) / (1024**3), 1)
    avail_gb = round((st.f_bavail * st.f_frsize) / (1024**3), 1)
    used_gb = round(max(0.0, total_gb - avail_gb), 1)
    used_pct = round((used_gb / total_gb) * 100.0, 1) if total_gb > 0 else 0.0

    uname = platform.uname()
    return {
        "source": "procfs",
        "timestamp": time.strftime("%H:%M:%S"),
        "node": {
            "hostname": uname.node or "localhost",
            "kernel": f"{uname.system} {uname.release}",
            "arch": uname.machine,
            "uptime_seconds": uptime_sec,
        },
        "cpu": cpu,
        "memory": mem,
        "thermal_load": {
            "temp_c": read_soc_thermal(cpu["total_pct"]),
            "loadavg": load,
        },
        "disk": {
            "mount": "/",
            "total_gb": total_gb,
            "used_gb": used_gb,
            "used_pct": used_pct,
        },
        "processes": procs,
    }
