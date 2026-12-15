# Pembagian kerja 3 anggota

Versi lengkap (beserta jadwal harian H1–H21) ada di Lampiran B laporan. Ringkasan untuk repositori:

| | Anggota A — Arsitektur & integrasi | Anggota B — Layanan bisnis | Anggota C — AI & operasi |
|---|---|---|---|
| Memimpin | Tahap 1 (H1–H7) | Tahap 2 (H8–H14) | Tahap 3 (H15–H21) |
| Kode | `services/gateway/`, `common/http_client.py`, `services/pesanan/pesanan/saga.py`, `docs/openapi/`, `docs/events/`, `scripts/cek_kontrak.py` | `services/katalog/`, `services/pesanan/` (selain saga.py), `services/pembayaran/`, `services/notifikasi/` + tes | `services/rekomendasi/`, `common/observability.py`, `docker/`, `docker-compose.yml`, `.github/`, `scripts/run_local.py`, `uji_beban.py`, `chaos.sh` |
| Bab laporan | 3, 4 | 2, 5 | 1, 6 |
| Storytelling | Slide 4–6 (keputusan) | Slide 1–3 (konteks) | Slide 7–10 (risiko, kegagalan, metrik) |
| Peninjau PR utama untuk | B | C | A |

## Aturan Git

1. `main` diproteksi: hanya lewat PR, minimal 1 persetujuan peninjau utama, CI hijau.
2. Cabang: `<anggota>/<layanan>-<topik>`, contoh `b/katalog-reservasi`, `c/rekomendasi-train`.
3. Satu PR = satu topik, idealnya < 400 baris.
4. Pesan commit: `<layanan>: <apa yang berubah>`.
5. Rapat 15 menit tiap 2 hari; catatan di `docs/rapat/YYYY-MM-DD.md` memakai `docs/rapat/_template.md`.
6. Rotasi pemahaman H13 dan H19: setiap anggota menjelaskan layanan milik anggota lain selama 5 menit.

## Urutan PR yang disarankan (supaya riwayat commit mencerminkan kerja masing-masing)

| Urutan | PR | Pembuat | Peninjau |
|---|---|---|---|
| 1 | Kerangka repo, `common/observability.py`, `common/db.py`, Dockerfile | C | A |
| 2 | `common/http_client.py` + `common/tests` | A | C |
| 3 | Katalog + SOAP + tes | B | C |
| 4 | Pembayaran + tes | B | C |
| 5 | Rekomendasi: data, `train.py`, model, layanan, tes | C | A |
| 6 | Pesanan (tanpa Saga) + outbox + tes | B | C |
| 7 | `saga.py` + tes Saga | A | B |
| 8 | Notifikasi + tes | B | C |
| 9 | Gateway + tes | A | B |
| 10 | OpenAPI, event schema, `cek_kontrak.py` | A | B |
| 11 | docker-compose, CI, `run_local.py`, skrip uji | C | A |
| 12 | ADR, bukti uji, README | A, B, C | bergiliran |
