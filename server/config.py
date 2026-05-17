"""
config.py — Server Configuration
=================================
Central configuration for the HTTP server.
All tunable parameters live here so the rest of the codebase
stays clean and decoupled from hard-coded values.
"""

import os

# ──────────────────────────────────────────────
# NETWORK SETTINGS
# ──────────────────────────────────────────────
HOST          = "0.0.0.0"          # Listen on all interfaces
PORT          = 8080               # Default HTTP port
BACKLOG       = 128                # OS-level connection backlog
RECV_BUFFER   = 8192              # Bytes read per socket recv()
TIMEOUT       = 30                 # Client socket timeout in seconds
KEEP_ALIVE    = True               # Support HTTP keep-alive connections
MAX_KEEPALIVE_REQUESTS = 100       # Max requests per keep-alive connection

# ──────────────────────────────────────────────
# THREAD POOL
# ──────────────────────────────────────────────
THREAD_POOL_SIZE = 50              # Worker threads in the pool
QUEUE_MAX_SIZE   = 500             # Max pending connections in task queue

# ──────────────────────────────────────────────
# CACHING
# ──────────────────────────────────────────────
CACHE_ENABLED    = True
CACHE_MAX_ITEMS  = 256             # Max items in LRU cache
CACHE_MAX_BYTES  = 50 * 1024 * 1024  # 50 MB total cache budget
CACHE_TTL        = 300             # Cache TTL in seconds (5 minutes)

# ──────────────────────────────────────────────
# FILE SERVING
# ──────────────────────────────────────────────
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
INDEX_FILE = "index.html"
MAX_FILE_SIZE = 100 * 1024 * 1024  # 100 MB max file size to serve

# ──────────────────────────────────────────────
# LOGGING
# ──────────────────────────────────────────────
LOG_DIR      = os.path.join(os.path.dirname(__file__), "logs")
LOG_FILE     = os.path.join(LOG_DIR, "server.log")
LOG_LEVEL    = "DEBUG"             # DEBUG | INFO | WARNING | ERROR
LOG_MAX_LINES = 10000              # Max lines kept in memory for live viewer

# ──────────────────────────────────────────────
# METRICS
# ──────────────────────────────────────────────
METRICS_WINDOW = 60               # Rolling window in seconds for req/sec

# ──────────────────────────────────────────────
# COMPRESSION (gzip)
# ──────────────────────────────────────────────
GZIP_ENABLED    = True
GZIP_MIN_SIZE   = 1024            # Only compress responses > 1 KB
GZIP_LEVEL      = 6               # Compression level 1-9

# ──────────────────────────────────────────────
# SUPPORTED MIME TYPES
# ──────────────────────────────────────────────
MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css":  "text/css; charset=utf-8",
    ".js":   "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png":  "image/png",
    ".jpg":  "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif":  "image/gif",
    ".svg":  "image/svg+xml",
    ".ico":  "image/x-icon",
    ".woff": "font/woff",
    ".woff2":"font/woff2",
    ".ttf":  "font/ttf",
    ".txt":  "text/plain; charset=utf-8",
    ".pdf":  "application/pdf",
    ".mp4":  "video/mp4",
    ".webp": "image/webp",
}

# ──────────────────────────────────────────────
# HTTP
# ──────────────────────────────────────────────
SERVER_NAME    = "NexusHTTP/1.1"
HTTP_VERSION   = "HTTP/1.1"
