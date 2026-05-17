"""
logger.py — Persistent + Colored Console Logger
=================================================
Two outputs simultaneously:
  1. Rotating file log  (logs/server.log)
  2. ANSI-colored terminal output for live visibility

Computer Networks Concept:
  Production web servers (Apache, NGINX) write Combined Log Format
  entries per request.  This module mimics that pattern.

Log format (file):
  [TIMESTAMP] LEVEL  client_ip  METHOD /path  STATUS  duration_ms  bytes
"""

import os
import sys
import logging
import threading
from datetime import datetime
from collections import deque
from server import config

# ── ANSI color codes ──────────────────────────────────────────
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

BG_RED    = "\033[41m"
BG_GREEN  = "\033[42m"
BG_YELLOW = "\033[43m"
BG_BLUE   = "\033[44m"

# ── Map HTTP status → color ────────────────────────────────────
def _status_color(status: int) -> str:
    if 200 <= status < 300:
        return GREEN
    if 300 <= status < 400:
        return CYAN
    if 400 <= status < 500:
        return YELLOW
    if status >= 500:
        return RED
    return WHITE

# ── Map log level → color ─────────────────────────────────────
_LEVEL_COLOR = {
    "DEBUG":   DIM + WHITE,
    "INFO":    BLUE,
    "WARNING": YELLOW,
    "ERROR":   RED,
    "CRITICAL": BG_RED + WHITE,
}


class ColorFormatter(logging.Formatter):
    """Custom formatter that adds ANSI color to console output."""

    def format(self, record: logging.LogRecord) -> str:
        color  = _LEVEL_COLOR.get(record.levelname, WHITE)
        ts     = datetime.fromtimestamp(record.created).strftime("%H:%M:%S.%f")[:-3]
        level  = f"{color}{record.levelname:<8}{RESET}"
        name   = f"{DIM}{record.name}{RESET}"
        msg    = record.getMessage()
        return f"{DIM}{ts}{RESET}  {level}  {msg}"


class ServerLogger:
    """
    Wraps Python's logging module to provide:
      - File handler with plain text (machine-readable)
      - Stream handler with colors (human-readable)
      - In-memory deque for the live /api/logs endpoint
    """

    def __init__(self):
        self._lock  = threading.Lock()
        self._lines: deque[dict] = deque(maxlen=config.LOG_MAX_LINES)

        # Ensure logs directory exists
        os.makedirs(config.LOG_DIR, exist_ok=True)

        # ── Root logger ──────────────────────────────────────
        self._logger = logging.getLogger("NexusHTTP")
        self._logger.setLevel(logging.DEBUG)

        # ── File handler (plain text) ────────────────────────
        fh = logging.FileHandler(config.LOG_FILE, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter(
            fmt="%(asctime)s  %(levelname)-8s  %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        ))
        self._logger.addHandler(fh)

        # ── Console handler (colors) ─────────────────────────
        ch = logging.StreamHandler(sys.stdout)
        ch.setLevel(logging.DEBUG)
        ch.setFormatter(ColorFormatter())
        self._logger.addHandler(ch)

    # ────────────────────────────────────────────────────────
    # HTTP REQUEST LOG
    # ────────────────────────────────────────────────────────

    def log_request(
        self,
        client_ip:   str,
        method:      str,
        path:        str,
        status:      int,
        duration_ms: float,
        bytes_sent:  int,
        cache_hit:   bool = False,
    ) -> None:
        """Log one HTTP request in Combined-Log-style format."""
        sc     = _status_color(status)
        hit    = f"{GREEN}[HIT]{RESET}" if cache_hit else f"{DIM}[---]{RESET}"
        method_c = f"{CYAN}{method:<6}{RESET}"
        path_c   = f"{WHITE}{path}{RESET}"
        status_c = f"{sc}{status}{RESET}"
        dur_c    = f"{YELLOW}{duration_ms:6.1f}ms{RESET}"
        bytes_c  = f"{DIM}{bytes_sent}B{RESET}"

        msg = (
            f"{hit} {method_c} {path_c}  →  {status_c}  {dur_c}  {bytes_c}"
            f"  from {DIM}{client_ip}{RESET}"
        )

        self._logger.info(msg)

        # Also store plain version in the in-memory ring buffer
        with self._lock:
            self._lines.append({
                "ts":         datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "level":      "INFO",
                "client_ip":  client_ip,
                "method":     method,
                "path":       path,
                "status":     status,
                "duration_ms": round(duration_ms, 2),
                "bytes_sent": bytes_sent,
                "cache_hit":  cache_hit,
            })

    # ────────────────────────────────────────────────────────
    # GENERAL LOG HELPERS
    # ────────────────────────────────────────────────────────

    def debug(self, msg: str):
        self._logger.debug(msg)
        self._append("DEBUG", msg)

    def info(self, msg: str):
        self._logger.info(msg)
        self._append("INFO", msg)

    def warning(self, msg: str):
        self._logger.warning(msg)
        self._append("WARNING", msg)

    def error(self, msg: str):
        self._logger.error(msg)
        self._append("ERROR", msg)

    def critical(self, msg: str):
        self._logger.critical(msg)
        self._append("CRITICAL", msg)

    # ────────────────────────────────────────────────────────
    # IN-MEMORY LOG ACCESS (for /api/logs)
    # ────────────────────────────────────────────────────────

    def get_recent(self, limit: int = 500) -> list[dict]:
        with self._lock:
            return list(self._lines)[-limit:]

    def _append(self, level: str, msg: str):
        with self._lock:
            self._lines.append({
                "ts":    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "level": level,
                "msg":   msg,
            })


# ── Module-level singleton ─────────────────────────────────────
log = ServerLogger()
