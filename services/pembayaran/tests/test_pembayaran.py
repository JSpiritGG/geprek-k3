import pytest

from pembayaran import create_app


@pytest.fixture
def client(tmp_path):
    return create_app(str(tmp_path / "p.db")).test_client()


def saldo(client, who):
    return client.get(f"/v1/saldo/{who}").get_json()["saldo"]


def test_pay_with_saldo_success(client):
    r = client.post("/v1/pembayaran", json={"order_id": "O1", "pelanggan": "andi", "jumlah": 17000, "metode": "SALDO_KANTIN"})
    assert r.status_code == 201 and r.get_json()["status"] == "BERHASIL"
    assert saldo(client, "andi") == 150000 - 17000


def test_insufficient_saldo_rejected(client):
    r = client.post("/v1/pembayaran", json={"order_id": "O2", "pelanggan": "budi", "jumlah": 17000, "metode": "SALDO_KANTIN"})
    assert r.status_code == 402 and r.get_json()["status"] == "DITOLAK"
    assert saldo(client, "budi") == 10000


def test_idempotent_per_order(client):
    body = {"order_id": "O3", "pelanggan": "sari", "jumlah": 20000, "metode": "SALDO_KANTIN"}
    a = client.post("/v1/pembayaran", json=body).get_json()
    b = client.post("/v1/pembayaran", json=body)
    assert b.status_code == 200 and b.get_json()["id"] == a["id"]
    assert saldo(client, "sari") == 60000


def test_refund_restores_saldo_and_is_idempotent(client):
    p = client.post("/v1/pembayaran", json={"order_id": "O4", "pelanggan": "andi", "jumlah": 30000, "metode": "SALDO_KANTIN"}).get_json()
    assert client.post(f"/v1/pembayaran/{p['id']}/refund").get_json()["status"] == "DIKEMBALIKAN"
    client.post(f"/v1/pembayaran/{p['id']}/refund")
    assert saldo(client, "andi") == 150000


def test_refund_by_order_unknown_returns_404(client):
    assert client.post("/v1/pembayaran/order/TIDAK-ADA/refund").status_code == 404


def test_qris_limit_and_validation(client):
    r = client.post("/v1/pembayaran", json={"order_id": "O5", "pelanggan": "x", "jumlah": 250000, "metode": "QRIS"})
    assert r.status_code == 402
    assert client.post("/v1/pembayaran", json={"order_id": "O6", "pelanggan": "x", "jumlah": 0, "metode": "QRIS"}).status_code == 422
    assert client.post("/v1/pembayaran", json={"order_id": "O7", "pelanggan": "x", "jumlah": 1, "metode": "TUNAI"}).status_code == 422
