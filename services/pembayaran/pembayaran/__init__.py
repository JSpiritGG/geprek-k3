"""Layanan Pembayaran (simulasi): Saldo Kantin dan QRIS tiruan, plus refund
sebagai compensating transaction. Tidak memproses uang sungguhan.

Pemilik data: tabel `saldo` dan `pembayaran`.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

from flask import Flask, jsonify, request

from common.db import init_schema, reader, transaction
from common.observability import ApiError, init_observability, log

SCHEMA = """
CREATE TABLE IF NOT EXISTS saldo (
    pelanggan TEXT PRIMARY KEY,
    saldo INTEGER NOT NULL CHECK (saldo >= 0)
);
CREATE TABLE IF NOT EXISTS pembayaran (
    id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL UNIQUE,
    pelanggan TEXT NOT NULL,
    jumlah INTEGER NOT NULL CHECK (jumlah > 0),
    metode TEXT NOT NULL CHECK (metode IN ('SALDO_KANTIN','QRIS')),
    status TEXT NOT NULL CHECK (status IN ('BERHASIL','DITOLAK','DIKEMBALIKAN')),
    alasan TEXT,
    created_at TEXT NOT NULL,
    refunded_at TEXT
);
"""

# Data contoh. "budi" sengaja bersaldo kecil untuk demo pembayaran gagal.
SEED_SALDO = [("andi", 150000), ("sari", 80000), ("budi", 10000)]
QRIS_LIMIT = 200000  # batas simulasi transaksi QRIS kantin


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init_db(path: str) -> None:
    init_schema(path, SCHEMA)
    with transaction(path) as conn:
        if conn.execute("SELECT COUNT(*) FROM saldo").fetchone()[0] == 0:
            conn.executemany("INSERT INTO saldo VALUES (?,?)", SEED_SALDO)


def _view(row) -> dict:
    return {k: row[k] for k in row.keys()}


def create_app(db_path: str | None = None) -> Flask:
    app = Flask(__name__)
    path = db_path or os.environ.get("DB_PATH", "/data/pembayaran.db")
    init_db(path)

    def health():
        try:
            with reader(path) as conn:
                conn.execute("SELECT 1")
            return {"database": "ok"}
        except Exception:
            return {"database": "down"}

    logger, metrics = init_observability(app, "pembayaran", health)

    @app.post("/v1/pembayaran")
    def pay():
        b = request.get_json(silent=True) or {}
        order_id, pelanggan, jumlah, metode = b.get("order_id"), b.get("pelanggan"), b.get("jumlah"), b.get("metode")
        if not order_id or not pelanggan or not isinstance(jumlah, int) or jumlah <= 0 or metode not in ("SALDO_KANTIN", "QRIS"):
            raise ApiError(422, "VALIDASI_GAGAL", "order_id, pelanggan, jumlah (>0), metode (SALDO_KANTIN|QRIS) wajib")

        with transaction(path) as conn:
            existing = conn.execute("SELECT * FROM pembayaran WHERE order_id=?", (order_id,)).fetchone()
            if existing is not None:  # idempoten per order_id
                v = _view(existing)
                return jsonify(v), (402 if v["status"] == "DITOLAK" else 200)

            status, alasan = "BERHASIL", None
            if metode == "SALDO_KANTIN":
                row = conn.execute("SELECT saldo FROM saldo WHERE pelanggan=?", (pelanggan,)).fetchone()
                saldo = row["saldo"] if row else 0
                if saldo < jumlah:
                    status, alasan = "DITOLAK", f"Saldo kantin tidak cukup (saldo {saldo}, tagihan {jumlah})"
                else:
                    conn.execute("UPDATE saldo SET saldo = saldo - ? WHERE pelanggan=?", (jumlah, pelanggan))
            elif jumlah > QRIS_LIMIT:
                status, alasan = "DITOLAK", "Melebihi batas transaksi QRIS simulasi"

            pid = "PAY-" + uuid.uuid4().hex[:10].upper()
            conn.execute("INSERT INTO pembayaran (id,order_id,pelanggan,jumlah,metode,status,alasan,created_at) VALUES (?,?,?,?,?,?,?,?)",
                         (pid, order_id, pelanggan, jumlah, metode, status, alasan, _now()))
            v = _view(conn.execute("SELECT * FROM pembayaran WHERE id=?", (pid,)).fetchone())

        metrics.inc(f"pembayaran_{status.lower()}_total")
        log(logger, "pembayaran_diproses", order_id=order_id, status=status, jumlah=jumlah, metode=metode)
        return jsonify(v), (201 if status == "BERHASIL" else 402)

    def _refund(conn, row) -> dict:
        if row["status"] == "BERHASIL":
            if row["metode"] == "SALDO_KANTIN":
                conn.execute("UPDATE saldo SET saldo = saldo + ? WHERE pelanggan=?", (row["jumlah"], row["pelanggan"]))
            conn.execute("UPDATE pembayaran SET status='DIKEMBALIKAN', refunded_at=? WHERE id=?", (_now(), row["id"]))
            metrics.inc("pembayaran_refund_total")
            log(logger, "kompensasi_refund", order_id=row["order_id"], jumlah=row["jumlah"])
        elif row["status"] == "DITOLAK":
            raise ApiError(409, "TIDAK_BISA_REFUND", "Pembayaran ditolak tidak dapat di-refund")
        return _view(conn.execute("SELECT * FROM pembayaran WHERE id=?", (row["id"],)).fetchone())

    @app.post("/v1/pembayaran/<pid>/refund")
    def refund(pid):
        with transaction(path) as conn:
            row = conn.execute("SELECT * FROM pembayaran WHERE id=?", (pid,)).fetchone()
            if row is None:
                raise ApiError(404, "PEMBAYARAN_TIDAK_DITEMUKAN", "Pembayaran tidak ditemukan")
            return jsonify(_refund(conn, row))

    @app.post("/v1/pembayaran/order/<order_id>/refund")
    def refund_by_order(order_id):
        """Dipakai Saga ketika hasil pembayaran tidak pasti (timeout)."""
        with transaction(path) as conn:
            row = conn.execute("SELECT * FROM pembayaran WHERE order_id=?", (order_id,)).fetchone()
            if row is None:
                return jsonify({"order_id": order_id, "status": "TIDAK_ADA"}), 404
            if row["status"] == "DITOLAK":
                return jsonify(_view(row))
            return jsonify(_refund(conn, row))

    @app.get("/v1/pembayaran/<pid>")
    def detail(pid):
        with reader(path) as conn:
            row = conn.execute("SELECT * FROM pembayaran WHERE id=?", (pid,)).fetchone()
        if row is None:
            raise ApiError(404, "PEMBAYARAN_TIDAK_DITEMUKAN", "Pembayaran tidak ditemukan")
        return jsonify(_view(row))

    @app.get("/v1/saldo/<pelanggan>")
    def saldo(pelanggan):
        with reader(path) as conn:
            row = conn.execute("SELECT saldo FROM saldo WHERE pelanggan=?", (pelanggan,)).fetchone()
        return jsonify({"pelanggan": pelanggan, "saldo": row["saldo"] if row else 0})

    return app
