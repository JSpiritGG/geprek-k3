import json

import pytest
from werkzeug.security import generate_password_hash

import gateway as gw
from common.http_client import CircuitBreaker, CircuitOpenError, UpstreamError

SECRET = "x" * 40
USERS = {"andi": {"password_hash": generate_password_hash("rahasia-andi"), "role": "pelanggan"},
         "bu_rini": {"password_hash": generate_password_hash("rahasia-rini"), "role": "penjual"}}


class R:
    def __init__(self, status, body):
        self.status_code = status
        self.content = json.dumps(body).encode()
        self._b = body

    def json(self):
        return self._b


class Fake:
    def __init__(self):
        self.down = set()
        self.calls = []

    def __call__(self, name, method, url, json=None, params=None, headers=None, breaker=None, **kw):
        self.calls.append((name, method, url, json, dict(params or {}), headers))
        if breaker is not None and not breaker.allow():
            raise CircuitOpenError(name)
        if name in self.down:
            if breaker is not None:
                breaker.record_failure()
            raise UpstreamError(name, "ConnectionError")
        if name == "katalog":
            return R(200, {"data": [{"id": "AG-ORI", "nama": "Ayam Geprek Original", "harga": 13000, "tersedia": True},
                                    {"id": "ES-TEH", "nama": "Es Teh Manis", "harga": 4000, "tersedia": True},
                                    {"id": "NASI", "nama": "Nasi", "harga": 4000, "tersedia": False}]})
        if name == "rekomendasi":
            return R(200, {"model_version": "1.0.0", "data": [{"menu_id": "NASI", "skor": 0.9, "alasan": "a"},
                                                             {"menu_id": "ES-TEH", "skor": 0.8, "alasan": "b"}]})
        if name == "pesanan" and method == "GET" and url.endswith("/v1/pesanan"):
            return R(200, {"data": [{"id": "P1", "status": "DIMASAK"}]})
        if name == "pesanan" and method == "GET":
            return R(200, {"id": "P9", "pelanggan": "sari"})
        if name == "pesanan" and method == "POST":
            return R(201, {"id": "P2", "pelanggan": json["pelanggan"], "status": "DIBAYAR"})
        return R(200, {})


@pytest.fixture
def env(monkeypatch):
    fake = Fake()
    monkeypatch.setattr(gw, "call", fake)
    app = gw.create_app({"JWT_SECRET": SECRET, "USERS_JSON": json.dumps(USERS)})
    return app.test_client(), fake, app


def login(c, u, p):
    return {"Authorization": "Bearer " + c.post("/auth/token", json={"username": u, "password": p}).get_json()["access_token"]}


def test_requires_secret_from_environment(monkeypatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        gw.create_app({"USERS_JSON": "{}"})


def test_login_wrong_password(env):
    c, _, _ = env
    assert c.post("/auth/token", json={"username": "andi", "password": "salah"}).status_code == 401


def test_menu_is_public_but_order_needs_token(env):
    c, _, _ = env
    assert c.get("/api/v1/menu").status_code == 200
    assert c.post("/api/v1/pesanan", json={}).status_code == 401
    bad = {"Authorization": "Bearer abc.def.ghi"}
    assert c.post("/api/v1/pesanan", json={}, headers=bad).get_json()["error"]["code"] == "TOKEN_TIDAK_VALID"


def test_pelanggan_taken_from_token_not_body(env):
    c, fake, _ = env
    h = login(c, "andi", "rahasia-andi")
    r = c.post("/api/v1/pesanan", json={"pelanggan": "budi", "items": []}, headers=h)
    assert r.status_code == 201 and r.get_json()["pelanggan"] == "andi"


def test_role_enforced(env):
    c, _, _ = env
    h = login(c, "andi", "rahasia-andi")
    assert c.patch("/api/v1/pesanan/P1/status", json={"status": "DIMASAK"}, headers=h).status_code == 403
    hp = login(c, "bu_rini", "rahasia-rini")
    assert c.patch("/api/v1/pesanan/P1/status", json={"status": "DIMASAK"}, headers=hp).status_code == 200


def test_cannot_read_other_customers_order(env):
    c, _, _ = env
    h = login(c, "andi", "rahasia-andi")
    assert c.get("/api/v1/pesanan/P9", headers=h).status_code == 404


def test_composite_beranda(env):
    c, fake, _ = env
    r = c.get("/api/v1/beranda?keranjang=AG-ORI", headers=login(c, "andi", "rahasia-andi")).get_json()
    assert r["degraded"] == []
    assert [m["id"] for m in r["menu"]] == ["AG-ORI", "ES-TEH"]  # NASI habis disembunyikan
    assert [x["menu_id"] for x in r["rekomendasi"]["data"]] == ["ES-TEH"]  # rekomendasi stok habis dibuang
    assert r["pesanan_aktif"][0]["id"] == "P1"
    assert {x[0] for x in fake.calls} == {"katalog", "rekomendasi", "pesanan"}


def test_composite_degrades_when_ai_down(env):
    c, fake, _ = env
    fake.down.add("rekomendasi")
    r = c.get("/api/v1/beranda", headers=login(c, "andi", "rahasia-andi"))
    body = r.get_json()
    assert r.status_code == 200 and body["degraded"] == ["rekomendasi"]
    assert body["rekomendasi"]["sumber"] == "fallback-statis"
    assert body["menu"] is not None


def test_circuit_opens_after_repeated_failures(env):
    c, fake, app = env
    fake.down.add("katalog")
    for _ in range(3):
        assert c.get("/api/v1/menu").status_code == 503
    assert app.extensions["breakers"]["katalog"].state == CircuitBreaker.OPEN
    n = len(fake.calls)
    r = c.get("/api/v1/menu")
    assert r.status_code == 503 and "circuit" in r.get_json()["error"]["message"]
    assert len(fake.calls) == n + 1  # ditolak oleh breaker, bukan diteruskan ke jaringan


def test_fault_header_blocked_by_default(env):
    c, fake, _ = env
    c.post("/api/v1/pesanan", json={"items": []}, headers={**login(c, "andi", "rahasia-andi"), "X-Simulasi-Gagal": "konfirmasi"})
    assert "X-Simulasi-Gagal" not in fake.calls[-1][5]
