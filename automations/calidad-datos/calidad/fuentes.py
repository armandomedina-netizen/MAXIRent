"""De dónde sale cada fuente. Sólo lectura: el permiso que se pide a Google no alcanza para escribir."""
from __future__ import annotations

import json
import logging
import os
import time

from .base import filas

log = logging.getLogger("calidad.fuentes")
ALCANCE = ["https://www.googleapis.com/auth/spreadsheets.readonly"]

# fuente: (variable con el id del libro, pestaña, renglón del encabezado empezando en 0)
CATALOGO = {
    "leads_cp": ("SPREADSHEET_ID_CLIENTES_NUEVOS", "MKT", 0),
    "clientes_nuevos": ("SPREADSHEET_ID_CLIENTES_NUEVOS", "BD CLIENTES NUEVOS", 0),
    "entregas": ("SPREADSHEET_ID_CLIENTES_NUEVOS", "BD ENTREGAS", 0),
    "encuestas": ("SPREADSHEET_ID_CLIENTES_NUEVOS", "ENCUESTAS", 0),
    "abandono": ("SPREADSHEET_ID_TABLERO_CP", "Clientes en abandono", 0),
    "bitacora": ("SPREADSHEET_ID_TABLERO_CP", "BITACORA CP Mes Corriente", 0),
    "facturacion": ("SPREADSHEET_ID_TABLERO_CP", "FACTURACION SAAS", 0),
    "flota": ("SPREADSHEET_ID_TABLERO_CP", "FLOTA CP", 0),
    "mtto": ("SPREADSHEET_ID_MTTO_TALLER", "Base", 0),
    "leads_lp": ("SPREADSHEET_ID_SECUNDARIO", "MONDAY LEADS", 0),
    "oportunidades_lp": ("SPREADSHEET_ID_SECUNDARIO", "MONDAY OPORTUNIDADES", 0),
    "rentas_lp": ("SPREADSHEET_ID_QUERY", "TARIFA DETALLE", 0),
}
# Las hojas traen fórmulas arrastradas hasta el fondo: un renglón existe si trae esta columna.
ANCLA = {"clientes_nuevos": "ClientNo", "flota": "Placa", "rentas_lp": "PLACA", "abandono": "No. Cliente", "leads_lp": "ID"}


def _cliente():
    import gspread
    from google.oauth2.service_account import Credentials
    crudo = (os.environ.get("GOOGLE_CREDS_JSON") or "").strip()
    cred = (Credentials.from_service_account_info(json.loads(crudo), scopes=ALCANCE) if crudo
            else Credentials.from_service_account_file(os.environ["GOOGLE_CREDS_PATH"], scopes=ALCANCE))
    return gspread.authorize(cred)


def preparar(fuente: str, matriz: list[list], encabezado: int = 0) -> list[dict]:
    ancla = ANCLA.get(fuente)
    renglones = filas(matriz, encabezado)
    return [r for r in renglones if str(r.get(ancla, "")).strip()] if ancla else renglones


def leer() -> dict[str, list[dict]]:
    """Una llamada por libro. Si una pestaña cambió de nombre se detiene: calificar a medias daría una nota falsa."""
    faltan = sorted({v for v, _, _ in CATALOGO.values() if not os.environ.get(v)})
    if faltan:
        raise RuntimeError(f"Faltan variables de entorno: {', '.join(faltan)}")
    gc, salida = _cliente(), {}
    for variable in dict.fromkeys(v for v, _, _ in CATALOGO.values()):
        propias = [(f, p, e) for f, (v, p, e) in CATALOGO.items() if v == variable]
        for intento in range(1, 4):
            try:
                rangos = gc.open_by_key(os.environ[variable]).values_batch_get(
                    [f"'{p}'" for _, p, _ in propias],
                    params={"valueRenderOption": "UNFORMATTED_VALUE", "dateTimeRenderOption": "FORMATTED_STRING"})["valueRanges"]
                break
            except Exception as e:
                codigo = getattr(getattr(e, "response", None), "status_code", None)
                if codigo not in (429, 500, 502, 503) or intento == 3:
                    raise RuntimeError(f"No se pudo leer el libro de {variable} (código {codigo}): {type(e).__name__}") from None
                time.sleep(20 * intento)
        for (f, _, e), rango in zip(propias, rangos):
            salida[f] = preparar(f, rango.get("values", []), e)
            log.info("%s: %d renglones", f, len(salida[f]))
    return salida
