"""Cek kesesuaian kontrak: setiap route Flask harus ada di docs/openapi/<layanan>.v1.yaml
dan sebaliknya. Dijalankan di CI sehingga dokumen API tidak tertinggal dari kode."""
import os
import re
import sys
import tempfile

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("JWT_SECRET", "x" * 40)
gagal = False
for svc in ["katalog", "pesanan", "pembayaran", "notifikasi", "rekomendasi", "gateway"]:
    sys.path.insert(0, os.path.join(ROOT, "services", svc))
    m = __import__(svc)
    tmp = os.path.join(tempfile.mkdtemp(), "x.db")
    if svc in ("katalog", "pembayaran"):
        app = m.create_app(tmp)
    elif svc == "pesanan":
        app = m.create_app(tmp, start_relay=False)
    elif svc == "notifikasi":
        app = m.create_app(tmp, start_consumer=False)
    elif svc == "rekomendasi":
        app = m.create_app()
    else:
        app = m.create_app({"USERS_JSON": "{}"})
    spec = yaml.safe_load(open(os.path.join(ROOT, "docs", "openapi", f"{svc}.v1.yaml")))["paths"]
    kode = {(re.sub(r"<(\w+)>", r"{\1}", r.rule), mt.lower()) for r in app.url_map.iter_rules()
            for mt in r.methods - {"HEAD", "OPTIONS"} if r.endpoint != "static" and not r.rule.startswith("/soap")}
    dok = {(p, mt) for p, ops in spec.items() for mt in ops if mt != "parameters"}
    status = "OK" if kode == dok else "TIDAK SESUAI"
    gagal |= kode != dok
    print(f"{svc:12s} {status}  belum didokumentasikan={sorted(kode - dok)}  hanya-di-dokumen={sorted(dok - kode)}")
sys.exit(1 if gagal else 0)
