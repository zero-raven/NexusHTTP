"""
router.py — URL Router & Static File Server
============================================
Maps incoming request paths to handlers:
  /api/metrics  → JSON metrics snapshot
  /api/logs     → JSON log tail
  /api/cache    → JSON cache stats
  /api/clear-cache → flush cache
  /*            → static file in ./static/

Computer Networks Concept:
  Routing is how a web server decides *what* to do with a request.
  In production servers (NGINX, Apache) this is configuration-driven.
  Here we implement it programmatically so every decision is visible.
"""

import json
import mimetypes
import os
import time
from server import config
from server.cache import cache
from server.logger import log
from server.metrics import metrics
from server.request_parser import Request
from server.response_builder import (
    ResponseBuilder,
    error_response,
    head_response,
    json_response,
    not_found_response,
    ok_response,
    redirect_response,
)


class Router:
    """
    Lightweight URL router.  Checks built-in API routes first,
    then falls back to static file serving.
    """

    def __init__(self):
        self._static_root = config.STATIC_DIR
        os.makedirs(self._static_root, exist_ok=True)

    # ────────────────────────────────────────────────────────
    # DISPATCH
    # ────────────────────────────────────────────────────────

    def dispatch(self, request: Request) -> bytes:
        """
        Main entry point.  Returns complete HTTP response bytes.
        Called by the connection handler for every request.
        """
        path   = request.path
        method = request.method
        gzip   = request.wants_gzip()

        # ── API routes (JSON) ────────────────────────────────
        if path == "/api/metrics":
            return self._handle_metrics()

        if path == "/api/logs":
            return self._handle_logs(request)

        if path == "/api/cache":
            return json_response(cache.stats())

        if path == "/api/cache/clear":
            cache.clear()
            return json_response({"status": "ok", "message": "Cache cleared"})

        if path == "/api/ping":
            return json_response({"pong": True, "ts": time.time()})

        # ── Method guard ─────────────────────────────────────
        if method not in ("GET", "HEAD"):
            return error_response(405, f"Method {method} not allowed", gzip)

        # ── Root redirect ────────────────────────────────────
        if path == "/":
            path = "/" + config.INDEX_FILE

        # ── Static file serving ──────────────────────────────
        return self._serve_file(path, method, gzip)

    # ────────────────────────────────────────────────────────
    # API HANDLERS
    # ────────────────────────────────────────────────────────

    def _handle_metrics(self) -> bytes:
        """Return live server metrics as JSON."""
        data = metrics.snapshot(cache_stats=cache.stats())
        return json_response(data)

    def _handle_logs(self, request: Request) -> bytes:
        """Return recent log entries as JSON."""
        # Optional ?limit=N query parameter
        limit = 200
        if "limit=" in request.query:
            try:
                for part in request.query.split("&"):
                    if part.startswith("limit="):
                        limit = int(part.split("=")[1])
            except (ValueError, IndexError):
                pass
        entries = log.get_recent(limit)
        return json_response({"entries": entries, "count": len(entries)})

    # ────────────────────────────────────────────────────────
    # STATIC FILE SERVING
    # ────────────────────────────────────────────────────────

    def _serve_file(self, path: str, method: str, want_gzip: bool) -> bytes:
        """
        Serve a file from the static directory.

        Steps:
          1. Resolve filesystem path from URL path
          2. Security check (no directory traversal)
          3. Check LRU cache
          4. Read file from disk
          5. Detect MIME type
          6. Build + return response
        """
        # ── Resolve filesystem path ──────────────────────────
        # Strip leading "/" and join with static root
        rel     = path.lstrip("/").replace("/", os.sep)
        fs_path = os.path.normpath(os.path.join(self._static_root, rel))

        # ── Security: path traversal guard ──────────────────
        if not fs_path.startswith(os.path.normpath(self._static_root)):
            log.warning(f"Path traversal attempt blocked: {path}")
            return error_response(403, "Access denied", want_gzip)

        # ── Auto-index for directories ───────────────────────
        if os.path.isdir(fs_path):
            fs_path = os.path.join(fs_path, config.INDEX_FILE)

        # ── File existence check ─────────────────────────────
        if not os.path.isfile(fs_path):
            return not_found_response(path, want_gzip)

        # ── File size guard ──────────────────────────────────
        file_size = os.path.getsize(fs_path)
        if file_size > config.MAX_FILE_SIZE:
            return error_response(413, "File too large to serve", want_gzip)

        # ── MIME type detection ──────────────────────────────
        ext          = os.path.splitext(fs_path)[1].lower()
        content_type = config.MIME_TYPES.get(ext) or (
            mimetypes.guess_type(fs_path)[0] or "application/octet-stream"
        )

        # ── Cache-first serving ──────────────────────────────
        cache_key = path                    # Key by URL path
        cached    = cache.get(cache_key)

        if cached is not None:
            # Cache HIT — return cached response bytes directly
            if method == "HEAD":
                # For HEAD, rebuild headers-only from cached data
                return self._head_from_cache(cached, content_type, file_size)
            return cached                   # Full response bytes

        # ── Cache MISS — read from disk ──────────────────────
        try:
            with open(fs_path, "rb") as f:
                body = f.read()
        except PermissionError:
            return error_response(403, "Permission denied", want_gzip)
        except OSError as exc:
            log.error(f"File read error for {fs_path}: {exc}")
            return error_response(500, "File read error", want_gzip)

        # ── Build response ───────────────────────────────────
        last_modified = _http_date(os.path.getmtime(fs_path))
        extra = {
            "Last-Modified": last_modified,
            "Cache-Control": "public, max-age=300",
        }

        if method == "HEAD":
            return head_response(content_type, len(body), extra)

        response = ok_response(
            body         = body,
            content_type = content_type,
            extra_headers = extra,
            want_gzip    = want_gzip,
        )

        # ── Store in cache for next time ─────────────────────
        # Note: we cache the raw response bytes (headers + body)
        # so subsequent requests skip all file I/O and response
        # building — they just copy from the in-memory store.
        cache.put(cache_key, response)

        return response

    def _head_from_cache(
        self,
        cached_response: bytes,
        content_type:    str,
        content_length:  int,
    ) -> bytes:
        """Strip body from a cached full response for HEAD method."""
        return head_response(content_type, content_length)


# ── Shared HTTP date helper ────────────────────────────────────
def _http_date(ts: float | None = None) -> str:
    from datetime import datetime, timezone
    if ts is None:
        import time
        ts = time.time()
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    return dt.strftime("%a, %d %b %Y %H:%M:%S GMT")
