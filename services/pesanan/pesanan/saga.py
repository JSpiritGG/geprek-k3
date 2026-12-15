"""Orkestrator Saga pesanan (Richardson, 2018; MOD 5.2).

Urutan langkah dan kompensasinya:

  1. Reservasi stok (Katalog)      -> kompensasi: lepas reservasi
  2. Pembayaran (Pembayaran)       -> kompensasi: refund
  3. Konfirmasi stok (Katalog)     -> (langkah terakhir, tidak dikompensasi)

Bila langkah ke-n gagal, kompensasi langkah 1..n-1 dijalankan terbalik.
Kode HTTP hasil Saga sengaja TIDAK memakai 502/503/504 (lihat ADR-007):
kode itu dianggap kegagalan infrastruktur oleh klien HTTP gateway sehingga
memicu retry dan circuit breaker Pesanan padahal Pesanan sehat. Kegagalan
yang sudah dikompensasi -> 409, dependensi tidak tersedia -> 424.

Kompensasi yang gagal (layanan sedang mati) dicatat di tabel
`kompensasi_tertunda` dan diulang oleh relay sampai berhasil.
"""
from __future__ import annotations

from dataclasses import dataclass

from common.db import reader, transaction
from common.http_client import CircuitOpenError, UpstreamError, call
from common.observability import log


@dataclass
class SagaResult:
    ok: bool
    http_status: int = 201
    code: str = ""
    message: str = ""


