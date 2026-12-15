"""API Gateway (Backend for Frontend) untuk aplikasi pemesanan kantin.

Tanggung jawab: satu pintu masuk, autentikasi token (JWT), perutean,
endpoint komposit /api/v1/beranda, serta timeout, retry, dan circuit
breaker ke setiap upstream. Gateway TIDAK berisi logika bisnis
(perhitungan harga, aturan stok, dll.) supaya tidak menjadi "smart pipe".
"""
from __future__ import annotations

import contextvars
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import wraps

import jwt
from flask import Flask, g, jsonify, request
from werkzeug.security import check_password_hash

from common.http_client import CircuitBreaker, CircuitOpenError, UpstreamError, call
from common.observability import ApiError, init_observability, log

FALLBACK_REKOMENDASI = ["ES-TEH", "NASI", "TAHU-TEMPE"]


def create_app(config: dict | None = None) -> Flask:
    app = Flask(__name__)
    cfg = {
        "JWT_SECRET": os.environ.get("JWT_SECRET"),
        "USERS_JSON": os.environ.get("USERS_JSON", "{}"),
        "TOKEN_TTL_MIN": int(os.environ.get("TOKEN_TTL_MIN", "60")),
        "ALLOW_FAULT_HEADER": os.environ.get("ALLOW_FAULT_HEADER") == "1",
        "URLS": {
            "katalog": os.environ.get("KATALOG_URL", "http://katalog:8000"),
            "pesanan": os.environ.get("PESANAN_URL", "http://pesanan:8000"),
            "pembayaran": os.environ.get("PEMBAYARAN_URL", "http://pembayaran:8000"),
            "notifikasi": os.environ.get("NOTIFIKASI_URL", "http://notifikasi:8000"),
            "rekomendasi": os.environ.get("REKOMENDASI_URL", "http://rekomendasi:8000"),
        },
    }
    cfg.update(config or {})
    if not cfg["JWT_SECRET"] or len(cfg["JWT_SECRET"]) < 32 or cfg["JWT_SECRET"].startswith("GANTI"):
        raise RuntimeError("JWT_SECRET wajib diisi lewat environment (minimal 32 karakter)")
    users = json.loads(cfg["USERS_JSON"])
    urls = cfg["URLS"]
    breakers = {name: CircuitBreaker(name, failure_threshold=3, reset_timeout=10) for name in urls}
    pool = ThreadPoolExecutor(max_workers=8)

    logger, metrics = init_observability(app, "gateway")
    app.extensions["breakers"] = breakers

    # ---------- autentikasi ----------
    @app.post("/auth/token")
    def token():
        b = request.get_json(silent=True) or {}
        u = users.get(b.get("username", ""))
        if not u or not check_password_hash(u["password_hash"], b.get("password", "")):
            metrics.inc("auth_gagal_total")
            raise ApiError(401, "KREDENSIAL_SALAH", "Username atau password salah")
        exp = datetime.now(timezone.utc) + timedelta(minutes=cfg["TOKEN_TTL_MIN"])
        tok = jwt.encode({"sub": b["username"], "role": u["role"], "exp": exp}, cfg["JWT_SECRET"], algorithm="HS256")
        return jsonify({"access_token": tok, "token_type": "Bearer", "expires_in": cfg["TOKEN_TTL_MIN"] * 60, "role": u["role"]})

    def auth(*roles, optional=False):
        def deco(fn):
            @wraps(fn)
            def wrapper(*a, **kw):
                h = request.headers.get("Authorization", "")
                g.user = None
                if h.startswith("Bearer "):
                    try:
                        g.user = jwt.decode(h[7:], cfg["JWT_SECRET"], algorithms=["HS256"])
                    except jwt.ExpiredSignatureError:
                        raise ApiError(401, "TOKEN_KEDALUWARSA", "Token sudah kedaluwarsa")
                    except jwt.InvalidTokenError:
                        raise ApiError(401, "TOKEN_TIDAK_VALID", "Token tidak valid")
                if g.user is None and not optional:
                    raise ApiError(401, "BUTUH_LOGIN", "Sertakan header Authorization: Bearer <token>")
                if roles and g.user and g.user["role"] not in roles:
                    raise ApiError(403, "AKSES_DITOLAK", "Peran Anda tidak diizinkan untuk aksi ini")
                return fn(*a, **kw)
            return wrapper
        return deco

    # ---------- proxy ----------
    def upstream(name, method, path, **kw):
        return call(name, method, urls[name] + path, breaker=breakers[name], **kw)

    def forward(name, method, path, **kw):
        try:
            r = upstream(name, method, path, **kw)
        except CircuitOpenError:
            metrics.inc(f"circuit_open_reject_{name}_total")
            raise ApiError(503, "LAYANAN_TIDAK_TERSEDIA", f"Layanan {name} sementara tidak tersedia (circuit terbuka)")
        except UpstreamError as exc:
            raise ApiError(503, "LAYANAN_TIDAK_TERSEDIA", f"Layanan {name} tidak merespons", {"sebab": str(exc)})
        return app.response_class(r.content, status=r.status_code, mimetype="application/json")

    def fault_header():
        v = request.headers.get("X-Simulasi-Gagal")
        return {"X-Simulasi-Gagal": v} if (v and cfg["ALLOW_FAULT_HEADER"]) else {}

    @app.get("/api/v1/menu")
    def menu():
        return forward("katalog", "GET", "/v1/menu", params=request.args, timeout=1.5)

    @app.get("/api/v1/menu/<menu_id>")
    def menu_detail(menu_id):
        return forward("katalog", "GET", f"/v1/menu/{menu_id}", timeout=1.5)

    @app.put("/api/v1/menu/<menu_id>/stok")
    @auth("penjual")
    def set_stok(menu_id):
        return forward("katalog", "PUT", f"/v1/menu/{menu_id}/stok", json=request.get_json(silent=True), timeout=1.5)

    @app.get("/api/v1/rekomendasi")
    @auth(optional=True)
    def rekomendasi():
        return forward("rekomendasi", "GET", "/v1/rekomendasi", params=request.args, timeout=1.0, retries=1)

    @app.post("/api/v1/pesanan")
    @auth("pelanggan")
    def buat_pesanan():
        body = dict(request.get_json(silent=True) or {})
        body["pelanggan"] = g.user["sub"]  # least privilege: pelanggan diambil dari token, bukan dari body
        headers = fault_header()
        if request.headers.get("Idempotency-Key"):
            headers["Idempotency-Key"] = request.headers["Idempotency-Key"]
        # retries=0 kecuali ada Idempotency-Key (diatur di http_client); timeout lebih panjang karena Saga.
        return forward("pesanan", "POST", "/v1/pesanan", json=body, headers=headers, timeout=10.0)

    @app.get("/api/v1/pesanan/<pid>")
    @auth()
    def detail_pesanan(pid):
        resp = forward("pesanan", "GET", f"/v1/pesanan/{pid}", timeout=1.5)
        if resp.status_code == 200 and g.user["role"] != "penjual":
            if json.loads(resp.get_data()).get("pelanggan") != g.user["sub"]:
                raise ApiError(404, "PESANAN_TIDAK_DITEMUKAN", "Pesanan tidak ditemukan")
        return resp

    @app.get("/api/v1/pesanan-saya")
    @auth("pelanggan")
    def pesanan_saya():
        return forward("pesanan", "GET", "/v1/pesanan", params={"pelanggan": g.user["sub"], "aktif": request.args.get("aktif", "0")}, timeout=1.5)

    @app.get("/api/v1/antrean")
    @auth("penjual")
    def antrean():
        return forward("pesanan", "GET", "/v1/pesanan", params={"aktif": "1"}, timeout=1.5)

    @app.patch("/api/v1/pesanan/<pid>/status")
    @auth("penjual")
    def ubah_status(pid):
        return forward("pesanan", "PATCH", f"/v1/pesanan/{pid}/status", json=request.get_json(silent=True), timeout=1.5)

    @app.get("/api/v1/saldo")
    @auth("pelanggan")
    def saldo():
        return forward("pembayaran", "GET", f"/v1/saldo/{g.user['sub']}", timeout=1.5)

    @app.get("/api/v1/notifikasi")
    @auth("pelanggan")
    def notifikasi():
        return forward("notifikasi", "GET", "/v1/notifikasi", params={"pelanggan": g.user["sub"]}, timeout=1.5)

    # ---------- endpoint komposit ----------
    @app.get("/api/v1/beranda")
    @auth("pelanggan")
    def beranda():
        """Satu respons untuk layar beranda: menu tersedia, rekomendasi, dan
        pesanan aktif. Tiga panggilan berjalan paralel (latensi = yang terlama,
        bukan jumlah). Bila satu upstream gagal, bagian itu diganti fallback
        dan dicatat di `degraded`, bukan menggagalkan seluruh layar."""
        user = g.user["sub"]
        keranjang = request.args.get("keranjang", "")
        jam = request.args.get("jam", str(datetime.now().hour))

        def job(name, path, params, timeout, retries=1):
            r = upstream(name, "GET", path, params=params, timeout=timeout, retries=retries)
            if r.status_code != 200:
                raise ValueError(f"{name} HTTP {r.status_code}")
            return r.json()

        tasks = {
            "menu": ("katalog", "/v1/menu", {}, 1.0),
            "rekomendasi": ("rekomendasi", "/v1/rekomendasi", {"keranjang": keranjang, "jam": jam, "k": 5}, 0.8),
            "pesanan_aktif": ("pesanan", "/v1/pesanan", {"pelanggan": user, "aktif": "1"}, 1.0),
        }
        futures = {k: pool.submit(contextvars.copy_context().run, job, *v) for k, v in tasks.items()}
        hasil, degraded = {}, []
        for key, fut in futures.items():
            try:
                hasil[key] = fut.result()
            except (CircuitOpenError, UpstreamError, ValueError) as exc:
                degraded.append(key)
                hasil[key] = None
                log(logger, "komposit_fallback", 30, bagian=key, sebab=str(exc))

        menu_list = hasil["menu"]["data"] if hasil["menu"] else None
        stok = {m["id"]: m for m in (menu_list or [])}
        if hasil["rekomendasi"]:
            rek = hasil["rekomendasi"]["data"]
            sumber = f"model {hasil['rekomendasi'].get('model_version')}"
        else:
            rek = [{"menu_id": m, "skor": None, "alasan": "Rekomendasi standar (layanan AI tidak tersedia)"} for m in FALLBACK_REKOMENDASI]
            sumber = "fallback-statis"
        if stok:  # buang rekomendasi yang stoknya habis, lengkapi nama dan harga
            rek = [dict(r, nama=stok[r["menu_id"]]["nama"], harga=stok[r["menu_id"]]["harga"])
                   for r in rek if r["menu_id"] in stok and stok[r["menu_id"]]["tersedia"]]
        metrics.inc("beranda_degraded_total", 1 if degraded else 0)
        return jsonify({
            "pelanggan": user,
            "menu": [m for m in menu_list if m["tersedia"]] if menu_list is not None else None,
            "rekomendasi": {"sumber": sumber, "data": rek[:3]},
            "pesanan_aktif": hasil["pesanan_aktif"]["data"] if hasil["pesanan_aktif"] else None,
            "degraded": degraded,
        })

    @app.get("/health/dependencies")
    def deps():
        out = {}
        for name, base in urls.items():
            try:
                r = call(name, "GET", base + "/health", timeout=0.8, retries=0)
                out[name] = {"status": "ok" if r.status_code == 200 else "degraded", "circuit": breakers[name].state}
            except (UpstreamError, CircuitOpenError):
                out[name] = {"status": "down", "circuit": breakers[name].state}
        return jsonify(out)

    return app
