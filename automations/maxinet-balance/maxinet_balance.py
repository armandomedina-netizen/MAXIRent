"""
Automatización por hora del BALANCE de Entregas / Retornos LP.

Reproduce, sin navegador, el proceso que Nuvia documentó en su skill
"balance-entregas-retornos-lp": baja de Maxinet (vía requests) los reportes
del periodo (del día 1 del mes en curso a hoy, hora CDMX) y los carga en las
pestañas del BALANCE.

    ONHIRE           <- LP > Entregas / Retornos, Tipo = ENTREGAS  (A:O)
    RETORNOS         <- LP > Entregas / Retornos, Tipo = RETORNOS  (A:O)
    SOLICITUDES ENTREGAS / RECOLECCIONES <- LP > Solicitudes de traslado, filtrando por Fecha
                        Entrega/Recolección: primero Entregas y debajo
                        Recolecciones (43 columnas desde Folio). Esta
                        descarga llega hasta hoy + SOLICITUDES_DIAS_FUTUROS
                        (7 por omisión), como el pegado de Nuvia, para
                        incluir las solicitudes ya programadas.
    PRONÓSTICO ENTREGAS: entregas y recolecciones de los próximos 7 días
                        (fórmulas de Nuvia sobre SOLICITUDES); se crea si
                        falta y se corrigen sus fórmulas si alguien las cambia.
    P:R de ONHIRE y RETORNOS: STATUS MAXINET, FLOTA MES ANTERIOR y COMPARATIVO con
                        las reglas que Nuvia fijó el 30-oct y su regla de reemplazo (CAMBIO -> NUEVO). P y R son fórmulas
                        matriciales de una sola celda (ONHIRE: P2 y R2; RETORNOS:
                        R2) y RETORNOS!P va por fila; Q y S por fila.
    S de ONHIRE y RETORNOS: EJECUTIVO REAL (columna H de EJECUTIVOS buscada
                        por cliente en la pestaña EJECUTIVO), como en el archivo
                        de Nuvia.
    BALANCE: dos bloques (entregas nuevas y recolecciones por ejecutivo y día,
                        contados por la columna R) y, desde la fila 21, el resumen
                        ejecutivo | entregas | retornos del mes.

Endpoints (confirmados contra el HTML real de cada página):
    POST {MAXINET_BASE_URL}/includes/reportesLP/reporte-entregas-retornos.php
         Desde, Hasta, Tipo = ENTREGAS | RETORNOS
    POST {MAXINET_BASE_URL}/includes/traslados/lp-traslados-solicitudes.php
         criterio = fecha_entrega_recoleccion, Desde, Hasta,
         tipoSolicitud = entregas | recolecciones, valueCriterio vacío
         (con ese criterio el parámetro Estatus no filtra nada)

Además de lo que dice el skill:
    - FLOTA MES ANTERIOR se rota sola el primer día de cada mes: una pestaña
      oculta FLOTA ACTUAL guarda la flota ON HIRE (placa y cliente, tomada de
      la pestaña QUERY de la copia de CLIENTES ACTIVOS) y al cambiar de mes
      pasa a FLOTA MES ANTERIOR, que es lo que usa la columna Q.
    - Al cambiar de mes, las pestañas del mes que cierra se guardan como
      valores en pestañas ocultas ("RETORNOS 2026-09"...): Nuvia empieza de
      cero cada mes y ese historial no existe en su archivo.

Variables de entorno (ver .env.example):
    MAXINET_BASE_URL, MAXINET_USER, MAXINET_PASS, GOOGLE_CREDS_PATH
    SPREADSHEET_ID_BALANCE  -> copia automatizada del BALANCE (destino)
    SPREADSHEET_ID_QUERY    -> copia automatizada de CLIENTES ACTIVOS (QUERY)
    SOLICITUDES_DIAS_FUTUROS -> días después de hoy que abarca la descarga
                               de SOLICITUDES (opcional, 7 por omisión)
"""

import os
import re
import sys
import json
import time
import logging
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests
import gspread
from gspread.exceptions import APIError
from gspread.http_client import HTTPClient
from google.oauth2 import service_account
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("maxinet_balance")

ZONA_CDMX = ZoneInfo("America/Mexico_City")
EPOCH_SHEETS = date(1899, 12, 30)
EPOCH_SHEETS_DT = datetime(1899, 12, 30)

HOJA_BALANCE = "BALANCE"
HOJA_ONHIRE = "ONHIRE"
HOJA_RETORNOS = "RETORNOS"
HOJA_REPORTE = "SOLICITUDES ENTREGAS / RECOLECCIONES"
HOJA_FLOTA_ANTERIOR = "FLOTA MES ANTERIOR"
HOJA_FLOTA_ACTUAL = "FLOTA ACTUAL"
HOJA_PRONOSTICO = "PRONÓSTICO ENTREGAS"

SOLICITUDES_DIAS_FUTUROS_DEFAULT = 7

ENCABEZADO_ER = [
    "NO CLIENTE", "CLIENTE", "RESERVA", "ESTATUS", "PUDATE", "RETURNDATE", "DIAS", "EFECTO 0",
    "EJECUTIVO", "FOLIO TRASLADO", "TIPO TRASLADO", "EJECUTIVO PROHIRE", "PLACA", "GRUPO", "MODELO",
    "STATUS MAXINET", "FLOTA MES ANTERIOR", "COMPARTIVO", "EJECUTIVO REAL",
]
ENCABEZADO_REPORTE = [
    "Folio", "Responsable", "Fecha Solicitud", "Área", "Tipo Solicitud", "Motivo", "Req. Remolque",
    "Estatus", "Reserva", "# Cliente", "Cliente", "Grupo", "Placa", "Vehículo", "Placa Reemplazo",
    "Vehículo Reemplazo", "Fecha Ent.", "Fecha Rec.", "Hora Ent./Rec.", "Fecha Finalizado",
    "Hora Finalizado", "Estatus Ent./Rec.", "Fecha PROHIRE", "Hora PROHIRE", "Estatus reserva",
    "Edo.Origen", "Cd.Origen", "Edo.Destino", "Cd.Destino", "Proveedor", "Costo TrasladoOficial",
    "Costo Cliente", "Costo TrasladoDiferencia", "¿Aplica cargo a cliente (DEL o COL)? *",
    "Justificación(SIN CARGO)", "Evidencia(SIN CARGO)", "Cargo cliente regreso",
    "Requiere verificación", "Site", "Booked_by", "Requiere accesorios", "Aplica cargo a cliente",
    "Seguimientos",
]
ENCABEZADO_FLOTA = [
    "Rental No", "Order Ref", "Reg No", "Fleet ID", "PU Site", "Return Site", "PU Date",
    "Return Date", "Status", "Name", "Booking No", "Client No",
]

# Reporte Entregas / Retornos: A:O. Índices que no son texto.
ER_FECHAS = (4, 5)      # PUDATE, RETURNDATE
ER_ENTEROS = (6, 9)     # DIAS, FOLIO TRASLADO (viene como enlace HTML)
ER_FORMATOS = [
    (ER_FECHAS, {"type": "DATE", "pattern": "yyyy-mm-dd"}),
    ((6,), {"type": "NUMBER", "pattern": "0"}),   # DIAS
]

