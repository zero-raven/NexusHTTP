#!/usr/bin/env python3
"""
client.py — Custom HTTP Client
================================
A lightweight HTTP/1.1 client built with raw sockets.

Computer Networks Concept:
  The client is the other end of the TCP connection.  It:
    1. Resolves the host → IP (getaddrinfo)
    2. Opens a TCP socket and calls connect()
    3. Sends a hand-crafted HTTP request as bytes
    4. Reads the raw HTTP response bytes
    5. Parses the status line and headers manually
    6. Prints everything with ANSI colors

Usage:
  python client.py GET /
  python client.py GET /dashboard.html
  python client.py HEAD /
  python client.py GET /api/metrics
  python client.py GET / --host 192.168.1.10 --port 9000
  python client.py GET / --bench 100 --concurrency 10
"""

import argparse
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

# ── ANSI colours ──────────────────────────────────────────────
RESET  = "\033[0m"
BOLD   = "\033[1m"
DIM    = "\033[2m"

BLACK   = "\033[30m"
RED     = "\033[31m"
GREEN   = "\033[32m"
YELLOW  = "\033[33m"
BLUE    = "\033[34m"
MAGENTA = "\033[35m"
CYAN    = "\033[36m"
WHITE   = "\033[37m"
BRIGHT_WHITE = "\033[97m"

BG_GREEN  = "\033[42m"
BG_RED    = "\033[41m"
BG_YELLOW = "\033[43m"
BG_BLUE   = "\033[44m"


def color_status(code: int) -> str:
    if 200 <= code < 300:
        return f"{GREEN}{BOLD}{code}{RESET}"
    if 300 <= code < 400:
        return f"{CYAN}{BOLD}{code}{RESET}"
    if 400 <= code < 500:
        return f"{YELLOW}{BOLD}{code}{RESET}"
    if code >= 500:
        return f"{RED}{BOLD}{code}{RESET}"
    return str(code)


def color_method(method: str) -> str:
    colors = {
        "GET":    GREEN,
        "POST":   YELLOW,
        "HEAD":   CYAN,
        "PUT":    MAGENTA,
        "DELETE": RED,
    }
    c = colors.get(method, WHITE)
    return f"{c}{BOLD}{method}{RESET}"


# ─────────────────────────────────────────────────────────────
# HTTPClient
# ─────────────────────────────────────────────────────────────

