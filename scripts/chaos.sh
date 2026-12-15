#!/usr/bin/env bash
# Uji ketahanan ala Chaos Monkey (Hari 15-16): matikan satu layanan dengan sengaja,
# lalu periksa fungsi yang tidak terkait tetap berjalan.
# Pemakaian: scripts/chaos.sh [rekomendasi|pembayaran|notifikasi|katalog]   (mode Docker Compose)
#            MODE=local scripts/chaos.sh rekomendasi                         (mode run_local.py)
set -euo pipefail
SVC=${1:-rekomendasi}
URL=${URL:-http://localhost:8080}
MODE=${MODE:-docker}

TOKEN=$(curl -s -X POST "$URL/auth/token" -H 'Content-Type: application/json' \
  -d '{"username":"andi","password":"geprek-andi-123"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')

echo ">> Mematikan layanan: $SVC"
if [ "$MODE" = "local" ]; then python3 scripts/run_local.py stop "$SVC"; else docker compose stop "$SVC"; fi
sleep 1

echo ">> Status dependensi menurut gateway"
curl -s "$URL/health/dependencies"; echo
echo ">> Menu (katalog)";        curl -s -o /dev/null -w "HTTP %{http_code} %{time_total}s\n" "$URL/api/v1/menu"
echo ">> Beranda (komposit)";    curl -s -H "Authorization: Bearer $TOKEN" "$URL/api/v1/beranda" | python3 -c 'import sys,json;d=json.load(sys.stdin);print("degraded =",d.get("degraded"),"| sumber rekomendasi =",d["rekomendasi"]["sumber"])'
echo ">> Buat pesanan";          curl -s -o /dev/null -w "HTTP %{http_code} %{time_total}s\n" -X POST "$URL/api/v1/pesanan" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"items":[{"menu_id":"AG-ORI","qty":1}]}'

echo ">> Menghidupkan kembali $SVC"
if [ "$MODE" = "local" ]; then python3 scripts/run_local.py start "$SVC"; else docker compose start "$SVC"; fi
