# NexusHTTP — Architecture Deep Dive

## 1. Network Layer: TCP Socket Server

### Why TCP?
HTTP requires **reliable, ordered delivery**. TCP provides:
- Guaranteed delivery via ACK/retransmission
- In-order byte stream (HTTP headers must arrive in order)
- Connection-oriented session for Keep-Alive

### Socket Options

```python
# Allow immediate rebind after server restart
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

# Enable OS-level keep-alive probes
sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
```

`SO_REUSEADDR` bypasses the `TIME_WAIT` state (up to 60s in some OSes) that would otherwise block re-binding to the same port immediately after a restart.

### Accept Loop with `select()`

```python
# Use select() with 1s timeout so SIGINT is checked between accepts
readable, _, _ = select.select([sock], [], [], 1.0)
if readable:
    conn, addr = sock.accept()
```

A raw `accept()` blocks indefinitely, making Ctrl+C unresponsive. `select()` with a timeout creates a check-point every second.

---

## 2. Concurrency: Thread Pool

### Architecture

```
Main Thread (accept loop)
    │
    │  task_queue.put_nowait((conn, addr))
    ▼
┌─────────────────────────────────────────┐
│           task_queue (bounded)          │  ← backpressure
└──┬──────┬──────┬──────┬──────┬──────────┘
   ▼      ▼      ▼      ▼      ▼
[W-0]  [W-1]  [W-2]  [W-N-1] ...      ← blocking on queue.get()
```

### Why not thread-per-request?
- Thread creation costs ~1ms on Linux (OS kernel call)
- Under 1000 req/s, that's 1 second of overhead per second — 100% overhead
- Pre-spawned threads eliminate this; the pool is created once at startup

### Backpressure
```python
try:
    self._queue.put_nowait((conn, addr))
except queue.Full:
    conn.sendall(error_response(503))
    conn.close()
```
When all 50 workers are busy AND the queue is full, new connections receive `503 Service Unavailable`. This is correct behaviour — it's better to fail fast than to queue indefinitely and degrade latency for everyone.

---

## 3. HTTP Parsing

### Wire Format (RFC 7230)

```
GET /path?query HTTP/1.1\r\n
Host: localhost:8080\r\n
Accept: text/html\r\n
\r\n
[optional body]
```

### Parser Steps

1. **Read until `\r\n\r\n`** — the header terminator. We accumulate bytes in a buffer, appending each `recv()` chunk.
2. **Split request line** — `"GET /index.html HTTP/1.1".split(" ")` → `[method, path, version]`.
3. **Parse headers** — each `Name: value\r\n` line is split on `:`.
4. **Read body** — if `Content-Length` header is present, read exactly that many more bytes.
5. **Normalize path** — `os.path.normpath(unquote(path))` collapses `../` and percent-encodings.

### Security: Path Traversal

```
Attacker sends: GET /../../../etc/passwd HTTP/1.1

After unquote:     /../../../etc/passwd
After normpath:    /etc/passwd
Static root:       /home/user/project/server/static

Starts-with check: /etc/passwd.startswith(/home/user/.../static) → FALSE → 403
```

---

## 4. Caching: Adaptive LRU

### Data Structure

```python
# OrderedDict: insertion order = recency order
# head = LRU (eviction candidate)
# tail = MRU (most recently used)

_store: OrderedDict[str, CacheEntry]
```

### Operations — All O(1)

| Operation | Mechanism                              |
|-----------|----------------------------------------|
| `get(k)`  | `_store.get(k)` + `move_to_end(k, last=True)` |
| `put(k)`  | `_store[k] = entry` + `move_to_end(k)` |
| `evict`   | `_store.popitem(last=False)` (removes head = LRU) |

### What Gets Cached

The cache stores **complete HTTP response bytes** (headers + body). A cache hit means zero file I/O, zero response building — just a `memcpy` from the in-memory store to the socket.

### TTL + Byte Budget

```python
def is_expired(self) -> bool:
    return (time.time() - self.timestamp) > config.CACHE_TTL

# Before inserting:
while total_bytes + new_size > max_bytes:
    evict_lru()
```

---

## 5. Response Building

### Manual Serialization

```python
status_line  = "HTTP/1.1 200 OK\r\n"
header_lines = "Content-Type: text/html\r\nContent-Length: 4096\r\n"
separator    = "\r\n"
body         = b"<html>...</html>"

wire_bytes   = (status_line + header_lines + separator).encode("latin-1") + body
conn.sendall(wire_bytes)
```

`latin-1` encoding is used for headers because RFC 7230 specifies the header field syntax uses US-ASCII (a subset of latin-1), while the body encoding is file-specific.

### Gzip Compression

```python
if "gzip" in request.get_header("accept-encoding"):
    body = gzip.compress(body, compresslevel=6)
    headers["Content-Encoding"] = "gzip"
```

Only compresses if: (a) client advertises `Accept-Encoding: gzip`, (b) body is larger than `GZIP_MIN_SIZE` (default 1 KB), and (c) gzip is enabled in config.

---

## 6. Keep-Alive Connections

### HTTP/1.1 Default Behaviour

HTTP/1.1 connections are **persistent by default**. The server loops:

```python
while running:
    request = parser.parse()    # blocks on recv()
    if request is None: break   # client closed
    response = router.dispatch(request)
    conn.sendall(response)
    if not request.is_keep_alive(): break
    if req_count >= MAX_KEEPALIVE_REQUESTS: break
```

This allows a browser to reuse one TCP connection for HTML + CSS + JS + images, avoiding repeated 3-way handshakes.

### Keep-Alive Decision Logic

```python
def is_keep_alive(self) -> bool:
    conn = self.get_header("connection", "").lower()
    if self.version == "HTTP/1.1":
        return conn != "close"    # alive by default in 1.1
    return conn == "keep-alive"   # must be explicit in 1.0
```

---

## 7. Metrics Engine

### Rolling Window

```python
# Store (timestamp, latency_ms) tuples in a deque
_response_times: deque = deque(maxlen=10_000)

@property
def requests_per_second(self):
    cutoff = time.time() - METRICS_WINDOW  # last 60 seconds
    recent = sum(1 for t in _req_timestamps if t >= cutoff)
    window = min(uptime, METRICS_WINDOW)
    return recent / window
```

The deque's `maxlen` automatically evicts old entries without a cleanup thread.

### p99 Latency

```python
recent = sorted(ms for ts, ms in _response_times if ts >= cutoff)
idx    = int(len(recent) * 0.99)
p99    = recent[idx]
```

The 99th percentile means 99% of requests completed faster than this value — a standard SLO (Service Level Objective) metric in production systems.
