"""Membuat `common` dan paket setiap layanan dapat diimpor saat pytest
dijalankan dari akar repositori maupun dari folder satu layanan."""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
for svc in os.listdir(os.path.join(ROOT, "services")):
    sys.path.insert(0, os.path.join(ROOT, "services", svc))