# Reporte de traslados (43 columnas desde Folio, índice 0).
RT_FECHA_HORA = (2,)
RT_FECHAS = (16, 17, 19, 22)
RT_HORAS = (18, 20, 23)
RT_COSTOS = (30, 31, 32)
RT_ENTEROS = (0,)
RT_FORMATOS = [
    (RT_FECHA_HORA, {"type": "DATE_TIME", "pattern": "yyyy-mm-dd h:mm"}),
    (RT_FECHAS, {"type": "DATE", "pattern": "yyyy-mm-dd"}),
    (RT_HORAS, {"type": "TIME", "pattern": "h:mm"}),
    (RT_COSTOS, {"type": "CURRENCY", "pattern": '#,##0.00"$"'}),
    (RT_ENTEROS, {"type": "NUMBER", "pattern": "0"}),
]

_SOL = "'SOLICITUDES ENTREGAS / RECOLECCIONES'"
_FLOTA = "'FLOTA MES ANTERIOR'"
FORMULA_Q = "=XLOOKUP(M{r}," + _FLOTA + "!$C:$C," + _FLOTA + '!$J:$J,"")'

# Reglas de Nuvia (su archivo, transcritas sin cambios): las del 30-oct y, después, la de
# reemplazo en ONHIRE!P2.
#
# P (STATUS MAXINET) ya no busca la solicitud sólo por reserva: toma el tipo de
# la solicitud MÁS RECIENTE (SORT descendente por Fecha Solicitud) que coincide
# por placa (o placa de reemplazo) y # cliente; si no hay, por reserva.
#   ONHIRE:   una sola fórmula matricial (MAP) en P2, que se derrama.
#   RETORNOS: una fórmula por fila, sobre las solicitudes RECOLECCION.
# Regla de reemplazo (sólo ONHIRE): si la solicitud encontrada es ENTREGA (CAMBIO) y la placa de la fila es
# su placa de reemplazo (la unidad que sustituye a la que falló), y esa misma reserva tiene una
# ENTREGA (NUEVO) que no está en TRASLADO CANCELADO, la fila cuenta como ENTREGA (NUEVO): el reemplazo es la
# entrega real de la renta nueva. La unidad que falló conserva ENTREGA (CAMBIO) para no contarla dos veces.
# Protección: si la reserva ya estaba en FLOTA MES ANTERIOR (columna K, Booking No) no se convierte: un
# reemplazo de una renta del mes pasado no es una renta nueva.
FORMULA_P_ONHIRE = (
    "=MAP(A2:A,C2:C,M2:M,LAMBDA(cli,res,pla,IF(pla=\"\",\"\",LET("
    "sFec," + _SOL + "!$C$2:$C,sEst," + _SOL + "!$H$2:$H,sTip," + _SOL + "!$E$2:$E,sRes," + _SOL + "!$I$2:$I,"
    "sCli," + _SOL + "!$J$2:$J,sPla," + _SOL + "!$M$2:$M,sRem," + _SOL + "!$O$2:$O,"
    "vacio,HSTACK(\"\",\"\",\"\",\"\"),"
    "porPlaca,IFERROR(CHOOSEROWS(SORT(FILTER(HSTACK(sFec,sTip,sRes,sRem),LEFT(sTip,7)=\"ENTREGA\","
    "((sPla=pla)+(sRem=pla))>0,sCli=cli),1,FALSE),1),vacio),"
    "mejor,IF(INDEX(porPlaca,1,2)=\"\",IFERROR(CHOOSEROWS(SORT(FILTER(HSTACK(sFec,sTip,sRes,sRem),"
    "LEFT(sTip,7)=\"ENTREGA\",sRes=res),1,FALSE),1),vacio),porPlaca),"
    "tipoSol,INDEX(mejor,1,2),"
    "IF(tipoSol=\"\",\"\",IF(AND(tipoSol=\"ENTREGA (CAMBIO)\",UPPER(INDEX(mejor,1,4))=UPPER(pla),"
    "COUNTIFS(sRes,INDEX(mejor,1,3),sTip,\"ENTREGA (NUEVO)\",sEst,\"<>TRASLADO CANCELADO\")>0,"
    "COUNTIF(" + _FLOTA + "!$K:$K,INDEX(mejor,1,3))=0),\"ENTREGA (NUEVO)\",tipoSol))))))"
)
FORMULA_P_RETORNOS = (
    '=IF(M{r}="","",IFERROR(INDEX(SORT(FILTER({' + _SOL + "!$C$2:$C," + _SOL + "!$E$2:$E}," + _SOL
    + '!$E$2:$E="RECOLECCION",((' + _SOL + "!$I$2:$I=C{r})+((" + _SOL + "!$M$2:$M=M{r})*(" + _SOL
    + '!$J$2:$J=A{r})))>0),1,FALSE),1,2),""))'
)
# R (COMPARATIVO) es ahora la clasificación que cuenta el BALANCE, en una sola
# fórmula matricial en R2:
#   ONHIRE:   CAMBIO DE RESERVA si la placa ya estaba con ese cliente en la flota
#             del mes anterior; si no, el tipo de solicitud (P) o SIN SOLICITUD.
#   RETORNOS: RECOLECCION si hay solicitud de recolección y la placa no sigue con
#             ese cliente en otra reserva de ONHIRE; CAMBIO DE RESERVA o SIN
#             SOLICITUD en los demás casos.
_EN_FLOTA = (
    "COUNTIFS(" + _FLOTA + "!$C:$C,M2:M," + _FLOTA + "!$L:$L,A2:A)+COUNTIFS(" + _FLOTA + "!$C:$C,M2:M," + _FLOTA + "!$J:$J,B2:B)>0"
)
FORMULA_R_ONHIRE = '=ARRAYFORMULA(IF(M2:M="","",IF(' + _EN_FLOTA + ',"CAMBIO DE RESERVA",IF(P2:P="","SIN SOLICITUD",P2:P))))'
FORMULA_R_RETORNOS = (
    '=ARRAYFORMULA(IF(M2:M="","",IF((P2:P<>"")*((COUNTIFS(ONHIRE!$M:$M,M2:M,ONHIRE!$A:$A,A2:A,ONHIRE!$C:$C,"<>"&C2:C)'
    '+COUNTIFS(ONHIRE!$C:$C,C2:C,ONHIRE!$M:$M,"<>"&M2:M))=0),"RECOLECCION",IF(' + _EN_FLOTA
    + ',"CAMBIO DE RESERVA",IF(P2:P="","SIN SOLICITUD","CAMBIO DE RESERVA")))))'
)
# Columnas que son UNA fórmula matricial (en la fila 2) y por eso nada puede
# escribirse debajo de ellas; el resto de P:S va fórmula por fila.
FORMULAS_MATRICIALES = {
    "ONHIRE": {"P": FORMULA_P_ONHIRE, "R": FORMULA_R_ONHIRE},
    "RETORNOS": {"R": FORMULA_R_RETORNOS},
}
# Ejecutivo de la cuenta: columna H ("EJECUTIVO KAM") del libro DATA EJECUTIVOS DE
# CUENTAS, pestaña EJECUTIVOS, que la pestaña EJECUTIVO del BALANCE importa con
# IMPORTRANGE. Nuvia la llama EJECUTIVO REAL; ni EJECUTIVO ni EJECUTIVO PROHIRE
# del reporte de Maxinet sirven para el BALANCE.
FORMULA_S = '=IF(M{r}="","",XLOOKUP(B{r},EJECUTIVO!$B:$B,EJECUTIVO!$H:$H,"SIN ASIGNACIÓN"))'
FORMULAS_POR_FILA = {
    "ONHIRE": {"Q": FORMULA_Q, "S": FORMULA_S},
    "RETORNOS": {"P": FORMULA_P_RETORNOS, "Q": FORMULA_Q, "S": FORMULA_S},
}


