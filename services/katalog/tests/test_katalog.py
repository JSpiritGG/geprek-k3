import pytest

from katalog import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FAULT_INJECTION", "1")
    return create_app(str(tmp_path / "k.db")).test_client()


def stok(client, mid):
    return client.get(f"/v1/menu/{mid}").get_json()["stok"]


def test_health_and_trace_header(client):
    r = client.get("/health", headers={"X-Trace-Id": "t-1"})
    assert r.status_code == 200 and r.headers["X-Trace-Id"] == "t-1"


def test_list_menu_and_filter(client):
    data = client.get("/v1/menu").get_json()["data"]
    assert len(data) == 11
    geprek = client.get("/v1/menu?kategori=geprek").get_json()["data"]
    assert {m["kategori"] for m in geprek} == {"geprek"}


def test_menu_not_found_uniform_error(client):
    r = client.get("/v1/menu/TIDAK-ADA")
    assert r.status_code == 404
    assert r.get_json()["error"]["code"] == "MENU_TIDAK_DITEMUKAN"


def test_reserve_reduces_stock_and_is_idempotent(client):
    before = stok(client, "AG-ORI")
    body = {"order_id": "O1", "items": [{"menu_id": "AG-ORI", "qty": 2}, {"menu_id": "ES-TEH", "qty": 1}]}
    r = client.post("/v1/reservasi", json=body)
    assert r.status_code == 201 and r.get_json()["total"] == 2 * 13000 + 4000
    r2 = client.post("/v1/reservasi", json=body)
    assert r2.status_code == 200
    assert stok(client, "AG-ORI") == before - 2  # tidak terpotong dua kali


def test_insufficient_stock_rejected_atomically(client):
    before_teh = stok(client, "ES-TEH")
    r = client.post("/v1/reservasi", json={"order_id": "O2", "items": [{"menu_id": "ES-TEH", "qty": 1}, {"menu_id": "AG-MOZA", "qty": 16}]})
    assert r.status_code == 409
    assert r.get_json()["error"]["details"]["items"][0]["menu_id"] == "AG-MOZA"
    assert stok(client, "ES-TEH") == before_teh


def test_release_is_compensation_and_idempotent(client):
    before = stok(client, "AG-KEJU")
    client.post("/v1/reservasi", json={"order_id": "O3", "items": [{"menu_id": "AG-KEJU", "qty": 3}]})
    assert client.post("/v1/reservasi/O3/batal").get_json()["status"] == "RELEASED"
    assert client.post("/v1/reservasi/O3/batal").status_code == 200
    assert stok(client, "AG-KEJU") == before


def test_confirm_then_release_conflict(client):
    client.post("/v1/reservasi", json={"order_id": "O4", "items": [{"menu_id": "NASI", "qty": 1}]})
    assert client.post("/v1/reservasi/O4/konfirmasi").get_json()["status"] == "CONFIRMED"
    assert client.post("/v1/reservasi/O4/batal").status_code == 409


def test_fault_injection_on_confirm(client):
    client.post("/v1/reservasi", json={"order_id": "O5", "items": [{"menu_id": "NASI", "qty": 1}]})
    r = client.post("/v1/reservasi/O5/konfirmasi", headers={"X-Simulasi-Gagal": "konfirmasi"})
    assert r.status_code == 500


def test_validation(client):
    assert client.post("/v1/reservasi", json={"order_id": "x", "items": [{"menu_id": "NASI", "qty": 0}]}).status_code == 422
    assert client.put("/v1/menu/NASI/stok", json={"stok": -1}).status_code == 422
    assert client.put("/v1/menu/NASI/stok", json={"stok": 5}).get_json()["stok"] == 5


def test_soap_wsdl_and_cek_harga(client):
    assert b"CekHargaRequest" in client.get("/soap/katalog?wsdl").data
    env = ('<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" xmlns:k="urn:geprek-k3:katalog">'
           "<soap:Body><k:CekHargaRequest><k:menuId>AG-MOZA</k:menuId></k:CekHargaRequest></soap:Body></soap:Envelope>")
    r = client.post("/soap/katalog", data=env, content_type="text/xml")
    assert r.status_code == 200 and b"<tns:harga>19000</tns:harga>" in r.data
    bad = env.replace("AG-MOZA", "XYZ")
    assert b"Fault" in client.post("/soap/katalog", data=bad, content_type="text/xml").data


def test_metrics_exposed(client):
    client.get("/v1/menu")
    text = client.get("/metrics").data.decode()
    assert 'http_requests_total{service="katalog",method="GET",endpoint="/v1/menu",status="200"}' in text
