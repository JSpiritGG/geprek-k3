"""Layanan Katalog: menu ayam geprek, harga, stok, dan reservasi stok untuk Saga.

Pemilik data: tabel `menu` dan `reservasi` di basis data katalog.
Layanan lain hanya membaca harga/stok lewat API ini (bukan lewat basis data).
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from flask import Flask, jsonify, request

from common.db import init_schema, reader, transaction
from common.observability import ApiError, init_observability, log

from .soap import register_soap

SEED_MENU = [
    # id, nama, kategori, harga (Rp), stok awal
    ("AG-ORI", "Ayam Geprek Original", "geprek", 13000, 40),
    ("AG-BAWANG", "Ayam Geprek Sambal Bawang", "geprek", 14000, 30),
    ("AG-MATAH", "Ayam Geprek Sambal Matah", "geprek", 15000, 20),
    ("AG-KEJU", "Ayam Geprek Keju", "geprek", 16000, 25),
    ("AG-MOZA", "Ayam Geprek Mozarella", "geprek", 19000, 15),
    ("NASI", "Nasi Putih Tambah", "tambahan", 4000, 60),
    ("TELUR", "Telur Dadar", "tambahan", 5000, 30),
    ("TAHU-TEMPE", "Tahu Tempe Goreng", "tambahan", 4000, 40),
    ("ES-TEH", "Es Teh Manis", "minuman", 4000, 80),
    ("ES-JERUK", "Es Jeruk", "minuman", 6000, 50),
    ("AIR", "Air Mineral", "minuman", 4000, 50),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS menu (
    id TEXT PRIMARY KEY,
    nama TEXT NOT NULL,
    kategori TEXT NOT NULL,
    harga INTEGER NOT NULL CHECK (harga >= 0),
    stok INTEGER NOT NULL CHECK (stok >= 0),
    aktif INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS reservasi (
    order_id TEXT NOT NULL,
    menu_id TEXT NOT NULL REFERENCES menu(id),
    qty INTEGER NOT NULL CHECK (qty > 0),
    harga INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('RESERVED','CONFIRMED','RELEASED')),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (order_id, menu_id)
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init_db(path: str) -> None:
    init_schema(path, SCHEMA)
    with transaction(path) as conn:
        if conn.execute("SELECT COUNT(*) FROM menu").fetchone()[0] == 0:
            conn.executemany("INSERT INTO menu (id,nama,kategori,harga,stok) VALUES (?,?,?,?,?)", SEED_MENU)


def _menu_dict(row) -> dict:
    return {"id": row["id"], "nama": row["nama"], "kategori": row["kategori"],
            "harga": row["harga"], "stok": row["stok"], "tersedia": bool(row["aktif"]) and row["stok"] > 0}


def get_menu(path: str, menu_id: str):
    with reader(path) as conn:
        return conn.execute("SELECT * FROM menu WHERE id=?", (menu_id,)).fetchone()


def _reservation_view(conn, order_id: str) -> dict | None:
    rows = conn.execute("SELECT * FROM reservasi WHERE order_id=? ORDER BY menu_id", (order_id,)).fetchall()
    if not rows:
        return None
    items = [{"menu_id": r["menu_id"], "qty": r["qty"], "harga": r["harga"], "subtotal": r["qty"] * r["harga"]} for r in rows]
    return {"order_id": order_id, "status": rows[0]["status"], "items": items, "total": sum(i["subtotal"] for i in items)}


def create_app(db_path: str | None = None) -> Flask:
    app = Flask(__name__)
    path = db_path or os.environ.get("DB_PATH", "/data/katalog.db")
    fault_injection = os.environ.get("FAULT_INJECTION") == "1"
    init_db(path)

    def health():
        try:
            with reader(path) as conn:
                conn.execute("SELECT 1")
            return {"database": "ok"}
        except Exception:
            return {"database": "down"}

    logger, metrics = init_observability(app, "katalog", health)

    @app.get("/v1/menu")
    def list_menu():
        kategori = request.args.get("kategori")
        with reader(path) as conn:
            if kategori:
                rows = conn.execute("SELECT * FROM menu WHERE kategori=? ORDER BY kategori,harga", (kategori,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM menu ORDER BY kategori,harga").fetchall()
        return jsonify({"data": [_menu_dict(r) for r in rows]})

    @app.get("/v1/menu/<menu_id>")
    def detail_menu(menu_id):
        row = get_menu(path, menu_id)
        if row is None:
            raise ApiError(404, "MENU_TIDAK_DITEMUKAN", f"Menu {menu_id} tidak ditemukan")
        return jsonify(_menu_dict(row))

    @app.put("/v1/menu/<menu_id>/stok")
    def set_stok(menu_id):
        body = request.get_json(silent=True) or {}
        stok = body.get("stok")
        if not isinstance(stok, int) or stok < 0:
            raise ApiError(422, "VALIDASI_GAGAL", "stok harus bilangan bulat >= 0")
        with transaction(path) as conn:
            cur = conn.execute("UPDATE menu SET stok=? WHERE id=?", (stok, menu_id))
            if cur.rowcount == 0:
                raise ApiError(404, "MENU_TIDAK_DITEMUKAN", f"Menu {menu_id} tidak ditemukan")
            row = conn.execute("SELECT * FROM menu WHERE id=?", (menu_id,)).fetchone()
        log(logger, "stok_diperbarui", menu_id=menu_id, stok=stok)
        return jsonify(_menu_dict(row))

    # ---------- Reservasi stok (langkah Saga) ----------
    @app.post("/v1/reservasi")
    def reserve():
        body = request.get_json(silent=True) or {}
        order_id = body.get("order_id")
        items = body.get("items")
        if not order_id or not isinstance(items, list) or not items:
            raise ApiError(422, "VALIDASI_GAGAL", "order_id dan items wajib diisi")
        merged: dict[str, int] = {}
        for it in items:
            mid, qty = it.get("menu_id"), it.get("qty")
            if not isinstance(mid, str) or not isinstance(qty, int) or qty <= 0 or qty > 20:
                raise ApiError(422, "VALIDASI_GAGAL", "setiap item butuh menu_id dan qty 1-20")
            merged[mid] = merged.get(mid, 0) + qty

        with transaction(path) as conn:
            existing = _reservation_view(conn, order_id)
            if existing is not None:  # idempoten: retry dari Pesanan tidak menggandakan reservasi
                return jsonify(existing), 200
            kurang = []
            for mid, qty in merged.items():
                row = conn.execute("SELECT * FROM menu WHERE id=?", (mid,)).fetchone()
                if row is None or not row["aktif"]:
                    raise ApiError(404, "MENU_TIDAK_DITEMUKAN", f"Menu {mid} tidak ditemukan")
                if row["stok"] < qty:
                    kurang.append({"menu_id": mid, "diminta": qty, "tersedia": row["stok"]})
            if kurang:
                raise ApiError(409, "STOK_TIDAK_CUKUP", "Stok tidak mencukupi", {"items": kurang})
            for mid, qty in merged.items():
                harga = conn.execute("SELECT harga FROM menu WHERE id=?", (mid,)).fetchone()["harga"]
                conn.execute("UPDATE menu SET stok = stok - ? WHERE id=?", (qty, mid))
                conn.execute("INSERT INTO reservasi VALUES (?,?,?,?, 'RESERVED', ?)", (order_id, mid, qty, harga, _now()))
            view = _reservation_view(conn, order_id)
        metrics.inc("stok_reservasi_total")
        log(logger, "stok_direservasi", order_id=order_id, total=view["total"])
        return jsonify(view), 201

    @app.post("/v1/reservasi/<order_id>/konfirmasi")
    def confirm(order_id):
        if fault_injection and request.headers.get("X-Simulasi-Gagal") == "konfirmasi":
            raise ApiError(500, "SIMULASI_GAGAL", "Kegagalan konfirmasi disimulasikan")
        with transaction(path) as conn:
            view = _reservation_view(conn, order_id)
            if view is None:
                raise ApiError(404, "RESERVASI_TIDAK_DITEMUKAN", "Reservasi tidak ditemukan")
            if view["status"] == "RELEASED":
                raise ApiError(409, "RESERVASI_SUDAH_DIBATALKAN", "Reservasi sudah dilepas")
            conn.execute("UPDATE reservasi SET status='CONFIRMED', updated_at=? WHERE order_id=?", (_now(), order_id))
            view = _reservation_view(conn, order_id)
        return jsonify(view)

    @app.post("/v1/reservasi/<order_id>/batal")
    def release(order_id):
        """Compensating transaction: kembalikan stok. Idempoten."""
        with transaction(path) as conn:
            view = _reservation_view(conn, order_id)
            if view is None:
                return jsonify({"order_id": order_id, "status": "RELEASED", "items": [], "total": 0})
            if view["status"] == "RESERVED":
                for it in view["items"]:
                    conn.execute("UPDATE menu SET stok = stok + ? WHERE id=?", (it["qty"], it["menu_id"]))
                conn.execute("UPDATE reservasi SET status='RELEASED', updated_at=? WHERE order_id=?", (_now(), order_id))
                metrics.inc("stok_kompensasi_total")
                log(logger, "kompensasi_stok_dilepas", order_id=order_id)
            elif view["status"] == "CONFIRMED":
                raise ApiError(409, "RESERVASI_SUDAH_DIKONFIRMASI", "Reservasi terkonfirmasi tidak dapat dilepas")
            view = _reservation_view(conn, order_id)
        return jsonify(view)

    register_soap(app, path)
    return app
