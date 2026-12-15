"""Model rekomendasi ringan: asosiasi item (co-occurrence / confidence) yang
dipadukan dengan popularitas per slot waktu. Tanpa dependensi ML berat
supaya image kecil dan perilakunya mudah dijelaskan saat tanya jawab.

skor(b | keranjang, jam) = 0.7 * max_a confidence(a -> b) + 0.3 * popularitas_slot(b)
Keranjang kosong -> murni popularitas slot waktu (fallback cold start).
"""
from __future__ import annotations

import csv
import hashlib
import json
import random
from collections import Counter, defaultdict
from datetime import datetime, timezone

W_ASOSIASI, W_POPULER = 0.7, 0.3
MIN_SUPPORT_PAIR = 5  # pasangan yang muncul < 5 kali dianggap noise


def slot(jam: int) -> str:
    return "pagi" if jam < 11 else ("siang" if jam < 14 else "sore")


def load_transactions(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [{"tanggal": r["tanggal"], "jam": int(r["jam"]), "items": r["items"].split(";")} for r in csv.DictReader(fh)]


def fit(transactions: list[dict]) -> dict:
    item_count: Counter = Counter()
    pair_count: Counter = Counter()
    slot_count: dict[str, Counter] = defaultdict(Counter)
    for t in transactions:
        items = set(t["items"])
        item_count.update(items)
        slot_count[slot(t["jam"])].update(items)
        for a in items:
            for b in items:
                if a != b:
                    pair_count[(a, b)] += 1
    asosiasi: dict[str, dict[str, float]] = defaultdict(dict)
    for (a, b), c in pair_count.items():
        if c >= MIN_SUPPORT_PAIR:
            asosiasi[a][b] = round(c / item_count[a], 4)
    popularitas = {}
    for s, cnt in slot_count.items():
        top = max(cnt.values())
        popularitas[s] = {k: round(v / top, 4) for k, v in cnt.items()}
    return {"asosiasi": dict(asosiasi), "popularitas": popularitas}


def recommend(model: dict, keranjang: list[str], jam: int, k: int = 3, exclude: set[str] | None = None) -> list[dict]:
    pop = model["popularitas"].get(slot(jam), {})
    ban = set(keranjang) | (exclude or set())
    hasil = []
    for item, p in pop.items():
        if item in ban:
            continue
        best_conf, best_src = 0.0, None
        for a in keranjang:
            c = model["asosiasi"].get(a, {}).get(item, 0.0)
            if c > best_conf:
                best_conf, best_src = c, a
        if keranjang:
            skor = W_ASOSIASI * best_conf + W_POPULER * p
        else:
            skor = p
        if best_src:
            alasan = f"{round(best_conf * 100)}% pembeli {best_src} juga membeli menu ini"
        else:
            alasan = f"Populer pada slot {slot(jam)}"
        hasil.append({"menu_id": item, "skor": round(skor, 4), "alasan": alasan})
    hasil.sort(key=lambda x: (-x["skor"], x["menu_id"]))
    return hasil[:k]


def hit_rate(model: dict, transactions: list[dict], k: int = 3, seed: int = 7, use_baseline: bool = False) -> float:
    """Leave-one-out: sembunyikan satu item dari keranjang (>=2 item), cek apakah
    item itu muncul di top-k rekomendasi dari sisa keranjang."""
    rng = random.Random(seed)
    hits = total = 0
    overall = Counter()
    for s in model["popularitas"].values():
        overall.update(s)
    for t in transactions:
        if len(t["items"]) < 2:
            continue
        items = list(t["items"])
        hidden = rng.choice(items)
        rest = [i for i in items if i != hidden]
        if use_baseline:
            top = [i for i, _ in overall.most_common() if i not in rest][:k]
        else:
            top = [r["menu_id"] for r in recommend(model, rest, t["jam"], k)]
        hits += hidden in top
        total += 1
    return round(hits / total, 4) if total else 0.0


def train(csv_path: str, version: str) -> dict:
    data = load_transactions(csv_path)
    data.sort(key=lambda t: (t["tanggal"], t["jam"]))
    cut = int(len(data) * 0.8)  # split berbasis waktu, bukan acak, agar tidak bocor dari masa depan
    train_set, test_set = data[:cut], data[cut:]
    m = fit(train_set)
    metrics = {
        "hit_rate_at_3": hit_rate(m, test_set),
        "baseline_populer_hit_rate_at_3": hit_rate(m, test_set, use_baseline=True),
        "n_train": len(train_set), "n_test": len(test_set),
    }
    final = fit(data)  # model rilis dilatih ulang pada seluruh data
    with open(csv_path, "rb") as fh:
        sha = hashlib.sha256(fh.read()).hexdigest()
    return {
        "version": version,
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "algoritma": "asosiasi item (confidence) + popularitas per slot waktu",
        "bobot": {"asosiasi": W_ASOSIASI, "popularitas": W_POPULER},
        "data": {"file": csv_path.split("/")[-1], "sha256": sha, "n_transaksi": len(data),
                 "rentang": [data[0]["tanggal"], data[-1]["tanggal"]], "jenis": "SINTETIS"},
        "metrics": metrics,
        "batasan": [
            "Dilatih pada data sintetis; akurasi pada pembeli nyata belum terbukti.",
            "Tidak personal: semua pengguna dengan keranjang dan jam sama mendapat hasil sama.",
            "Menu baru tidak akan direkomendasikan sampai muncul di data latih (cold start item).",
            "Tidak mengetahui stok; penyaringan stok dilakukan gateway.",
            "Asosiasi bukan kausalitas; pola bisa berubah saat ada promo atau ganti semester.",
        ],
        **final,
    }


def save(model: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(model, fh, ensure_ascii=False, indent=1)
