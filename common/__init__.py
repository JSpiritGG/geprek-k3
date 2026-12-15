"""Pustaka bersama lintas layanan (observabilitas, klien HTTP, akses SQLite).

Catatan desain (lihat ADR-006): pustaka ini hanya berisi kode teknis
lintas-potong, bukan logika bisnis, supaya tidak menjadi sumber
coupling yang memicu distributed monolith.
"""
