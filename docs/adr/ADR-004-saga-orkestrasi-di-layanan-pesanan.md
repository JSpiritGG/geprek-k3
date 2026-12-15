# ADR-004: Saga orkestrasi di layanan Pesanan

**Status:** Diterima  
**Pemilik:** Anggota A (arsitektur), ditinjau B dan C

## Konteks
Alur pesanan → stok → bayar perlu kompensasi terbalik bila satu langkah gagal (syarat 5).

## Keputusan
Pesanan menjadi orkestrator: memanggil Katalog dan Pembayaran secara berurutan, mencatat setiap langkah di saga_log, dan menjalankan kompensasi terbalik.

## Alternatif yang ditolak
Koreografi murni lewat event: tidak ada pusat, tetapi alur tersebar di tiga layanan sehingga sulit ditelusuri dan diuji oleh tim kecil.

## Konsekuensi
Alur mudah dibaca di satu berkas (saga.py) dan mudah diuji. Pesanan mengenal API Katalog dan Pembayaran (coupling yang disadari).
