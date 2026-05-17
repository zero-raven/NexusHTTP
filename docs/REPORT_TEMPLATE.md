# REPORT TEMPLATE
# NexusHTTP — Computer Networks Mini-Project Report

---

## Title Page

**Project Title:** Lightweight Multi-Threaded HTTP Web Server and Client System with Adaptive Caching

**Course:** Computer Networks (CN)

**Team Members:**
- [Name 1] — [Roll No]
- [Name 2] — [Roll No]
- [Name 3] — [Roll No]

**Submitted to:** [Professor Name]

**Date:** [Submission Date]

---

## Abstract

This report presents the design and implementation of NexusHTTP, a
lightweight multi-threaded HTTP/1.1 web server built from scratch using
Python's raw socket API. The system demonstrates core Computer Networks
concepts including TCP socket programming, HTTP protocol implementation,
concurrent request handling via a thread pool, in-memory LRU caching,
and real-time performance monitoring. The server serves static files,
supports HTTP Keep-Alive connections, implements gzip compression, and
exposes a live dashboard for request monitoring.

---

## 1. Introduction

### 1.1 Motivation

Modern web servers like NGINX and Apache serve millions of requests per
second. Understanding how they work at the protocol level requires
building one from scratch. This project implements a production-style
HTTP server without using any web frameworks, exposing every layer of
the HTTP stack to direct inspection and modification.

### 1.2 Objectives

1. Implement HTTP/1.1 protocol parsing and response generation manually
2. Demonstrate multi-threaded concurrent request handling
3. Implement an adaptive LRU cache to accelerate repeated requests
4. Build a custom HTTP client for testing
5. Create a live monitoring dashboard
6. Measure and analyze server performance under load

---

## 2. System Architecture

### 2.1 Component Overview

[Include the architecture diagram from the dashboard page]

### 2.2 Request Lifecycle

1. **TCP Accept**: Main thread accepts TCP connections via `socket.accept()`
2. **Queue**: Connection pushed to bounded `queue.Queue`
3. **Worker Thread**: Pool worker picks up connection
4. **Parse**: `RequestParser` reads bytes and extracts method, path, headers
5. **Route**: `Router` decides handler (API vs static file)
6. **Cache**: LRU cache checked; hit returns cached bytes, miss reads disk
7. **Build**: `ResponseBuilder` constructs HTTP response bytes
8. **Send**: Worker calls `conn.sendall(bytes)`

### 2.3 Module Descriptions

| Module               | Responsibility                        |
|----------------------|---------------------------------------|
| `server.py`          | Main accept loop, lifecycle           |
| `config.py`          | Centralised configuration             |
| `thread_pool.py`     | Worker pool with bounded task queue   |
| `request_parser.py`  | RFC 7230 HTTP parser                  |
| `response_builder.py`| HTTP response serialization           |
| `router.py`          | URL dispatch and file serving         |
| `cache.py`           | LRU cache with TTL and byte budget    |
| `metrics.py`         | Real-time performance tracking        |
| `logger.py`          | File + colored terminal logging       |

---

## 3. Implementation Details

### 3.1 TCP Socket Programming

```python
# Create IPv4 TCP socket
sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

# Allow immediate re-bind after server restart
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

sock.bind(("0.0.0.0", 8080))
sock.listen(128)    # OS backlog: max pending connections

# Main accept loop (simplified)
conn, addr = sock.accept()   # Blocks until client connects
```

### 3.2 Multi-Threading

```python
# Thread pool — N workers share one queue
class ThreadPool:
    def __init__(self, size, queue_size, handler):
        self._queue = queue.Queue(maxsize=queue_size)
        for i in range(size):
            t = threading.Thread(target=self._worker_loop, daemon=True)
            t.start()

    def submit(self, conn, addr):
        self._queue.put_nowait((conn, addr))  # Non-blocking; raises Full if saturated
```

### 3.3 HTTP Parsing

```python
# Read until header terminator
while b"\r\n\r\n" not in buf:
    buf += conn.recv(8192)

# Parse request line
method, path, version = buf.split(b"\r\n")[0].decode().split(" ")

# Parse headers
for line in header_block.split("\r\n")[1:]:
    name, _, value = line.partition(":")
    headers[name.strip().lower()] = value.strip()
```

### 3.4 LRU Cache

