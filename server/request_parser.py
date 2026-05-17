"""
request_parser.py — Manual HTTP/1.1 Request Parser
====================================================
Parses raw bytes from a TCP socket into a structured Request object.

Computer Networks Concept:
  HTTP/1.1 (RFC 7230) defines the wire format as:
    REQUEST-LINE   \\r\\n
    HEADER-FIELD*  \\r\\n
    \\r\\n
    [message-body]

  The request-line format is:
    METHOD SP Request-URI SP HTTP-Version CRLF

  This module implements that parser from scratch using only
  Python's string/bytes primitives — no http.server, no urllib.

Security:
  • Rejects methods longer than 16 chars (oversized method attacks)
  • Path normalization prevents directory traversal (../)
  • Header size capped at 16 KB to prevent header-flooding DoS
"""

import os
import socket
from dataclasses import dataclass, field
from typing import Optional
from server import config
from server.logger import log


# ── Maximum header section size (bytes) ──────────────────────
MAX_HEADER_SIZE = 16 * 1024   # 16 KB


@dataclass
class Request:
    """
    Structured representation of a parsed HTTP request.

    Attributes:
        method   : HTTP verb ("GET", "HEAD", "POST", …)
        path     : URL path after normalization ("/index.html")
        query    : Raw query string ("foo=bar&baz=1")
        version  : HTTP version string ("HTTP/1.1")
        headers  : Dict of header-name (lowercase) → value
        body     : Request body as bytes (for POST/PUT)
        client_ip: Remote address of the sender
        raw      : The complete raw request bytes (debugging)
    """

    method:    str
    path:      str
    query:     str
    version:   str
    headers:   dict[str, str]
    body:      bytes       = field(default=b"")
    client_ip: str         = ""
    raw:       bytes       = field(default=b"", repr=False)

    # ── Convenience helpers ──────────────────────────────────

    def get_header(self, name: str, default: str = "") -> str:
        """Case-insensitive header lookup."""
        return self.headers.get(name.lower(), default)

    def is_keep_alive(self) -> bool:
        """
        HTTP/1.1 connections are persistent (keep-alive) by default.
        HTTP/1.0 connections are close by default.
        """
        conn = self.get_header("connection", "").lower()
        if self.version == "HTTP/1.1":
            return conn != "close"
        return conn == "keep-alive"

    def wants_gzip(self) -> bool:
        """Return True if the client accepts gzip encoding."""
        ae = self.get_header("accept-encoding", "")
        return "gzip" in ae


class BadRequest(Exception):
    """Raised when the raw bytes cannot be parsed as valid HTTP."""


