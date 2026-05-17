# NexusHTTP — Lightweight Multi-Threaded HTTP Web Server

> A **Computer Networks Mini-Project** demonstrating socket programming,
> HTTP/1.1 protocol implementation, multi-threading, adaptive caching,
> and live performance monitoring.

---

## 🚀 Quick Start

```bash
# 1. Clone / navigate to project
cd project/

# 2. Install optional dependencies
pip install matplotlib requests   # only for benchmarking & graphs

# 3. Start the server
python server/server.py

# 4. Open browser
#    Landing page   → http://localhost:8080/
#    Dashboard      → http://localhost:8080/dashboard.html
#    Architecture   → http://localhost:8080/architecture.html
#    Live Logs      → http://localhost:8080/logs.html
```

---

## 📁 Project Structure

```
project/
│
├── server/                   # Server package
│   ├── server.py             # Main server — TCP accept loop
│   ├── config.py             # Centralised configuration
│   ├── router.py             # URL dispatch + static file serving
│   ├── request_parser.py     # Manual HTTP/1.1 request parser
│   ├── response_builder.py   # Manual HTTP/1.1 response builder
│   ├── cache.py              # Thread-safe LRU cache with TTL
│   ├── logger.py             # Colored terminal + file logger
│   ├── metrics.py            # Real-time performance metrics
│   ├── thread_pool.py        # Fixed-size worker thread pool
│   │
│   ├── static/               # Web root (served by the server)
│   │   ├── index.html        # Landing page
│   │   ├── dashboard.html    # Live metrics dashboard
│   │   ├── architecture.html # Architecture + viva Q&A
│   │   ├── logs.html         # Live log viewer
│   │   └── css/style.css     # Shared stylesheet
│   │
│   └── logs/server.log       # Persistent access log
│
├── client/
│   ├── client.py             # Custom HTTP client (raw sockets)
│   └── stress_test.py        # Concurrent stress tester
│
├── benchmarks/
│   ├── benchmark.py          # Automated benchmark suite
│   ├── graphs/               # Generated PNG charts
│   └── results/              # Raw JSON results
│
├── docs/
│   ├── README.md             # This file
│   ├── architecture.md       # Detailed architecture notes
│   ├── API.md                # API endpoint reference
│   └── REPORT_TEMPLATE.md   # Academic report template
│
└── requirements.txt
```

---

## ⚙️ Server Options

```bash
python server/server.py [options]

Options:
  --host HOST        Bind address (default: 0.0.0.0)
  --port PORT        Bind port    (default: 8080)
  --threads N        Worker thread pool size (default: 50)
  --no-cache         Disable in-memory caching
  --debug            Verbose debug logging
```

---

## 🔌 Client Usage

```bash
# Single request
python client/client.py GET /
python client/client.py GET /dashboard.html
python client/client.py HEAD /api/metrics

# Benchmark mode
python client/client.py GET / --bench 500 --concurrency 20

# Different server
python client/client.py GET / --host 192.168.1.10 --port 9000
```

---

## 📊 Benchmarking

```bash
# Run full benchmark suite (generates graphs)
python benchmarks/benchmark.py

# Quick run
python benchmarks/benchmark.py --quick

# Stress test with cache comparison
python client/stress_test.py --compare-cache --requests 1000 --concurrency 50
```

---

## 🌐 API Endpoints

| Endpoint           | Method | Description                     |
|--------------------|--------|---------------------------------|
| `/`                | GET    | Landing page                    |
| `/dashboard.html`  | GET    | Live metrics dashboard          |
| `/architecture.html` | GET  | Architecture explainer          |
| `/logs.html`       | GET    | Live log viewer                 |
| `/api/metrics`     | GET    | JSON metrics snapshot           |
| `/api/logs`        | GET    | JSON log tail (`?limit=N`)      |
| `/api/cache`       | GET    | JSON cache statistics           |
| `/api/cache/clear` | GET    | Flush cache                     |
| `/api/ping`        | GET    | Health check                    |

---

## 🧠 Computer Networks Concepts

| Concept               | Implementation                              |
|-----------------------|---------------------------------------------|
| TCP Sockets           | `socket.socket(AF_INET, SOCK_STREAM)`       |
| 3-Way Handshake       | OS handles; `accept()` returns ready socket |
| HTTP/1.1 Parsing      | Manual byte-level parsing in `request_parser.py` |
| HTTP Keep-Alive       | Per-connection loop; honours `Connection` header |
| Content Negotiation   | `Accept-Encoding: gzip` → compressed response |
| Thread Pool           | Fixed workers + bounded `queue.Queue`       |
| LRU Cache             | `OrderedDict` with O(1) eviction            |
| Path Traversal        | `os.path.normpath()` + prefix check        |
| SO_REUSEADDR          | `setsockopt(SOL_SOCKET, SO_REUSEADDR, 1)`  |
| Backpressure          | `queue.put_nowait()` → 503 when saturated  |

---

## 📐 Architecture Overview

```
Client (TCP)
    │
    ▼ accept() [Main Thread]
Thread Pool → task queue → worker thread
    │
    ▼ RequestParser.parse()
        ├─ Request Line  (method, path, version)
        ├─ Headers       (name: value)
        └─ Body          (if Content-Length > 0)
    │
    ▼ Router.dispatch()
        ├─ /api/*   → JSON handler
        └─ /*       → static file
                ├─ cache.get(path) [HIT] → return cached bytes
                └─ open(file)     [MISS] → build + cache response
    │
    ▼ ResponseBuilder.build()
        ├─ Status Line
        ├─ Headers (Content-Type, Content-Length, Date, Server)
        └─ Body    (optionally gzip-compressed)
    │
    ▼ conn.sendall(bytes)
```

---

## 🛡️ Security Features

1. **Path Traversal Prevention** — `GET /../etc/passwd` is blocked by
   `os.path.normpath()` + prefix validation.

2. **Header Size Limit** — Headers > 16 KB are rejected (prevents
   header-flooding DoS).

3. **Socket Timeout** — Idle connections are closed after 30s.

4. **Backpressure** — Thread pool queue cap prevents memory exhaustion
   under extreme load.

5. **Method Whitelist** — Only GET, HEAD, POST, PUT, DELETE, OPTIONS
   are accepted; others return 405.

---

## 🔮 Future Enhancements

- [ ] HTTPS/TLS via `ssl` module wrapping the socket
- [ ] HTTP/2 multiplexing (requires binary framing layer)
- [ ] WebSocket upgrade support
- [ ] Range requests (partial content for video streaming)
- [ ] Conditional GET (`If-Modified-Since`, `ETag`)
- [ ] Rate limiting per IP address
- [ ] Access control lists (IP whitelist/blacklist)
- [ ] Prometheus `/metrics` scrape endpoint

---

## 👥 Team / Course Info

- **Course**: Computer Networks
- **Project**: Lightweight Multi-Threaded HTTP Server with Adaptive Caching
- **Stack**: Python 3.11+ · Raw Sockets · Vanilla JavaScript
