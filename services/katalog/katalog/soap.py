"""Adaptor SOAP 1.1 (bonus): operasi CekHarga di atas data Katalog.

Adaptor ini sengaja tipis: hanya menerjemahkan amplop SOAP ke fungsi baca
katalog yang sama dengan REST. Tidak ada logika bisnis di sini, sehingga
tidak mengulang "smart pipe syndrome" ESB (MOD 2.3).
Contoh pemakai: sistem keuangan kampus lama yang hanya mengerti SOAP.
"""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from flask import Flask, Response, request

from common.db import reader

SOAP_ENV = "http://schemas.xmlsoap.org/soap/envelope/"
TNS = "urn:geprek-k3:katalog"
WSDL_PATH = os.path.join(os.path.dirname(__file__), "katalog.wsdl")


def _envelope(body_xml: str) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<soap:Envelope xmlns:soap="{SOAP_ENV}" xmlns:tns="{TNS}"><soap:Body>{body_xml}</soap:Body></soap:Envelope>')


def _fault(code: str, message: str, status: int = 500) -> Response:
    body = f"<soap:Fault><faultcode>soap:{code}</faultcode><faultstring>{escape(message)}</faultstring></soap:Fault>"
    return Response(_envelope(body), status=status, mimetype="text/xml")


def register_soap(app: Flask, db_path: str) -> None:
    @app.get("/soap/katalog")
    def wsdl():
        if "wsdl" not in {k.lower() for k in request.args}:
            return _fault("Client", "Gunakan ?wsdl untuk mengambil kontrak", 400)
        with open(WSDL_PATH, encoding="utf-8") as fh:
            return Response(fh.read(), mimetype="text/xml")

    @app.post("/soap/katalog")
    def soap_call():
        try:
            root = ET.fromstring(request.data)
        except ET.ParseError:
            return _fault("Client", "XML tidak valid", 400)
        req = root.find(f".//{{{TNS}}}CekHargaRequest")
        if req is None:
            return _fault("Client", "Operasi tidak dikenal; yang didukung: CekHarga", 400)
        menu_id = (req.findtext(f"{{{TNS}}}menuId") or "").strip()
        with reader(db_path) as conn:
            row = conn.execute("SELECT * FROM menu WHERE id=?", (menu_id,)).fetchone()
        if row is None:
            return _fault("Client", f"Menu {menu_id} tidak ditemukan", 404)
        body = (f"<tns:CekHargaResponse><tns:menuId>{escape(row['id'])}</tns:menuId>"
                f"<tns:nama>{escape(row['nama'])}</tns:nama><tns:harga>{row['harga']}</tns:harga>"
                f"<tns:stok>{row['stok']}</tns:stok></tns:CekHargaResponse>")
        return Response(_envelope(body), mimetype="text/xml")
