"""Tes Saga dengan upstream tiruan: Katalog dan Pembayaran diganti fungsi
yang merekam panggilan, sehingga skenario gagal dapat diatur per tes."""
import json

import pytest

import pesanan.saga as saga_mod
from common.db import reader
from common.http_client import UpstreamError
from pesanan import create_app


class R:
    def __init__(self, status, body=None):
        self.status_code, self._b = status, body or {}

    def json(self):
        return self._b


class FakeUpstream:
    def __init__(self):
        self.calls = []
        self.pay_status = 201
        self.reserve_status = 201
        self.confirm_status = 200
        self.katalog_down = False
        self.pembayaran_down = False

    def __call__(self, name, method, url, json=None, headers=None, **kw):
        path = url.split(":8000", 1)[1]
        self.calls.append((method, path))
        if name == "katalog" and self.katalog_down:
            raise UpstreamError("katalog", "ConnectionError")
        if name == "pembayaran" and self.pembayaran_down and path == "/v1/pembayaran":
            raise UpstreamError("pembayaran", "ReadTimeout")
        if path == "/v1/reservasi":
            total = sum(i["qty"] * 13000 for i in json["items"])
            return R(self.reserve_status, {"order_id": json["order_id"], "status": "RESERVED", "total": total,
                                           "items": [dict(i, harga=13000) for i in json["items"]], "field_baru": "diabaikan"})
        if path.endswith("/konfirmasi"):
            return R(self.confirm_status)
        if path.endswith("/batal"):
            return R(200, {"status": "RELEASED"})
        if path == "/v1/pembayaran":
            if self.pay_status == 402:
                return R(402, {"status": "DITOLAK", "alasan": "Saldo kantin tidak cukup"})
            return R(self.pay_status, {"id": "PAY-1", "status": "BERHASIL"})
        if path.endswith("/refund"):
            return R(200, {"status": "DIKEMBALIKAN"})
        raise AssertionError(path)


@pytest.fixture
def env(tmp_path, monkeypatch):
    fake = FakeUpstream()
    monkeypatch.setattr(saga_mod, "call", fake)
    monkeypatch.setenv("KATALOG_URL", "http://katalog:8000")
    monkeypatch.setenv("PEMBAYARAN_URL", "http://pembayaran:8000")
    db = str(tmp_path / "ps.db")
    app = create_app(db, start_relay=False)
    return app.test_client(), fake, db


ORDER = {"pelanggan": "andi", "items": [{"menu_id": "AG-ORI", "qty": 1}, {"menu_id": "AG-ORI", "qty": 1}], "level_pedas": 3}


def events(db):
    with reader(db) as conn:
        return [json.loads(r["payload"])["type"] for r in conn.execute("SELECT payload FROM outbox ORDER BY id")]


def test_saga_success(env):
    c, fake, db = env
    r = c.post("/v1/pesanan", json=ORDER)
    assert r.status_code == 201
    body = r.get_json()
    assert body["status"] == "DIBAYAR" and body["total"] == 26000 and body["payment_id"] == "PAY-1"
    assert body["items"] == [{"menu_id": "AG-ORI", "qty": 2, "harga": 13000}]  # item digabung
    assert [p for _, p in fake.calls] == ["/v1/reservasi", "/v1/pembayaran", f"/v1/reservasi/{body['id']}/konfirmasi"]
    assert events(db) == ["pesanan.dibuat", "pesanan.dibayar"]


def test_payment_rejected_releases_stock(env):
    c, fake, db = env
    fake.pay_status = 402
    r = c.post("/v1/pesanan", json=ORDER)
    assert r.status_code == 402
    err = r.get_json()["error"]
    assert err["code"] == "PEMBAYARAN_DITOLAK" and err["details"]["pesanan"]["status"] == "GAGAL"
    pid = err["details"]["pesanan"]["id"]
    assert ("POST", f"/v1/reservasi/{pid}/batal") in fake.calls
    assert not any(p.endswith("/refund") for _, p in fake.calls)
    assert events(db) == ["pesanan.dibuat", "pesanan.gagal"]
    langkah = c.get(f"/v1/pesanan/{pid}/saga").get_json()["langkah"]
    assert ("KOMPENSASI_LEPAS_STOK", "BERHASIL") in [(x["langkah"], x["hasil"]) for x in langkah]


def test_confirm_failure_refunds_then_releases(env):
    c, fake, _ = env
    fake.confirm_status = 500
    r = c.post("/v1/pesanan", json=ORDER)
    assert r.status_code == 409  # bukan 502: lihat ADR-007
    paths = [p for _, p in fake.calls]
    i_refund = next(i for i, p in enumerate(paths) if p.endswith("/refund"))
    i_batal = next(i for i, p in enumerate(paths) if p.endswith("/batal"))
    assert i_refund < i_batal  # kompensasi berjalan terbalik


