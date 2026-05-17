"""
thread_pool.py — Fixed-Size Worker Thread Pool
================================================
A classic producer-consumer pattern implemented with Python's
threading + queue modules.

Computer Networks Concept:
  A single-threaded server blocks on I/O and can only serve one
  client at a time.  A thread-per-request model wastes OS resources.
  A *thread pool* pre-spawns N workers that each block on a shared
  task queue.  When a client connects, the main accept() loop pushes
  the socket onto the queue; a free worker pops it and handles it.
  This gives O(1) thread creation overhead and natural backpressure
  (when the queue is full, new connections are rejected gracefully).

Architecture:
  ┌──────────────────────────────────────────┐
  │  Main Thread                             │
  │    accept()  →  task_queue.put(conn)     │
  └──────────────────────────────────────────┘
              │          (queue)
              ▼
  ┌──────────┬──────────┬──────────┐
  │ Worker 0 │ Worker 1 │ Worker N │  (all blocking on queue.get())
  └──────────┴──────────┴──────────┘
"""

import queue
import threading
import time
from server import config
from server.logger import log


class ThreadPool:
    """
    Fixed-size pool of daemon worker threads sharing a bounded Queue.

    Parameters
    ----------
    size        : int  – number of worker threads
    queue_size  : int  – max pending tasks (backpressure limit)
    handler     : callable(conn, addr) – called per accepted socket
    """

    def __init__(
        self,
        size:       int,
        queue_size: int,
        handler:    callable,
    ):
        self.size      = size
        self.handler   = handler
        self._queue: queue.Queue = queue.Queue(maxsize=queue_size)
        self._workers: list[threading.Thread] = []
        self._shutdown = threading.Event()

        # Track how many workers are currently busy
        self._busy_count = 0
        self._busy_lock  = threading.Lock()

    # ────────────────────────────────────────────────────────
    # LIFECYCLE
    # ────────────────────────────────────────────────────────

    def start(self) -> None:
        """Spawn all worker threads.  Called once at server startup."""
        log.info(f"Starting thread pool with {self.size} workers …")
        for i in range(self.size):
            t = threading.Thread(
                target=self._worker_loop,
                name=f"worker-{i:03d}",
                daemon=True,           # Die with the main process
            )
            t.start()
            self._workers.append(t)
        log.info(f"Thread pool ready — {self.size} workers active")

    def submit(self, conn, addr) -> bool:
        """
        Push a new connection onto the task queue.

        Returns True if accepted, False if the queue is full
        (i.e. server is saturated — caller should close conn).
        """
        try:
            self._queue.put_nowait((conn, addr))
            return True
        except queue.Full:
            log.warning(
                f"Task queue full ({self._queue.maxsize} items) — "
                f"dropping connection from {addr[0]}"
            )
            return False

    def shutdown(self, timeout: float = 5.0) -> None:
        """
        Signal workers to stop and wait for them to drain the queue.
        Uses a sentinel value (None) to wake each blocked worker.
        """
        log.info("Shutting down thread pool …")
        self._shutdown.set()

        # One sentinel per worker so each wakes up
        for _ in self._workers:
            self._queue.put(None)

        deadline = time.time() + timeout
        for t in self._workers:
            remaining = max(0.1, deadline - time.time())
            t.join(timeout=remaining)

        log.info("Thread pool stopped")

    # ────────────────────────────────────────────────────────
    # STATS (exposed to metrics dashboard)
    # ────────────────────────────────────────────────────────

    @property
    def queue_depth(self) -> int:
        return self._queue.qsize()

    @property
    def busy_workers(self) -> int:
        with self._busy_lock:
            return self._busy_count

    @property
    def idle_workers(self) -> int:
        return self.size - self.busy_workers

    # ────────────────────────────────────────────────────────
    # WORKER LOOP
    # ────────────────────────────────────────────────────────

    def _worker_loop(self) -> None:
        """
        Each worker runs this loop indefinitely.
        It blocks on queue.get() which yields the CPU to other threads
        (Python's GIL releases during blocking I/O calls).
        """
        name = threading.current_thread().name

        while not self._shutdown.is_set():
            try:
                task = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue        # Re-check shutdown flag

            if task is None:    # Sentinel → exit
                break

            conn, addr = task

            # ── Mark worker as busy ──────────────────────────
            with self._busy_lock:
                self._busy_count += 1

            try:
                self.handler(conn, addr)
            except Exception as exc:
                log.error(f"[{name}] Unhandled exception in handler: {exc}")
            finally:
                with self._busy_lock:
                    self._busy_count -= 1
                self._queue.task_done()
