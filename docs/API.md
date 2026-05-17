# NexusHTTP — API Reference

All API endpoints return `application/json` with CORS headers (`Access-Control-Allow-Origin: *`).

---

## GET `/api/metrics`

Returns a live snapshot of server performance metrics.

### Response

```json
{
  "uptime":             "00:04:32",
  "uptime_seconds":     272.1,
  "total_requests":     1847,
  "total_errors":       3,
  "active_connections": 2,
  "bytes_sent":         5242880,
  "mb_sent":            5.0,
  "requests_per_sec":   12.4,
  "avg_response_ms":    1.82,
  "p99_response_ms":    8.34,
  "status_counts": {
    "200": 1840,
    "404": 4,
    "500": 3
  },
  "recent_requests": [
    {
      "time":      "10:23:45",
      "method":    "GET",
      "path":      "/dashboard.html",
      "status":    200,
      "ms":        1.23,
      "bytes":     8192,
      "ip":        "127.0.0.1",
      "cache_hit": true
    }
  ],
  "cache": {
    "enabled":    true,
    "hits":       1230,
    "misses":     617,
    "hit_ratio":  66.63,
    "items":      12,
    "max_items":  256,
    "bytes_used": 204800,
    "max_bytes":  52428800,
    "evictions":  0,
    "ttl_seconds": 300
  }
}
```

---

## GET `/api/logs`

Returns recent log entries.

### Query Parameters

| Parameter | Type | Default | Description           |
|-----------|------|---------|-----------------------|
| `limit`   | int  | 200     | Max entries to return |

### Response

```json
{
  "entries": [
    {
      "ts":          "2024-01-15 10:23:45",
      "level":       "INFO",
      "client_ip":   "127.0.0.1",
      "method":      "GET",
      "path":        "/index.html",
      "status":      200,
      "duration_ms": 0.84,
      "bytes_sent":  4096,
      "cache_hit":   true
    }
  ],
  "count": 128
}
```

---

## GET `/api/cache`

Returns cache statistics only.

### Response

```json
{
  "enabled":    true,
  "hits":       1230,
  "misses":     617,
  "hit_ratio":  66.63,
  "items":      12,
  "max_items":  256,
  "bytes_used": 204800,
  "max_bytes":  52428800,
  "evictions":  0,
  "ttl_seconds": 300
}
```

---

## GET `/api/cache/clear`

Flushes all items from the in-memory cache.

### Response

```json
{ "status": "ok", "message": "Cache cleared" }
```

---

## GET `/api/ping`

Health check endpoint.

### Response

```json
{ "pong": true, "ts": 1705312345.678 }
```

---

## Error Responses

All errors return a JSON body for API routes or an HTML body for static file routes.

```json
{ "error": "Not Found", "path": "/missing.html" }
```

| Status | Meaning                                      |
|--------|----------------------------------------------|
| 200    | OK                                            |
| 400    | Bad Request (malformed HTTP)                  |
| 403    | Forbidden (path traversal blocked)            |
| 404    | Not Found                                     |
| 405    | Method Not Allowed                            |
| 500    | Internal Server Error                         |
| 503    | Service Unavailable (thread pool saturated)   |
