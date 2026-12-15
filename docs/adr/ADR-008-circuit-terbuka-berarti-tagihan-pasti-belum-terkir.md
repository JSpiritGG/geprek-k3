# ADR-008: Circuit terbuka berarti tagihan pasti belum terkirim

**Status:** Diterima (ditulis Hari uji ketahanan)  
**Pemilik:** Anggota A (arsitektur), ditinjau B dan C

## Konteks
Uji chaos: setelah circuit Pembayaran terbuka, pesanan tetap butuh ±0,85 detik untuk gagal, karena kompensasi refund mencoba menghubungi layanan yang mati dengan 3 retry.

## Keputusan
Bila panggilan ditolak circuit breaker (CircuitOpenError), permintaan tidak pernah dikirim, jadi refund dilewati dan hanya stok yang dilepas. Bila timeout (hasil tidak pasti), refund dicoba sekali tanpa retry lalu diantrekan.

## Alternatif yang ditolak
Selalu refund saat ragu: aman tetapi memperlambat dan membebani layanan yang sedang mati.

## Konsekuensi
Waktu gagal turun dari 847 ms menjadi 16 ms. Membedakan 'pasti tidak terkirim' dari 'tidak pasti' menjadi aturan tim.