class HTTPClient:
    """
    Single-connection raw HTTP/1.1 client.

    Builds requests manually and parses responses manually.
    No urllib, no http.client — just socket bytes.
    """

    RECV_BUFFER = 65536   # 64 KB read buffer

    def __init__(self, host: str, port: int, timeout: float = 10.0):
        self.host    = host
        self.port    = port
        self.timeout = timeout

    # ────────────────────────────────────────────────────────
    # PUBLIC
    # ────────────────────────────────────────────────────────

    def request(
        self,
        method:  str,
        path:    str,
        headers: dict[str, str] | None = None,
        body:    bytes = b"",
    ) -> dict:
        """
        Send an HTTP request and return a parsed response dict.

        Returns:
          {
            "status":   int,
            "reason":   str,
            "version":  str,
            "headers":  dict,
            "body":     bytes,
            "duration_ms": float,
          }
        """
        raw_request = self._build_request(method, path, headers, body)

        t_start = time.perf_counter()

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)

        try:
            # TCP connect()
            sock.connect((self.host, self.port))

            # Send HTTP request
            sock.sendall(raw_request)

            # Receive response
            raw_response = self._recv_response(sock)

        finally:
            sock.close()

        duration_ms = (time.perf_counter() - t_start) * 1000

        parsed = self._parse_response(raw_response)
        parsed["duration_ms"] = round(duration_ms, 3)
        return parsed

    # ────────────────────────────────────────────────────────
    # REQUEST BUILDING
    # ────────────────────────────────────────────────────────

    def _build_request(
        self,
        method:  str,
        path:    str,
        headers: dict | None,
        body:    bytes,
    ) -> bytes:
        """
        Manually build an HTTP/1.1 request.

        Format:
          METHOD /path HTTP/1.1\r\n
          Host: hostname\r\n
          [Other headers]\r\n
          \r\n
          [body]
        """
        default_headers = {
            "Host":            self.host if self.port == 80 else f"{self.host}:{self.port}",
            "Connection":      "close",
            "Accept":          "*/*",
            "Accept-Encoding": "gzip, identity",
            "User-Agent":      "NexusClient/1.1",
        }

        if body:
            default_headers["Content-Length"] = str(len(body))

        if headers:
            default_headers.update(headers)

        # Assemble header block
        header_lines = "\r\n".join(
            f"{k}: {v}" for k, v in default_headers.items()
        )

        request_text = (
            f"{method} {path} HTTP/1.1\r\n"
            f"{header_lines}\r\n"
            f"\r\n"
        )

        return request_text.encode("latin-1") + body

    # ────────────────────────────────────────────────────────
    # RESPONSE READING
    # ────────────────────────────────────────────────────────

    def _recv_response(self, sock: socket.socket) -> bytes:
        """
        Read the complete HTTP response.

        Strategy:
          1. Read until \r\n\r\n to get headers.
          2. Parse Content-Length from headers.
          3. Read exactly that many additional bytes for the body.
          4. If no Content-Length, read until socket closes.
        """
        buf = b""

        # Phase 1: read headers
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(self.RECV_BUFFER)
            if not chunk:
                break
            buf += chunk

        # Phase 2: read body using Content-Length
        sep_idx = buf.find(b"\r\n\r\n")
        if sep_idx == -1:
            return buf  # Malformed, return what we have

        header_bytes = buf[:sep_idx + 4]
        body_so_far  = buf[sep_idx + 4:]

        # Extract Content-Length from headers
        content_length = 0
        for line in header_bytes.decode("latin-1", errors="replace").split("\r\n"):
            if line.lower().startswith("content-length:"):
                try:
                    content_length = int(line.split(":", 1)[1].strip())
                except ValueError:
                    pass

        # Read remaining body bytes
        if content_length > 0:
            while len(body_so_far) < content_length:
                needed = content_length - len(body_so_far)
                chunk  = sock.recv(min(self.RECV_BUFFER, needed))
                if not chunk:
                    break
                body_so_far += chunk
        else:
            # No Content-Length — read until close
            while True:
                try:
                    chunk = sock.recv(self.RECV_BUFFER)
                    if not chunk:
                        break
                    body_so_far += chunk
                except socket.timeout:
                    break

        return header_bytes + body_so_far

    # ────────────────────────────────────────────────────────
    # RESPONSE PARSING
    # ────────────────────────────────────────────────────────

    def _parse_response(self, raw: bytes) -> dict:
        """
        Parse raw response bytes into a structured dict.

        HTTP response format:
          HTTP/1.1 200 OK\r\n
          Header: value\r\n
          \r\n
          [body bytes]
        """
        sep_idx = raw.find(b"\r\n\r\n")
        if sep_idx == -1:
            return {"status": 0, "reason": "No response", "headers": {}, "body": raw, "version": "?"}

        header_text = raw[:sep_idx].decode("latin-1", errors="replace")
        body        = raw[sep_idx + 4:]

        lines = header_text.split("\r\n")

        # ── Status line ──────────────────────────────────────
        status_line = lines[0] if lines else ""
        parts = status_line.split(" ", 2)
        version = parts[0] if parts else "HTTP/1.1"
        status  = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        reason  = parts[2] if len(parts) > 2 else ""

        # ── Headers ──────────────────────────────────────────
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                name, _, value = line.partition(":")
                headers[name.strip().lower()] = value.strip()

        return {
            "status":  status,
            "reason":  reason,
            "version": version,
            "headers": headers,
            "body":    body,
        }


# ─────────────────────────────────────────────────────────────
# PRETTY PRINTING
# ─────────────────────────────────────────────────────────────

def print_banner():
    print(f"""
{CYAN}{BOLD}
  ╔═══════════════════════════════════════╗
  ║   NexusHTTP Client  ·  v1.1          ║
  ║   Custom HTTP Client (raw sockets)   ║
  ╚═══════════════════════════════════════╝
{RESET}""")


def print_request(method: str, path: str, host: str, port: int):
    ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
    print(f"\n{DIM}[{ts}]{RESET} {BOLD}Sending request{RESET}")
    print(f"  {DIM}→{RESET} {color_method(method)} {BRIGHT_WHITE}{path}{RESET}")
    print(f"  {DIM}→{RESET} {CYAN}{host}:{port}{RESET}")
    print()


