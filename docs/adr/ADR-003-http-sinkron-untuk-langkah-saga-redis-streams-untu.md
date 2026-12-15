# ADR-003: HTTP sinkron untuk langkah Saga, Redis Streams untuk event

**Status:** Diterima  
**Pemilik:** Anggota A (arsitektur), ditinjau B dan C

## Konteks
Langkah Saga butuh jawaban segera (stok ada? bayar berhasil?). Notifikasi cukup tahu bahwa sesuatu terjadi, dan tidak boleh menggagalkan pesanan.

## Keputusan
Langkah Saga lewat REST + Idempotency-Key. Event lewat Redis Streams dengan consumer group 'notifikasi' (at-least-once, ack eksplisit).

## Alternatif yang ditolak
RabbitMQ: fitur routing lebih kaya, tetapi beban operasional dan kurva belajar lebih besar. Redis Pub/Sub: pesan hilang bila konsumen sedang mati, sehingga gagal di uji ketahanan.

## Konsekuensi
Konsumen harus idempoten (event_id). Redis menjadi dependensi operasional; ketergantungan Pesanan padanya dihapus oleh ADR-009.
