# ADR-006: Pustaka common hanya untuk kode teknis

**Status:** Diterima  
**Pemilik:** Anggota A (arsitektur), ditinjau B dan C

## Konteks
Log, trace ID, metrik, dan klien HTTP harus seragam di semua layanan. Pustaka bersama berisi model bisnis adalah gejala distributed monolith.

## Keputusan
common/ hanya berisi observabilitas, klien HTTP tahan gagal, dan akses SQLite. Tidak ada kelas Pesanan, Menu, atau aturan bisnis di dalamnya.

## Alternatif yang ditolak
Salin-tempel kode yang sama ke tiap layanan: rawan perbedaan perilaku. Model data bersama: memaksa rilis serentak.

## Konsekuensi
Perubahan di common memengaruhi semua image; CI menguji common bersama setiap layanan.