def print_response(resp: dict, verbose: bool = True):
    status = resp["status"]
    reason = resp["reason"]
    dur    = resp["duration_ms"]
    body   = resp["body"]
    hdrs   = resp["headers"]

    # ── Status line ──────────────────────────────────────────
    status_c  = color_status(status)
    latency_c = (
        f"{GREEN}" if dur < 50 else
        f"{YELLOW}" if dur < 200 else
        f"{RED}"
    )

    print(f"  {status_c}  {DIM}{reason}{RESET}  {latency_c}{dur:.1f}ms{RESET}")
    print()

    # ── Headers ──────────────────────────────────────────────
    if verbose and hdrs:
        print(f"{BOLD}  Response Headers:{RESET}")
        for k, v in hdrs.items():
            print(f"    {DIM}{k}:{RESET} {CYAN}{v}{RESET}")
        print()

    # ── Body preview ─────────────────────────────────────────
    ct = hdrs.get("content-type", "")
    if body and verbose:
        try:
            text = body.decode("utf-8", errors="replace")
            preview = text[:1000].strip()
            if len(text) > 1000:
                preview += f"\n{DIM}… ({len(text)} total chars){RESET}"
            if "json" in ct:
                print(f"{BOLD}  Response Body (JSON):{RESET}")
                import json
                try:
                    parsed = json.loads(text)
                    formatted = json.dumps(parsed, indent=2)
                    for line in formatted.split("\n")[:40]:
                        print(f"    {GREEN}{line}{RESET}")
                    if len(formatted.split("\n")) > 40:
                        print(f"    {DIM}… truncated{RESET}")
                except json.JSONDecodeError:
                    print(f"    {preview}")
            elif "html" in ct:
                print(f"{BOLD}  Response Body (HTML, first 500 chars):{RESET}")
                for line in preview.split("\n")[:15]:
                    print(f"    {DIM}{line}{RESET}")
            else:
                print(f"{BOLD}  Response Body:{RESET}")
                print(f"    {preview}")
            print()
        except Exception:
            print(f"  {DIM}[binary body, {len(body)} bytes]{RESET}")

    # ── Summary ──────────────────────────────────────────────
    size_str = (
        f"{len(body)} B" if len(body) < 1024
        else f"{len(body)/1024:.1f} KB"
    )
    print(f"  {DIM}Body size: {size_str} · Server: {hdrs.get('server', '?')}{RESET}")


# ─────────────────────────────────────────────────────────────
# BENCHMARK MODE
# ─────────────────────────────────────────────────────────────

