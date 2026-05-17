"""
cache.py — Adaptive LRU Cache
==============================
Implements a thread-safe Least-Recently-Used (LRU) cache with:
  - Configurable item limit
  - Byte-budget limit (evicts large items first)
  - Per-item TTL (time-to-live) expiry
  - Hit/miss statistics

Computer Networks Concept:
  Caching is analogous to proxy/CDN caching where frequently
  requested resources are stored closer to the client to reduce
  latency and server load.  A cache "hit" means the response is
  served from memory without disk I/O; a "miss" means a full
  file read is required.
"""

import threading
import time
from collections import OrderedDict
from server import config


class CacheEntry:
    """
    Represents a single cached response.

    Attributes:
        data      (bytes) : Raw response bytes (headers + body).
        size      (int)   : len(data) in bytes.
        timestamp (float) : Unix time when the entry was inserted.
        hits      (int)   : How many times this entry was returned.
    """

    __slots__ = ("data", "size", "timestamp", "hits")

    def __init__(self, data: bytes):
        self.data      = data
        self.size      = len(data)
        self.timestamp = time.time()
        self.hits      = 0

    def is_expired(self) -> bool:
        """Return True if TTL has elapsed since insertion."""
        return (time.time() - self.timestamp) > config.CACHE_TTL

    def touch(self):
        """Record a cache hit."""
        self.hits += 1


class LRUCache:
    """
    Thread-safe LRU cache backed by an OrderedDict.

    OrderedDict preserves insertion order; moving a key to the end
    on access makes the head (first item) the LRU candidate.

    Key   : URL path string  (e.g. "/index.html")
    Value : CacheEntry object
    """

    def __init__(
        self,
        max_items: int = config.CACHE_MAX_ITEMS,
        max_bytes: int = config.CACHE_MAX_BYTES,
    ):
        self._store: OrderedDict[str, CacheEntry] = OrderedDict()
        self._lock   = threading.RLock()    # Reentrant lock for nested calls
        self.max_items = max_items
        self.max_bytes = max_bytes

        # ── Statistics ──────────────────────────────────────
        self.hits        = 0
        self.misses      = 0
        self.evictions   = 0
        self.total_bytes = 0

    # ────────────────────────────────────────────────────────
    # PUBLIC API
    # ────────────────────────────────────────────────────────

    def get(self, key: str) -> bytes | None:
        """
        Retrieve an item from the cache.

        Returns raw bytes if found and not expired, else None.
        Expired items are lazily evicted on access.
        """
        with self._lock:
            entry = self._store.get(key)

            if entry is None:
                self.misses += 1
                return None

            if entry.is_expired():
                # Lazy expiry — remove stale entry
                self._remove(key)
                self.misses += 1
                return None

            # Move to end → mark as most-recently-used
            self._store.move_to_end(key)
            entry.touch()
            self.hits += 1
            return entry.data

    def put(self, key: str, data: bytes) -> None:
        """
        Insert or update a cache entry.

        Evicts LRU items as needed to satisfy both item and
        byte-budget constraints before inserting.
        """
        if not config.CACHE_ENABLED:
            return

        size = len(data)

        # If a single file exceeds the entire byte budget, skip caching
        if size > self.max_bytes:
            return

        with self._lock:
            # Remove existing entry to refresh it
            if key in self._store:
                self._remove(key)

            # Evict LRU items until we have room
            while (
                len(self._store) >= self.max_items
                or self.total_bytes + size > self.max_bytes
            ):
                if not self._store:
                    break
                self._evict_lru()

            entry = CacheEntry(data)
            self._store[key] = entry
            self._store.move_to_end(key)
            self.total_bytes += size

    def invalidate(self, key: str) -> None:
        """Remove a specific entry (used when files change on disk)."""
        with self._lock:
            if key in self._store:
                self._remove(key)

    def clear(self) -> None:
        """Flush the entire cache."""
        with self._lock:
            self._store.clear()
            self.total_bytes = 0
            self.evictions   = 0

    # ────────────────────────────────────────────────────────
    # STATISTICS
    # ────────────────────────────────────────────────────────

    @property
    def hit_ratio(self) -> float:
        """Return cache hit ratio as a float in [0, 1]."""
        total = self.hits + self.misses
        return self.hits / total if total > 0 else 0.0

    @property
    def item_count(self) -> int:
        with self._lock:
            return len(self._store)

    def stats(self) -> dict:
        """Return a snapshot of cache statistics (for the dashboard)."""
        with self._lock:
            return {
                "enabled":     config.CACHE_ENABLED,
                "hits":        self.hits,
                "misses":      self.misses,
                "hit_ratio":   round(self.hit_ratio * 100, 2),
                "items":       len(self._store),
                "max_items":   self.max_items,
                "bytes_used":  self.total_bytes,
                "max_bytes":   self.max_bytes,
                "evictions":   self.evictions,
                "ttl_seconds": config.CACHE_TTL,
            }

    # ────────────────────────────────────────────────────────
    # PRIVATE HELPERS
    # ────────────────────────────────────────────────────────

    def _evict_lru(self) -> None:
        """Remove the least-recently-used (oldest) item."""
        if not self._store:
            return
        key, entry = self._store.popitem(last=False)   # FIFO end = LRU
        self.total_bytes -= entry.size
        self.evictions   += 1

    def _remove(self, key: str) -> None:
        """Remove a specific key and adjust byte counter."""
        entry = self._store.pop(key, None)
        if entry:
            self.total_bytes -= entry.size


# ── Module-level singleton used across the server ─────────────
cache = LRUCache()
