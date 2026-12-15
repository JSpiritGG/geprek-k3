# ADR-005: Gateway BFF tipis buatan sendiri dengan JWT HS256

**Status:** Diterima  
**Pemilik:** Anggota A (arsitektur), ditinjau B dan C

## Konteks
Butuh satu pintu masuk, autentikasi token, dan endpoint komposit (syarat 6 dan 7). Kubernetes dan service mesh di luar cakupan.

## Keputusan
Gateway Flask yang hanya melakukan autentikasi, otorisasi peran, perutean, endpoint /beranda, dan circuit breaker per upstream. Pelanggan diambil dari token, bukan dari body.

## Alternatif yang ditolak
Kong atau Nginx: perutean bagus, tetapi endpoint komposit tetap butuh kode. Gateway berisi logika bisnis: mengulang masalah ESB.

## Konsekuensi
Rahasia JWT tunggal (HS256) di .env. Belum ada rotasi kunci, rate limit, atau HTTPS (dicatat di register risiko).