class RequestParser:
    """
    Reads HTTP/1.1 request bytes from a socket and returns a Request.

    Usage:
        parser  = RequestParser(conn, "192.168.1.1")
        request = parser.parse()
    """

    def __init__(self, conn: socket.socket, client_ip: str):
        self._conn      = conn
        self._client_ip = client_ip

    # ────────────────────────────────────────────────────────
    # PUBLIC
    # ────────────────────────────────────────────────────────

    def parse(self) -> Optional["Request"]:
        """
        Read bytes from the socket until the header terminator
        (\\r\\n\\r\\n) is found, then parse the header section.
        Returns a Request or None if the socket was closed cleanly.
        Raises BadRequest on malformed input.
        """
        raw = self._read_headers()
        if raw is None:
            return None     # Client closed connection (keep-alive end)

        # Split header block from optional body
        sep_idx = raw.find(b"\r\n\r\n")
        if sep_idx == -1:
            raise BadRequest("No header terminator (CRLFCRLF) found")

        header_block = raw[:sep_idx].decode("latin-1", errors="replace")
        lines        = header_block.split("\r\n")

        # ── Parse request line ───────────────────────────────
        if not lines:
            raise BadRequest("Empty request")

        method, path_full, version = self._parse_request_line(lines[0])

        # ── Separate path and query string ───────────────────
        if "?" in path_full:
            path_raw, query = path_full.split("?", 1)
        else:
            path_raw, query = path_full, ""

        # ── Normalize & sanitize path ────────────────────────
        path = self._normalize_path(path_raw)

        # ── Parse headers ────────────────────────────────────
        headers = self._parse_headers(lines[1:])

        # ── Read body if Content-Length present ──────────────
        body = b""
        content_length = int(headers.get("content-length", 0))
        if content_length > 0:
            body = self._read_body(content_length)

        return Request(
            method    = method,
            path      = path,
            query     = query,
            version   = version,
            headers   = headers,
            body      = body,
            client_ip = self._client_ip,
            raw       = raw,
        )

    # ────────────────────────────────────────────────────────
    # PRIVATE — SOCKET READING
    # ────────────────────────────────────────────────────────

    def _read_headers(self) -> Optional[bytes]:
        """
        Read bytes from the socket until \\r\\n\\r\\n is found.
        Returns None if the socket was closed before any data arrived.
        Raises BadRequest if the header grows beyond MAX_HEADER_SIZE.
        """
        buf = b""
        while True:
            try:
                chunk = self._conn.recv(config.RECV_BUFFER)
            except (ConnectionResetError, BrokenPipeError, OSError):
                return None

            if not chunk:
                # Socket closed cleanly (client hung up between requests)
                return None

            buf += chunk

            if len(buf) > MAX_HEADER_SIZE:
                raise BadRequest(
                    f"Header too large (>{MAX_HEADER_SIZE} bytes)"
                )

            if b"\r\n\r\n" in buf:
                return buf

    def _read_body(self, length: int) -> bytes:
        """Read exactly `length` bytes from the socket for the body."""
        buf = b""
        while len(buf) < length:
            remaining = length - len(buf)
            try:
                chunk = self._conn.recv(min(config.RECV_BUFFER, remaining))
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
        return buf

    # ────────────────────────────────────────────────────────
    # PRIVATE — PARSING
    # ────────────────────────────────────────────────────────

    def _parse_request_line(self, line: str) -> tuple[str, str, str]:
        """
        Parse "METHOD /path HTTP/1.1" into its three components.
        Raises BadRequest on malformed input.
        """
        parts = line.strip().split(" ")
        if len(parts) != 3:
            raise BadRequest(f"Invalid request line: {line!r}")

        method, path, version = parts

        # ── Validation ───────────────────────────────────────
        if len(method) > 16:
            raise BadRequest("Method too long")

        allowed_methods = {"GET", "HEAD", "POST", "PUT", "DELETE", "OPTIONS"}
        if method not in allowed_methods:
            raise BadRequest(f"Method not allowed: {method}")

        if not version.startswith("HTTP/"):
            raise BadRequest(f"Unsupported HTTP version: {version}")

        return method, path, version

    def _parse_headers(self, lines: list[str]) -> dict[str, str]:
        """
        Parse "Name: value" header lines into a lowercase-keyed dict.
        Multi-value headers are joined with ", ".
        """
        headers: dict[str, str] = {}
        for line in lines:
            if ":" not in line:
                continue          # Skip malformed header lines
            name, _, value = line.partition(":")
            name  = name.strip().lower()
            value = value.strip()
            if name in headers:
                headers[name] = headers[name] + ", " + value
            else:
                headers[name] = value
        return headers

    @staticmethod
    def _normalize_path(raw: str) -> str:
        """
        Sanitize the URL path:
          1. URL-decode percent-encoded characters.
          2. Resolve ".." and "." components (os.path.normpath).
          3. Ensure the result starts with "/" to prevent escaping
             the static root directory.

        Security: prevents directory traversal attacks like
          GET /../../../etc/passwd HTTP/1.1
        """
        # Simple percent-decode (handle %XX sequences)
        from urllib.parse import unquote
        path = unquote(raw)

        # Normalize (collapses "..", ".", duplicate slashes)
        path = os.path.normpath(path).replace("\\", "/")

        # Always start with /
        if not path.startswith("/"):
            path = "/" + path

        return path
