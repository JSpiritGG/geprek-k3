# Geprek K3 — Pemesanan Ayam Geprek Kantin Kampus 3 (Microservices)

Prototipe UAS *Inovasi Solusi Teknologi berbasis AI* (IF2578603). Monolit pemesanan kantin dipecah
menjadi enam layanan Python/Flask yang berkomunikasi lewat REST (sinkron) dan Redis Streams (asinkron).

| Layanan | Port internal | Tanggung jawab | Data | Pemilik |
|---|---|---|---|---|
| gateway | 8000 → **host 8080** | JWT, peran, perutean, endpoint komposit `/api/v1/beranda`, circuit breaker | — | A |
| katalog | 8000 | Menu, harga, stok, reservasi stok (Saga), adaptor SOAP | `katalog.db` | B |
| pesanan | 8000 | Pesanan, status, orkestrasi Saga, transactional outbox | `pesanan.db` | B |
| pembayaran | 8000 | Simulasi saldo kantin & QRIS, refund | `pembayaran.db` | B |
| notifikasi | 8000 | Konsumen event `geprek.events`, notifikasi via log | `notifikasi.db` | B |
| rekomendasi | 8000 | Rekomendasi menu dari model berversi | `models/rekomendasi-v1.0.0.json` | C |

## Menjalankan

```bash
cp .env.example .env
# isi JWT_SECRET:  python -c "import secrets; print(secrets.token_hex(32))"
docker compose up --build
curl localhost:8080/health/dependencies
```

Tanpa Docker (butuh `redis-server` lokal):

```bash
pip install flask gunicorn requests redis PyJWT
python scripts/run_local.py          # menjalankan semua layanan, log di logs/
python scripts/run_local.py down     # mematikan semua
```

### Akun demo

| Username | Password | Peran | Catatan |
|---|---|---|---|
| andi | geprek-andi-123 | pelanggan | saldo Rp150.000 |
| sari | geprek-sari-123 | pelanggan | saldo Rp80.000 |
| budi | geprek-budi-123 | pelanggan | saldo Rp10.000 (untuk demo pembayaran gagal) |
| bu_rini | dapur-rini-123 | penjual | ubah status pesanan, atur stok |

Hash password ada di `.env.example`; password hanya untuk demo lokal.

### Contoh pemakaian

```bash
TOKEN=$(curl -s -X POST localhost:8080/auth/token -H 'Content-Type: application/json' \
  -d '{"username":"andi","password":"geprek-andi-123"}' | python -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')

curl localhost:8080/api/v1/menu
curl -H "Authorization: Bearer $TOKEN" "localhost:8080/api/v1/beranda?keranjang=AG-KEJU"
curl -X POST localhost:8080/api/v1/pesanan -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"items":[{"menu_id":"AG-KEJU","qty":1},{"menu_id":"ES-JERUK","qty":1}],"level_pedas":3}'
```

## Skrip

| Skrip | Kegunaan |
|---|---|
| `scripts/demo.py` | 5 skenario demo Checkpoint 2 (sukses, bayar ditolak, konfirmasi gagal, penjual, komposit) |
| `scripts/chaos.sh <layanan>` | Matikan satu layanan, cek fungsi lain tetap jalan (`MODE=local` untuk tanpa Docker) |
| `scripts/uji_beban.py` | Uji beban ringan, mencetak p50/p95/p99 |
| `scripts/cek_kontrak.py` | Memastikan rute Flask = dokumen OpenAPI (dijalankan di CI) |

Skenario 3 di `demo.py` butuh `FAULT_INJECTION=1` dan `ALLOW_FAULT_HEADER=1` di `.env`. Kembalikan ke 0 setelah demo.

## Tes dan CI

```bash
pip install -r requirements-dev.txt flask requests redis PyJWT pyyaml
pytest                      # 56 tes
ruff check .
python scripts/cek_kontrak.py
```

CI (`.github/workflows/ci.yml`): lint + cek kontrak → tes matriks per layanan (cakupan ≥75%) → `docker compose build` + smoke test.

## Dokumen

- `docs/openapi/*.v1.yaml` — kontrak API per layanan (gateway = kontrak publik)
- `docs/events/*.json` — JSON Schema event
- `docs/adr/` — 10 catatan keputusan arsitektur
- `docs/bukti/` — hasil uji beban, chaos, circuit breaker, dan trace lintas layanan
- `docs/PEMBAGIAN_TUGAS.md` — pembagian kerja 3 anggota dan aturan Git
- `docs/rapat/` — catatan rapat 2 harian

## Batasan yang disadari

- Pembayaran adalah simulasi; tidak ada uang sungguhan.
- Model rekomendasi dilatih pada data **sintetis** (`services/rekomendasi/data/`); lihat `GET /v1/model` untuk metrik dan batasan.
- SQLite per layanan cocok untuk prototipe, bukan produksi.
- Belum ada HTTPS, rate limit, rotasi kunci JWT, dan pemulihan otomatis Saga yang terputus saat restart.
