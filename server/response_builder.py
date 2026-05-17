"""
response_builder.py — Manual HTTP/1.1 Response Builder
=======================================================
Constructs raw HTTP response bytes from status code + headers + body.

Computer Networks Concept:
  HTTP/1.1 response wire format (RFC 7230):
    STATUS-LINE   \\r\\n
    HEADER-FIELD* \\r\\n
    \\r\\n
    [message-body]

  Status-line format:
    HTTP-Version SP Status-Code SP Reason-Phrase CRLF

  This module builds that byte sequence entirely by hand so
  students can see exactly what travels over the TCP socket.

Gzip:
  If the client sends "Accept-Encoding: gzip" and the response
  body is large enough, we compress it using Python's built-in
  zlib module with gzip framing.
"""

import gzip
import json
import mimetypes
import os
import time
from datetime import datetime, timezone
from server import config
from server.logger import log


# ── Status code → reason phrase mapping ──────────────────────
STATUS_REASONS: dict[int, str] = {
    200: "OK",
    201: "Created",
    204: "No Content",
    206: "Partial Content",
    301: "Moved Permanently",
    302: "Found",
    304: "Not Modified",
    400: "Bad Request",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    408: "Request Timeout",
    413: "Payload Too Large",
    429: "Too Many Requests",
    500: "Internal Server Error",
    503: "Service Unavailable",
}


def _http_date(ts: float | None = None) -> str:
    """Format a Unix timestamp as an HTTP-date (RFC 7231 §7.1.1.1)."""
    dt = datetime.fromtimestamp(ts or time.time(), tz=timezone.utc)
    return dt.strftime("%a, %d %b %Y %H:%M:%S GMT")


class ResponseBuilder:
    """
    Fluent builder for HTTP responses.

    Usage:
        data = ResponseBuilder() \\
            .status(200) \\
            .header("Content-Type", "text/html; charset=utf-8") \\
            .body(html_bytes) \\
            .build()
        conn.sendall(data)
    """

    def __init__(self):
        self._status:  int   = 200
        self._headers: dict[str, str] = {}
        self._body:    bytes = b""

    # ────────────────────────────────────────────────────────
    # FLUENT SETTERS
    # ────────────────────────────────────────────────────────

    def status(self, code: int) -> "ResponseBuilder":
        self._status = code
        return self

    def header(self, name: str, value: str) -> "ResponseBuilder":
        self._headers[name] = value
        return self

    def body(self, data: bytes) -> "ResponseBuilder":
        self._body = data
        return self

    # ────────────────────────────────────────────────────────
    # BUILD
    # ────────────────────────────────────────────────────────

    def build(self, want_gzip: bool = False) -> bytes:
        """
        Assemble and return the complete HTTP response as bytes.
        Applies gzip compression if requested and body qualifies.
        """
        body = self._body

        # ── Gzip compression ─────────────────────────────────
        compressed = False
        if (
            want_gzip
            and config.GZIP_ENABLED
            and len(body) >= config.GZIP_MIN_SIZE
        ):
            body = gzip.compress(body, compresslevel=config.GZIP_LEVEL)
            self._headers["Content-Encoding"] = "gzip"
            compressed = True

        # ── Mandatory headers ────────────────────────────────
        self._headers.setdefault("Server",       config.SERVER_NAME)
        self._headers.setdefault("Date",         _http_date())
        self._headers["Content-Length"] = str(len(body))

        # ── Status line ──────────────────────────────────────
        reason = STATUS_REASONS.get(self._status, "Unknown")
        status_line = f"{config.HTTP_VERSION} {self._status} {reason}\r\n"

        # ── Serialize headers ────────────────────────────────
        header_lines = "".join(
            f"{k}: {v}\r\n" for k, v in self._headers.items()
        )

        # ── Combine into wire bytes ──────────────────────────
        head  = (status_line + header_lines + "\r\n").encode("latin-1")
        return head + body


# ────────────────────────────────────────────────────────────
# FACTORY FUNCTIONS
# (Pre-built common responses to reduce boilerplate in router)
# ────────────────────────────────────────────────────────────

