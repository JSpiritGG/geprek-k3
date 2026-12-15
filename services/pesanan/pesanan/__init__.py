"""Layanan Pesanan: membuat pesanan, mengelola status, dan mengorkestrasi Saga
pesanan -> reservasi stok -> pembayaran -> konfirmasi stok.

Pemilik data: tabel `pesanan`, `pesanan_item`, `saga_log`, `outbox`,
dan `kompensasi_tertunda`. Event keluar lewat pola transactional outbox
sehingga pesanan tetap bisa dibuat walau broker (Redis) sedang mati.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone

from flask import Flask, jsonify, request

from common.db import init_schema, reader, transaction
from common.http_client import CircuitBreaker
from common.observability import ApiError, current_trace_id, init_observability, log

from .saga import SagaOrchestrator

SCHEMA = """
CREATE TABLE IF NOT EXISTS pesanan (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    pelanggan TEXT NOT NULL,
    status TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    metode_bayar TEXT NOT NULL,
    level_pedas INTEGER NOT NULL DEFAULT 0,
    catatan TEXT,
    payment_id TEXT,
    alasan_gagal TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pesanan_item (
    pesanan_id TEXT NOT NULL REFERENCES pesanan(id),
    menu_id TEXT NOT NULL,
    qty INTEGER NOT NULL,
    harga INTEGER,
    PRIMARY KEY (pesanan_id, menu_id)
);
CREATE TABLE IF NOT EXISTS saga_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pesanan_id TEXT NOT NULL,
    langkah TEXT NOT NULL,
    hasil TEXT NOT NULL,
    keterangan TEXT,
    ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    type TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    published_at TEXT
);
CREATE TABLE IF NOT EXISTS kompensasi_tertunda (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pesanan_id TEXT NOT NULL,
    aksi TEXT NOT NULL,
    target TEXT NOT NULL,
    percobaan INTEGER NOT NULL DEFAULT 0,
    selesai INTEGER NOT NULL DEFAULT 0
);
"""

# Transisi status yang sah setelah pembayaran berhasil (diubah oleh penjual).
TRANSISI = {"DIBAYAR": {"DIMASAK"}, "DIMASAK": {"SIAP_DIAMBIL"}, "SIAP_DIAMBIL": {"SELESAI"}}
STATUS_AKTIF = ("DIBUAT", "STOK_DIRESERVASI", "DIBAYAR", "DIMASAK", "SIAP_DIAMBIL")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def emit(conn, event_type: str, data: dict) -> None:
    """Simpan event di outbox dalam transaksi yang sama dengan perubahan data."""
    event = {"event_id": uuid.uuid4().hex, "type": event_type, "version": 1,
             "occurred_at": now(), "trace_id": current_trace_id(), "data": data}
    conn.execute("INSERT INTO outbox (event_id,type,payload,created_at) VALUES (?,?,?,?)",
                 (event["event_id"], event_type, json.dumps(event), event["occurred_at"]))


def pesanan_view(conn, pid: str) -> dict | None:
    row = conn.execute("SELECT * FROM pesanan WHERE id=?", (pid,)).fetchone()
    if row is None:
        return None
    items = conn.execute("SELECT menu_id, qty, harga FROM pesanan_item WHERE pesanan_id=? ORDER BY menu_id", (pid,)).fetchall()
    v = {k: row[k] for k in row.keys() if k != "idempotency_key"}
    v["items"] = [dict(i) for i in items]
    return v


class RedisPublisher:
    STREAM = "geprek.events"

    def __init__(self, url: str):
        import redis  # impor lambat supaya tes unit tidak butuh Redis

        self.client = redis.Redis.from_url(url, socket_timeout=1, socket_connect_timeout=1)

    def publish(self, event_json: str) -> None:
        self.client.xadd(self.STREAM, {"event": event_json}, maxlen=10000, approximate=True)


class OutboxRelay(threading.Thread):
    """Memindahkan event dari outbox ke broker, dan mengulang kompensasi tertunda."""

    def __init__(self, path, publisher, saga: SagaOrchestrator, logger, metrics, interval=0.5):
        super().__init__(daemon=True, name="outbox-relay")
        self.path, self.publisher, self.saga = path, publisher, saga
        self.logger, self.metrics, self.interval = logger, metrics, interval
        self.stop_event = threading.Event()
        self.broker_ok = True

    def relay_once(self) -> int:
        with reader(self.path) as conn:
            rows = conn.execute("SELECT id, payload FROM outbox WHERE published_at IS NULL ORDER BY id LIMIT 50").fetchall()
        sent = 0
        for row in rows:
            try:
                self.publisher.publish(row["payload"])
            except Exception as exc:
                if self.broker_ok:
                    log(self.logger, "broker_tidak_tersedia", 30, error=type(exc).__name__)
                self.broker_ok = False
                break
            with transaction(self.path) as conn:
                conn.execute("UPDATE outbox SET published_at=? WHERE id=?", (now(), row["id"]))
            sent += 1
        if sent and not self.broker_ok:
            log(self.logger, "broker_pulih", terkirim=sent)
        if sent:
            self.broker_ok = True
        with reader(self.path) as conn:
            pending = conn.execute("SELECT COUNT(*) FROM outbox WHERE published_at IS NULL").fetchone()[0]
        self.metrics.set("outbox_pending", pending)
        return sent

    def run(self):
        tick = 0
        while not self.stop_event.is_set():
            try:
                self.relay_once()
                tick += 1
                if tick % 10 == 0:
                    self.saga.retry_pending_compensations()
            except Exception:
                self.logger.exception("outbox_relay_error")
            self.stop_event.wait(self.interval if self.broker_ok else 2.0)


def create_app(db_path: str | None = None, publisher=None, start_relay: bool | None = None) -> Flask:
    app = Flask(__name__)
    path = db_path or os.environ.get("DB_PATH", "/data/pesanan.db")
    init_schema(path, SCHEMA)

    def health():
        try:
            with reader(path) as conn:
                conn.execute("SELECT 1")
            return {"database": "ok"}
        except Exception:
            return {"database": "down"}

    logger, metrics = init_observability(app, "pesanan", health)
    breakers = {
        "katalog": CircuitBreaker("katalog", failure_threshold=3, reset_timeout=10),
        "pembayaran": CircuitBreaker("pembayaran", failure_threshold=3, reset_timeout=10),
    }
    saga = SagaOrchestrator(
        db_path=path,
        katalog_url=os.environ.get("KATALOG_URL", "http://katalog:8000"),
        pembayaran_url=os.environ.get("PEMBAYARAN_URL", "http://pembayaran:8000"),
        breakers=breakers, logger=logger, metrics=metrics, emit=emit, now=now,
    )
    app.extensions["saga"] = saga

    if start_relay is None:
        start_relay = os.environ.get("START_RELAY", "1") == "1"
    if start_relay:
        pub = publisher or RedisPublisher(os.environ.get("REDIS_URL", "redis://redis:6379/0"))
        relay = OutboxRelay(path, pub, saga, logger, metrics)
        relay.start()
        app.extensions["relay"] = relay

    @app.post("/v1/pesanan")
    def buat_pesanan():
        b = request.get_json(silent=True) or {}
        pelanggan, items = b.get("pelanggan"), b.get("items")
        metode = b.get("metode_bayar", "SALDO_KANTIN")
        level = b.get("level_pedas", 0)
        if not pelanggan or not isinstance(items, list) or not items:
            raise ApiError(422, "VALIDASI_GAGAL", "pelanggan dan items wajib diisi")
        if not isinstance(level, int) or not 0 <= level <= 5:
            raise ApiError(422, "VALIDASI_GAGAL", "level_pedas harus 0-5")
        if metode not in ("SALDO_KANTIN", "QRIS"):
            raise ApiError(422, "VALIDASI_GAGAL", "metode_bayar harus SALDO_KANTIN atau QRIS")
        for it in items:
            if not isinstance(it, dict) or not isinstance(it.get("menu_id"), str) or not isinstance(it.get("qty"), int) or not 1 <= it["qty"] <= 20:
                raise ApiError(422, "VALIDASI_GAGAL", "setiap item butuh menu_id dan qty 1-20")

        idem = request.headers.get("Idempotency-Key")
        if idem:
            with reader(path) as conn:
                row = conn.execute("SELECT id FROM pesanan WHERE idempotency_key=?", (idem,)).fetchone()
                if row:
                    return jsonify(pesanan_view(conn, row["id"])), 200

        pid = "GK3-" + datetime.now().strftime("%y%m%d") + "-" + uuid.uuid4().hex[:6].upper()
        merged: dict[str, int] = {}
        for it in items:
            merged[it["menu_id"]] = merged.get(it["menu_id"], 0) + it["qty"]
        with transaction(path) as conn:
            conn.execute("INSERT INTO pesanan (id,idempotency_key,pelanggan,status,metode_bayar,level_pedas,catatan,created_at,updated_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?)",
                         (pid, idem, pelanggan, "DIBUAT", metode, level, (b.get("catatan") or "")[:200], now(), now()))
            conn.executemany("INSERT INTO pesanan_item (pesanan_id,menu_id,qty) VALUES (?,?,?)", [(pid, m, q) for m, q in merged.items()])
            emit(conn, "pesanan.dibuat", {"pesanan_id": pid, "pelanggan": pelanggan})
        log(logger, "pesanan_dibuat", pesanan_id=pid, pelanggan=pelanggan)

        fault = request.headers.get("X-Simulasi-Gagal")
        result = saga.run(pid, pelanggan, merged, metode, fault_header=fault)
        with reader(path) as conn:
            view = pesanan_view(conn, pid)
        if result.ok:
            return jsonify(view), 201
        raise ApiError(result.http_status, result.code, result.message, {"pesanan": view})

    @app.get("/v1/pesanan/<pid>")
    def detail(pid):
        with reader(path) as conn:
            v = pesanan_view(conn, pid)
        if v is None:
            raise ApiError(404, "PESANAN_TIDAK_DITEMUKAN", "Pesanan tidak ditemukan")
        return jsonify(v)

    @app.get("/v1/pesanan")
    def daftar():
        pelanggan = request.args.get("pelanggan")
        aktif = request.args.get("aktif") == "1"
        sql, args = "SELECT id FROM pesanan WHERE 1=1", []
        if pelanggan:
            sql += " AND pelanggan=?"
            args.append(pelanggan)
        if aktif:
            sql += f" AND status IN ({','.join('?' * len(STATUS_AKTIF))})"
            args.extend(STATUS_AKTIF)
        sql += " ORDER BY created_at DESC LIMIT 50"
        with reader(path) as conn:
            ids = [r["id"] for r in conn.execute(sql, args).fetchall()]
            data = [pesanan_view(conn, i) for i in ids]
        return jsonify({"data": data})

    @app.patch("/v1/pesanan/<pid>/status")
    def ubah_status(pid):
        baru = (request.get_json(silent=True) or {}).get("status")
        with transaction(path) as conn:
            row = conn.execute("SELECT status, pelanggan FROM pesanan WHERE id=?", (pid,)).fetchone()
            if row is None:
                raise ApiError(404, "PESANAN_TIDAK_DITEMUKAN", "Pesanan tidak ditemukan")
            if baru not in TRANSISI.get(row["status"], set()):
                raise ApiError(409, "TRANSISI_TIDAK_SAH", f"Tidak bisa mengubah {row['status']} menjadi {baru}")
            conn.execute("UPDATE pesanan SET status=?, updated_at=? WHERE id=?", (baru, now(), pid))
            emit(conn, "pesanan.status_berubah", {"pesanan_id": pid, "pelanggan": row["pelanggan"], "status_lama": row["status"], "status": baru})
            v = pesanan_view(conn, pid)
        log(logger, "status_pesanan_berubah", pesanan_id=pid, status=baru)
        return jsonify(v)

    @app.get("/v1/pesanan/<pid>/saga")
    def saga_log(pid):
        with reader(path) as conn:
            rows = conn.execute("SELECT langkah, hasil, keterangan, ts FROM saga_log WHERE pesanan_id=? ORDER BY id", (pid,)).fetchall()
        return jsonify({"pesanan_id": pid, "langkah": [dict(r) for r in rows]})

    return app