def _con_fila(formula: str, fila: int) -> str:
    """Sustituye {r}; no se usa str.format porque RETORNOS!P lleva llaves de matriz."""
    return formula.replace("{r}", str(fila))

# Pestaña BALANCE (estructura de Nuvia del 6-oct): dos bloques, cada uno con la
# lista de ejecutivos (UNIQUE) y una columna por día del mes.
BALANCE_COL_INICIO = 3     # C
BALANCE_DIAS = 31          # C:AG
BALANCE_FILAS_EJEC = 8     # filas 2-9 (entregas) y 11-18 (retornos)
BALANCE_FILA_RETORNOS = 10
# Resaltado de Nuvia en BALANCE (días con al menos un movimiento), sobre las
# filas de ejecutivos de cada bloque, desde la columna A hasta el día 31.
BALANCE_RESALTADO = {
    "condition": {"type": "NUMBER_GREATER_THAN_EQ", "values": [{"userEnteredValue": "1"}]},
    "format": {"backgroundColor": {"red": 1, "green": 0.7529412}, "textFormat": {"bold": True}},
}

# PRONÓSTICO ENTREGAS: A1, F1, A3 y F3 como en el archivo de Nuvia, salvo la
# fecha de A3 y F3. C1 y H1 suman hasta la fila 1000, como dicen los textos de
# A1 y F1 (en su archivo sólo suman C3:C9 y H3:H35). A3 y F3 se derraman hacia
# abajo: nada se escribe debajo de ellas.
# Fecha del movimiento: Fecha Ent. (Q) y, si viene vacía, Fecha Rec. (R). Maxinet
# llena una u otra según el mes y mientras la solicitud espera proveedor sólo
# trae una; filtrar sólo por R perdía entregas y recolecciones por programar.
_FILTRO_PRONOSTICO = (
    "=IFERROR(LET(f,ARRAYFORMULA(IF('SOLICITUDES ENTREGAS / RECOLECCIONES'!Q2:Q<>\"\","
    "'SOLICITUDES ENTREGAS / RECOLECCIONES'!Q2:Q,'SOLICITUDES ENTREGAS / RECOLECCIONES'!R2:R)),"
    "QUERY(FILTER({{'SOLICITUDES ENTREGAS / RECOLECCIONES'!K2:K,'SOLICITUDES ENTREGAS / RECOLECCIONES'!L2:L,f}}, "
    "TRIM(UPPER('SOLICITUDES ENTREGAS / RECOLECCIONES'!E2:E))=\"{tipo}\", "
    "TRIM(UPPER('SOLICITUDES ENTREGAS / RECOLECCIONES'!H2:H))<>\"TRASLADO CANCELADO\", "
    "f<>\"\", f>=TODAY(), f<=TODAY()+7), "
    "\"select Col1, Col2, count(Col1), Col3 group by Col1, Col2, Col3 order by Col3, Col1 label count(Col1) ''\", 0)),"
    "\"Sin movimientos\")"
)
PRONOSTICO_CELDAS = {
    "A1": '="ENTREGAS: "&SUM(C3:C)&" placas en próximos 7 días"',
    "C1": "=SUM(C3:C1000)",
    "F1": '="RECOLECCIONES: "&SUM(H3:H)&" placas en próximos 7 días"',
    "H1": "=SUM(H3:H1000)",
    "A3": _FILTRO_PRONOSTICO.format(tipo="ENTREGA (NUEVO)"),
    "F3": _FILTRO_PRONOSTICO.format(tipo="RECOLECCION"),
}
PRONOSTICO_ENCABEZADO = ["CLIENTE", "GRUPO", "PLACAS", "FECHA", "", "CLIENTE", "GRUPO", "PLACAS", "FECHA"]


def _hoy_cdmx() -> date:
    return datetime.now(ZONA_CDMX).date()


def _dias_futuros_solicitudes() -> int:
    """Días después de hoy que abarca la descarga de SOLICITUDES. Nuvia pega
    también las solicitudes ya programadas (Fecha Rec. futura), que usan la
    columna P de RETORNOS y la pestaña PRONÓSTICO ENTREGAS."""
    valor = os.environ.get("SOLICITUDES_DIAS_FUTUROS", "").strip()
    if not valor:
        return SOLICITUDES_DIAS_FUTUROS_DEFAULT
    if not re.fullmatch(r"\d+", valor):
        raise ValueError("SOLICITUDES_DIAS_FUTUROS debe ser un entero de 0 en adelante")
    return int(valor)


def _instalar_reintentos_gspread() -> None:
    """Google Sheets limita las lecturas por minuto por usuario y esa cuota
    la comparten todos los procesos que usan la misma cuenta de servicio. Un
    429 se rechaza antes de procesarse, así que reintentar es seguro; los
    errores 5xx sólo se reintentan en lecturas (GET), para no duplicar una
    escritura."""
    original = HTTPClient.request

    def con_reintentos(self, method, *args, **kwargs):
        for intento in range(1, 7):
            try:
                return original(self, method, *args, **kwargs)
            except APIError as e:
                codigo = getattr(e.response, "status_code", None)
                reintentable = codigo == 429 or (codigo in (500, 502, 503) and str(method).lower() == "get")
                if not reintentable or intento == 6:
                    raise
                espera = 20 * intento
                log.warning("Google Sheets respondió %s; reintento %d de 5 en %d s", codigo, intento, espera)
                time.sleep(espera)

    HTTPClient.request = con_reintentos


def _parse_json_bom(resp: requests.Response):
    texto = resp.content.decode("utf-8-sig")
    try:
        return json.loads(texto)
    except json.JSONDecodeError:
        log.error("Respuesta de Maxinet no es JSON válido. Primeros 300 caracteres: %r", texto[:300])
        raise


def _post_con_reintentos(session: requests.Session, url: str, data: dict, intentos: int = 3):
    for n in range(1, intentos + 1):
        try:
            return session.post(url, data=data, timeout=120)
        except (requests.ConnectionError, requests.Timeout):
            if n == intentos:
                raise
            log.warning("Maxinet cortó la conexión (intento %d de %d); reintentando", n, intentos)
            time.sleep(5 * n)


def login_maxinet() -> requests.Session:
    base_url = os.environ["MAXINET_BASE_URL"].rstrip("/")
    session = requests.Session()
    resp = session.post(
        f"{base_url}/includes/users/AccessValidate.php",
        data={"email": os.environ["MAXINET_USER"], "password": os.environ["MAXINET_PASS"]},
    )
    data = _parse_json_bom(resp)
    if data.get("respuesta") == "error":
        raise RuntimeError(f"Login falló en Maxinet: {data.get('valor')}")
    log.info("Login en Maxinet exitoso")
    return session


