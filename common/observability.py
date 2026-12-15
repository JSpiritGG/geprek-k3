"""Observabilitas bersama: log JSON terstruktur, trace ID lintas layanan,
endpoint /health dan /metrics, serta format galat yang seragam.

Dipakai oleh semua layanan supaya satu permintaan dapat ditelusuri dari
gateway sampai layanan paling belakang hanya dengan satu trace_id.
"""
from __future__ import annotations

import json
import logging
import sys
import threading
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

from flask import Flask, g, jsonify, request
from werkzeug.exceptions import HTTPException

TRACE_HEADER = "X-Trace-Id"
_trace_id: ContextVar[str | None] = ContextVar("trace_id", default=None)


def current_trace_id() -> str | None:
    return _trace_id.get()


def set_trace_id(value: str | None) -> None:
    _trace_id.set(value)


def new_trace_id() -> str:
    return uuid.uuid4().hex


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str):
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self.service,
            "trace_id": getattr(record, "trace_id", None) or current_trace_id(),
            "msg": record.getMessage(),
        }
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            data.update(extra)
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False, default=str)


def get_logger(service: str) -> logging.Logger:
    logger = logging.getLogger(service)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter(service))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def log(logger: logging.Logger, msg: str, level: int = logging.INFO, **fields) -> None:
    logger.log(level, msg, extra={"fields": fields})


class ApiError(Exception):
    """Galat bisnis yang diubah menjadi respons JSON seragam."""

    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


def error_body(code: str, message: str, details: dict | None = None) -> dict:
    body = {"error": {"code": code, "message": message, "trace_id": current_trace_id()}}
    if details:
        body["error"]["details"] = details
    return body


class Metrics:
    """Metrik sederhana berformat teks Prometheus (tanpa dependensi luar)."""

    BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)

    def __init__(self, service: str):
        self.service = service
        self._lock = threading.Lock()
        self.requests: dict[tuple, int] = {}
        self.hist: dict[str, list[int]] = {}
        self.sum: dict[str, float] = {}
        self.count: dict[str, int] = {}
        self.custom: dict[str, float] = {}

    def observe(self, method: str, endpoint: str, status: int, seconds: float) -> None:
        with self._lock:
            key = (method, endpoint, status)
            self.requests[key] = self.requests.get(key, 0) + 1
            b = self.hist.setdefault(endpoint, [0] * len(self.BUCKETS))
            for i, le in enumerate(self.BUCKETS):
                if seconds <= le:
                    b[i] += 1
            self.sum[endpoint] = self.sum.get(endpoint, 0.0) + seconds
            self.count[endpoint] = self.count.get(endpoint, 0) + 1

    def inc(self, name: str, value: float = 1.0) -> None:
        with self._lock:
            self.custom[name] = self.custom.get(name, 0.0) + value

    def set(self, name: str, value: float) -> None:
        with self._lock:
            self.custom[name] = value

    def render(self) -> str:
        lines = ["# TYPE http_requests_total counter"]
        with self._lock:
            for (m, e, s), v in sorted(self.requests.items()):
                lines.append(f'http_requests_total{{service="{self.service}",method="{m}",endpoint="{e}",status="{s}"}} {v}')
            lines.append("# TYPE http_request_duration_seconds histogram")
            for e, buckets in sorted(self.hist.items()):
                for le, v in zip(self.BUCKETS, buckets, strict=True):
                    lines.append(f'http_request_duration_seconds_bucket{{service="{self.service}",endpoint="{e}",le="{le}"}} {v}')
                lines.append(f'http_request_duration_seconds_bucket{{service="{self.service}",endpoint="{e}",le="+Inf"}} {self.count[e]}')
                lines.append(f'http_request_duration_seconds_sum{{service="{self.service}",endpoint="{e}"}} {self.sum[e]:.6f}')
                lines.append(f'http_request_duration_seconds_count{{service="{self.service}",endpoint="{e}"}} {self.count[e]}')
            for name, v in sorted(self.custom.items()):
                lines.append(f'{name}{{service="{self.service}"}} {v}')
        return "\n".join(lines) + "\n"


def init_observability(app: Flask, service: str, health_checks=None) -> tuple[logging.Logger, Metrics]:
    """Pasang trace ID, log akses JSON, /health, /metrics, dan penanganan galat."""
    logger = get_logger(service)
    metrics = Metrics(service)
    app.extensions["logger"] = logger
    app.extensions["metrics"] = metrics

    @app.before_request
    def _start():
        tid = request.headers.get(TRACE_HEADER) or new_trace_id()
        set_trace_id(tid)
        g.trace_id = tid
        g.t0 = time.perf_counter()

    @app.after_request
    def _finish(resp):
        elapsed = time.perf_counter() - g.get("t0", time.perf_counter())
        endpoint = request.url_rule.rule if request.url_rule else "unmatched"
        resp.headers[TRACE_HEADER] = g.get("trace_id", "")
        if endpoint not in ("/metrics",):
            metrics.observe(request.method, endpoint, resp.status_code, elapsed)
            log(logger, "http_request", method=request.method, path=request.path,
                status=resp.status_code, duration_ms=round(elapsed * 1000, 2))
        return resp

    @app.errorhandler(ApiError)
    def _api_error(err: ApiError):
        return jsonify(error_body(err.code, err.message, err.details)), err.status

    @app.errorhandler(HTTPException)
    def _http_error(err: HTTPException):
        return jsonify(error_body(err.name.upper().replace(" ", "_"), err.description)), err.code

    @app.errorhandler(Exception)
    def _unhandled(err: Exception):
        logger.exception("unhandled_error")
        return jsonify(error_body("INTERNAL_ERROR", "Terjadi galat internal")), 500

    @app.get("/health")
    def _health():
        checks = health_checks() if health_checks else {}
        ok = all(v == "ok" for v in checks.values())
        return jsonify({"status": "ok" if ok else "degraded", "service": service, "checks": checks}), 200 if ok else 503

    @app.get("/metrics")
    def _metrics():
        return metrics.render(), 200, {"Content-Type": "text/plain; version=0.0.4"}

    return logger, metrics
