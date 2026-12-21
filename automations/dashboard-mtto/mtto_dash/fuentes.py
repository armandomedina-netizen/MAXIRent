"""Adaptadores de lectura: de dónde salen los datos. Todo es de sólo lectura (nunca escribe en Sheets ni en Maxinet).

* Órdenes: el archivo que ya mantiene `maxinet-mtto-taller` (año completo por ingreso a taller, se actualiza cada hora).
  Se reutiliza en vez de volver a consultar Maxinet para tener una sola versión de la verdad.
* Proyector de mantenimientos y serie histórica de % de vencimiento: directo de Maxinet (los mismos endpoints que ya
  usan `maxinet-mtto-proyector` y `maxinet-sync`).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import time

import requests

log = logging.getLogger("mtto_dash.fuentes")
TIMEOUT_SEG = 180


# ---------------------------------------------------------------- archivos locales (pruebas y trabajo sin red)

def leer_json(ruta: str):
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- Google Sheets (sólo lectura)

def _credenciales():
    from google.oauth2.service_account import Credentials
    alcance = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
    crudo = (os.environ.get("GOOGLE_CREDS_JSON") or "").strip()
    if crudo:
        return Credentials.from_service_account_info(json.loads(crudo), scopes=alcance)
    return Credentials.from_service_account_file(os.environ["GOOGLE_CREDS_PATH"], scopes=alcance)


def leer_ordenes_sheet() -> list[list]:
    """Matriz de la pestaña de órdenes (fila 1 = encabezados). Las fechas llegan como texto AAAA-MM-DD."""
    import gspread
    libro = gspread.authorize(_credenciales()).open_by_key(os.environ["SPREADSHEET_ID_MTTO_TALLER"])
    ref = (os.environ.get("WORKSHEET_MTTO_TALLER") or "").strip().strip("\"'").strip()
    hoja = next((w for w in libro.worksheets() if ref and (str(w.id) == ref or w.title == ref)), None)
    if hoja is None:
        raise RuntimeError("No se encontró la pestaña de órdenes: revisar WORKSHEET_MTTO_TALLER (nombre o gid)")
    valores = hoja.get_all_values(value_render_option="UNFORMATTED_VALUE", date_time_render_option="FORMATTED_STRING")
    log.info("Órdenes leídas de la hoja: %d filas", max(len(valores) - 1, 0))
    return valores


# ---------------------------------------------------------------- Maxinet

def _con_reintentos(llamada, intentos: int = 3):
    for n in range(1, intentos + 1):
        try:
            return llamada()
        except (requests.ConnectionError, requests.Timeout):
            if n == intentos:
                raise
            log.warning("Maxinet cortó la conexión (intento %d de %d); reintentando", n, intentos)
            time.sleep(5 * n)


def login_maxinet() -> requests.Session:
    base = os.environ["MAXINET_BASE_URL"].rstrip("/")
    s = requests.Session()
    r = _con_reintentos(lambda: s.post(f"{base}/includes/users/AccessValidate.php", timeout=TIMEOUT_SEG,
                                       data={"email": os.environ["MAXINET_USER"], "password": os.environ["MAXINET_PASS"]}))
    r.raise_for_status()
    return s


def _json_bom(resp: requests.Response):
    return json.loads(resp.content.decode("utf-8-sig"))


def leer_proyector(session: requests.Session) -> list[list]:
    base = os.environ["MAXINET_BASE_URL"].rstrip("/")
    r = _con_reintentos(lambda: session.get(f"{base}/includes/mttoLP/lp-mtto-proyeccionmtto-data.php", timeout=TIMEOUT_SEG))
    r.raise_for_status()
    filas = _json_bom(r)["dataReservas"]
    log.info("Proyector: %d placas", len(filas))
    return filas


def leer_serie_vencimiento(session: requests.Session, desde: dt.date, hasta: dt.date) -> dict[dt.date, float]:
    base = os.environ["MAXINET_BASE_URL"].rstrip("/")
    r = _con_reintentos(lambda: session.post(f"{base}/includes/mttoLP/charMttosVencidos.php", timeout=TIMEOUT_SEG,
                                             data={"Desde": desde.isoformat(), "Hasta": hasta.isoformat()}))
    r.raise_for_status()
    texto = r.content.decode("utf-8-sig")
    cats = re.search(r"categories:\s*\[(.*?)\]", texto, re.S)
    serie = re.search(r"name:\s*'% Vencimiento'.*?data:\s*\[(.*?)\]", texto, re.S)
    if not cats or not serie:
        raise RuntimeError("charMttosVencidos.php ya no regresa categories/serie '% Vencimiento'; el formato cambió")
    fechas = re.findall(r"\d{4}-\d{2}-\d{2}", cats.group(1))
    valores = re.findall(r"-?\d+(?:\.\d+)?|null", serie.group(1))
    if len(fechas) != len(valores):
        raise RuntimeError(f"charMttosVencidos.php: {len(fechas)} fechas pero {len(valores)} valores")
    return {dt.date.fromisoformat(f): float(v) for f, v in zip(fechas, valores) if v != "null"}
