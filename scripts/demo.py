"""Skenario demo Checkpoint 2 (10 menit), dijalankan terhadap gateway.

  1. Pesanan sukses (andi)          -> Saga lengkap, notifikasi terkirim
  2. Pembayaran gagal (budi)        -> kompensasi: stok dikembalikan
  3. Konfirmasi stok gagal (sari)   -> kompensasi: refund + stok dikembalikan
     (butuh FAULT_INJECTION=1 dan ALLOW_FAULT_HEADER=1 di .env)
  4. Penjual memproses pesanan      -> event status, notifikasi "siap diambil"
  5. Endpoint komposit /beranda

Pemakaian: python scripts/demo.py [http://localhost:8080]
"""
import json
import sys
import time

import requests

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080"
PW = {"andi": "geprek-andi-123", "budi": "geprek-budi-123", "sari": "geprek-sari-123", "bu_rini": "dapur-rini-123"}


def tok(u):
    r = requests.post(f"{BASE}/auth/token", json={"username": u, "password": PW[u]}, timeout=5)
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def stok(mid):
    return requests.get(f"{BASE}/api/v1/menu/{mid}", timeout=5).json()["stok"]


def saldo(h):
    return requests.get(f"{BASE}/api/v1/saldo", headers=h, timeout=5).json()["saldo"]


def show(title, r):
    print(f"\n=== {title} ===  HTTP {r.status_code}  trace={r.headers.get('X-Trace-Id')}")
    print(json.dumps(r.json(), ensure_ascii=False, indent=1)[:900])
    return r


ORDER = {"items": [{"menu_id": "AG-KEJU", "qty": 1}, {"menu_id": "ES-JERUK", "qty": 1}], "level_pedas": 3, "metode_bayar": "SALDO_KANTIN"}

andi, budi, sari, rini = tok("andi"), tok("budi"), tok("sari"), tok("bu_rini")

s0, a0 = stok("AG-KEJU"), saldo(andi)
r1 = show("1. Pesanan sukses (andi)", requests.post(f"{BASE}/api/v1/pesanan", json=ORDER, headers=andi, timeout=15))
pid = r1.json()["id"]
print(f"stok AG-KEJU {s0} -> {stok('AG-KEJU')}, saldo andi {a0} -> {saldo(andi)}")

s0 = stok("AG-KEJU")
r2 = show("2. Pembayaran ditolak (budi, saldo kurang)", requests.post(f"{BASE}/api/v1/pesanan", json=ORDER, headers=budi, timeout=15))
print(f"stok AG-KEJU {s0} -> {stok('AG-KEJU')} (harus sama: kompensasi lepas stok)")

s0, b0 = stok("AG-KEJU"), saldo(sari)
r3 = show("3. Konfirmasi stok gagal (sari, fault injection)",
          requests.post(f"{BASE}/api/v1/pesanan", json=ORDER, headers={**sari, "X-Simulasi-Gagal": "konfirmasi"}, timeout=15))
print(f"stok AG-KEJU {s0} -> {stok('AG-KEJU')}, saldo sari {b0} -> {saldo(sari)} (harus sama bila fault injection aktif)")

for st in ("DIMASAK", "SIAP_DIAMBIL"):
    show(f"4. Penjual: {st}", requests.patch(f"{BASE}/api/v1/pesanan/{pid}/status", json={"status": st}, headers=rini, timeout=5))

time.sleep(1.5)  # beri waktu relay outbox + konsumen notifikasi
show("Notifikasi andi", requests.get(f"{BASE}/api/v1/notifikasi", headers=andi, timeout=5))
show("5. Endpoint komposit /beranda", requests.get(f"{BASE}/api/v1/beranda?keranjang=AG-ORI", headers=andi, timeout=5))
