"""Membangkitkan data transaksi CONTOH (sintetis) kantin Kampus 3.

Penting: data ini buatan, bukan transaksi nyata. Pola yang ditanam
(mis. menu keju/mozarella lebih sering dipasangkan es jeruk) adalah asumsi
kelompok, sehingga metrik model hanya membuktikan pipeline bekerja,
bukan bahwa rekomendasinya benar untuk pembeli sungguhan. Lihat batasan
di README layanan dan Bab 5.5 laporan.

Pemakaian: python generate_data.py data/transaksi_contoh.csv
"""
from __future__ import annotations

import csv
import random
import sys
from datetime import date, timedelta

GEPREK = {"AG-ORI": 0.34, "AG-BAWANG": 0.2, "AG-MATAH": 0.14, "AG-KEJU": 0.19, "AG-MOZA": 0.13}


def pick(rng, dist):
    r, acc = rng.random(), 0.0
    for k, p in dist.items():
        acc += p
        if r <= acc:
            return k
    return k


def basket(rng, jam: int) -> list[str]:
    items = [pick(rng, GEPREK)]
    if rng.random() < 0.12:  # beli untuk teman
        items.append(pick(rng, GEPREK))
    utama = items[0]
    keju = utama in ("AG-KEJU", "AG-MOZA")
    # minuman
    r = rng.random()
    if keju:
        drink = "ES-JERUK" if r < 0.5 else ("ES-TEH" if r < 0.85 else ("AIR" if r < 0.95 else None))
    elif jam >= 14:
        drink = "ES-TEH" if r < 0.45 else ("ES-JERUK" if r < 0.7 else ("AIR" if r < 0.85 else None))
    else:
        drink = "ES-TEH" if r < 0.6 else ("ES-JERUK" if r < 0.7 else ("AIR" if r < 0.85 else None))
    if drink:
        items.append(drink)
    if utama in ("AG-ORI", "AG-BAWANG") and rng.random() < 0.35:
        items.append("NASI")
    if 11 <= jam <= 13 and rng.random() < 0.28:
        items.append("TAHU-TEMPE")
    if jam < 11 and rng.random() < 0.3:
        items.append("TELUR")
    elif rng.random() < 0.06:
        items.append("TELUR")
    return sorted(set(items))


def main(out: str, n_hari: int = 60, seed: int = 42) -> None:
    rng = random.Random(seed)
    start = date(2026, 9, 1)
    jam_dist = [(8, 0.05), (9, 0.05), (10, 0.07), (11, 0.17), (12, 0.25), (13, 0.17), (14, 0.08), (15, 0.07), (16, 0.05), (17, 0.04)]
    rows, tid = [], 1
    for d in range(n_hari):
        tgl = start + timedelta(days=d)
        if tgl.weekday() == 6:  # Minggu kantin tutup
            continue
        n = rng.randint(15, 25) if tgl.weekday() == 5 else rng.randint(30, 50)
        for _ in range(n):
            r, acc = rng.random(), 0.0
            for jam, p in jam_dist:  # noqa: B007 (jam dipakai setelah loop)
                acc += p
                if r <= acc:
                    break
            rows.append({"transaksi_id": f"T{tid:05d}", "tanggal": tgl.isoformat(), "jam": jam, "items": ";".join(basket(rng, jam))})
            tid += 1
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["transaksi_id", "tanggal", "jam", "items"])
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} transaksi ditulis ke {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/transaksi_contoh.csv")
