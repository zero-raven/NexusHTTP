#!/usr/bin/env python3
"""
stress_test.py — Concurrent HTTP Stress Tester
================================================
Hammers the server with configurable concurrency levels and
collects detailed per-request metrics.

This script is used to demonstrate:
  - Thread-pool saturation behaviour
  - Cache effectiveness under load (hit rate vs load)
  - Keep-alive vs close performance difference
  - Latency percentile distribution

Usage:
  python stress_test.py
  python stress_test.py --url http://localhost:8080/ --requests 1000 --concurrency 50
  python stress_test.py --compare-cache   (runs with cache ON vs OFF)
"""

import argparse
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import defaultdict

# Allow running from project root
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import requests as _req_lib
    USE_REQUESTS = True
except ImportError:
    USE_REQUESTS = False

# Use our own socket client if requests not available
if not USE_REQUESTS:
    import socket

# ── ANSI ─────────────────────────────────────────────────────
R  = "\033[0m"
B  = "\033[1m"
D  = "\033[2m"
G  = "\033[32m"
Y  = "\033[33m"
C  = "\033[36m"
RE = "\033[31m"
M  = "\033[35m"
W  = "\033[97m"


# ─────────────────────────────────────────────────────────────
# Raw socket request (no external lib)
# ─────────────────────────────────────────────────────────────

def _raw_request(host: str, port: int, path: str) -> tuple[int, float]:
    """Make a GET request via raw socket. Returns (status, ms)."""
    t = time.perf_counter()
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(10)
        sock.connect((host, port))
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Connection: close\r\n"
            f"User-Agent: NexusStressTest/1.0\r\n"
            f"\r\n"
        ).encode()
        sock.sendall(req)

        buf = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf += chunk
        sock.close()

        ms = (time.perf_counter() - t) * 1000
        status_line = buf.split(b"\r\n")[0].decode("latin-1", errors="replace")
        parts = status_line.split()
        status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        return status, ms
    except Exception:
        return 0, (time.perf_counter() - t) * 1000


def _requests_request(url: str) -> tuple[int, float]:
    """Make a GET request using the requests library."""
    t = time.perf_counter()
    try:
        r = _req_lib.get(url, timeout=10)
        ms = (time.perf_counter() - t) * 1000
        return r.status_code, ms
    except Exception:
        return 0, (time.perf_counter() - t) * 1000


# ─────────────────────────────────────────────────────────────
# Stress runner
# ─────────────────────────────────────────────────────────────

class StressResult:
    def __init__(self):
        self.durations: list[float] = []
        self.statuses:  dict[int, int] = defaultdict(int)
        self.errors     = 0
        self._lock      = threading.Lock()

    def record(self, status: int, ms: float):
        with self._lock:
            if status == 0:
                self.errors += 1
            else:
                self.durations.append(ms)
                self.statuses[status] += 1

    @property
    def n_ok(self):    return len(self.durations)
    @property
    def total(self):   return self.n_ok + self.errors
    @property
    def pct(self, p):  pass

    def percentile(self, p: float) -> float:
        if not self.durations:
            return 0.0
        s = sorted(self.durations)
        i = int(len(s) * p / 100)
        return s[min(i, len(s) - 1)]

    def avg(self):
        return sum(self.durations) / len(self.durations) if self.durations else 0


def run_stress(
    host:        str,
    port:        int,
    paths:       list[str],
    n_requests:  int,
    concurrency: int,
    label:       str = "Test",
) -> tuple[StressResult, float]:
    """
    Run stress test. Returns (StressResult, total_wall_seconds).
    """
    result  = StressResult()
    done    = [0]
    lock    = threading.Lock()
    use_req = USE_REQUESTS

    def task(i):
        path = paths[i % len(paths)]
        if use_req:
            url = f"http://{host}:{port}{path}"
            st, ms = _requests_request(url)
        else:
            st, ms = _raw_request(host, port, path)
        result.record(st, ms)

        with lock:
            done[0] += 1
            pct = done[0] / n_requests * 100
            bar = "█" * int(pct / 2) + "░" * (50 - int(pct / 2))
            rps = done[0] / max((time.perf_counter() - _wall_start), 0.001)
            sys.stdout.write(
                f"\r  {D}[{C}{bar}{R}{D}]{R} {pct:5.1f}%  "
                f"{done[0]}/{n_requests}  {Y}{rps:.0f} req/s{R}   "
            )
            sys.stdout.flush()

    print(f"\n{B}{C}  ▶ {label}{R}")
    print(f"  {D}Requests: {n_requests}  Concurrency: {concurrency}{R}\n")

    _wall_start = time.perf_counter()

    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        futs = [ex.submit(task, i) for i in range(n_requests)]
        for f in as_completed(futs):
            pass  # progress printed inside task()

    wall = time.perf_counter() - _wall_start
    print()
    return result, wall


# ─────────────────────────────────────────────────────────────
# Printing
# ─────────────────────────────────────────────────────────────

