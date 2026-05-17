#!/usr/bin/env python3
"""
benchmark.py — Automated Benchmark Suite
==========================================
Runs structured benchmarks and generates publication-quality graphs.

Tests performed:
  1. Throughput vs Concurrency   (1, 5, 10, 20, 50, 100 threads)
  2. Latency Distribution        (p50/p90/p99 at different loads)
  3. Cache ON vs OFF Comparison  (requests/sec, avg latency)
  4. Thread Pool Saturation      (what happens when workers are exhausted)

Output:
  benchmarks/results/results_<timestamp>.json
  benchmarks/graphs/throughput.png
  benchmarks/graphs/latency.png
  benchmarks/graphs/cache_comparison.png
  benchmarks/graphs/thread_saturation.png

Usage:
  python benchmarks/benchmark.py
  python benchmarks/benchmark.py --host 127.0.0.1 --port 8080 --quick
"""

import argparse
import json
import os
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import matplotlib
    matplotlib.use("Agg")   # Non-interactive backend (no GUI needed)
    import matplotlib.pyplot as plt
    import matplotlib.patches as mpatches
    HAS_MATPLOTLIB = True
except ImportError:
    HAS_MATPLOTLIB = False
    print("Note: matplotlib not installed — graphs skipped. Run: pip install matplotlib")

# ── ANSI ─────────────────────────────────────────────────────
R = "\033[0m"; B = "\033[1m"; G = "\033[32m"
Y = "\033[33m"; C = "\033[36m"; RE = "\033[31m"; D = "\033[2m"

# ─────────────────────────────────────────────────────────────
# Core request function (raw socket, no external deps)
# ─────────────────────────────────────────────────────────────

def raw_get(host: str, port: int, path: str = "/") -> tuple[int, float]:
    """Single GET via raw socket. Returns (status_code, latency_ms)."""
    t = time.perf_counter()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(10)
        s.connect((host, port))
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Connection: close\r\n"
            f"User-Agent: NexusBenchmark/1.0\r\n\r\n"
        ).encode()
        s.sendall(req)
        buf = b""
        while True:
            c = s.recv(65536)
            if not c:
                break
            buf += c
        s.close()
        ms = (time.perf_counter() - t) * 1000
        line = buf.split(b"\r\n")[0].decode("latin-1", errors="replace")
        parts = line.split()
        status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        return status, ms
    except Exception:
        return 0, (time.perf_counter() - t) * 1000


def run_batch(
    host: str,
    port: int,
    path: str,
    n: int,
    concurrency: int,
    silent: bool = False,
) -> dict:
    """
    Run n requests at given concurrency level.
    Returns aggregated statistics dict.
    """
    durations: list[float] = []
    statuses:  dict[int, int] = {}
    errors = 0
    lock = threading.Lock()
    done = [0]

    def task(_):
        st, ms = raw_get(host, port, path)
        with lock:
            done[0] += 1
            if st == 0:
                nonlocal errors
                errors += 1
            else:
                durations.append(ms)
                statuses[st] = statuses.get(st, 0) + 1
            if not silent:
                pct = done[0] / n * 100
                bar = "█" * int(pct / 2) + "░" * (50 - int(pct / 2))
                sys.stdout.write(f"\r    [{C}{bar}{R}] {pct:4.0f}%")
                sys.stdout.flush()

    wall_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        futs = [ex.submit(task, i) for i in range(n)]
        for f in as_completed(futs):
            pass
    wall = time.perf_counter() - wall_start

    if not silent:
        print()

    durations.sort()
    nn = len(durations)

    def pct(p):
        if not nn:
            return 0.0
        i = int(nn * p / 100)
        return durations[min(i, nn - 1)]

    return {
        "n":            n,
        "concurrency":  concurrency,
        "ok":           nn,
        "errors":       errors,
        "wall_seconds": round(wall, 4),
        "rps":          round(nn / wall if wall else 0, 2),
        "min_ms":       round(min(durations) if durations else 0, 3),
        "avg_ms":       round(sum(durations) / nn if nn else 0, 3),
        "p50_ms":       round(pct(50), 3),
        "p90_ms":       round(pct(90), 3),
        "p99_ms":       round(pct(99), 3),
        "max_ms":       round(max(durations) if durations else 0, 3),
        "statuses":     statuses,
    }


