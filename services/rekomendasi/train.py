"""Latih model rekomendasi dan simpan sebagai berkas berversi.

Pemakaian: python train.py data/transaksi_contoh.csv 1.0.0
Menghasilkan models/rekomendasi-v<versi>.json. Berkas lama tidak ditimpa,
sehingga rollback cukup dengan mengganti MODEL_PATH.
"""
import json
import os
import sys

from rekomendasi.model import save, train

csv_path = sys.argv[1] if len(sys.argv) > 1 else "data/transaksi_contoh.csv"
version = sys.argv[2] if len(sys.argv) > 2 else "1.0.0"
out = f"models/rekomendasi-v{version}.json"
if os.path.exists(out):
    sys.exit(f"{out} sudah ada; naikkan nomor versi.")
model = train(csv_path, version)
save(model, out)
print(json.dumps({"model": out, "metrics": model["metrics"]}, indent=1))
