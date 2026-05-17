"""
metrics.py — Live Server Metrics
==================================
Thread-safe counters and time-series data for the dashboard.

Computer Networks Concept:
  Real-world load balancers and proxies (NGINX, HAProxy) expose
  metrics in formats like Prometheus.  This module mimics that
  telemetry layer, tracking throughput (req/sec), latency
  (avg response time), and connection state.
"""

import threading
import time
from collections import deque
from server import config


class Metrics:
    """
    Central metrics store.  All attributes are updated atomically
    using a single reentrant lock so reads from the HTTP handler
    and writes from worker threads never race.
    """

    def __init__(self):
        self._lock = threading.RLock()

        # ── Counters ────────────────────────────────────────
        self.total_requests    = 0
        self.total_bytes_sent  = 0
        self.total_errors      = 0
        self.active_connections = 0

        # ── Response time tracking ───────────────────────────
        # Stores (timestamp, duration_ms) tuples for the rolling window
        self._response_times: deque = deque(maxlen=10_000)

        # ── Request timestamps for req/sec calculation ───────
        self._req_timestamps: deque = deque(maxlen=10_000)

        # ── Status code breakdown ────────────────────────────
        self.status_counts: dict[int, int] = {}

        # ── Recent request log (for live dashboard) ──────────
        self._recent_requests: deque = deque(maxlen=200)

        # ── Server start time ────────────────────────────────
        self.start_time = time.time()

    # ────────────────────────────────────────────────────────
    # RECORDING
    # ────────────────────────────────────────────────────────

    def record_request(
        self,
        method:   str,
        path:     str,
        status:   int,
        duration_ms: float,
        bytes_sent:  int,
        client_ip:   str,
        cache_hit:   bool = False,
    ) -> None:
        """
        Called by the request handler after every response is sent.
        Updates all relevant counters atomically.
        """
        now = time.time()
        with self._lock:
            self.total_requests   += 1
            self.total_bytes_sent += bytes_sent
            if status >= 400:
                self.total_errors += 1

            self.status_counts[status] = self.status_counts.get(status, 0) + 1

            self._response_times.append((now, duration_ms))
            self._req_timestamps.append(now)

            # Keep the recent request log trimmed
            self._recent_requests.append({
                "time":      time.strftime("%H:%M:%S", time.localtime(now)),
                "method":    method,
                "path":      path,
                "status":    status,
                "ms":        round(duration_ms, 2),
                "bytes":     bytes_sent,
                "ip":        client_ip,
                "cache_hit": cache_hit,
            })

    def connection_open(self) -> None:
        with self._lock:
            self.active_connections += 1

    def connection_close(self) -> None:
        with self._lock:
            self.active_connections = max(0, self.active_connections - 1)

    # ────────────────────────────────────────────────────────
    # COMPUTED PROPERTIES
    # ────────────────────────────────────────────────────────

    @property
    def uptime_seconds(self) -> float:
        return time.time() - self.start_time

    @property
    def requests_per_second(self) -> float:
        """
        Count requests in the last METRICS_WINDOW seconds.
        Uses a deque of timestamps so old entries are naturally
        pruned without a separate cleanup thread.
        """
        now    = time.time()
        cutoff = now - config.METRICS_WINDOW
        with self._lock:
            recent = sum(1 for t in self._req_timestamps if t >= cutoff)
        window = min(self.uptime_seconds, config.METRICS_WINDOW)
        return recent / window if window > 0 else 0.0

    @property
    def avg_response_ms(self) -> float:
        """Average response time over the rolling window."""
        cutoff = time.time() - config.METRICS_WINDOW
        with self._lock:
            recent = [ms for ts, ms in self._response_times if ts >= cutoff]
        return sum(recent) / len(recent) if recent else 0.0

    @property
    def p99_response_ms(self) -> float:
        """99th-percentile response time over the rolling window."""
        cutoff = time.time() - config.METRICS_WINDOW
        with self._lock:
            recent = sorted(ms for ts, ms in self._response_times if ts >= cutoff)
        if not recent:
            return 0.0
        idx = int(len(recent) * 0.99)
        return recent[min(idx, len(recent) - 1)]

    # ────────────────────────────────────────────────────────
    # SNAPSHOT (for JSON API)
    # ────────────────────────────────────────────────────────

    def snapshot(self, cache_stats: dict | None = None) -> dict:
        """
        Return a JSON-serialisable dict for the /api/metrics endpoint.
        Called every few seconds by the dashboard's polling loop.
        """
        with self._lock:
            recent = list(self._recent_requests)[-50:]  # Last 50 requests

        uptime = self.uptime_seconds
        hours, rem = divmod(int(uptime), 3600)
        mins,  sec = divmod(rem, 60)

        return {
            "uptime":           f"{hours:02d}:{mins:02d}:{sec:02d}",
            "uptime_seconds":   round(uptime, 1),
            "total_requests":   self.total_requests,
            "total_errors":     self.total_errors,
            "active_connections": self.active_connections,
            "bytes_sent":       self.total_bytes_sent,
            "mb_sent":          round(self.total_bytes_sent / (1024 * 1024), 2),
            "requests_per_sec": round(self.requests_per_second, 2),
            "avg_response_ms":  round(self.avg_response_ms, 2),
            "p99_response_ms":  round(self.p99_response_ms, 2),
            "status_counts":    dict(self.status_counts),
            "recent_requests":  recent,
            "cache":            cache_stats or {},
        }


# ── Module-level singleton ─────────────────────────────────────
metrics = Metrics()