```python
class LRUCache:
    def __init__(self):
        self._store = OrderedDict()   # Maintains access order

    def get(self, key):
        if key in self._store:
            self._store.move_to_end(key)   # Mark as recently used
            return self._store[key].data
        return None

    def evict_lru(self):
        self._store.popitem(last=False)    # Remove least-recently-used (head)
```

---

## 4. Computer Networks Concepts Demonstrated

| Concept               | Where Implemented              | RFC/Standard     |
|-----------------------|--------------------------------|------------------|
| TCP Sockets           | `server.py`                    | RFC 793          |
| HTTP Request Parsing  | `request_parser.py`            | RFC 7230         |
| HTTP Response Format  | `response_builder.py`          | RFC 7231         |
| Keep-Alive            | `server.py` (connection loop)  | RFC 7230 §6.3    |
| Content Encoding      | `response_builder.py` (gzip)   | RFC 7231 §3.1.2  |
| MIME Types            | `router.py`, `config.py`       | RFC 2046         |
| Path Traversal        | `request_parser.py`            | OWASP            |
| Thread Pool           | `thread_pool.py`               | —                |
| LRU Cache             | `cache.py`                     | —                |

---

## 5. Performance Analysis

### 5.1 Benchmark Setup

- Machine: [Your spec]
- Python: 3.11.x
- OS: [Your OS]
- Test tool: `benchmarks/benchmark.py`

### 5.2 Results

#### Throughput vs Concurrency

| Concurrency | Req/sec | Avg Latency (ms) |
|-------------|---------|------------------|
| 1           | [val]   | [val]            |
| 5           | [val]   | [val]            |
| 10          | [val]   | [val]            |
| 20          | [val]   | [val]            |
| 50          | [val]   | [val]            |

[Insert throughput.png here]

#### Cache ON vs OFF Comparison

| Metric       | Cache ON | Cache OFF | Improvement |
|--------------|----------|-----------|-------------|
| Req/sec      | [val]    | [val]     | [N]×        |
| Avg latency  | [val]ms  | [val]ms   | [N]×        |
| p99 latency  | [val]ms  | [val]ms   | [N]×        |

[Insert cache_comparison.png here]

### 5.3 Analysis

*[Write 2-3 paragraphs analyzing the results, e.g.:]*

The cache delivers a significant speedup because it eliminates filesystem
I/O for repeated requests. The file system call (`open()` + `read()`) takes
approximately [X]ms while a cache hit (dictionary lookup + memcpy) takes
[Y]ms — a [N]× reduction.

Thread pool performance peaks at approximately [N] concurrent connections,
after which latency increases due to OS scheduling overhead. Beyond [M]
concurrent connections, the bounded queue causes 503 responses — the
server correctly enforces backpressure.

---

## 6. Demo Instructions

### Starting the Server

```bash
python server/server.py --port 8080 --threads 50
```

### Live Dashboard Tour

1. Open http://localhost:8080/ (landing page)
2. Open http://localhost:8080/dashboard.html (metrics)
3. Run stress test in another terminal:
   ```bash
   python client/stress_test.py --requests 500 --concurrency 20
   ```
4. Watch the dashboard update in real-time

### Cache Demo

```bash
# Request 1 — cache MISS (file read from disk)
python client/client.py GET /dashboard.html

# Request 2 — cache HIT (served from memory, faster)
python client/client.py GET /dashboard.html

# Clear cache and compare
curl http://localhost:8080/api/cache/clear
python client/client.py GET /dashboard.html
```

---

## 7. Conclusion

NexusHTTP demonstrates that the core functionality of a web server —
accepting TCP connections, parsing HTTP, serving files, and handling
concurrent clients — can be implemented in approximately 1,500 lines of
well-commented Python. The live dashboard makes the system's behaviour
visible and intuitive, showing how caching, threading, and protocol
choices affect real performance metrics.

Key takeaways:
1. HTTP is a text protocol built on TCP — nothing magical
2. Thread pools are essential for concurrent performance
3. Caching dramatically reduces I/O latency (often 10-100×)
4. Backpressure (bounded queues) prevents cascading failures

---

## 8. References

1. RFC 7230 — HTTP/1.1: Message Syntax and Routing
2. RFC 7231 — HTTP/1.1: Semantics and Content
3. RFC 793  — Transmission Control Protocol
4. Python Docs — `socket`, `threading`, `queue`, `collections`
5. OWASP — Path Traversal Attack Prevention
