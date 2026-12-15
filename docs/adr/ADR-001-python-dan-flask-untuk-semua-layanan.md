# ADR-001: Python dan Flask untuk semua layanan

**Status:** Diterima  
**Pemilik:** Anggota A (arsitektur), ditinjau B dan C

## Konteks
Kelas memakai REF2 edisi 1 (Flask). Tiga anggota paling lancar di Python; mata kuliah menilai arsitektur, bukan keragaman bahasa.

## Keputusan
Semua layanan memakai Python 3.12 + Flask 3, dijalankan gunicorn (1 worker, 8 thread).

## Alternatif yang ditolak
Quart (REF2 edisi 2): async lebih efisien untuk I/O, tetapi belum dipakai di kelas. FastAPI: di luar bahan. Campuran bahasa: menambah beban tanpa manfaat bagi tim 3 orang.

## Konsekuensi
Mudah saling membaca kode antarlayanan. Kemampuan polyglot microservices tidak dimanfaatkan. Bila dosen mewajibkan Quart, migrasi per layanan dimungkinkan karena kontrak HTTP tidak berubah.
