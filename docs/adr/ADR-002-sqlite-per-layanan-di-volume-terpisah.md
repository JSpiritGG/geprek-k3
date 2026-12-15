# ADR-002: SQLite per layanan di volume terpisah

**Status:** Diterima  
**Pemilik:** Anggota A (arsitektur), ditinjau B dan C

## Konteks
Setiap layanan wajib memiliki datanya sendiri tanpa kueri lintas basis data (syarat 2). Prototipe harus jalan di laptop mahasiswa.

## Keputusan
Katalog, Pesanan, Pembayaran, dan Notifikasi masing-masing memakai satu berkas SQLite (mode WAL) di volume Docker sendiri. Rekomendasi hanya memegang berkas model.

## Alternatif yang ditolak
Satu PostgreSQL dengan skema per layanan: lebih realistis, tetapi menggoda join lintas skema dan menambah satu kontainer berat. PostgreSQL per layanan: 4 kontainer basis data, berlebihan untuk prototipe.

## Konsekuensi
Tidak bisa diskalakan horizontal (satu penulis per berkas). Jalur keluar: ganti modul common/db.py ke PostgreSQL per layanan tanpa mengubah API.