def print_result(res: StressResult, wall: float):
    n   = res.n_ok
    rps = n / wall if wall > 0 else 0

    print(f"\n  {B}Results:{R}")
    print(f"  {'OK responses':<20} {G}{n}{R}")
    print(f"  {'Errors':<20} {RE if res.errors else D}{res.errors}{R}")
    print(f"  {'Wall time':<20} {wall:.3f}s")
    print(f"  {'Req / sec':<20} {B}{C}{rps:.1f}{R}")
    print()

    if n:
        print(f"  {B}Latency percentiles:{R}")
        for lbl, p in [("min", 0), ("p25", 25), ("p50", 50),
                       ("avg", -1), ("p90", 90), ("p99", 99), ("max", 100)]:
            if lbl == "avg":
                val = res.avg()
            elif p == 0:
                val = min(res.durations)
            elif p == 100:
                val = max(res.durations)
            else:
                val = res.percentile(p)

            color = G if val < 10 else Y if val < 100 else RE
            bar = "█" * int(min(val, 500) / 10)
            print(f"    {lbl:>4}  {color}{val:>8.2f}ms{R}  {D}{bar}{R}")
    print()

    print(f"  {B}Status codes:{R}")
    for code, cnt in sorted(res.statuses.items()):
        color = G if code < 300 else Y if code < 500 else RE
        print(f"    {color}{code}{R}  ×{cnt}")
    print()


def print_comparison(res_on: StressResult, wall_on: float,
                     res_off: StressResult, wall_off: float):
    """Side-by-side cache ON vs OFF comparison."""

    rps_on  = res_on.n_ok  / wall_on  if wall_on  else 0
    rps_off = res_off.n_ok / wall_off if wall_off else 0
    speedup = rps_on / rps_off if rps_off else 0

    avg_on  = res_on.avg()
    avg_off = res_off.avg()
    p99_on  = res_on.percentile(99)
    p99_off = res_off.percentile(99)

    W_COL = 20

    sep = "═" * 60
    print(f"\n{B}{C}  ╔{sep}╗{R}")
    print(f"{B}{C}  ║          Cache ON vs OFF Comparison              ║{R}")
    print(f"{B}{C}  ╠{sep}╣{R}")
    print(f"  ║  {'Metric':<20}  {'Cache ON':>14}  {'Cache OFF':>14}  ║")
    print(f"  ╠{sep}╣{R}")

    def row(label, v_on, v_off, fmt=".1f", higher_better=True):
        diff  = (v_on / v_off - 1) * 100 if v_off else 0
        arrow = "↑" if (diff > 0) == higher_better else "↓"
        color = G if (diff > 0) == higher_better else RE
        print(
            f"  ║  {label:<20}  "
            f"{G}{v_on:>10{fmt}}{R}  "
            f"{Y}{v_off:>10{fmt}}{R}  "
            f"{color}({arrow}{abs(diff):.0f}%){R}  ║"
        )

    row("Req/sec",   rps_on,  rps_off,  ".1f",  higher_better=True)
    row("Avg ms",    avg_on,  avg_off,  ".2f",  higher_better=False)
    row("p99 ms",    p99_on,  p99_off,  ".2f",  higher_better=False)

    print(f"  ╠{sep}╣{R}")
    print(f"  ║  {G}Cache SPEEDUP: {speedup:.2f}×{R}{' ' * 38}║")
    print(f"  ╚{sep}╝\n")


# ─────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(
        description="NexusHTTP Stress Tester",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p.add_argument("--host",        default="127.0.0.1")
    p.add_argument("--port",        type=int, default=8080)
    p.add_argument("--requests",    type=int, default=500,
                   help="Number of requests to send")
    p.add_argument("--concurrency", type=int, default=20,
                   help="Concurrent worker threads")
    p.add_argument("--paths",       nargs="+",
                   default=["/", "/dashboard.html", "/architecture.html"],
                   help="URL paths to request (round-robin)")
    p.add_argument("--compare-cache", action="store_true",
                   help="Run test twice and compare cache ON vs OFF latency")

    args = p.parse_args()

    print(f"""
{B}{C}
  ┌────────────────────────────────────────┐
  │  NexusHTTP Stress Tester  ·  v1.1     │
  │  {"requests" if USE_REQUESTS else "raw-socket"} mode{"":<29}│
  └────────────────────────────────────────┘
{R}
  Server   : http://{args.host}:{args.port}
  Paths    : {", ".join(args.paths)}
  Requests : {args.requests}  |  Concurrency : {args.concurrency}
""")

    if args.compare_cache:
        # ── Test with cache ON ────────────────────────────
        print(f"\n  {Y}Step 1 of 2 — Cache should be warm (run server normally){R}")
        res_on, wall_on = run_stress(
            args.host, args.port, args.paths,
            args.requests, args.concurrency,
            label="Cache ON (warm)",
        )
        print_result(res_on, wall_on)

        # ── Pause and inform user ─────────────────────────
        print(f"\n  {Y}Now restart server with --no-cache and press Enter…{R}")
        input("  Press Enter when ready: ")

        # ── Test with cache OFF ───────────────────────────
        res_off, wall_off = run_stress(
            args.host, args.port, args.paths,
            args.requests, args.concurrency,
            label="Cache OFF",
        )
        print_result(res_off, wall_off)

        # ── Comparison table ──────────────────────────────
        print_comparison(res_on, wall_on, res_off, wall_off)

    else:
        res, wall = run_stress(
            args.host, args.port, args.paths,
            args.requests, args.concurrency,
            label="Stress Test",
        )
        print_result(res, wall)


if __name__ == "__main__":
    main()