def ok_response(
    body:         bytes,
    content_type: str  = "text/html; charset=utf-8",
    extra_headers: dict | None = None,
    want_gzip:    bool = False,
) -> bytes:
    """Build a 200 OK response."""
    b = ResponseBuilder().status(200).header("Content-Type", content_type)
    if extra_headers:
        for k, v in extra_headers.items():
            b.header(k, v)
    return b.body(body).build(want_gzip)


def not_found_response(path: str, want_gzip: bool = False) -> bytes:
    """Build a 404 Not Found response with a styled HTML body."""
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>404 — Not Found</title>
  <style>
    *{{margin:0;padding:0;box-sizing:border-box}}
    body{{background:#0a0a0f;color:#e2e8f0;font-family:monospace;
         display:flex;align-items:center;justify-content:center;
         min-height:100vh;text-align:center}}
    .code{{font-size:8rem;font-weight:900;color:#6366f1;
           text-shadow:0 0 60px #6366f180}}
    .msg{{font-size:1.25rem;color:#94a3b8;margin-top:1rem}}
    .path{{color:#f59e0b;margin-top:.5rem;font-size:.9rem}}
    a{{color:#6366f1;text-decoration:none;margin-top:2rem;
       display:inline-block;border:1px solid #6366f140;
       padding:.5rem 1.5rem;border-radius:6px}}
    a:hover{{background:#6366f120}}
  </style>
</head>
<body>
  <div>
    <div class="code">404</div>
    <p class="msg">Resource Not Found</p>
    <p class="path">{path}</p>
    <a href="/">← Back to home</a>
  </div>
</body>
</html>""".encode("utf-8")

    return (
        ResponseBuilder()
        .status(404)
        .header("Content-Type", "text/html; charset=utf-8")
        .body(html)
        .build(want_gzip)
    )


def error_response(
    code: int,
    message: str = "",
    want_gzip: bool = False,
) -> bytes:
    """Build a generic error response (500, 400, etc.)."""
    reason  = STATUS_REASONS.get(code, "Error")
    message = message or reason

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>{code} — {reason}</title>
  <style>
    *{{margin:0;padding:0;box-sizing:border-box}}
    body{{background:#0a0a0f;color:#e2e8f0;font-family:monospace;
         display:flex;align-items:center;justify-content:center;
         min-height:100vh;text-align:center}}
    .code{{font-size:8rem;font-weight:900;color:#ef4444;
           text-shadow:0 0 60px #ef444480}}
    .msg{{font-size:1.25rem;color:#94a3b8;margin-top:1rem}}
    .detail{{color:#f87171;margin-top:.5rem;font-size:.85rem;
             max-width:400px}}
  </style>
</head>
<body>
  <div>
    <div class="code">{code}</div>
    <p class="msg">{reason}</p>
    <p class="detail">{message}</p>
  </div>
</body>
</html>""".encode("utf-8")

    return (
        ResponseBuilder()
        .status(code)
        .header("Content-Type", "text/html; charset=utf-8")
        .body(html)
        .build(want_gzip)
    )


def json_response(data: dict, status: int = 200) -> bytes:
    """Build a JSON API response."""
    body = json.dumps(data, separators=(",", ":")).encode("utf-8")
    return (
        ResponseBuilder()
        .status(status)
        .header("Content-Type", "application/json")
        .header("Access-Control-Allow-Origin", "*")
        .header("Cache-Control", "no-cache")
        .body(body)
        .build(want_gzip=False)
    )


def redirect_response(location: str, permanent: bool = False) -> bytes:
    """Build a 301/302 redirect response."""
    code = 301 if permanent else 302
    return (
        ResponseBuilder()
        .status(code)
        .header("Location", location)
        .header("Content-Type", "text/html; charset=utf-8")
        .body(b"")
        .build()
    )


def head_response(
    content_type:   str,
    content_length: int,
    extra_headers:  dict | None = None,
) -> bytes:
    """Build a HEAD response (headers only, no body)."""
    b = (
        ResponseBuilder()
        .status(200)
        .header("Content-Type",   content_type)
        .header("Content-Length", str(content_length))
    )
    if extra_headers:
        for k, v in extra_headers.items():
            b.header(k, v)
    return b.build()
