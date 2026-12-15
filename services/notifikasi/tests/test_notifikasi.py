import pytest

from notifikasi import create_app, render_message


@pytest.fixture
def app(tmp_path):
    return create_app(str(tmp_path / "n.db"), start_consumer=False)


def ev(eid, t, **data):
    return {"event_id": eid, "type": t, "version": 1, "trace_id": "tr-1", "data": data}


def test_render_messages():
    assert "Rp26.000" in render_message(ev("1", "pesanan.dibayar", pesanan_id="P1", total=26000))
    assert "SIAP DIAMBIL" in render_message(ev("2", "pesanan.status_berubah", pesanan_id="P1", status="SIAP_DIAMBIL"))
    assert "gagal" in render_message(ev("3", "pesanan.gagal", pesanan_id="P1", alasan="Saldo kurang"))


def test_unknown_event_is_ignored():
    assert render_message(ev("4", "promo.baru")) is None


def test_handle_is_idempotent(app):
    n = app.extensions["notifier"]
    e = ev("e-1", "pesanan.dibayar", pesanan_id="P1", pelanggan="andi", total=13000)
    assert n.handle(e) is True
    assert n.handle(e) is False  # pengiriman ulang dari broker tidak menggandakan notifikasi
    data = app.test_client().get("/v1/notifikasi?pelanggan=andi").get_json()["data"]
    assert len(data) == 1 and data[0]["kanal"] == "LOG"


def test_health_without_consumer(app):
    assert app.test_client().get("/health").status_code == 200
