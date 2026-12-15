"""Menjalankan seluruh sistem TANPA Docker (untuk pengembangan atau bila
Docker Desktop tidak tersedia di laptop anggota). Butuh redis-server lokal.

Pemakaian:  python scripts/run_local.py            # jalankan semua
            python scripts/run_local.py stop rekomendasi   # matikan satu layanan (uji chaos)
            python scripts/run_local.py start rekomendasi
Gateway: http://localhost:8080. Log JSON tiap layanan: logs/<layanan>.log
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORTS = {"katalog": 8001, "pesanan": 8002, "pembayaran": 8003, "notifikasi": 8004, "rekomendasi": 8005, "gateway": 8080}
LOGS = os.path.join(ROOT, "logs")
RUN = os.path.join(ROOT, ".run")


def read_env() -> dict:
    env = {}
    path = os.path.join(ROOT, ".env")
    if not os.path.exists(path):
        sys.exit("Buat .env dulu: cp .env.example .env lalu isi JWT_SECRET")
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        env[k] = v
    return env


def service_env(name: str, base: dict) -> dict:
    e = dict(os.environ, **base)
    e["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "services", name)])
    e["DB_PATH"] = os.path.join(RUN, f"{name}.db")
    e["REDIS_URL"] = "redis://localhost:6379/0"
    for svc, port in PORTS.items():
        e[f"{svc.upper()}_URL"] = f"http://localhost:{port}"
    return e


def start(name: str, base: dict) -> None:
    os.makedirs(LOGS, exist_ok=True)
    os.makedirs(RUN, exist_ok=True)
    log = open(os.path.join(LOGS, f"{name}.log"), "a")
    p = subprocess.Popen([sys.executable, "-m", "gunicorn", "-b", f"127.0.0.1:{PORTS[name]}", "-w", "1", "--threads", "8",
                          "--timeout", "30", f"{name}:create_app()"], cwd=os.path.join(ROOT, "services", name),
                         env=service_env(name, base), stdout=log, stderr=log, start_new_session=True)
    open(os.path.join(RUN, f"{name}.pid"), "w").write(str(p.pid))


def stop(name: str) -> None:
    pidf = os.path.join(RUN, f"{name}.pid")
    if os.path.exists(pidf):
        try:
            os.killpg(int(open(pidf).read()), signal.SIGTERM)
        except ProcessLookupError:
            pass
        os.remove(pidf)


def wait_healthy(name: str, timeout: float = 15) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(f"http://localhost:{PORTS[name]}/health", timeout=1)
            return True
        except Exception:
            time.sleep(0.3)
    return False


def main() -> None:
    base = read_env()
    if len(sys.argv) == 3 and sys.argv[1] in ("start", "stop"):
        (start(sys.argv[2], base) if sys.argv[1] == "start" else stop(sys.argv[2]))
        return
    if len(sys.argv) == 2 and sys.argv[1] == "down":
        for n in PORTS:
            stop(n)
        return
    if shutil.which("redis-server"):
        subprocess.Popen(["redis-server", "--port", "6379", "--save", "", "--daemonize", "yes"])
    for n in PORTS:
        start(n, base)
    for n in PORTS:
        print(f"{n:12s} :{PORTS[n]}  {'OK' if wait_healthy(n) else 'TIDAK SEHAT'}")


if __name__ == "__main__":
    main()