def descargar_entregas_retornos(session: requests.Session, desde: date, hasta: date, tipo: str) -> list:
    base_url = os.environ["MAXINET_BASE_URL"].rstrip("/")
    resp = _post_con_reintentos(
        session, f"{base_url}/includes/reportesLP/reporte-entregas-retornos.php",
        {"Desde": desde.isoformat(), "Hasta": hasta.isoformat(), "Tipo": tipo},
    )
    return _parse_json_bom(resp)["data"]


def descargar_traslados(session: requests.Session, desde: date, hasta: date, tipo_solicitud: str) -> list:
    base_url = os.environ["MAXINET_BASE_URL"].rstrip("/")
    resp = _post_con_reintentos(
        session, f"{base_url}/includes/traslados/lp-traslados-solicitudes.php",
        {
            "criterio": "fecha_entrega_recoleccion", "Estatus": "1",
            "Desde": desde.isoformat(), "Hasta": hasta.isoformat(), "valueCriterio": "",
            "tipoSolicitud": tipo_solicitud, "permisoVerCostosLogistica": 0,
        },
    )
    return _parse_json_bom(resp)["data"]


def _sin_html(valor) -> str:
    if valor is None:
        return ""
    return re.sub(r"<[^>]+>", "", str(valor)).strip()


def _serial_fecha(texto: str):
    try:
        return (datetime.strptime(texto[:10], "%Y-%m-%d").date() - EPOCH_SHEETS).days
    except ValueError:
        return texto


def _serial_hora(texto: str):
    try:
        horas, minutos = texto.split(":")[:2]
        return (int(horas) * 60 + int(minutos)) / 1440
    except ValueError:
        return texto


def convertir_fila_er(fila: list) -> list:
    """Fila del reporte Entregas / Retornos -> A:O con los tipos del pegado
    manual (fechas y enteros reales, textos recortados)."""
    salida = []
    for i in range(15):
        texto = _sin_html(fila[i]) if i < len(fila) else ""
        if texto == "":
            salida.append("")
        elif i in ER_FECHAS:
            salida.append(_serial_fecha(texto))
        elif i in ER_ENTEROS and re.fullmatch(r"-?\d+", texto):
            salida.append(int(texto))
        else:
            salida.append(texto)
    return salida


def convertir_fila_traslado(fila: list) -> list:
    """Fila del reporte de traslados -> 43 columnas desde Folio (se
    descartan las columnas Detalle y PDF)."""
    salida = []
    for i, valor in enumerate(fila[2:45]):
        texto = _sin_html(valor)
        if texto == "":
            salida.append("")
            continue
        try:
            if i in RT_FECHA_HORA:
                salida.append((datetime.strptime(texto, "%Y-%m-%d %H:%M") - EPOCH_SHEETS_DT).total_seconds() / 86400)
            elif i in RT_FECHAS:
                salida.append(_serial_fecha(texto))
            elif i in RT_HORAS:
                salida.append(_serial_hora(texto))
            elif i in RT_COSTOS:
                salida.append(float(texto.replace("$", "").replace(",", "")))
            elif i in RT_ENTEROS and re.fullmatch(r"\d+", texto):
                salida.append(int(texto))
            else:
                salida.append(texto)
        except ValueError:
            salida.append(texto)
    return salida


