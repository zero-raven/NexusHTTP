"""
server.py — Main HTTP Server Entry Point
==========================================
Ties together all modules:
  socket  → thread pool  → request parser → router → response

Computer Networks Concepts Demonstrated:
  1. TCP socket creation (socket.socket)
  2. SO_REUSEADDR to avoid TIME_WAIT binding failures
  3. Non-blocking accept() with select() for graceful shutdown
  4. Keep-alive connection loop per client
  5. Thread pool for concurrent request handling

How to run:
  python server.py                   # default port 8080
  python server.py --port 9000       # custom port
  python server.py --no-cache        # disable caching
  python server.py --threads 20      # custom thread pool size
"""

import argparse
import os
import select
import signal
import socket
import sys
import time

# ── Ensure the project root is on the path ────────────────────
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import config
from server.cache import cache
from server.logger import log
from server.metrics import metrics
from server.request_parser import BadRequest, RequestParser
from server.response_builder import error_response
from server.router import Router
from server.thread_pool import ThreadPool


class HTTPServer:
    """
    Lightweight HTTP/1.1 server using raw TCP sockets.

    Architecture:
        ┌─────────────────────────────────────┐
        │  HTTPServer.run()                   │
        │    └─ accept loop                   │
        │         └─ thread_pool.submit()     │
        │              └─ _handle_connection  │
        │                   └─ request loop   │
        │                        ├─ parse     │
        │                        └─ route     │
        └─────────────────────────────────────┘
    """

    def __init__(self, host: str, port: int):
        self.host        = host
        self.port        = port
        self._running    = False
        self._router     = Router()
        self._pool       = ThreadPool(
            size       = config.THREAD_POOL_SIZE,
            queue_size = config.QUEUE_MAX_SIZE,
            handler    = self._handle_connection,
        )
        self._server_sock: socket.socket | None = None

    # ────────────────────────────────────────────────────────
    # LIFECYCLE
    # ────────────────────────────────────────────────────────

    def run(self) -> None:
        """
        Create the listening socket, start the thread pool,
        enter the accept loop.
        """
        self._server_sock = self._create_server_socket()
        self._pool.start()
        self._running = True

        # ── Register signal handlers for graceful shutdown ───
        signal.signal(signal.SIGINT,  self._handle_signal)
        signal.signal(signal.SIGTERM, self._handle_signal)

        self._print_banner()
        log.info(
            f"NexusHTTP server listening on "
            f"http://{self.host}:{self.port}"
        )

        try:
            self._accept_loop()
        except Exception as exc:
            log.critical(f"Server crashed: {exc}")
            raise
        finally:
            self._shutdown()

    def _accept_loop(self) -> None:
        """
        Main accept loop.

        Uses select() with a 1-second timeout so the loop can
        check self._running between accepts and respond to
        SIGINT/SIGTERM without hanging in accept().
        """
        sock = self._server_sock

        while self._running:
            # select() blocks until the socket is readable or timeout
            readable, _, _ = select.select([sock], [], [], 1.0)

            if not readable:
                continue        # Timeout → check _running flag again

            try:
                conn, addr = sock.accept()
            except OSError:
                break           # Socket was closed → exit cleanly

            # Set per-connection read timeout
            conn.settimeout(config.TIMEOUT)

            metrics.connection_open()

            # Push to thread pool (non-blocking)
            accepted = self._pool.submit(conn, addr)
            if not accepted:
                # Pool saturated — close immediately
                try:
                    conn.sendall(
                        error_response(503, "Server overloaded")
                    )
                except OSError:
                    pass
                conn.close()
                metrics.connection_close()

    # ────────────────────────────────────────────────────────
    # CONNECTION HANDLER (runs inside worker thread)
    # ────────────────────────────────────────────────────────

    def _handle_connection(
        self,
        conn: socket.socket,
        addr: tuple[str, int],
    ) -> None:
        """
        Handle one client connection.  Runs in a worker thread.

        Keep-alive loop:
          The HTTP/1.1 spec says connections are persistent by
          default.  We loop — parsing and responding — until:
            a) The client sends "Connection: close"
            b) The socket times out (idle client)
            c) MAX_KEEPALIVE_REQUESTS is reached
            d) The server is shutting down
        """
        client_ip  = addr[0]
        req_count  = 0         # Requests on this connection
        parser     = RequestParser(conn, client_ip)

        try:
            while self._running:
                # ── Parse next request ───────────────────────
                t_start = time.perf_counter()

                try:
                    request = parser.parse()
                except BadRequest as exc:
                    log.warning(f"Bad request from {client_ip}: {exc}")
                    try:
                        conn.sendall(error_response(400, str(exc)))
                    except OSError:
                        pass
                    break
                except socket.timeout:
                    # Idle keep-alive connection timed out — normal
                    break

                if request is None:
                    break      # Client closed connection

                req_count += 1

                # ── Route and build response ─────────────────
                cache_before = cache.hits

                try:
                    response = self._router.dispatch(request)
                except Exception as exc:
                    log.error(
                        f"Router error for {request.method} "
                        f"{request.path}: {exc}"
                    )
                    response = error_response(500, "Internal Server Error")

                cache_hit = (cache.hits > cache_before)

                # ── Send response ────────────────────────────
                duration_ms = (time.perf_counter() - t_start) * 1000
                bytes_sent  = 0
                status      = 200

                # Extract status code from the first line of response
                try:
                    first_line = response[:response.index(b"\r\n")].decode()
                    status     = int(first_line.split()[1])
                except (ValueError, IndexError):
                    pass

                try:
                    conn.sendall(response)
                    bytes_sent = len(response)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    break

                # ── Record metrics & log ─────────────────────
                metrics.record_request(
                    method      = request.method,
                    path        = request.path,
                    status      = status,
                    duration_ms = duration_ms,
                    bytes_sent  = bytes_sent,
                    client_ip   = client_ip,
                    cache_hit   = cache_hit,
                )

                log.log_request(
                    client_ip   = client_ip,
                    method      = request.method,
                    path        = request.path,
                    status      = status,
                    duration_ms = duration_ms,
                    bytes_sent  = bytes_sent,
                    cache_hit   = cache_hit,
                )

                # ── Keep-alive decision ──────────────────────
                if not request.is_keep_alive():
                    break
                if req_count >= config.MAX_KEEPALIVE_REQUESTS:
                    log.debug(
                        f"Max keep-alive requests reached for {client_ip}"
                    )
                    break

        finally:
            try:
                conn.close()
            except OSError:
                pass
            metrics.connection_close()

    # ────────────────────────────────────────────────────────
    # SOCKET SETUP
    # ────────────────────────────────────────────────────────

    def _create_server_socket(self) -> socket.socket:
        """
        Create a TCP socket with:
          SO_REUSEADDR  — avoids "address already in use" after restart
          SO_REUSEPORT  — allows multiple processes to share the port
          Bind + Listen
        """
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

        # Allow re-binding immediately after server restart
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

        # Enable TCP keep-alive at OS level
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)

        sock.bind((self.host, self.port))
        sock.listen(config.BACKLOG)
        log.info(
            f"Socket bound to {self.host}:{self.port} "
            f"(backlog={config.BACKLOG})"
        )
        return sock

    # ────────────────────────────────────────────────────────
    # SHUTDOWN
    # ────────────────────────────────────────────────────────

    def _handle_signal(self, signum, frame) -> None:
        log.info(f"Received signal {signum} — initiating graceful shutdown …")
        self._running = False

    def _shutdown(self) -> None:
        log.info("Shutting down server …")
        if self._server_sock:
            try:
                self._server_sock.close()
            except OSError:
                pass
        self._pool.shutdown()

        # Print final stats
        snap = metrics.snapshot(cache.stats())
        log.info(
            f"Final stats: {snap['total_requests']} requests, "
            f"{snap['mb_sent']} MB sent, "
            f"cache hit ratio {snap['cache']['hit_ratio']}%"
        )
        log.info("Server stopped cleanly.")

    # ────────────────────────────────────────────────────────
    # BANNER
    # ────────────────────────────────────────────────────────

    def _print_banner(self) -> None:
        cyan  = "\033[36m"
        green = "\033[32m"
        bold  = "\033[1m"
        dim   = "\033[2m"
        reset = "\033[0m"

        print(f"""
{cyan}{bold}
  ███╗   ██╗███████╗██╗  ██╗██╗   ██╗███████╗
  ████╗  ██║██╔════╝╚██╗██╔╝██║   ██║██╔════╝
  ██╔██╗ ██║█████╗   ╚███╔╝ ██║   ██║███████╗
  ██║╚██╗██║██╔══╝   ██╔██╗ ██║   ██║╚════██║
  ██║ ╚████║███████╗██╔╝ ██╗╚██████╔╝███████║
  ╚═╝  ╚═══╝╚══════╝╚═╝  ╚═╝ ╚═════╝ ╚══════╝
{reset}
  {bold}NexusHTTP — Lightweight Multi-Threaded Web Server{reset}
  {dim}Computer Networks Mini-Project{reset}

  {green}●{reset} Listening   : http://{self.host}:{self.port}
  {green}●{reset} Dashboard   : http://localhost:{self.port}/dashboard.html
  {green}●{reset} Workers     : {config.THREAD_POOL_SIZE} threads
  {green}●{reset} Cache       : {'enabled' if config.CACHE_ENABLED else 'disabled'} ({config.CACHE_MAX_ITEMS} items / {config.CACHE_MAX_BYTES // 1024 // 1024} MB)
  {green}●{reset} Static root : {config.STATIC_DIR}
  {dim}Press Ctrl+C to stop{reset}
        """)


# ────────────────────────────────────────────────────────────
# CLI
# ────────────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="NexusHTTP — Lightweight Multi-Threaded HTTP Server",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p.add_argument("--host",     default=config.HOST,            help="Bind address")
    p.add_argument("--port",     type=int, default=config.PORT,  help="Bind port")
    p.add_argument("--threads",  type=int, default=config.THREAD_POOL_SIZE, help="Worker threads")
    p.add_argument("--no-cache", action="store_true",            help="Disable caching")
    p.add_argument("--debug",    action="store_true",            help="Verbose debug logging")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()

    # Apply CLI overrides to config
    config.HOST             = args.host
    config.PORT             = args.port
    config.THREAD_POOL_SIZE = args.threads
    if args.no_cache:
        config.CACHE_ENABLED = False

    # Start
    server = HTTPServer(args.host, args.port)
    server.run()