class SagaOrchestrator:
    def __init__(self, db_path, katalog_url, pembayaran_url, breakers, logger, metrics, emit, now):
        self.path = db_path
        self.katalog = katalog_url.rstrip("/")
        self.pembayaran = pembayaran_url.rstrip("/")
        self.breakers = breakers
        self.logger, self.metrics = logger, metrics
        self.emit, self.now = emit, now

    # ---------- utilitas ----------
    def _step(self, pid: str, langkah: str, hasil: str, ket: str = "") -> None:
        with transaction(self.path) as conn:
            conn.execute("INSERT INTO saga_log (pesanan_id,langkah,hasil,keterangan,ts) VALUES (?,?,?,?,?)",
                         (pid, langkah, hasil, ket[:300], self.now()))
        log(self.logger, "saga_langkah", pesanan_id=pid, langkah=langkah, hasil=hasil, keterangan=ket)

    def _set_status(self, pid: str, status: str, **cols) -> None:
        sets = ", ".join(f"{k}=?" for k in cols)
        with transaction(self.path) as conn:
            conn.execute(f"UPDATE pesanan SET status=?, updated_at=?{', ' + sets if sets else ''} WHERE id=?",
                         (status, self.now(), *cols.values(), pid))

    def _fail(self, pid: str, pelanggan: str, langkah: str, alasan: str, http_status: int, code: str) -> SagaResult:
        with transaction(self.path) as conn:
            conn.execute("UPDATE pesanan SET status='GAGAL', alasan_gagal=?, updated_at=? WHERE id=?", (alasan, self.now(), pid))
            self.emit(conn, "pesanan.gagal", {"pesanan_id": pid, "pelanggan": pelanggan, "langkah": langkah, "alasan": alasan})
        self.metrics.inc("saga_gagal_total")
        self._step(pid, "SAGA", "GAGAL", alasan)
        return SagaResult(False, http_status, code, alasan)

    def _katalog(self, method, path, **kw):
        return call("katalog", method, f"{self.katalog}{path}", breaker=self.breakers["katalog"], **kw)

    def _bayar(self, method, path, **kw):
        return call("pembayaran", method, f"{self.pembayaran}{path}", breaker=self.breakers["pembayaran"], **kw)

    # ---------- kompensasi ----------
    def _compensate(self, pid: str, aksi: str, target: str, retries: int = 3) -> bool:
        """Jalankan satu kompensasi tanpa circuit breaker (kompensasi harus dicoba)."""
        try:
            if aksi == "LEPAS_STOK":
                r = call("katalog", "POST", f"{self.katalog}/v1/reservasi/{target}/batal",
                         headers={"Idempotency-Key": f"batal-{target}"}, retries=retries)
                ok = r.status_code == 200
            elif aksi == "REFUND":
                r = call("pembayaran", "POST", f"{self.pembayaran}/v1/pembayaran/order/{target}/refund",
                         headers={"Idempotency-Key": f"refund-{target}"}, retries=retries)
                ok = r.status_code in (200, 404)  # 404: pembayaran memang tidak pernah tercatat
            else:
                ok = False
        except (UpstreamError, CircuitOpenError):
            ok = False
        self._step(pid, f"KOMPENSASI_{aksi}", "BERHASIL" if ok else "TERTUNDA")
        if ok:
            self.metrics.inc("saga_kompensasi_total")
        else:
            with transaction(self.path) as conn:
                conn.execute("INSERT INTO kompensasi_tertunda (pesanan_id,aksi,target) VALUES (?,?,?)", (pid, aksi, target))
        return ok

    def retry_pending_compensations(self) -> int:
        with reader(self.path) as conn:
            rows = conn.execute("SELECT * FROM kompensasi_tertunda WHERE selesai=0 AND percobaan < 50 ORDER BY id LIMIT 20").fetchall()
        done = 0
        for row in rows:
            try:
                path = (f"{self.katalog}/v1/reservasi/{row['target']}/batal" if row["aksi"] == "LEPAS_STOK"
                        else f"{self.pembayaran}/v1/pembayaran/order/{row['target']}/refund")
                r = call(row["aksi"].lower(), "POST", path, headers={"Idempotency-Key": f"{row['aksi']}-{row['target']}"}, retries=0)
                ok = r.status_code in (200, 404)
            except (UpstreamError, CircuitOpenError):
                ok = False
            with transaction(self.path) as conn:
                conn.execute("UPDATE kompensasi_tertunda SET percobaan=percobaan+1, selesai=? WHERE id=?", (1 if ok else 0, row["id"]))
            if ok:
                done += 1
                self._step(row["pesanan_id"], f"KOMPENSASI_{row['aksi']}", "BERHASIL", "diulang oleh relay")
        return done

    # ---------- alur utama ----------
    def run(self, pid: str, pelanggan: str, items: dict[str, int], metode: str, fault_header: str | None = None) -> SagaResult:
        idem = {"Idempotency-Key": pid}

        # Langkah 1: reservasi stok
        try:
            r = self._katalog("POST", "/v1/reservasi", json={"order_id": pid, "items": [{"menu_id": m, "qty": q} for m, q in items.items()]},
                              headers=idem, timeout=2.0)
        except (UpstreamError, CircuitOpenError) as exc:
            self._step(pid, "RESERVASI_STOK", "GAGAL", str(exc))
            return self._fail(pid, pelanggan, "RESERVASI_STOK", "Layanan katalog sedang tidak tersedia", 424, "KATALOG_TIDAK_TERSEDIA")
        if r.status_code == 409:
            self._step(pid, "RESERVASI_STOK", "GAGAL", "stok tidak cukup")
            return self._fail(pid, pelanggan, "RESERVASI_STOK", "Stok tidak cukup untuk sebagian menu", 409, "STOK_TIDAK_CUKUP")
        if r.status_code == 404:
            self._step(pid, "RESERVASI_STOK", "GAGAL", "menu tidak ditemukan")
            return self._fail(pid, pelanggan, "RESERVASI_STOK", "Ada menu yang tidak dikenal", 422, "MENU_TIDAK_DITEMUKAN")
        if r.status_code not in (200, 201):
            self._step(pid, "RESERVASI_STOK", "GAGAL", f"HTTP {r.status_code}")
            return self._fail(pid, pelanggan, "RESERVASI_STOK", "Reservasi stok gagal", 409, "RESERVASI_GAGAL")

        reservasi = r.json()  # tolerant reader: hanya membaca total dan items[].menu_id/harga
        total = int(reservasi.get("total", 0))
        with transaction(self.path) as conn:
            for it in reservasi.get("items", []):
                conn.execute("UPDATE pesanan_item SET harga=? WHERE pesanan_id=? AND menu_id=?", (it.get("harga"), pid, it.get("menu_id")))
            conn.execute("UPDATE pesanan SET status='STOK_DIRESERVASI', total=?, updated_at=? WHERE id=?", (total, self.now(), pid))
        self._step(pid, "RESERVASI_STOK", "BERHASIL", f"total {total}")

        # Langkah 2: pembayaran
        try:
            p = self._bayar("POST", "/v1/pembayaran", json={"order_id": pid, "pelanggan": pelanggan, "jumlah": total, "metode": metode},
                            headers=idem, timeout=3.0)
        except CircuitOpenError as exc:
            # Circuit terbuka: permintaan TIDAK pernah dikirim, jadi pasti belum ada tagihan.
            # Cukup lepas stok; tidak perlu refund (temuan uji chaos, lihat ADR-008).
            self._step(pid, "PEMBAYARAN", "DITOLAK_CIRCUIT", str(exc))
            self._compensate(pid, "LEPAS_STOK", pid)
            return self._fail(pid, pelanggan, "PEMBAYARAN", "Layanan pembayaran sedang tidak tersedia", 424, "PEMBAYARAN_TIDAK_TERSEDIA")
        except UpstreamError as exc:
            # Hasil tidak pasti: bisa saja tagihan sempat tercatat. Coba refund sekali tanpa retry
            # (layanan kemungkinan masih mati); bila gagal, refund diantrekan untuk relay. Lalu lepas stok.
            self._step(pid, "PEMBAYARAN", "TIDAK_PASTI", str(exc))
            self._compensate(pid, "REFUND", pid, retries=0)
            self._compensate(pid, "LEPAS_STOK", pid)
            return self._fail(pid, pelanggan, "PEMBAYARAN", "Layanan pembayaran sedang tidak tersedia", 424, "PEMBAYARAN_TIDAK_TERSEDIA")
        if p.status_code == 402:
            alasan = p.json().get("alasan") or "Pembayaran ditolak"
            self._step(pid, "PEMBAYARAN", "DITOLAK", alasan)
            self._compensate(pid, "LEPAS_STOK", pid)
            return self._fail(pid, pelanggan, "PEMBAYARAN", alasan, 402, "PEMBAYARAN_DITOLAK")
        if p.status_code not in (200, 201):
            self._step(pid, "PEMBAYARAN", "GAGAL", f"HTTP {p.status_code}")
            self._compensate(pid, "LEPAS_STOK", pid)
            return self._fail(pid, pelanggan, "PEMBAYARAN", "Pembayaran gagal diproses", 409, "PEMBAYARAN_GAGAL")
        payment_id = p.json().get("id")
        self._step(pid, "PEMBAYARAN", "BERHASIL", payment_id or "")

        # Langkah 3: konfirmasi stok
        hdr = dict(idem)
        if fault_header:
            hdr["X-Simulasi-Gagal"] = fault_header
        try:
            c = self._katalog("POST", f"/v1/reservasi/{pid}/konfirmasi", headers=hdr, timeout=2.0)
            ok = c.status_code == 200
            ket = f"HTTP {c.status_code}"
        except (UpstreamError, CircuitOpenError) as exc:
            ok, ket = False, str(exc)
        if not ok:
            self._step(pid, "KONFIRMASI_STOK", "GAGAL", ket)
            self._compensate(pid, "REFUND", pid)
            self._compensate(pid, "LEPAS_STOK", pid)
            return self._fail(pid, pelanggan, "KONFIRMASI_STOK", "Konfirmasi stok gagal; dana dikembalikan", 409, "KONFIRMASI_STOK_GAGAL")
        self._step(pid, "KONFIRMASI_STOK", "BERHASIL")

        with transaction(self.path) as conn:
            conn.execute("UPDATE pesanan SET status='DIBAYAR', payment_id=?, updated_at=? WHERE id=?", (payment_id, self.now(), pid))
            self.emit(conn, "pesanan.dibayar", {"pesanan_id": pid, "pelanggan": pelanggan, "total": total, "payment_id": payment_id})
        self.metrics.inc("saga_berhasil_total")
        self._step(pid, "SAGA", "BERHASIL")
        return SagaResult(True)
