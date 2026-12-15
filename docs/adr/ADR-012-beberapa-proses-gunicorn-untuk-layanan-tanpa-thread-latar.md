# ADR-012: Beberapa proses gunicorn untuk layanan tanpa thread latar

**Status:** Diterima (ditulis setelah investigasi uji beban Docker, 14 Desember 2026)
**Pemilik:** Anggota C (operasi), ditinjau A dan B

## Konteks
Katalog (1 proses x 8 thread) di Docker Desktop dengan 16 inti: 804 rps pada 3 pengguna, 458 pada 5,
203 pada 8, lalu datar ~205 pada 9-10 pengguna. ADR-011 hanya memperbaiki sebagian.
Dua uji pembeda:
- Dua proses generator beban (5 + 5 pengguna) bersamaan: total 208 rps. Jadi yang jenuh adalah Katalog,
  bukan generator beban.
- Katalog dikunci ke 1 inti fisik (`docker update --cpuset-cpus 0`): 1.091 rps, p50 8,5 ms pada 10 pengguna,
  5,4 kali lebih cepat daripada saat bebas memakai 16 inti.
Kesimpulan: banyak thread Python dalam SATU proses saling berebut GIL lintas inti (GIL convoy).
Catatan: `docker update --cpus 1` bukan uji yang sah untuk ini, karena membatasi jatah waktu CPU,
bukan jumlah inti, dan memicu throttling (p99 170 ms).

## Keputusan
Jumlah proses dan thread gunicorn dibaca dari environment (`GUNICORN_WORKERS`, `GUNICORN_THREADS`).
Katalog, Pembayaran, Rekomendasi, dan Gateway memakai 4 proses x 2 thread (slot serentak tetap 8).
Pesanan dan Notifikasi tetap 1 proses x 8 thread, karena relay outbox dan konsumen event hanya boleh
berjalan sekali.

## Alternatif yang ditolak
Mengunci kontainer ke 1 inti (`cpuset`): cepat, tetapi bergantung pada mesin dan membuang inti lain.
Python free-threaded (3.13t): belum matang untuk Flask/gunicorn. Bahasa lain: melanggar ADR-001.

## Konsekuensi
SQLite WAL aman dipakai banyak proses; seeding data awal aman karena memakai BEGIN IMMEDIATE.
State circuit breaker di Gateway kini per proses: perlu sampai 4 x 3 kegagalan sebelum semua proses
membuka circuit (demo circuit breaker Pesanan tidak terpengaruh karena Pesanan tetap 1 proses).
Pesanan dan Notifikasi masih rentan GIL convoy pada beban tinggi; jalur keluarnya memisahkan relay/
konsumen menjadi proses tersendiri.
Hasil di Docker: [isi setelah diukur ulang].
