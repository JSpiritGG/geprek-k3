# ADR-007: Hasil bisnis Saga tidak memakai kode 502/503/504

**Status:** Diterima (ditulis Hari implementasi)  
**Pemilik:** Anggota A (arsitektur), ditinjau B dan C

## Konteks
Saat demo skenario 3, Pesanan menjawab 502 untuk Saga yang sudah dikompensasi. Klien gateway menganggap 502 sebagai kegagalan infrastruktur: pesan galat menyesatkan dan circuit breaker Pesanan ikut terhitung, padahal Pesanan sehat.

## Keputusan
Saga yang gagal dan sudah dikompensasi menjawab 409. Dependensi yang tidak tersedia menjawab 424 (Failed Dependency). Kode 502/503/504 hanya untuk kegagalan infrastruktur.

## Alternatif yang ditolak
Tetap 502 dan membuat klien HTTP membaca body: mencampur logika bisnis ke klien teknis.

## Konsekuensi
Satu layanan yang dependensinya mati tidak ikut dianggap mati oleh gateway, sehingga kegagalan tidak merambat.