def test_payment_timeout_is_treated_as_uncertain(env):
    c, fake, _ = env
    fake.pembayaran_down = True
    r = c.post("/v1/pesanan", json=ORDER)
    assert r.status_code == 424
    paths = [p for _, p in fake.calls]
    assert any(p.startswith("/v1/pembayaran/order/") and p.endswith("/refund") for p in paths)
    assert any(p.endswith("/batal") for p in paths)


def test_out_of_stock(env):
    c, fake, _ = env
    fake.reserve_status = 409
    r = c.post("/v1/pesanan", json=ORDER)
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "STOK_TIDAK_CUKUP"


def test_katalog_down_returns_424_and_pending_compensation_not_needed(env):
    c, fake, db = env
    fake.katalog_down = True
    r = c.post("/v1/pesanan", json=ORDER)
    assert r.status_code == 424
    with reader(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM kompensasi_tertunda").fetchone()[0] == 0


def test_failed_compensation_is_queued_and_retried(env, monkeypatch):
    c, fake, db = env
    fake.pay_status = 402
    orig = fake.__call__

    def flaky(name, method, url, **kw):
        if url.endswith("/batal") and not getattr(flaky, "pulih", False):
            raise UpstreamError("katalog", "ConnectionError")
        return orig(name, method, url, **kw)

    monkeypatch.setattr(saga_mod, "call", flaky)
    c.post("/v1/pesanan", json=ORDER)
    with reader(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM kompensasi_tertunda WHERE selesai=0").fetchone()[0] == 1
    flaky.pulih = True
    saga = c.application.extensions["saga"]
    assert saga.retry_pending_compensations() == 1


def test_idempotency_key(env):
    c, fake, _ = env
    a = c.post("/v1/pesanan", json=ORDER, headers={"Idempotency-Key": "k-1"})
    b = c.post("/v1/pesanan", json=ORDER, headers={"Idempotency-Key": "k-1"})
    assert b.status_code == 200 and a.get_json()["id"] == b.get_json()["id"]
    assert sum(1 for _, p in fake.calls if p == "/v1/pembayaran") == 1


def test_status_transitions(env):
    c, _, db = env
    pid = c.post("/v1/pesanan", json=ORDER).get_json()["id"]
    assert c.patch(f"/v1/pesanan/{pid}/status", json={"status": "SELESAI"}).status_code == 409
    for s in ("DIMASAK", "SIAP_DIAMBIL", "SELESAI"):
        assert c.patch(f"/v1/pesanan/{pid}/status", json={"status": s}).get_json()["status"] == s
    assert events(db).count("pesanan.status_berubah") == 3
    assert c.get("/v1/pesanan?pelanggan=andi&aktif=1").get_json()["data"] == []


def test_validation(env):
    c, _, _ = env
    assert c.post("/v1/pesanan", json={"pelanggan": "a", "items": []}).status_code == 422
    assert c.post("/v1/pesanan", json=dict(ORDER, level_pedas=9)).status_code == 422
    assert c.post("/v1/pesanan", json=dict(ORDER, metode_bayar="TUNAI")).status_code == 422


def test_outbox_relay_survives_broker_down(env):
    from pesanan import OutboxRelay

    c, _, db = env
    c.post("/v1/pesanan", json=ORDER)

    class Broker:
        up = False
        sent = []

        def publish(self, e):
            if not self.up:
                raise ConnectionError()
            self.sent.append(e)

    b = Broker()
    app = c.application
    relay = OutboxRelay(db, b, app.extensions["saga"], app.extensions["logger"], app.extensions["metrics"])
    assert relay.relay_once() == 0  # broker mati: event tetap aman di outbox
    b.up = True
    assert relay.relay_once() == 2 and len(b.sent) == 2


def test_open_circuit_skips_refund(env):
    """Bila circuit pembayaran terbuka, permintaan tidak pernah terkirim -> tidak perlu refund."""
    c, fake, _ = env
    c.application.extensions["saga"].breakers["pembayaran"].record_failure()
    for _ in range(2):
        c.application.extensions["saga"].breakers["pembayaran"].record_failure()

    def via_breaker(name, method, url, breaker=None, **kw):
        if breaker is not None and not breaker.allow():
            from common.http_client import CircuitOpenError
            raise CircuitOpenError(name)
        return fake(name, method, url, **kw)

    import pesanan.saga as sm
    sm.call = via_breaker
    try:
        r = c.post("/v1/pesanan", json=ORDER)
    finally:
        sm.call = fake
    assert r.status_code == 424
    assert not any(p.endswith("/refund") for _, p in fake.calls)
    assert any(p.endswith("/batal") for _, p in fake.calls)
