# ADR-009: Transactional outbox untuk event

**Status:** Diterima  
**Pemilik:** Anggota A (arsitektur), ditinjau B dan C

## Konteks
Bila Pesanan langsung menulis ke Redis setelah commit, event bisa hilang saat Redis mati, dan pesanan bisa gagal hanya karena broker.

## Keputusan
Event disimpan di tabel outbox dalam transaksi yang sama dengan perubahan pesanan. Thread relay memindahkannya ke Redis dan menandai terkirim.

## Alternatif yang ditolak
Publikasi langsung: lebih sederhana, tetapi kehilangan event atau ketergantungan pada broker.

## Konsekuensi
Terbukti: pesanan tetap 201 saat Redis mati, dan event terkirim ≤6 detik setelah Redis hidup. Event bisa terkirim dua kali, sehingga konsumen wajib idempoten.