# ─────────────────────────────────────────────────────────────
# Graph helpers
# ─────────────────────────────────────────────────────────────

STYLE = {
    "bg":      "#07070f",
    "surface": "#0e0e1c",
    "accent":  "#6366f1",
    "cyan":    "#22d3ee",
    "green":   "#34d399",
    "yellow":  "#fbbf24",
    "red":     "#f87171",
    "text":    "#f0f0ff",
    "muted":   "#5a5a8a",
    "grid":    "#1a1a2e",
}

def setup_dark_style():
    if not HAS_MATPLOTLIB:
        return
    plt.rcParams.update({
        "figure.facecolor":  STYLE["bg"],
        "axes.facecolor":    STYLE["surface"],
        "axes.edgecolor":    STYLE["grid"],
        "axes.labelcolor":   STYLE["text"],
        "axes.titlecolor":   STYLE["text"],
        "axes.titlesize":    13,
        "axes.labelsize":    10,
        "axes.titlepad":     14,
        "xtick.color":       STYLE["muted"],
        "ytick.color":       STYLE["muted"],
        "text.color":        STYLE["text"],
        "grid.color":        STYLE["grid"],
        "grid.linestyle":    "--",
        "grid.alpha":        0.6,
        "legend.facecolor":  STYLE["surface"],
        "legend.edgecolor":  STYLE["grid"],
        "legend.fontsize":   9,
        "font.family":       "monospace",
    })


def save_graph(fig, filename: str, graph_dir: str):
    os.makedirs(graph_dir, exist_ok=True)
    path = os.path.join(graph_dir, filename)
    fig.savefig(path, dpi=150, bbox_inches="tight", facecolor=STYLE["bg"])
    plt.close(fig)
    print(f"    {G}✓{R} Saved: {path}")


# ─────────────────────────────────────────────────────────────
# Individual benchmark suites
# ─────────────────────────────────────────────────────────────

def bench_throughput(host, port, path, n, concurrencies, graph_dir):
    print(f"\n{B}{C}[1/4] Throughput vs Concurrency{R}")
    results = []

    for c in concurrencies:
        print(f"  Concurrency {c:>3}:", end=" ", flush=True)
        r = run_batch(host, port, path, n, c)
        results.append(r)
        print(f"    {G}{r['rps']:.1f} req/s{R}  avg {Y}{r['avg_ms']:.1f}ms{R}")

    if HAS_MATPLOTLIB:
        setup_dark_style()
        fig, ax = plt.subplots(figsize=(10, 5))
        fig.suptitle("Throughput vs Concurrency", color=STYLE["text"], fontsize=14, fontweight="bold")

        xs = [r["concurrency"] for r in results]
        ys = [r["rps"] for r in results]

        ax.fill_between(xs, ys, alpha=0.15, color=STYLE["accent"])
        ax.plot(xs, ys, "o-", color=STYLE["accent"], linewidth=2.5, markersize=7,
                label="Requests/sec")
        ax.set_xlabel("Concurrent Connections")
        ax.set_ylabel("Requests / Second")
        ax.grid(True)
        ax.legend()

        for x, y in zip(xs, ys):
            ax.annotate(f"{y:.0f}", (x, y), textcoords="offset points",
                        xytext=(0, 10), ha="center", fontsize=8, color=STYLE["cyan"])

        save_graph(fig, "throughput.png", graph_dir)

    return results


def bench_latency(host, port, path, n, concurrencies, graph_dir):
    print(f"\n{B}{C}[2/4] Latency Distribution{R}")
    results = []

    for c in concurrencies:
        print(f"  Concurrency {c:>3}:", end=" ", flush=True)
        r = run_batch(host, port, path, n, c)
        results.append(r)
        print(f"    p50 {Y}{r['p50_ms']:.1f}ms{R}  p99 {RE}{r['p99_ms']:.1f}ms{R}")

    if HAS_MATPLOTLIB:
        setup_dark_style()
        fig, ax = plt.subplots(figsize=(10, 5))
        fig.suptitle("Latency Percentiles vs Concurrency", color=STYLE["text"],
                     fontsize=14, fontweight="bold")

        xs  = [r["concurrency"] for r in results]
        p50 = [r["p50_ms"]      for r in results]
        p90 = [r["p90_ms"]      for r in results]
        p99 = [r["p99_ms"]      for r in results]

        ax.plot(xs, p50, "o-", color=STYLE["green"],  lw=2, ms=6, label="p50")
        ax.plot(xs, p90, "s-", color=STYLE["yellow"], lw=2, ms=6, label="p90")
        ax.plot(xs, p99, "^-", color=STYLE["red"],    lw=2, ms=6, label="p99")
        ax.fill_between(xs, p50, p99, alpha=0.08, color=STYLE["yellow"])

        ax.set_xlabel("Concurrent Connections")
        ax.set_ylabel("Latency (ms)")
        ax.grid(True)
        ax.legend()

        save_graph(fig, "latency.png", graph_dir)

    return results


