# Satu Dockerfile untuk semua layanan; layanan dipilih lewat build arg SERVICE.
# Setiap layanan tetap menjadi image dan kontainer terpisah (isolasi runtime, MOD 3.2).
FROM python:3.12-slim

ARG SERVICE
ENV SERVICE=${SERVICE} \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY services/${SERVICE}/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

COPY common /app/common
COPY services/${SERVICE}/ /app/

RUN useradd --system --uid 10001 app && mkdir -p /data && chown app /data
USER app
EXPOSE 8000

# Jumlah proses dan thread diatur per layanan lewat environment (lihat ADR-012):
# - layanan tanpa thread latar (katalog, pembayaran, rekomendasi, gateway): 4 proses x 2 thread,
#   karena banyak thread dalam SATU proses Python saling berebut GIL di mesin multi-inti;
# - pesanan dan notifikasi: 1 proses x 8 thread, karena relay outbox / konsumen event
#   hanya boleh berjalan sekali.
ENV GUNICORN_WORKERS=1 GUNICORN_THREADS=8
CMD gunicorn --bind 0.0.0.0:8000 --workers ${GUNICORN_WORKERS} --threads ${GUNICORN_THREADS} --timeout 30 "${SERVICE}:create_app()"
