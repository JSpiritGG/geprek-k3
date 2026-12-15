"""Layanan Notifikasi: mengonsumsi event dari Redis Streams (consumer group)
lalu "mengirim" pemberitahuan. Pengiriman disimulasikan lewat log JSON dan
disimpan di basis data sendiri agar bisa dilihat lewat API.

Konsumen idempoten berdasarkan event_id, sehingga pengiriman ulang dari
broker (at-least-once) tidak menghasilkan notifikasi ganda.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone

from flask import Flask, jsonify, request

from common.db import init_schema, reader, transaction
from common.observability import init_observability, log, set_trace_id

SCHEMA = """
CREATE TABLE IF NOT EXISTS notifikasi (
    event_id TEXT PRIMARY KEY,
    pelanggan TEXT,
    pesanan_id TEXT,
    jenis TEXT NOT NULL,
    pesan TEXT NOT NULL,
    kanal TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

STREAM = "geprek.events"
GROUP = "notifikasi"

STATUS_TEKS = {
    "DIMASAK": "sedang digeprek dan dimasak",
    "SIAP_DIAMBIL": "SIAP DIAMBIL di kantin Kampus 3. Tunjukkan kode pesanan ke penjual",
    "SELESAI": "selesai. Terima kasih, sampai jumpa lagi",
}


def render_message(event: dict) -> str | None:
    """Ubah event menjadi teks pemberitahuan. Event tak dikenal diabaikan
    (tolerant reader): menambah jenis event baru tidak mematahkan layanan ini."""
    t, d = event.get("type"), event.get("data", {})
    pid = d.get("pesanan_id", "?")
    if t == "pesanan.dibuat":
        return f"Pesanan {pid} diterima dan sedang diproses."
    if t == "pesanan.dibayar":
        return f"Pembayaran pesanan {pid} sebesar Rp{d.get('total', 0):,} berhasil. Pesananmu masuk antrean dapur.".replace(",", ".")
    if t == "pesanan.gagal":
        return f"Pesanan {pid} gagal: {d.get('alasan', 'tanpa keterangan')}. Tidak ada dana yang terpotong."
    if t == "pesanan.status_berubah":
        teks = STATUS_TEKS.get(d.get("status"))
        return f"Pesanan {pid} {teks}." if teks else None
    return None


class Notifier:
    def __init__(self, db_path: str, logger, metrics, kanal: str = "LOG"):
        self.path, self.logger, self.metrics, self.kanal = db_path, logger, metrics, kanal

    def handle(self, event: dict) -> bool:
        """Proses satu event. Kembalikan True bila notifikasi baru dibuat."""
        set_trace_id(event.get("trace_id"))
        pesan = render_message(event)
        if pesan is None:
            return False
        d = event.get("data", {})
        with transaction(self.path) as conn:
            if conn.execute("SELECT 1 FROM notifikasi WHERE event_id=?", (event["event_id"],)).fetchone():
                return False  # duplikat
            conn.execute("INSERT INTO notifikasi VALUES (?,?,?,?,?,?,?)",
                         (event["event_id"], d.get("pelanggan"), d.get("pesanan_id"), event["type"], pesan, self.kanal,
                          datetime.now(timezone.utc).isoformat(timespec="seconds")))
        self.metrics.inc("notifikasi_terkirim_total")
        log(self.logger, "notifikasi_terkirim", kanal=self.kanal, pelanggan=d.get("pelanggan"), pesanan_id=d.get("pesanan_id"), pesan=pesan)
        return True


class StreamConsumer(threading.Thread):
    def __init__(self, redis_url: str, notifier: Notifier, logger, consumer_name: str = "notifikasi-1"):
        super().__init__(daemon=True, name="stream-consumer")
        import redis

        self.r = redis.Redis.from_url(redis_url, socket_timeout=5, socket_connect_timeout=2)
        self.notifier, self.logger, self.name_ = notifier, logger, consumer_name
        self.alive = False
        self.stop_event = threading.Event()

    def _ensure_group(self):
        try:
            self.r.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
        except Exception as exc:  # BUSYGROUP = grup sudah ada
            if "BUSYGROUP" not in str(exc):
                raise

    def run(self):
        while not self.stop_event.is_set():
            try:
                self._ensure_group()
                self.alive = True
                # pertama ambil pesan yang tertunda (belum di-ack) milik konsumen ini, lalu pesan baru
                for start in ("0", ">"):
                    while not self.stop_event.is_set():
                        resp = self.r.xreadgroup(GROUP, self.name_, {STREAM: start}, count=20, block=2000)
                        if not resp or not resp[0][1]:
                            if start == "0":
                                break
                            continue
                        for msg_id, fields in resp[0][1]:
                            raw = fields.get(b"event") or fields.get("event")
                            try:
                                self.notifier.handle(json.loads(raw))
                            except Exception:
                                self.logger.exception("gagal_memproses_event")
                            self.r.xack(STREAM, GROUP, msg_id)
            except Exception as exc:
                if self.alive:
                    log(self.logger, "broker_terputus", 30, error=type(exc).__name__)
                self.alive = False
                self.stop_event.wait(2.0)


def create_app(db_path: str | None = None, start_consumer: bool | None = None) -> Flask:
    app = Flask(__name__)
    path = db_path or os.environ.get("DB_PATH", "/data/notifikasi.db")
    init_schema(path, SCHEMA)
    consumer_box: dict = {}

    def health():
        checks = {}
        try:
            with reader(path) as conn:
                conn.execute("SELECT 1")
            checks["database"] = "ok"
        except Exception:
            checks["database"] = "down"
        if "c" in consumer_box:
            checks["broker"] = "ok" if consumer_box["c"].alive else "down"
        return checks

    logger, metrics = init_observability(app, "notifikasi", health)
    notifier = Notifier(path, logger, metrics, os.environ.get("KANAL_NOTIFIKASI", "LOG"))
    app.extensions["notifier"] = notifier

    if start_consumer is None:
        start_consumer = os.environ.get("START_CONSUMER", "1") == "1"
    if start_consumer:
        c = StreamConsumer(os.environ.get("REDIS_URL", "redis://redis:6379/0"), notifier, logger)
        c.start()
        consumer_box["c"] = c

    @app.get("/v1/notifikasi")
    def daftar():
        pelanggan = request.args.get("pelanggan")
        with reader(path) as conn:
            if pelanggan:
                rows = conn.execute("SELECT * FROM notifikasi WHERE pelanggan=? ORDER BY created_at DESC, rowid DESC LIMIT 50", (pelanggan,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM notifikasi ORDER BY created_at DESC, rowid DESC LIMIT 50").fetchall()
        return jsonify({"data": [dict(r) for r in rows]})

    return app
