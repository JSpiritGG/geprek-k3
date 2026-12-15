"""Akses SQLite milik satu layanan. Setiap layanan memegang berkasnya
sendiri (volume terpisah di Docker), jadi tidak ada kueri lintas basis data.

Koneksi dipakai ulang per thread (bukan dibuka-tutup tiap permintaan).
Temuan uji beban 14 Des 2026 (ADR-011): dengan buka-tutup per permintaan,
throughput Katalog runtuh dari 691 menjadi 166 permintaan/detik saat
konkurensi naik dari 3 ke 10 pengguna.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager

_local = threading.local()


def connect(path: str) -> sqlite3.Connection:
    """Koneksi baru (dipakai untuk inisialisasi skema)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, timeout=5, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _thread_conn(path: str) -> sqlite3.Connection:
    conns = getattr(_local, "conns", None)
    if conns is None:
        conns = _local.conns = {}
    conn = conns.get(path)
    if conn is None:
        conn = conns[path] = connect(path)
    return conn


@contextmanager
def transaction(path: str):
    """Transaksi BEGIN IMMEDIATE supaya pengurangan stok tidak balapan."""
    conn = _thread_conn(path)
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


@contextmanager
def reader(path: str):
    yield _thread_conn(path)


def init_schema(path: str, schema: str) -> None:
    conn = connect(path)
    try:
        conn.executescript(schema)
    finally:
        conn.close()