def bench_cache_comparison(host, port, paths, n, concurrency, graph_dir):
    """
    Compares cached resources vs different paths (simulating cold cache).
    For a true cache ON/OFF comparison the user needs to restart the server.
    """
    print(f"\n{B}{C}[3/4] Cache Comparison (warm vs cold paths){R}")

    # Warm cache: same path repeatedly (should hit cache)
    print(f"  Warm cache (same path × {n}):", end=" ", flush=True)
    r_warm = run_batch(host, port, paths[0], n, concurrency)
    print(f"    {G}{r_warm['rps']:.1f} req/s{R}  avg {Y}{r_warm['avg_ms']:.1f}ms{R}")

    # Cold-ish: rotate through all paths
    results = [r_warm]
    for p in paths[1:]:
        print(f"  Path {p:<30}:", end=" ", flush=True)
        r = run_batch(host, port, p, n, concurrency)
        results.append(r)
        print(f"    {G}{r['rps']:.1f} req/s{R}  avg {Y}{r['avg_ms']:.1f}ms{R}")

    if HAS_MATPLOTLIB:
        setup_dark_style()
        fig, axes = plt.subplots(1, 2, figsize=(12, 5))
        fig.suptitle("Cache Performance by Path", color=STYLE["text"],
                     fontsize=14, fontweight="bold")

        labels = [r["concurrency"] and paths[i % len(paths)] for i, r in enumerate(results)]
        labels = paths[:len(results)]
        short_labels = [p.split("/")[-1] or "index" for p in labels]

        rps_vals = [r["rps"]    for r in results]
        lat_vals = [r["avg_ms"] for r in results]
        colors   = [STYLE["green"] if i == 0 else STYLE["accent"] for i in range(len(results))]

        ax0, ax1 = axes
        bars0 = ax0.bar(short_labels, rps_vals, color=colors, edgecolor=STYLE["grid"])
        ax0.set_title("Requests / Second")
        ax0.set_ylabel("req/s")
        ax0.grid(True, axis="y")
        for bar, v in zip(bars0, rps_vals):
            ax0.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.5,
                     f"{v:.0f}", ha="center", va="bottom", fontsize=9, color=STYLE["cyan"])

        bars1 = ax1.bar(short_labels, lat_vals, color=colors, edgecolor=STYLE["grid"])
        ax1.set_title("Average Latency (ms)")
        ax1.set_ylabel("ms")
        ax1.grid(True, axis="y")
        for bar, v in zip(bars1, lat_vals):
            ax1.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.1,
                     f"{v:.1f}", ha="center", va="bottom", fontsize=9, color=STYLE["cyan"])

        warm_patch = mpatches.Patch(color=STYLE["green"],  label="Primary (warm cache)")
        cold_patch = mpatches.Patch(color=STYLE["accent"], label="Other paths")
        fig.legend(handles=[warm_patch, cold_patch], loc="lower center", ncol=2, framealpha=.8)

        plt.tight_layout(rect=[0, 0.08, 1, 1])
        save_graph(fig, "cache_comparison.png", graph_dir)

    return results