def run_benchmark(
    host: str,
    port: int,
    path: str,
    n_requests: int,
    concurrency: int,
):
    """
    Send N requests with C concurrent connections.
    Measures:
      - Total time
      - Requests per second
      - Min/Avg/Max/p99 latency
      - Success rate
    """
    print(f"\n{BOLD}{CYAN}Benchmark Mode{RESET}")
    print(f"  Target      : http://{host}:{port}{path}")
    print(f"  Requests    : {n_requests}")
    print(f"  Concurrency : {concurrency}")
    print(f"  {DIM}Starting…{RESET}\n")

    results = []
    errors  = 0
    lock    = threading.Lock()

    def single_request(_):
        c = HTTPClient(host, port, timeout=10.0)
        t = time.perf_counter()
        try:
            r = c.request("GET", path)
            dur = (time.perf_counter() - t) * 1000
            return r["status"], dur
        except Exception as exc:
            return 0, 0.0

    t_start = time.perf_counter()

    # Progress bar
    done = [0]
    def tick(fut):
        status, dur = fut.result()
        with lock:
            done[0] += 1
            if status == 0:
                nonlocal errors
                errors += 1
            else:
                results.append((status, dur))
            # Print progress
            pct = done[0] / n_requests * 100
            bar = "█" * int(pct / 2) + "░" * (50 - int(pct / 2))
            sys.stdout.write(
                f"\r  [{CYAN}{bar}{RESET}] {pct:5.1f}%  "
                f"{done[0]}/{n_requests}"
            )
            sys.stdout.flush()

    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        futs = [ex.submit(single_request, i) for i in range(n_requests)]
        for f in as_completed(futs):
            tick(f)

    total_time = time.perf_counter() - t_start
    print()  # newline after progress bar

    # ── Statistics ────────────────────────────────────────
    durations = sorted(d for _, d in results)
    n = len(durations)
    ok = sum(1 for s, _ in results if 200 <= s < 300)

    if n == 0:
        print(f"\n  {RED}No successful responses!{RESET}")
        return

    avg  = sum(durations) / n
    minv = durations[0]
    maxv = durations[-1]
    p50  = durations[int(n * .50)]
    p99  = durations[int(n * .99)]
    rps  = n / total_time

    w = 35
    print(f"\n{BOLD}  ╔{'═'*w}╗{RESET}")
    print(f"{BOLD}  ║{CYAN}       Benchmark Results        {RESET}{BOLD} ║{RESET}")
    print(f"{BOLD}  ╠{'═'*w}╣{RESET}")
    print(f"  ║  Total requests   : {BRIGHT_WHITE}{n_requests:<13}{RESET}║")
    print(f"  ║  Successful       : {GREEN}{ok:<13}{RESET}║")
    print(f"  ║  Errors           : {RED if errors else DIM}{errors:<13}{RESET}║")
    print(f"  ║  Total time       : {YELLOW}{total_time:.3f}s{'':<8}{RESET}║")
    print(f"  ║  Requests/sec     : {BOLD}{CYAN}{rps:.1f}{'':<10}{RESET}║")
    print(f"  ╠{'═'*w}╣{RESET}")
    print(f"  ║  Min latency      : {GREEN}{minv:.2f}ms{'':<9}{RESET}║")
    print(f"  ║  Avg latency      : {YELLOW}{avg:.2f}ms{'':<9}{RESET}║")
    print(f"  ║  p50 latency      : {YELLOW}{p50:.2f}ms{'':<9}{RESET}║")
    print(f"  ║  p99 latency      : {RED}{p99:.2f}ms{'':<9}{RESET}║")
    print(f"  ║  Max latency      : {RED}{maxv:.2f}ms{'':<9}{RESET}║")
    print(f"  ╚{'═'*w}╝\n")

    # ── Distribution histogram ────────────────────────────
    print(f"  {BOLD}Latency Distribution:{RESET}")
    buckets = [0, 5, 10, 25, 50, 100, 250, 500, float("inf")]
    labels  = ["<5ms", "5-10", "10-25", "25-50", "50-100", "100-250", "250-500", ">500"]
    counts  = [0] * len(labels)

    for d in durations:
        for i in range(len(buckets) - 1):
            if buckets[i] <= d < buckets[i + 1]:
                counts[i] += 1
                break

    max_c = max(counts) or 1
    for lbl, cnt in zip(labels, counts):
        bar_len = int(cnt / max_c * 30)
        bar = "█" * bar_len
        pct = cnt / n * 100
        print(f"    {lbl:>8}  {CYAN}{bar:<30}{RESET}  {cnt:>5} ({pct:.1f}%)")

    print()


# ─────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="NexusHTTP Custom Client",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
Examples:
  python client.py GET /
  python client.py GET /dashboard.html --verbose
  python client.py GET /api/metrics
  python client.py HEAD /
  python client.py GET / --bench 200 --concurrency 20
  python client.py GET / --host 192.168.1.5 --port 9000
        """,
    )

    parser.add_argument("method", nargs="?", default="GET",
                        help="HTTP method (GET, HEAD, POST)")
    parser.add_argument("path",   nargs="?", default="/",
                        help="URL path (e.g. /dashboard.html)")
    parser.add_argument("--host", default="127.0.0.1",
                        help="Server hostname or IP")
    parser.add_argument("--port", type=int, default=8080,
                        help="Server port")
    parser.add_argument("--verbose", "-v", action="store_true", default=True,
                        help="Print headers and body")
    parser.add_argument("--bench", type=int, default=0,
                        metavar="N",
                        help="Benchmark mode: send N requests")
    parser.add_argument("--concurrency", "-c", type=int, default=10,
                        help="Concurrent connections for benchmark")
    parser.add_argument("--timeout", type=float, default=10.0,
                        help="Socket timeout in seconds")

    args = parser.parse_args()

    print_banner()

    if args.bench > 0:
        run_benchmark(
            host        = args.host,
            port        = args.port,
            path        = args.path,
            n_requests  = args.bench,
            concurrency = args.concurrency,
        )
        return

    # ── Single request ────────────────────────────────────
    print_request(args.method, args.path, args.host, args.port)

    client = HTTPClient(args.host, args.port, timeout=args.timeout)
    try:
        resp = client.request(args.method.upper(), args.path)
        print_response(resp, verbose=args.verbose)
    except ConnectionRefusedError:
        print(f"  {RED}Connection refused — is the server running?{RESET}")
        print(f"  {DIM}Try: python server/server.py --port {args.port}{RESET}\n")
        sys.exit(1)
    except socket.timeout:
        print(f"  {RED}Connection timed out after {args.timeout}s{RESET}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
