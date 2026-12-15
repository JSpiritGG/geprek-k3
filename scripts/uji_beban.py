"""Uji beban ringan dari gateway (stdlib + requests, tanpa alat luar).

Pemakaian: python scripts/uji_beban.py --url http://localhost:8080 --path /api/v1/menu --users 10 --detik 20
           python scripts/uji_beban.py --path /api/v1/beranda --login andi:geprek-andi-123
Mencetak throughput, p50/p95/p99, dan jumlah galat dalam JSON.
"""
import argparse
import json
import statistics
import threading
import time

import requests

ap = argparse.ArgumentParser()
ap.add_argument("--url", default="http://localhost:8080")
ap.add_argument("--path", default="/api/v1/menu")
ap.add_argument("--users", type=int, default=10)
ap.add_argument("--detik", type=float, default=20)
ap.add_argument("--login", default=None, help="username:password")
a = ap.parse_args()

headers = {}
if a.login:
    u, p = a.login.split(":", 1)
    headers["Authorization"] = "Bearer " + requests.post(f"{a.url}/auth/token", json={"username": u, "password": p}).json()["access_token"]

lat, errs, lock = [], {}, threading.Lock()
stop_at = time.time() + a.detik


def worker():
    s = requests.Session()
    while time.time() < stop_at:
        t0 = time.perf_counter()
        try:
            r = s.get(a.url + a.path, headers=headers, timeout=5)
            code = r.status_code
        except requests.RequestException as e:
            code = type(e).__name__
        dt = (time.perf_counter() - t0) * 1000
        with lock:
            lat.append(dt)
            if code != 200:
                errs[str(code)] = errs.get(str(code), 0) + 1


threads = [threading.Thread(target=worker) for _ in range(a.users)]
t0 = time.time()
for t in threads:
    t.start()
for t in threads:
    t.join()
elapsed = time.time() - t0
q = statistics.quantiles(lat, n=100)
print(json.dumps({"path": a.path, "users": a.users, "detik": round(elapsed, 1), "permintaan": len(lat),
                  "rps": round(len(lat) / elapsed, 1), "p50_ms": round(q[49], 1), "p95_ms": round(q[94], 1),
                  "p99_ms": round(q[98], 1), "galat": errs}, indent=1))
