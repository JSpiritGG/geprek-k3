# ADR-010: Model AI statistik ringan dalam berkas JSON berversi

**Status:** Diterima  
**Pemilik:** Anggota A (arsitektur), ditinjau B dan C

## Konteks
Butuh layanan AI sederhana yang terpisah, berversi, dan keterbatasannya bisa dijelaskan (syarat 12). Data transaksi nyata belum ada.

## Keputusan
Asosiasi item (confidence) + popularitas per slot waktu, dilatih train.py ke models/rekomendasi-v<versi>.json berisi metrik dan batasan. Model dimuat dari MODEL_PATH.

## Alternatif yang ditolak
scikit-learn (mis. kNN item): image lebih besar, hasil lebih sulit dijelaskan, data terlalu sedikit. Deep learning: berlebihan.

## Konsekuensi
Ringan dan bisa dijelaskan saat tanya jawab. Bias popularitas dan data sintetis menjadi batasan yang dilaporkan.