def bench_thread_saturation(host, port, path, graph_dir):
    """
    Gradually increase load until server saturates.
    """
    print(f"\n{B}{C}[4/4] Thread Pool Saturation{R}")

    levels = [1, 5, 10, 20, 30, 50, 75, 100, 150]
    n_each = 100
    results = []

    for c in levels:
        print(f"  {c:>3} concurrent:", end=" ", flush=True)
        r = run_batch(host, port, path, n_each, c, silent=True)
        results.append(r)
        err_c = f"  {RE}({r['errors']} errors){R}" if r["errors"] else ""
        print(f"  {G}{r['rps']:>7.1f} req/s{R}  {Y}{r['avg_ms']:>7.1f}ms avg{R}{err_c}")

    if HAS_MATPLOTLIB:
        setup_dark_style()
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 8))
        fig.suptitle("Server Behaviour Under Increasing Load",
                     color=STYLE["text"], fontsize=14, fontweight="bold")

        xs   = [r["concurrency"] for r in results]
        rps  = [r["rps"]         for r in results]
        avg  = [r["avg_ms"]      for r in results]
        errs = [r["errors"]      for r in results]

        # Throughput
        ax1.plot(xs, rps, "o-", color=STYLE["accent"], lw=2.5, ms=7)
        ax1.fill_between(xs, rps, alpha=0.12, color=STYLE["accent"])
        ax1.set_ylabel("Requests / Second")
        ax1.set_title("Throughput")
        ax1.grid(True)

        # Latency + errors
        ax2.plot(xs, avg, "s-", color=STYLE["yellow"], lw=2, ms=6, label="Avg latency")
        ax2_r = ax2.twinx()
        ax2_r.bar(xs, errs, alpha=0.35, color=STYLE["red"], label="Errors", width=3)
        ax2_r.set_ylabel("Errors", color=STYLE["red"])
        ax2.set_xlabel("Concurrent Connections")
        ax2.set_ylabel("Avg Latency (ms)")
        ax2.set_title("Latency & Error Rate")
        ax2.grid(True)

        lines, labels_ = ax2.get_legend_handles_labels()
        bars,  blabels = ax2_r.get_legend_handles_labels()
        ax2.legend(lines + bars, labels_ + blabels, loc="upper left")

        plt.tight_layout()
        save_graph(fig, "thread_saturation.png", graph_dir)

    return results


# ─────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(description="NexusHTTP Benchmark Suite")
    p.add_argument("--host",   default="127.0.0.1")
    p.add_argument("--port",   type=int, default=8080)
    p.add_argument("--path",   default="/",
                   help="Primary URL path to benchmark")
    p.add_argument("--paths",  nargs="+",
                   default=["/", "/dashboard.html", "/architecture.html", "/logs.html"],
                   help="Paths for multi-path tests")
    p.add_argument("--requests",   type=int, default=300,
                   help="Requests per sub-test")
    p.add_argument("--quick",  action="store_true",
                   help="Shorter test (fewer requests)")

    args = p.parse_args()
    n    = 100 if args.quick else args.requests

    base_dir   = os.path.dirname(os.path.abspath(__file__))
    graph_dir  = os.path.join(base_dir, "graphs")
    result_dir = os.path.join(base_dir, "results")
    os.makedirs(graph_dir, exist_ok=True)
    os.makedirs(result_dir, exist_ok=True)

    concurrencies = [1, 5, 10, 20] if args.quick else [1, 5, 10, 20, 50, 100]

    print(f"""
{B}{C}
  ╔══════════════════════════════════════════╗
  ║  NexusHTTP Benchmark Suite  ·  v1.1    ║
  ╚══════════════════════════════════════════╝
{R}
  Server : http://{args.host}:{args.port}
  Mode   : {'quick' if args.quick else 'full'}  ({n} requests per test)
  Graphs : {graph_dir}
""")

    all_results = {"meta": {
        "timestamp":   datetime.now().isoformat(),
        "host":        args.host,
        "port":        args.port,
        "n_requests":  n,
    }}

    all_results["throughput"]     = bench_throughput(
        args.host, args.port, args.path, n, concurrencies, graph_dir)

    all_results["latency"]        = bench_latency(
        args.host, args.port, args.path, n, concurrencies, graph_dir)

    all_results["cache"]          = bench_cache_comparison(
        args.host, args.port, args.paths, n, 10, graph_dir)

    all_results["saturation"]     = bench_thread_saturation(
        args.host, args.port, args.path, graph_dir)

    # ── Save JSON results ─────────────────────────────────
    ts       = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_file = os.path.join(result_dir, f"results_{ts}.json")
    with open(out_file, "w") as f:
        json.dump(all_results, f, indent=2)

    print(f"\n{G}{B}  ✓ Benchmark complete!{R}")
    print(f"  Results : {out_file}")
    if HAS_MATPLOTLIB:
        print(f"  Graphs  : {graph_dir}/")
    print()


if __name__ == "__main__":
    main()
