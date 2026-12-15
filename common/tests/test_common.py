import json
import logging

import pytest
import requests

from common import http_client
from common.http_client import CircuitBreaker, CircuitOpenError, UpstreamError, call
from common.observability import JsonFormatter, set_trace_id


class FakeResp:
    def __init__(self, status):
        self.status_code = status


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_circuit_breaker_open_halfopen_close():
    clock = Clock()
    cb = CircuitBreaker("x", failure_threshold=2, reset_timeout=5, clock=clock)
    cb.record_failure()
    assert cb.state == "CLOSED"
    cb.record_failure()
    assert cb.state == "OPEN" and not cb.allow()
    clock.t = 5.1
    assert cb.state == "HALF_OPEN" and cb.allow()
    cb.record_failure()  # percobaan gagal -> kembali OPEN
    assert cb.state == "OPEN"
    clock.t = 11
    cb.record_success()
    assert cb.state == "CLOSED"


def test_retry_with_exponential_backoff(monkeypatch):
    statuses = iter([503, 503, 200])
    monkeypatch.setattr(http_client._session, "request", lambda *a, **k: FakeResp(next(statuses)))
    sleeps = []
    r = call("svc", "GET", "http://x", retries=2, backoff=0.1, sleep=sleeps.append)
    assert r.status_code == 200
    assert len(sleeps) == 2
    assert 0.1 <= sleeps[0] <= 0.2 and 0.2 <= sleeps[1] <= 0.3  # 0.1*2^n + jitter


def test_post_without_idempotency_key_is_not_retried(monkeypatch):
    calls = []

    def fake(*a, **k):
        calls.append(1)
        raise requests.ConnectionError()

    monkeypatch.setattr(http_client._session, "request", fake)
    with pytest.raises(UpstreamError):
        call("svc", "POST", "http://x", retries=3, sleep=lambda s: None)
    assert len(calls) == 1


def test_breaker_rejects_without_network_call(monkeypatch):
    cb = CircuitBreaker("svc", failure_threshold=1)
    monkeypatch.setattr(http_client._session, "request", lambda *a, **k: (_ for _ in ()).throw(requests.Timeout()))
    with pytest.raises(UpstreamError):
        call("svc", "GET", "http://x", retries=0, breaker=cb)
    with pytest.raises(CircuitOpenError):
        call("svc", "GET", "http://x", retries=0, breaker=cb)


def test_trace_id_propagated(monkeypatch):
    seen = {}

    def fake(method, url, **k):
        seen.update(k["headers"])
        return FakeResp(200)

    monkeypatch.setattr(http_client._session, "request", fake)
    set_trace_id("abc123")
    call("svc", "GET", "http://x")
    assert seen["X-Trace-Id"] == "abc123"
    set_trace_id(None)


def test_json_log_format():
    rec = logging.LogRecord("t", logging.INFO, "", 0, "halo", None, None)
    rec.fields = {"pesanan_id": "GK3-1"}
    set_trace_id("tid-1")
    out = json.loads(JsonFormatter("uji").format(rec))
    assert out["service"] == "uji" and out["trace_id"] == "tid-1" and out["pesanan_id"] == "GK3-1"
    set_trace_id(None)
