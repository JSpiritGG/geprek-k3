import pytest

from rekomendasi import create_app
from rekomendasi.model import fit, recommend


@pytest.fixture
def client():
    return create_app().test_client()


def test_recommend_excludes_basket_and_has_reason(client):
    r = client.get("/v1/rekomendasi?keranjang=AG-MOZA&jam=12&k=3").get_json()
    ids = [x["menu_id"] for x in r["data"]]
    assert "AG-MOZA" not in ids and len(ids) == 3
    assert r["model_version"] == "1.0.0"
    assert all(x["alasan"] for x in r["data"])


def test_basket_changes_ranking(client):
    """Es jeruk harus naik peringkat untuk keranjang keju dibanding keranjang original.
    Catatan: es teh tetap peringkat 1 karena bobot popularitas (bias populer,
    dibahas di Bab 5.5 laporan) - temuan ini sengaja diuji agar tidak tersembunyi."""
    def rank(basket):
        ids = [x["menu_id"] for x in client.get(f"/v1/rekomendasi?keranjang={basket}&jam=15&k=8").get_json()["data"]]
        return ids.index("ES-JERUK")
    assert rank("AG-KEJU") < rank("AG-ORI")
    top = client.get("/v1/rekomendasi?keranjang=AG-KEJU&jam=15&k=1").get_json()["data"][0]
    assert top["menu_id"] == "ES-TEH"


def test_empty_basket_falls_back_to_popularity(client):
    data = client.get("/v1/rekomendasi?jam=12").get_json()["data"]
    assert data[0]["alasan"].startswith("Populer")


def test_validation(client):
    assert client.get("/v1/rekomendasi?jam=30").status_code == 422
    assert client.get("/v1/rekomendasi?k=abc").status_code == 422


def test_model_metadata_has_metrics_and_limitations(client):
    info = client.get("/v1/model").get_json()
    assert info["data"]["jenis"] == "SINTETIS"
    assert info["metrics"]["hit_rate_at_3"] > info["metrics"]["baseline_populer_hit_rate_at_3"]
    assert len(info["batasan"]) >= 3


def test_fit_ignores_rare_pairs():
    tx = [{"jam": 12, "items": ["A", "B"]}] * 2 + [{"jam": 12, "items": ["A"]}] * 5
    m = fit(tx)
    assert "B" not in m["asosiasi"].get("A", {})
    assert recommend(m, ["A"], 12, 1)[0]["menu_id"] == "B"  # tetap muncul lewat popularitas


def test_train_produces_versioned_model_with_holdout_metrics(tmp_path):
    import csv
    import os
    import sys

    from rekomendasi.model import save, train

    sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
    from generate_data import main as gen

    data = tmp_path / "tx.csv"
    gen(str(data), n_hari=20, seed=1)
    with open(data) as fh:
        assert len(list(csv.DictReader(fh))) > 300
    m = train(str(data), "9.9.9")
    assert m["version"] == "9.9.9" and len(m["data"]["sha256"]) == 64
    assert m["metrics"]["n_test"] > 0 and 0 <= m["metrics"]["hit_rate_at_3"] <= 1
    save(m, str(tmp_path / "m.json"))
    from rekomendasi import create_app
    c = create_app(str(tmp_path / "m.json")).test_client()
    assert c.get("/v1/model").get_json()["version"] == "9.9.9"
