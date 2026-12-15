# ADR-011: Koneksi SQLite dipakai ulang per thread

**Status:** Diterima (ditulis setelah uji beban Docker, 14 Desember 2026)
**Pemilik:** Anggota B (layanan bisnis), ditinjau C

## Konteks
Uji beban di Docker Desktop: `GET /v1/menu` langsung ke Katalog menghasilkan 691 permintaan/detik
(p50 4,2 ms) dengan 3 pengguna serentak, tetapi hanya 166 permintaan/detik (p50 60,1 ms) dengan 10 pengguna.
Throughput runtuh sekitar 4 kali saat konkurensi naik. Penyebab yang dicurigai: `common/db.py` membuka dan
menutup koneksi SQLite (beserta `PRAGMA journal_mode=WAL`) di setiap permintaan, sehingga thread saling
menunggu kunci berkas dan masuk ke busy-handler SQLite yang tidur bertahap.

## Keputusan
Setiap thread memakai ulang satu koneksi per berkas basis data (`threading.local`). PRAGMA hanya dijalankan
sekali saat koneksi dibuat. API `transaction()` dan `reader()` tidak berubah.

## Alternatif yang ditolak
Menambah worker/thread gunicorn: memperbanyak pihak yang berebut kunci. Pindah ke PostgreSQL: benar untuk
produksi, berlebihan untuk memperbaiki satu pola akses.

## Konsekuensi
Di lingkungan pengembangan (2 inti), throughput Katalog dengan 10 pengguna naik dari 753 menjadi
1.323 permintaan/detik (p50 12,5 → 6,3 ms). Di Docker hanya membantu sebagian: 3 pengguna 691 → 804, 10 pengguna
166 → 201 permintaan/detik. Keruntuhan ~4 kali tetap ada, jadi buka-tutup koneksi bukan penyebab utama (investigasi berlanjut).
Koneksi hidup selama thread hidup; tidak boleh ada transaksi bersarang pada thread yang sama.