def conectar_libro(variable: str):
    creds = service_account.Credentials.from_service_account_file(
        os.environ["GOOGLE_CREDS_PATH"], scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    return gspread.authorize(creds).open_by_key(os.environ[variable])


def _hoja_o_crear(libro, nombre: str, filas: int, columnas: int, oculta: bool = False):
    try:
        return libro.worksheet(nombre)
    except gspread.WorksheetNotFound:
        hoja = libro.add_worksheet(title=nombre, rows=filas, cols=columnas)
        if oculta:
            libro.batch_update({"requests": [{
                "updateSheetProperties": {"properties": {"sheetId": hoja.id, "hidden": True}, "fields": "hidden"},
            }]})
        log.info("Creada la pestaña %s", nombre)
        return hoja


def _peticiones_formato(hoja, indices_formato: list, ultima_fila: int) -> list:
    peticiones = []
    for indices, formato in indices_formato:
        for idx in indices:
            peticiones.append({"repeatCell": {
                "range": {"sheetId": hoja.id, "startRowIndex": 1, "endRowIndex": max(ultima_fila, 2),
                          "startColumnIndex": idx, "endColumnIndex": idx + 1},
                "cell": {"userEnteredFormat": {"numberFormat": formato}},
                "fields": "userEnteredFormat.numberFormat",
            }})
    return peticiones


def _quitar_tipos_de_tabla(libro, hoja) -> None:
    """Si la pestaña tiene una tabla de Sheets con tipos de columna, se los
    quita: un tipo de columna se impone a cualquier formato y en la copia
    venían desfasados del diseño anterior (PUDATE, RETURNDATE y DIAS como
    texto, DIAS como fecha), así que las fechas se guardaban como texto. Los
    formatos de estas pestañas los pone el script; la tabla y sus datos se
    conservan."""
    meta = libro.fetch_sheet_metadata(params={"fields": "sheets(properties(sheetId),tables(tableId,columnProperties))"})
    peticiones = []
    for s in meta.get("sheets", []):
        if s["properties"]["sheetId"] != hoja.id:
            continue
        for tabla in s.get("tables", []):
            columnas = tabla.get("columnProperties", [])
            if not any(c.get("columnType") not in (None, "COLUMN_TYPE_UNSPECIFIED") for c in columnas):
                continue
            nuevas = [{**c, "columnType": "COLUMN_TYPE_UNSPECIFIED"} for c in columnas]
            peticiones.append({"updateTable": {"table": {"tableId": tabla["tableId"], "columnProperties": nuevas},
                                               "fields": "columnProperties"}})
    if peticiones:
        libro.batch_update({"requests": peticiones})
        log.info("%s: se quitaron los tipos de columna de %d tabla(s) para que valgan los formatos del script", hoja.title, len(peticiones))


def _resetear_formato(libro, hoja, filas: int, columnas: int) -> None:
    """Quita el formato y las celdas combinadas que haya dejado el diseño
    anterior de una pestaña que se reconstruye (por ejemplo un formato de
    fecha en una columna de folios, o una fila combinada que se traga lo que
    se escribe en ella)."""
    rango = {"sheetId": hoja.id, "startRowIndex": 0, "endRowIndex": filas,
             "startColumnIndex": 0, "endColumnIndex": columnas}
    libro.batch_update({"requests": [
        {"unmergeCells": {"range": rango}},
        {"repeatCell": {"range": rango, "cell": {}, "fields": "userEnteredFormat"}},
    ]})


def _asegurar_tamano(hoja, filas: int, columnas: int) -> None:
    if hoja.row_count < filas:
        hoja.add_rows(filas - hoja.row_count + 200)
    if hoja.col_count < columnas:
        hoja.add_cols(columnas - hoja.col_count)


def _asegurar_formulas_matriciales(hoja, nombre_hoja: str) -> None:
    """P2 y R2 de ONHIRE (y R2 de RETORNOS) son una sola fórmula matricial que se
    derrama hacia abajo, como en el archivo de Nuvia. Si la celda tiene otra
    cosa (el diseño anterior las escribía por fila) se limpia toda la columna,
    porque cualquier valor debajo bloquearía el derrame con #REF!, y se escribe
    la fórmula. Si ya es la correcta no se toca nada."""
    for col, formula in FORMULAS_MATRICIALES.get(nombre_hoja, {}).items():
        actual = hoja.get(f"{col}2", value_render_option="FORMULA")
        actual = actual[0][0] if actual and actual[0] else ""
        if actual == formula:
            continue
        hoja.batch_clear([f"{col}2:{col}{hoja.row_count}"])
        hoja.update(values=[[formula]], range_name=f"{col}2", value_input_option="USER_ENTERED")
        log.info("%s: fórmula matricial de %s2 repuesta", nombre_hoja, col)


def cargar_entregas_retornos(libro, nombre_hoja: str, filas: list) -> None:
    """Reemplaza A2:O de ONHIRE o RETORNOS y mantiene P:S con las reglas de
    Nuvia: las columnas matriciales (ver FORMULAS_MATRICIALES) se aseguran una
    vez en la fila 2 y las demás (Q, S y, en RETORNOS, P) se extienden por fila.
    Primero escribe y luego limpia lo que sobre, para que la hoja nunca quede
    vacía a media corrida; el encabezado de la fila 1 se respeta si ya existe."""
    hoja = _hoja_o_crear(libro, nombre_hoja, 1000, len(ENCABEZADO_ER))
    _asegurar_tamano(hoja, len(filas) + 2, len(ENCABEZADO_ER))
    if hoja.row_values(1)[:len(ENCABEZADO_ER)] != ENCABEZADO_ER:
        if any(c.strip() for c in hoja.row_values(1)):
            log.warning("%s: el encabezado no coincide con el formato nuevo; se reconstruye toda la hoja", nombre_hoja)
            hoja.clear()
            _resetear_formato(libro, hoja, hoja.row_count, hoja.col_count)
        hoja.update(values=[ENCABEZADO_ER], range_name="A1", value_input_option="RAW")

    previas = len([c for c in hoja.col_values(1)[1:] if c.strip()])
    valores = [convertir_fila_er(f) for f in filas]
    ultima = len(valores) + 1
    # El formato va antes que los valores: un número escrito en una celda con
    # formato de texto se guarda como texto, y cambiar el formato después no
    # lo convierte.
    _quitar_tipos_de_tabla(libro, hoja)
    libro.batch_update({"requests": _peticiones_formato(hoja, ER_FORMATOS, ultima)})
    _asegurar_formulas_matriciales(hoja, nombre_hoja)
    por_fila = FORMULAS_POR_FILA[nombre_hoja]
    if valores:
        hoja.update(values=valores, range_name=f"A2:O{ultima}", value_input_option="RAW")
        hoja.batch_update(
            [{"range": f"{col}2:{col}{ultima}", "values": [[_con_fila(f, r)] for r in range(2, ultima + 1)]}
             for col, f in por_fila.items()],
            value_input_option="USER_ENTERED")
    if previas > len(valores):
        # Sólo lo que se escribe fila por fila: la columna matricial no se limpia
        # (borraría la fórmula de la fila 2 y con ella todo el derrame).
        sobrante = [f"A{ultima + 1}:O{hoja.row_count}"] + [f"{col}{ultima + 1}:{col}{hoja.row_count}" for col in por_fila]
        hoja.batch_clear(sobrante)
    log.info("%s: %d filas escritas en A2:O%d (P:S al día; antes había %d)", nombre_hoja, len(valores), ultima, previas)


def cargar_reporte_maxinet(libro, entregas: list, recolecciones: list) -> None:
    hoja = _hoja_o_crear(libro, HOJA_REPORTE, 1000, len(ENCABEZADO_REPORTE))
    valores = [convertir_fila_traslado(f) for f in entregas + recolecciones]
    _asegurar_tamano(hoja, len(valores) + 2, len(ENCABEZADO_REPORTE))
    if hoja.row_values(1)[:len(ENCABEZADO_REPORTE)] != ENCABEZADO_REPORTE:
        if any(c.strip() for c in hoja.row_values(1)):
            log.warning("%s: el encabezado no coincide con el formato nuevo; se reconstruye toda la hoja", HOJA_REPORTE)
            hoja.clear()
            _resetear_formato(libro, hoja, hoja.row_count, hoja.col_count)
        hoja.update(values=[ENCABEZADO_REPORTE], range_name="A1", value_input_option="RAW")

    previas = len([c for c in hoja.col_values(1)[1:] if c.strip()])
    ultima = len(valores) + 1
    _quitar_tipos_de_tabla(libro, hoja)
    libro.batch_update({"requests": _peticiones_formato(hoja, RT_FORMATOS, ultima)})
    if valores:
        hoja.update(values=valores, range_name=f"A2:AQ{ultima}", value_input_option="RAW")
    if previas > len(valores):
        hoja.batch_clear([f"A{ultima + 1}:AQ{hoja.row_count}"])
    log.info("%s: %d solicitudes escritas (%d entregas, %d recolecciones; antes había %d)",
             HOJA_REPORTE, len(valores), len(entregas), len(recolecciones), previas)


def _mes_de_serial(serial) -> str:
    return (EPOCH_SHEETS + timedelta(days=int(serial))).strftime("%Y-%m")


def archivar_mes_cerrado(libro, hoy: date) -> None:
    """Si RETORNOS todavía trae devoluciones de un mes anterior, guarda
    ONHIRE, RETORNOS y SOLICITUDES de ese mes como valores en pestañas
    ocultas antes de que se sobrescriban."""
    try:
        fechas = libro.worksheet(HOJA_RETORNOS).get("F2:F", value_render_option="UNFORMATTED_VALUE")
    except gspread.WorksheetNotFound:
        return
    series = [f[0] for f in fechas if f and isinstance(f[0], (int, float))]
    if not series:
        return
    mes_datos = _mes_de_serial(max(series))
    if mes_datos >= hoy.strftime("%Y-%m"):
        return
    existentes = {w.title for w in libro.worksheets()}
    for nombre in (HOJA_ONHIRE, HOJA_RETORNOS, HOJA_REPORTE):
        destino = f"{nombre} {mes_datos}"
        if destino in existentes or nombre not in existentes:
            continue
        valores = libro.worksheet(nombre).get_all_values(value_render_option="UNFORMATTED_VALUE")
        valores = [[c for c in fila[:15 if nombre != HOJA_REPORTE else 43]] for fila in valores if any(str(c).strip() for c in fila)]
        copia = _hoja_o_crear(libro, destino, len(valores) + 10, 43, oculta=True)
        copia.update(values=valores, range_name="A1", value_input_option="RAW")
        log.info("Archivado el mes %s: %s (%d filas)", mes_datos, destino, len(valores) - 1)


def _flota_desde_query(libro_query) -> list:
    """Flota ON HIRE en el formato de FLOTA MES ANTERIOR (12 columnas), una
    fila por placa, tomada de la línea RENT de la pestaña QUERY."""
    filas = libro_query.worksheet(os.environ.get("WORKSHEET_QUERY_NAME", "QUERY").strip()).get("A2:O", value_render_option="UNFORMATTED_VALUE")
    por_placa = {}
    for f in filas:
        f = list(f) + [""] * (15 - len(f))
        placa = str(f[2]).strip()
        if not placa or str(f[12]).strip() != "RENT":
            continue
        por_placa[placa] = [
            "", str(f[14]).strip(), placa, "", "", "", _serial_fecha(str(f[4])) if f[4] != "" else "",
            _serial_fecha(str(f[5])) if f[5] != "" else "", "ON HIRE", str(f[3]).strip(), str(f[0]).strip(), "",
        ]
    return sorted(por_placa.values(), key=lambda x: x[2])


def rotar_flota_mes_anterior(libro, libro_query, hoy: date) -> None:
    """Mantiene FLOTA ACTUAL con la flota de la última corrida y, el primer
    día de un mes nuevo, la pasa a FLOTA MES ANTERIOR (lo que usa la columna
    Q de ONHIRE y RETORNOS). El mes de los datos de FLOTA ACTUAL va en N1."""
    mes_actual = hoy.strftime("%Y-%m")
    hoja_actual = _hoja_o_crear(libro, HOJA_FLOTA_ACTUAL, 1500, 14, oculta=True)
    mes_guardado = str(hoja_actual.acell("N1").value or "").strip()

    if mes_guardado and mes_guardado < mes_actual:
        previas = hoja_actual.get("A2:L", value_render_option="UNFORMATTED_VALUE")
        if previas:
            anterior = _hoja_o_crear(libro, HOJA_FLOTA_ANTERIOR, 1000, len(ENCABEZADO_FLOTA))
            _asegurar_tamano(anterior, len(previas) + 2, len(ENCABEZADO_FLOTA))
            anterior.update(values=[ENCABEZADO_FLOTA], range_name="A1", value_input_option="RAW")
            anterior.update(values=previas, range_name=f"A2:L{len(previas) + 1}", value_input_option="RAW")
            sobrantes = anterior.row_count
            if sobrantes > len(previas) + 1:
                anterior.batch_clear([f"A{len(previas) + 2}:L{sobrantes}"])
            log.info("FLOTA MES ANTERIOR actualizada con la flota de %s (%d placas)", mes_guardado, len(previas))

    flota = _flota_desde_query(libro_query)
    if not flota:
        log.warning("La pestaña QUERY no trajo flota ON HIRE; FLOTA ACTUAL no se actualiza")
        return
    _asegurar_tamano(hoja_actual, len(flota) + 2, 14)
    hoja_actual.update(values=[ENCABEZADO_FLOTA], range_name="A1", value_input_option="RAW")
    hoja_actual.update(values=flota, range_name=f"A2:L{len(flota) + 1}", value_input_option="RAW")
    if hoja_actual.row_count > len(flota) + 1:
        hoja_actual.batch_clear([f"A{len(flota) + 2}:L{hoja_actual.row_count}"])
    hoja_actual.update(values=[[mes_actual]], range_name="N1", value_input_option="RAW")
    log.info("FLOTA ACTUAL: %d placas ON HIRE (mes %s)", len(flota), mes_actual)


BALANCE_FILA_RESUMEN = 21         # encabezado del resumen por ejecutivo (como en el de Nuvia)
BALANCE_FILAS_RESUMEN = 16        # filas de ejecutivos del resumen (22-37)


def _formulas_balance(hoy: date) -> tuple:
    """Valores y fórmulas de BALANCE como las tiene Nuvia: la lista de
    ejecutivos sale de UNIQUE sobre la columna S ("EJECUTIVO REAL") de ONHIRE
    y RETORNOS; cada celda cuenta las entregas nuevas (ONHIRE, COMPARATIVO =
    ENTREGA (NUEVO)) o las recolecciones (RETORNOS, COMPARATIVO = RECOLECCION)
    de ese ejecutivo ese día. Desde el 30-oct Nuvia cuenta por la columna R y
    no por la P. Las filas de ejecutivos que sobran quedan vacías (IF sobre la
    columna A) para que un COUNTIFS con criterio vacío no cuente celdas en
    blanco. Debajo, desde la fila 21, el resumen ejecutivo | entregas |
    retornos del mes."""
    columnas = BALANCE_COL_INICIO + BALANCE_DIAS - 1
    primer_dia = (hoy.replace(day=1) - EPOCH_SHEETS).days
    letra = lambda n: gspread.utils.rowcol_to_a1(1, n)[:-1]
    ultima = letra(columnas)
    primera = letra(BALANCE_COL_INICIO)

    filas = {}
    filas[1] = ["=UNIQUE(ONHIRE!S:S)", "TOTAL DE ENTREGAS"] + [primer_dia + k for k in range(BALANCE_DIAS)]
    for r in range(2, 2 + BALANCE_FILAS_EJEC):
        fila = [None, f'=IF($A{r}="","",SUM({primera}{r}:{ultima}{r}))']
        for c in range(BALANCE_COL_INICIO, columnas + 1):
            col = letra(c)
            fila.append(f'=IF($A{r}="","",COUNTIFS(ONHIRE!$S:$S,$A{r},ONHIRE!$E:$E,{col}$1,ONHIRE!$R:$R,"ENTREGA (NUEVO)"))')
        filas[r] = fila
    h = BALANCE_FILA_RETORNOS
    filas[h] = ["=UNIQUE(RETORNOS!S:S)", "TOTAL DE RETORNOS"] + [f"={letra(c)}1" for c in range(BALANCE_COL_INICIO, columnas + 1)]
    for r in range(h + 1, h + 1 + BALANCE_FILAS_EJEC):
        fila = [None, f'=IF($A{r}="","",SUM({primera}{r}:{ultima}{r}))']
        for c in range(BALANCE_COL_INICIO, columnas + 1):
            col = letra(c)
            fila.append(f'=IF($A{r}="","",COUNTIFS(RETORNOS!$S:$S,$A{r},RETORNOS!$F:$F,{col}${h},RETORNOS!$R:$R,"RECOLECCION"))')
        filas[r] = fila
    # Resumen: A es el UNIQUE de las dos listas (sin vacíos); B y C buscan el total de cada bloque.
    e0, e1 = 2, 1 + BALANCE_FILAS_EJEC
    r0, r1 = h + 1, h + BALANCE_FILAS_EJEC
    fin_bloques = r1
    f0 = BALANCE_FILA_RESUMEN
    filas[f0] = [f'=UNIQUE(FILTER(A1:A{fin_bloques},A1:A{fin_bloques}<>""))', "ENTREGAS", "RETORNOS"]
    for r in range(f0 + 1, f0 + 1 + BALANCE_FILAS_RESUMEN):
        filas[r] = [
            None,
            f'=IF($A{r}="","",XLOOKUP($A{r},$A${e0}:$A${e1},$B${e0}:$B${e1},0))',
            f'=IF($A{r}="","",XLOOKUP($A{r},$A${r0}:$A${r1},$B${r0}:$B${r1},0))',
        ]
    return filas, columnas


def actualizar_balance(libro, hoy: date) -> None:
    """Deja la pestaña BALANCE con la estructura de Nuvia y los días del mes
    en curso (C1 es el día 1). Cada corrida sólo reescribe si la estructura
    cambió (fórmulas de conteo o resumen) o si cambió el mes; si la pestaña
    está protegida sólo avisa."""
    try:
        hoja = libro.worksheet(HOJA_BALANCE)
        filas, columnas = _formulas_balance(hoy)
        f0 = BALANCE_FILA_RESUMEN
        actual = hoja.batch_get(["A1:C2", f"A{f0}:C{f0 + 1}"], value_render_option="FORMULA")
        fila1 = (actual[0][0] if actual[0] else []) + [""] * 3
        fila2 = (actual[0][1] if len(actual[0]) > 1 else []) + [""] * 3
        resumen = (actual[1][0] if actual[1] else []) + [""] * 3
        if (fila1[:3] == filas[1][:3] and fila2[2] == filas[2][2] and resumen[:3] == filas[f0][:3]):
            return
        _asegurar_tamano(hoja, f0 + BALANCE_FILAS_RESUMEN + 2, columnas)
        hoja.batch_clear([f"A1:AH{hoja.row_count}"])
        _resetear_formato(libro, hoja, hoja.row_count, hoja.col_count)
        # fila 1 y fila 10 primero (UNIQUE), luego el resto
        valores = {r: [("" if v is None else v) for v in filas[r]] for r in filas}
        hoja.update(values=[valores[r] for r in range(1, 2 + BALANCE_FILAS_EJEC)], range_name="A1", value_input_option="USER_ENTERED")
        hoja.update(values=[valores[r] for r in range(BALANCE_FILA_RETORNOS, BALANCE_FILA_RETORNOS + 1 + BALANCE_FILAS_EJEC)],
                    range_name=f"A{BALANCE_FILA_RETORNOS}", value_input_option="USER_ENTERED")
        hoja.update(values=[valores[r] for r in range(f0, f0 + 1 + BALANCE_FILAS_RESUMEN)], range_name=f"A{f0}", value_input_option="USER_ENTERED")
        fmt_fecha = {"numberFormat": {"type": "DATE", "pattern": "yyyy-mm-dd"}, "textFormat": {"bold": True}}
        fmt_negrita = {"textFormat": {"bold": True}}
        peticiones = []
        for fila_idx, ancho_ini in ((0, BALANCE_COL_INICIO - 1), (BALANCE_FILA_RETORNOS - 1, BALANCE_COL_INICIO - 1)):
            peticiones.append({"repeatCell": {
                "range": {"sheetId": hoja.id, "startRowIndex": fila_idx, "endRowIndex": fila_idx + 1,
                          "startColumnIndex": ancho_ini, "endColumnIndex": columnas},
                "cell": {"userEnteredFormat": fmt_fecha}, "fields": "userEnteredFormat(numberFormat,textFormat)"}})
            peticiones.append({"repeatCell": {
                "range": {"sheetId": hoja.id, "startRowIndex": fila_idx, "endRowIndex": fila_idx + 1,
                          "startColumnIndex": 0, "endColumnIndex": 2},
                "cell": {"userEnteredFormat": fmt_negrita}, "fields": "userEnteredFormat.textFormat"}})
        peticiones.append({"repeatCell": {
            "range": {"sheetId": hoja.id, "startRowIndex": f0 - 1, "endRowIndex": f0, "startColumnIndex": 0, "endColumnIndex": 3},
            "cell": {"userEnteredFormat": fmt_negrita}, "fields": "userEnteredFormat.textFormat"}})
        libro.batch_update({"requests": peticiones})
        log.info("BALANCE: estructura reconstruida para %s", hoy.strftime("%Y-%m"))
    except (gspread.WorksheetNotFound, APIError) as e:
        log.warning("BALANCE: no se pudo actualizar la pestaña (%s)", type(e).__name__)


def asegurar_resaltado_balance(libro) -> None:
    """Deja en BALANCE una sola regla de formato condicional, la de Nuvia
    (>= 1 en naranja y negrita), sobre las filas de ejecutivos de los dos
    bloques (2-9 y 11-18) desde la columna A hasta el día 31. Sólo escribe
    si las reglas actuales son distintas."""
    try:
        hoja = libro.worksheet(HOJA_BALANCE)
        meta = libro.fetch_sheet_metadata(params={"fields": "sheets(properties(sheetId,gridProperties),conditionalFormats)"})
        datos = next(s for s in meta["sheets"] if s["properties"]["sheetId"] == hoja.id)
        ultima_col = min(BALANCE_COL_INICIO + BALANCE_DIAS, datos["properties"]["gridProperties"]["columnCount"])
        rangos = [
            {"sheetId": hoja.id, "startRowIndex": inicio, "endRowIndex": inicio + BALANCE_FILAS_EJEC,
             "startColumnIndex": 0, "endColumnIndex": ultima_col}
            for inicio in (1, BALANCE_FILA_RETORNOS)
        ]
        actuales = datos.get("conditionalFormats", [])
        if (len(actuales) == 1 and actuales[0].get("ranges") == rangos
                and actuales[0].get("booleanRule", {}).get("condition") == BALANCE_RESALTADO["condition"]):
            return
        peticiones = [{"deleteConditionalFormatRule": {"sheetId": hoja.id, "index": i}} for i in reversed(range(len(actuales)))]
        peticiones.append({"addConditionalFormatRule": {"index": 0, "rule": {"ranges": rangos, "booleanRule": BALANCE_RESALTADO}}})
        libro.batch_update({"requests": peticiones})
        log.info("BALANCE: formato condicional ajustado a los bloques de ejecutivos (antes había %d regla(s))", len(actuales))
    except (gspread.WorksheetNotFound, APIError) as e:
        log.warning("BALANCE: no se pudo ajustar el formato condicional (%s)", type(e).__name__)


def _formato_pronostico(hoja) -> list:
    """Formato del archivo de Nuvia: títulos en verde (entregas) y naranja
    (recolecciones), encabezados en negrita, PLACAS centrado y FECHA como
    fecha. Sólo se aplica al crear la pestaña."""
    def rango(f0, f1, c0, c1):
        return {"sheetId": hoja.id, "startRowIndex": f0, "endRowIndex": f1, "startColumnIndex": c0, "endColumnIndex": c1}

    def celda(r, formato, campos):
        return {"repeatCell": {"range": r, "cell": {"userEnteredFormat": formato}, "fields": f"userEnteredFormat({campos})"}}

    verde = {"red": 0.20392157, "green": 0.65882355, "blue": 0.3254902}
    naranja = {"red": 1, "green": 0.42745098, "blue": 0.003921569}
    numero = {"numberFormat": {"type": "NUMBER", "pattern": "0"}, "horizontalAlignment": "CENTER"}
    fecha = {"numberFormat": {"type": "DATE", "pattern": "yyyy-mm-dd"}}
    peticiones = [
        celda(rango(0, 1, 0, 4), {"backgroundColor": verde, "textFormat": {"bold": True}}, "backgroundColor,textFormat"),
        celda(rango(0, 1, 5, 12), {"backgroundColor": naranja, "textFormat": {"bold": True}}, "backgroundColor,textFormat"),
        celda(rango(0, 1, 2, 4), {"horizontalAlignment": "CENTER"}, "horizontalAlignment"),
        celda(rango(0, 1, 7, 8), {"horizontalAlignment": "CENTER"}, "horizontalAlignment"),
        celda(rango(1, 2, 0, 12), {"textFormat": {"bold": True}}, "textFormat"),
        celda(rango(1, 2, 3, 4), {"horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE", "wrapStrategy": "WRAP"},
              "horizontalAlignment,verticalAlignment,wrapStrategy"),
        celda(rango(2, 1000, 2, 3), numero, "numberFormat,horizontalAlignment"),
        celda(rango(2, 1000, 7, 8), numero, "numberFormat,horizontalAlignment"),
        celda(rango(2, 1000, 3, 4), {**fecha, "horizontalAlignment": "CENTER"}, "numberFormat,horizontalAlignment"),
        celda(rango(2, 1000, 8, 12), fecha, "numberFormat"),
    ]
    for col, ancho in enumerate([340, 100, 66, 100, 100, 342, 100, 100, 100, 100, 100, 100]):
        peticiones.append({"updateDimensionProperties": {
            "range": {"sheetId": hoja.id, "dimension": "COLUMNS", "startIndex": col, "endIndex": col + 1},
            "properties": {"pixelSize": ancho}, "fields": "pixelSize"}})
    return peticiones


def asegurar_pronostico(libro) -> None:
    """Crea PRONÓSTICO ENTREGAS (junto a SOLICITUDES, como en el archivo de
    Nuvia) si no existe y repone sus fórmulas y encabezados si cambiaron.
    Nunca escribe dentro del derrame de A3 y F3."""
    try:
        try:
            hoja = libro.worksheet(HOJA_PRONOSTICO)
            nueva = False
        except gspread.WorksheetNotFound:
            indice = next((w.index + 1 for w in libro.worksheets() if w.title == HOJA_REPORTE), None)
            hoja = libro.add_worksheet(title=HOJA_PRONOSTICO, rows=1000, cols=24, index=indice)
            nueva = True
        actuales = hoja.batch_get(["A1:I3"], value_render_option="FORMULA")[0]
        actuales = [list(f) + [""] * (9 - len(f)) for f in actuales] + [[""] * 9] * (3 - len(actuales))
        cambios = []
        for a1, formula in PRONOSTICO_CELDAS.items():
            fila, col = gspread.utils.a1_to_rowcol(a1)
            if actuales[fila - 1][col - 1] != formula:
                cambios.append({"range": a1, "values": [[formula]]})
        if actuales[1] != PRONOSTICO_ENCABEZADO:
            cambios.append({"range": "A2:I2", "values": [PRONOSTICO_ENCABEZADO]})
        if nueva:
            libro.batch_update({"requests": _formato_pronostico(hoja)})
        if cambios:
            hoja.batch_update(cambios, value_input_option="USER_ENTERED")
            log.info("%s: %s; %d rango(s) de fórmulas o encabezados escritos", HOJA_PRONOSTICO,
                     "pestaña creada" if nueva else "fórmulas repuestas", len(cambios))
    except APIError as e:
        log.warning("%s: no se pudo mantener la pestaña (%s)", HOJA_PRONOSTICO, type(e).__name__)


def verificar_errores(libro) -> None:
    errores = {"#REF!", "#VALUE!", "#N/A", "#DIV/0!", "#NAME?", "#NUM!", "#NULL!", "#ERROR!"}
    for nombre in (HOJA_ONHIRE, HOJA_RETORNOS):
        hoja = libro.worksheet(nombre)
        valores = hoja.get("P2:S", value_render_option="FORMATTED_VALUE")
        malas = sum(1 for fila in valores for c in fila if c in errores)
        sin_kam = sum(1 for fila in valores if len(fila) < 4 or fila[3] in ("", "PENDIENTE", "SIN ASIGNACIÓN"))
        por_tipo = Counter(fila[2] for fila in valores if len(fila) > 2 and fila[2])
        resumen = ", ".join(f"{n} {k}" for k, n in sorted(por_tipo.items()))
        log.info("%s: COMPARATIVO (R): %s; %d sin ejecutivo, %d errores en P:S", nombre, resumen or "sin filas", sin_kam, malas)
    # BALANCE (p. ej. un UNIQUE de ejecutivos que ya no cabe en su bloque) y
    # el derrame del pronóstico.
    for rango in (f"{HOJA_BALANCE}!A1:AG{BALANCE_FILA_RESUMEN + BALANCE_FILAS_RESUMEN}", f"'{HOJA_PRONOSTICO}'!A1:I1000"):
        try:
            valores = libro.values_get(rango, params={"valueRenderOption": "FORMATTED_VALUE"}).get("values", [])
        except APIError:
            continue
        malas = sum(1 for fila in valores for c in fila if c in errores)
        if malas:
            log.warning("%s: %d celdas con error", rango, malas)
    try:
        pron = libro.values_get(f"'{HOJA_PRONOSTICO}'!A1:I1", params={"valueRenderOption": "UNFORMATTED_VALUE"}).get("values", [[]])[0]
        pron += [""] * (8 - len(pron))
        log.info("%s: %s placas a entregar y %s a recolectar en los próximos 7 días", HOJA_PRONOSTICO, pron[2], pron[7])
    except APIError:
        pass


def main():
    try:
        _instalar_reintentos_gspread()
        hoy = _hoy_cdmx()
        desde = hoy.replace(day=1)
        hasta_solicitudes = hoy + timedelta(days=_dias_futuros_solicitudes())
        session = login_maxinet()

        entregas = descargar_entregas_retornos(session, desde, hoy, "ENTREGAS")
        retornos = descargar_entregas_retornos(session, desde, hoy, "RETORNOS")
        traslados_ent = descargar_traslados(session, desde, hasta_solicitudes, "entregas")
        traslados_rec = descargar_traslados(session, desde, hasta_solicitudes, "recolecciones")
        log.info("Maxinet %s a %s: %d entregas, %d retornos; solicitudes hasta %s: %d de entrega, %d de recolección",
                 desde, hoy, len(entregas), len(retornos), hasta_solicitudes, len(traslados_ent), len(traslados_rec))
        if not entregas and not retornos and hoy.day > 1:
            raise RuntimeError("Maxinet no regresó entregas ni retornos del mes; no se sobrescribe nada")

        libro = conectar_libro("SPREADSHEET_ID_BALANCE")
        libro_query = conectar_libro("SPREADSHEET_ID_QUERY")

        archivar_mes_cerrado(libro, hoy)
        rotar_flota_mes_anterior(libro, libro_query, hoy)
        cargar_reporte_maxinet(libro, traslados_ent, traslados_rec)
        cargar_entregas_retornos(libro, HOJA_ONHIRE, entregas)
        cargar_entregas_retornos(libro, HOJA_RETORNOS, retornos)
        actualizar_balance(libro, hoy)
        asegurar_resaltado_balance(libro)
        asegurar_pronostico(libro)
        verificar_errores(libro)
        log.info("BALANCE: actualización completada con éxito")
    except Exception:
        log.exception("Error en la actualización del BALANCE")
        sys.exit(1)


if __name__ == "__main__":
    main()
