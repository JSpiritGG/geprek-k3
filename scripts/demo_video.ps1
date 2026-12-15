# Demo video Geprek K3 (maks. 5 menit), Windows PowerShell 5.1 / PowerShell 7.
# Setiap adegan berhenti menunggu Enter, jadi narasi bisa diucapkan dengan tenang.
#
# Cara menjalankan dari folder repo (data akan DIRESET):
#   powershell -ExecutionPolicy Bypass -File scripts\demo_video.ps1
# Syarat: Docker Desktop menyala, .env berisi FAULT_INJECTION=1 dan ALLOW_FAULT_HEADER=1,
#         dan `pip install requests` sudah dijalankan.

$ErrorActionPreference = "Stop"

# Bila ada galat, tampilkan pesannya dan tunggu Enter (jendela tidak langsung tertutup).
trap {
    Write-Host ""
    Write-Host "GALAT: $_" -ForegroundColor Red
    Write-Host $_.InvocationInfo.PositionMessage -ForegroundColor DarkRed
    Read-Host "Salin teks merah di atas, lalu tekan Enter untuk menutup"
    break
}
$env:PYTHONIOENCODING = "utf-8"
$B = "http://localhost:8080"

function Adegan($judul) {
    Write-Host ""
    Write-Host ("=" * 70) -ForegroundColor DarkYellow
    Write-Host "  $judul" -ForegroundColor Yellow
    Write-Host ("=" * 70) -ForegroundColor DarkYellow
}
function Lanjut { Read-Host "`n[Enter untuk lanjut]" | Out-Null }
function Token($u, $p) {
    $body = @{ username = $u; password = $p } | ConvertTo-Json
    (Invoke-RestMethod -Method Post "$B/auth/token" -ContentType "application/json" -Body $body).access_token
}
function Pesan($headers, $items) {
    $body = @{ items = $items } | ConvertTo-Json -Depth 4
    Invoke-RestMethod -Method Post "$B/api/v1/pesanan" -Headers $headers -ContentType "application/json" -Body $body
}

# ---------- Persiapan (JANGAN direkam) ----------
Write-Host "Menyiapkan data bersih..." -ForegroundColor DarkGray
docker compose down -v | Out-Null
docker compose up -d | Out-Null
$ok = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep 2
    try { Invoke-RestMethod "$B/health/dependencies" | Out-Null; $ok = $true; break } catch {}
}
if (-not $ok) { throw "Gateway belum siap. Cek: docker compose ps" }
Start-Sleep 8
$fi = (docker compose exec -T katalog printenv FAULT_INJECTION).Trim()
if ($fi -ne "1") { throw "FAULT_INJECTION di kontainer katalog = '$fi', harus 1. Perbaiki .env lalu ulangi." }
Write-Host "Siap. MULAI REKAM SEKARANG, lalu tekan Enter." -ForegroundColor Green
Lanjut

# ---------- Adegan 1 ----------
Adegan "1. Tujuh kontainer: enam layanan + Redis, masing-masing sehat"
docker compose ps --format "table {{.Service}}\t{{.Status}}\t{{.Ports}}"
Lanjut

# ---------- Adegan 2 ----------
Adegan "2. Gateway satu-satunya pintu: status dependensi dan daftar menu"
Invoke-RestMethod "$B/health/dependencies" | ConvertTo-Json
(Invoke-RestMethod "$B/api/v1/menu").data | Format-Table id, nama, harga, stok -AutoSize
Lanjut

# ---------- Adegan 3 ----------
Adegan "3. Lima skenario bisnis: Saga sukses, dua kompensasi, event, komposit"
python scripts/demo.py | Tee-Object -Variable baris
$teks = ($baris | ForEach-Object { "$_" }) -join "`n"
$trace3 = [regex]::Match($teks, '=== 3\.[^\n]*trace=([0-9a-f]+)').Groups[1].Value
if (-not $trace3) {
    $trace3 = (Read-Host "Trace skenario 3 tidak terbaca otomatis. Tempel nilai trace= dari baris '=== 3.'").Trim()
}
Write-Host ""
Write-Host "Ringkasan:" -ForegroundColor Cyan
$baris | Select-String "^=== |^stok " | ForEach-Object { Write-Host $_.Line -ForegroundColor Cyan }
Lanjut

# ---------- Adegan 4 ----------
Adegan "4. Satu trace ID skenario 3 ($trace3) di lima layanan, urut waktu"
docker compose logs --no-log-prefix |
    Select-String $trace3 |
    ForEach-Object {
        $jam = [regex]::Match($_.Line, '"ts": "[^T]+T([0-9:.]+)').Groups[1].Value
        try { $_.Line | ConvertFrom-Json | Add-Member -NotePropertyName waktu -NotePropertyValue $jam -PassThru } catch {}
    } |
    Sort-Object waktu |
    Format-Table waktu, service, msg, langkah, hasil -AutoSize
Lanjut

$H = @{ Authorization = "Bearer " + (Token "andi" "geprek-andi-123") }

# ---------- Adegan 5 ----------
Adegan "5. Layanan AI dimatikan: beranda tetap jalan dengan fallback"
docker compose stop rekomendasi
$r = Invoke-RestMethod "$B/api/v1/beranda" -Headers $H
Write-Host ("degraded            : " + ($r.degraded -join ", "))
Write-Host ("sumber rekomendasi  : " + $r.rekomendasi.sumber)
Write-Host ("jumlah menu tersedia: " + $r.menu.Count)
docker compose start rekomendasi
Lanjut

# ---------- Adegan 6 ----------
Adegan "6. Pembayaran dimatikan: circuit breaker membuat gagal-cepat"
docker compose stop pembayaran
1..6 | ForEach-Object {
    $n = $_
    $sw = [Diagnostics.Stopwatch]::StartNew()
    try { Pesan $H @(@{ menu_id = "ES-TEH"; qty = 1 }) | Out-Null; $c = 201 }
    catch { $c = [int]$_.Exception.Response.StatusCode }
    Write-Host ("Pesanan #{0}: HTTP {1}, {2} ms" -f $n, $c, $sw.ElapsedMilliseconds)
}
$es = (Invoke-RestMethod "$B/api/v1/menu/ES-TEH").stok
Write-Host "Stok ES-TEH tetap $es (tidak ada stok yang tertahan)"
docker compose start pembayaran
Write-Host "Menunggu circuit breaker kembali menerima percobaan (12 detik)..." -ForegroundColor DarkGray
Start-Sleep 12
Lanjut

# ---------- Adegan 7 ----------
Adegan "7. Broker Redis dimatikan: pesanan tetap masuk, notifikasi menyusul"
docker compose stop redis
$p = Pesan $H @(@{ menu_id = "AG-ORI"; qty = 1 })
Write-Host ("Pesanan {0} saat Redis mati: status {1}" -f $p.id, $p.status)
docker compose start redis
Write-Host "Redis hidup lagi, menunggu outbox terkirim (8 detik)..." -ForegroundColor DarkGray
Start-Sleep 8
(Invoke-RestMethod "$B/api/v1/notifikasi" -Headers $H).data |
    Where-Object { $_.pesanan_id -eq $p.id } |
    Format-Table jenis, pesan -AutoSize -Wrap
Lanjut

# ---------- Adegan 8 ----------
Adegan "8. Penutup: tunjukkan tab Actions di GitHub (CI hijau). Demo selesai."
docker compose ps --format "table {{.Service}}\t{{.Status}}"

Read-Host "`nDemo selesai. Hentikan rekaman, lalu tekan Enter untuk menutup"
