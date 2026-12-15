"""Klien HTTP antarlayanan dengan timeout, retry + exponential backoff (dengan
jitter), dan circuit breaker. Trace ID diteruskan otomatis.

Aturan retry: GET selalu boleh diulang; POST/PATCH hanya diulang bila
pemanggil mengirim Idempotency-Key, supaya pengulangan tidak menggandakan
efek (misalnya menagih dua kali).
"""
from __future__ import annotations

import random
import threading
import time

import requests

from .observability import TRACE_HEADER, current_trace_id

RETRY_STATUS = (502, 503, 504)


class CircuitOpenError(Exception):
    def __init__(self, name: str):
        super().__init__(f"circuit '{name}' terbuka")
        self.name = name


class UpstreamError(Exception):
    """Upstream gagal dijangkau (timeout, koneksi ditolak, atau 5xx berulang)."""

    def __init__(self, name: str, message: str, status: int | None = None):
        super().__init__(f"{name}: {message}")
        self.name = name
        self.status = status


class CircuitBreaker:
    """CLOSED -> OPEN setelah `failure_threshold` kegagalan beruntun.
    OPEN menolak panggilan selama `reset_timeout` detik, lalu HALF_OPEN
    mengizinkan satu panggilan percobaan."""

    CLOSED, OPEN, HALF_OPEN = "CLOSED", "OPEN", "HALF_OPEN"

    def __init__(self, name: str, failure_threshold: int = 3, reset_timeout: float = 10.0, clock=time.monotonic):
        self.name = name
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self.clock = clock
        self._state = self.CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        with self._lock:
            if self._state == self.OPEN and self.clock() - self._opened_at >= self.reset_timeout:
                self._state = self.HALF_OPEN
            return self._state

    def allow(self) -> bool:
        return self.state != self.OPEN

    def record_success(self) -> None:
        with self._lock:
            self._state = self.CLOSED
            self._failures = 0

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._state == self.HALF_OPEN or self._failures >= self.failure_threshold:
                self._state = self.OPEN
                self._opened_at = self.clock()


_session = requests.Session()


def call(
    name: str,
    method: str,
    url: str,
    *,
    json=None,
    params=None,
    headers: dict | None = None,
    timeout: float = 2.0,
    retries: int = 2,
    backoff: float = 0.1,
    breaker: CircuitBreaker | None = None,
    sleep=time.sleep,
) -> requests.Response:
    """Kembalikan Response untuk status < 500 (termasuk 4xx bisnis).
    Lempar CircuitOpenError atau UpstreamError untuk kegagalan teknis."""
    if breaker is not None and not breaker.allow():
        raise CircuitOpenError(name)

    hdrs = dict(headers or {})
    tid = current_trace_id()
    if tid:
        hdrs.setdefault(TRACE_HEADER, tid)
    idempotent = method.upper() in ("GET", "HEAD", "PUT", "DELETE") or "Idempotency-Key" in hdrs
    attempts = 1 + (retries if idempotent else 0)

    last_err: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = _session.request(method, url, json=json, params=params, headers=hdrs, timeout=timeout)
            if resp.status_code in RETRY_STATUS:
                last_err = UpstreamError(name, f"HTTP {resp.status_code}", resp.status_code)
            else:
                if breaker is not None:
                    breaker.record_success()
                return resp
        except requests.RequestException as exc:  # timeout, koneksi ditolak, dll.
            last_err = UpstreamError(name, type(exc).__name__)
        if attempt < attempts - 1:
            sleep(backoff * (2 ** attempt) + random.uniform(0, backoff))

    if breaker is not None:
        breaker.record_failure()
    assert last_err is not None
    raise last_err
