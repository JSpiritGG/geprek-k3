"""Layanan Rekomendasi AI: memuat model berversi dari berkas dan melayani
rekomendasi menu tambahan berdasarkan isi keranjang dan jam pemesanan.

Pemilik data: berkas model (models/rekomendasi-v*.json). Layanan ini tidak
memanggil layanan lain, jadi kegagalannya tidak merambat ke alur pesanan.
"""
from __future__ import annotations

import json
import os
from datetime import datetime

from flask import Flask, jsonify, request

from common.observability import ApiError, init_observability

from .model import recommend

DEFAULT_MODEL = os.path.join(os.path.dirname(os.path.dirname(__file__)), "models", "rekomendasi-v1.0.0.json")


def create_app(model_path: str | None = None) -> Flask:
    app = Flask(__name__)
    path = model_path or os.environ.get("MODEL_PATH", DEFAULT_MODEL)
    with open(path, encoding="utf-8") as fh:
        model = json.load(fh)

    logger, metrics = init_observability(app, "rekomendasi", lambda: {"model": "ok" if model.get("popularitas") else "down"})
    metrics.set("model_loaded_info", 1)

    @app.get("/v1/rekomendasi")
    def rekomendasi():
        raw = request.args.get("keranjang", "")
        keranjang = [x.strip() for x in raw.split(",") if x.strip()]
        try:
            jam = int(request.args.get("jam", datetime.now().hour))
            k = int(request.args.get("k", 3))
        except ValueError:
            raise ApiError(422, "VALIDASI_GAGAL", "jam dan k harus bilangan bulat")
        if not 0 <= jam <= 23 or not 1 <= k <= 10:
            raise ApiError(422, "VALIDASI_GAGAL", "jam 0-23 dan k 1-10")
        exclude = {x for x in request.args.get("kecuali", "").split(",") if x}
        hasil = recommend(model, keranjang, jam, k, exclude)
        metrics.inc("rekomendasi_dilayani_total")
        return jsonify({"model_version": model["version"], "keranjang": keranjang, "jam": jam, "data": hasil})

    @app.get("/v1/model")
    def info():
        return jsonify({k: model[k] for k in ("version", "trained_at", "algoritma", "bobot", "data", "metrics", "batasan")})

    return app
