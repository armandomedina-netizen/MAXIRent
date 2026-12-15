"""
Automatización diaria: login + descarga de datos de flota desde Maxinet
(vía requests, sin navegador) y actualización de datos en un Google Sheet
(sin borrar columnas índice).

Endpoint confirmado a partir del HTML/JS reales de Maxinet:
    Login:  POST {MAXINET_BASE_URL}/includes/users/AccessValidate.php
            body: email=<usuario>, password=<contraseña>
    Datos:  POST {MAXINET_BASE_URL}/includes/gpsrt/reporte-flota-maxirent.php
            body: Desde=YYYY-MM-DD, Hasta=YYYY-MM-DD
            respuesta: JSON estilo DataTables, con "data" = lista de listas
            (cada fila es un array de valores, mismo orden que COLUMNAS)

Requiere:
    pip install requests pandas gspread google-auth google-auth-oauthlib

Variables de entorno esperadas (usar un gestor de secretos, nunca hardcodear):
    MAXINET_BASE_URL     -> ej: http://189.206.77.107:8888/maxinetv2
    MAXINET_USER         -> usuario de Maxinet (parte antes de @maxirent.com.mx)
    MAXINET_PASS         -> contraseña de Maxinet
    GOOGLE_CREDS_PATH        -> ruta al JSON de la cuenta de servicio de Google
    SPREADSHEET_ID           -> ID del primer Google Sheet (rango B:AP)
    WORKSHEET_NAME           -> pestaña dentro del primer Sheet
    SPREADSHEET_ID_SECUNDARIO -> ID del segundo archivo de Sheets (FLOTA LP / UTILIZACION V3)
    WORKSHEET_FLOTA_LP       -> nombre de la pestaña "FLOTA LP"
    WORKSHEET_UTILIZACION    -> pestaña de utilización por día (hoy "REPORTE DE FLOTA", antes
                                "UTILIZACION V3"): nombre o gid; opcional, ver PESTANA_UTILIZACION
    WORKSHEET_GRUPO_AUTOS    -> pestaña de flota por grupo (hoy "FLOTA POR GRUPO", antes
                                "UTI. GRUPO DE AUTOS V1"): nombre o gid; opcional, ver PESTANA_GRUPO_AUTOS
    WORKSHEET_DURACION_ACTIVAS / WORKSHEET_DURACION_RETORNOS -> pestañas "Duracion de rentas" y
                                "Duración retornos" (nombre o gid); opcionales, ver PESTANA_DURACION_*

Flujo completo de la automatización diaria:
    1. Login en Maxinet + descarga de datos de flota del día anterior.
    2. Sobrescribe el rango de DATOS B2:AP... del primer Sheet (columna A,
       la fila de encabezados reales (fila 1), y lo que está a la derecha
       de AP tienen su propia estructura fija -> no se tocan).
    3. Pega el mismo bloque de datos (incluyendo columna A vacía, desde
       A2:AP...) en la pestaña "FLOTA LP" del segundo archivo. La fila de
       encabezados reales (fila 1) tampoco se toca ahí.
    4. En la pestaña "UTILIZACION V3" (tablero tipo calendario, 1 columna
       por día): encuentra la columna de "ayer" en la fila 2, copia las
       fórmulas de la columna anterior hacia ella, y convierte la columna
       anterior a valores fijos (para no acumular peso en el archivo).

Estructura del primer Sheet (confirmada por el usuario):
    - Encabezados reales en la fila 1, columnas B a AP (41 columnas) -> son
      fijos del archivo, la automatización NUNCA los sobrescribe (aunque el
      orden o nombre de columnas del reporte de Maxinet cambiara, la
      estructura del Sheet manda).
    - Datos desde la fila 2 hacia abajo (inmediatamente debajo del
      encabezado, sin renglón en blanco de por medio).
    - La columna A y todo lo que esté a la derecha de AP tiene fórmulas
      propias del Sheet -> NUNCA se tocan.
    - Cada corrida SOBRESCRIBE por completo el bloque de datos (no se hace
      merge/match por fila; el reporte de Maxinet reemplaza al anterior).
"""

import os
import re
import difflib
import sys
import unicodedata
import copy
import time
import json
import logging
from bisect import bisect_right
from collections import Counter
from datetime import date, datetime, timedelta

import requests
from zoneinfo import ZoneInfo
import pandas as pd
import gspread
from gspread.http_client import HTTPClient
from google.oauth2 import service_account
from dotenv import load_dotenv

# Carga las variables desde un archivo ".env" junto a este script (uso local;
# en cada máquina, copiar env.mac o env.windows como ".env"). En GitHub
# Actions no existe ese archivo y las variables ya vienen del entorno
# (Secrets), así que esta llamada simplemente no hace nada.
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("maxinet_sync")

# Tolerancia a filtros activos en las hojas (módulo común, ver automations/_comun): si Sheets rechaza una copia porque la
# fila modelo está oculta por un filtro, se reintenta con una fila visible o con el filtro suspendido y restaurado.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "_comun", "lib"))
import filtros_sheets  # noqa: E402

filtros_sheets.instalar()

# Mismo orden de columnas confirmado en el HTML y en el Excel de ejemplo
# (la columna vacía inicial del reporte -checkbox/acciones- se descarta).
# El 9-oct-2026 Maxinet agregó VIN y EntryDate al final del reporte (41
# columnas, antes 39): el sync completo falló con "39 columns passed, passed
# data had 41 columns" hasta que se agregaron aquí y el rango pasó a B:AP.
# El 4-nov-2026 agregó "Meses uso" (42 columnas): el sync falló con "trae [42]
# columnas y el script espera 41". Esa columna no cabe en el bloque B:AP (a su
# derecha están las fórmulas de la base: AQ:AS) y no se escribe en él: ver
# COLUMNAS_FUERA_DE_BLOQUE.
# El 26-nov-2026 agregó siete columnas más al final (49 columnas): Precio Compra,
# MOI (sin iva), Precio caja, Total MOI, Dep. Mensual, Dep. Acumulada y
# Remanente ajustado 14%. El sync completo falló con "trae [49] columnas y el
# script espera 42". Tampoco caben en B:AP: cada una va en la columna de la base
# que lleve su encabezado (ADR 0035).
COLUMNAS = [
    "Fecha", "Estado", "Placa", "BSite", "CurrentSite", "Segmento",
    "Estatus Vehiculo", "Geocerca", "Odometro", "Km", "Nombre Geocerca",
    "Ultimo Msj", "Semaforo dias s/reportar", "Dias s/reportar",
    "No. Dispositivos", "RT", "VIRTUAL", "DELTA", "Ubicacion", "Grupo",
    "Marca", "Modelo", "Reserva Actual", "# Cliente Actual", "Cliente Actual",
    "PUSite Actual", "PUDate Actual", "ReturnDate Actual", "Booked_by",
    "Reserva Ult. Renta", "Cliente Ult. Renta", "PUDate Ult. Renta",
    "Proxima Reserva", "Cliente Prox. Reserva", "PUDate Prox. Reserva",
    "Memo Reserva actual", "Comentario", "Fecha Ult.Coment.",
    "Responsable Ult.Coment.", "VIN", "EntryDate", "Meses uso",
    "Precio Compra", "MOI (sin iva)", "Precio caja", "Total MOI",
    "Dep. Mensual", "Dep. Acumulada", "Remanente ajustado 14%",
]

# Columnas del reporte que NO van en el bloque contiguo B:AP de la base: se
# escriben cada una en la columna de la base cuyo encabezado (fila 1) se llama
# igual, para no pisar las fórmulas de la derecha (ver
# actualizar_columnas_fuera_del_bloque). El resto, en el orden del reporte, es
# el bloque B:AP (COL_INICIO:COL_FIN).
COLUMNAS_FUERA_DE_BLOQUE = (
    "Meses uso", "Precio Compra", "MOI (sin iva)", "Precio caja", "Total MOI",
    "Dep. Mensual", "Dep. Acumulada", "Remanente ajustado 14%",
)
COLUMNAS_BLOQUE = [c for c in COLUMNAS if c not in COLUMNAS_FUERA_DE_BLOQUE]


ZONA_CDMX = ZoneInfo("America/Mexico_City")


def _hoy_cdmx() -> date:
    """Fecha de hoy en Ciudad de México. El servidor de GitHub Actions
    trabaja en UTC: después de las 18:00 hora CDMX su date.today() ya sería
    "mañana" y una corrida tardía avanzaría las columnas un día de más."""
    return datetime.now(ZONA_CDMX).date()


def _instalar_reintentos_gspread() -> None:
    """Google Sheets limita las lecturas por minuto por usuario y esa cuota
    la comparten TODOS los procesos que usan la misma cuenta de servicio
    (este sync, el Query Sync, las otras automatizaciones). El 2026-10-02 un
    429 a media corrida tiró el sync completo. Un 429 se rechaza antes de
    procesarse, así que reintentar es seguro; los errores 5xx sólo se
    reintentan en lecturas (GET), para no duplicar una escritura."""
    original = HTTPClient.request

    def con_reintentos(self, method, *args, **kwargs):
        for intento in range(1, 7):
            try:
                return original(self, method, *args, **kwargs)
            except gspread.exceptions.APIError as e:
                codigo = getattr(e.response, "status_code", None)
                reintentable = codigo == 429 or (codigo in (500, 502, 503) and str(method).lower() == "get")
                if not reintentable or intento == 6:
                    raise
                espera = 20 * intento
                log.warning("Google Sheets respondió %s; reintento %d de 5 en %d s", codigo, intento, espera)
                time.sleep(espera)

    HTTPClient.request = con_reintentos


_instalar_reintentos_gspread()


def _parse_json_bom(resp: requests.Response):
    """Maxinet antepone un BOM UTF-8 a sus respuestas JSON, lo que rompe
    resp.json() (confirmado contra el servidor real)."""
    return json.loads(resp.content.decode("utf-8-sig"))


def login_maxinet() -> requests.Session:
    """Inicia sesión en Maxinet y devuelve una sesión con la cookie válida."""
    base_url = os.environ["MAXINET_BASE_URL"].rstrip("/")
    usuario = os.environ["MAXINET_USER"]
    contrasena = os.environ["MAXINET_PASS"]

    session = requests.Session()
    resp = _post_con_reintentos(
        session, f"{base_url}/includes/users/AccessValidate.php",
        {"email": usuario, "password": contrasena},
    )
    data = _parse_json_bom(resp)
    if data.get("respuesta") == "error":
        raise RuntimeError(f"Login falló en Maxinet: {data.get('valor')}")

    log.info("Login en Maxinet exitoso")
    return session


class FotoFlotaVacia(RuntimeError):
    """Maxinet todavía no publicó la foto de flota del día: su corte nocturno no la generó (no es un cambio de estructura)."""


SONDEO_FOTO_SEG = 120      # cada cuánto se vuelve a pedir la foto de flota mientras Maxinet no la publica


def descargar_datos_flota(session: requests.Session) -> pd.DataFrame:
    """Pide al endpoint de datos el reporte del día anterior y arma un DataFrame."""
    base_url = os.environ["MAXINET_BASE_URL"].rstrip("/")
    fecha_ayer = (_hoy_cdmx() - timedelta(days=1)).strftime("%Y-%m-%d")

    resp = _post_con_reintentos(
        session, f"{base_url}/includes/gpsrt/reporte-flota-maxirent.php",
        {"Desde": fecha_ayer, "Hasta": fecha_ayer},
    )
    payload = _parse_json_bom(resp)

    # Confirmado contra el servidor real: la clave es "data", y cada fila
    # trae como primer elemento el link HTML del botón de comentarios
    # (checkbox/acciones de la tabla web) -> se descarta antes de armar el DF.
    filas = [fila[1:] for fila in payload["data"]]

    # Sin filas no es un cambio de estructura: Maxinet no ha generado la foto de ese día
    # (visto el 2026-10-30, cuando su corte nocturno no corrió). No se escribe nada.
    if not filas:
        raise FotoFlotaVacia(
            f"Maxinet todavía no publica la foto de flota del {fecha_ayer}: el reporte trae 0 filas. "
            "Su corte nocturno no generó ese día; no es un cambio de estructura. No se escribió nada.")

    # Si Maxinet vuelve a cambiar el ancho del reporte, fallar con un mensaje
    # claro (y sin escribir nada) en vez de pegar columnas corridas.
    anchos = {len(fila) for fila in filas}
    if anchos != {len(COLUMNAS)}:
        raise RuntimeError(
            f"El reporte de flota trae {sorted(anchos)} columnas y el script espera {len(COLUMNAS)}: "
            "Maxinet cambió la estructura; revisar COLUMNAS, COLUMNAS_FUERA_DE_BLOQUE, COL_FIN y las columnas de la base antes de correr."
        )

    df = pd.DataFrame(filas, columns=COLUMNAS)
    log.info("Datos descargados de Maxinet: %d filas (fecha %s)", len(df), fecha_ayer)
    return df


def descargar_datos_flota_esperando(session: requests.Session, espera_min: int, reloj=time.monotonic, dormir=time.sleep):
    """(DataFrame, sesión) con la foto de flota de ayer. Si Maxinet todavía no la publica (0 filas) y espera_min > 0,
    la vuelve a pedir cada SONDEO_FOTO_SEG segundos, con una sesión nueva, hasta que aparezca o se agote el tiempo
    (entonces falla con FotoFlotaVacia). Es lo primero que hace el sync: mientras espera no se ha escrito nada."""
    limite = reloj() + espera_min * 60
    while True:
        try:
            return descargar_datos_flota(session), session
        except FotoFlotaVacia as e:
            if reloj() >= limite:
                raise
            log.warning("%s Se vuelve a consultar en %d s (espera máxima: %d min).", e, SONDEO_FOTO_SEG, espera_min)
            dormir(SONDEO_FOTO_SEG)
            session = login_maxinet()


def _leer_tarifa_detalle(rango: str = "A:U") -> list:
    """Filas de datos (sin el encabezado) de 'TARIFA DETALLE' en la copia del
    Query (REPORTE TARIFA), que es de donde sale hoy la lista de rentas
    activas (antes se leía de la pestaña 'Rentas activas detalle' del
    tablero, una importación de esa misma pestaña). Se valida que las
    columnas que usa el sync sigan en su lugar: si alguien las mueve, el
    sync se detiene con un mensaje claro en vez de leer datos corridos."""
    creds = service_account.Credentials.from_service_account_file(
        os.environ["GOOGLE_CREDS_PATH"],
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    gc = gspread.authorize(creds)
    sh = gc.open_by_key(os.environ["SPREADSHEET_ID_QUERY"])
    pestana = _resolver_pestana(sh, os.environ.get("WORKSHEET_TARIFA_DETALLE") or HOJA_TARIFA_DETALLE)
    filas = pestana.get(rango, value_render_option="UNFORMATTED_VALUE")
    encabezado = list(filas[0]) if filas else []
    for idx, esperado in ENCABEZADOS_TARIFA_DETALLE.items():
        encontrado = str(encabezado[idx]).strip() if idx < len(encabezado) else ""
        if encontrado.lower() != esperado.lower():
            raise RuntimeError(
                f"'{HOJA_TARIFA_DETALLE}': la columna {_indice_a_col_letra(idx)} debería ser "
                f"'{esperado}' y es '{encontrado}'. Se detiene sin escribir nada: revisar si se movieron columnas."
            )
    return filas[1:]


def _obtener_clientes_rentas_lp() -> set:
    """Lee la columna T ('CLIENTES') de 'TARIFA DETALLE' (copia del Query)
    para diferenciar EN RENTA CLIENTE LP vs CP al reclasificar filas con
    Segmento 'OTROS' (confirmado con el equipo)."""
    clientes = set()
    for fila in _leer_tarifa_detalle():
        if len(fila) > IDX_RAD_CLIENTE:
            nombre = str(fila[IDX_RAD_CLIENTE]).strip().upper()
            if nombre:
                clientes.add(nombre)
    return clientes


def leer_datos(df: pd.DataFrame) -> pd.DataFrame:
    """Punto de limpieza/transformación adicional si el reporte lo requiere."""
    # Maxinet entrega varios campos de texto (Segmento, Estatus Vehiculo, etc.)
    # rellenados con espacios al final (campo de ancho fijo en su origen).
    # Las fórmulas de UTILIZACION V3 comparan texto exacto (ej. COUNTIFS con
    # criterio "EN RENTA CLIENTE LP") y nunca hacían match contra el valor
    # real "EN RENTA CLIENTE LP  " (con espacios) -> se limpia aquí.
    # Sólo se recortan los textos: en una columna mixta (por ejemplo "Precio caja", que trae el 0 como
    # número y los demás montos como texto) `.str.strip()` convertía los números en vacío y la base
    # perdía los ceros (27-nov-2026).
    for col in df.columns:
        if pd.api.types.is_string_dtype(df[col]) or pd.api.types.is_object_dtype(df[col]):
            df[col] = df[col].map(lambda v: v.strip() if isinstance(v, str) else v)

    # Regla del equipo: las placas de servicio (empiezan con "&SER") a veces
    # llegan de Maxinet con el Segmento/BSite/CurrentSite equivocado -> se
    # fuerzan siempre a "SERVICIOS" / "SE" / "SE".
    mask_servicios = df["Placa"].str.startswith("&SER", na=False)
    df.loc[mask_servicios, "Segmento"] = "SERVICIOS"
    df.loc[mask_servicios, "BSite"] = "SE"
    df.loc[mask_servicios, "CurrentSite"] = "SE"

    # Regla del equipo: Segmento "OTROS" con un cliente real asignado debe
    # reclasificarse a EN RENTA CLIENTE LP o CP, según si ese cliente aparece
    # en "TARIFA DETALLE" (columna T = LP). Maxinet reutiliza este
    # mismo campo "Cliente Actual" para varios estatus internos de flota
    # (traslados, taller, baja, uso interno, etc.) que NO son clientes reales
    # -> se excluyen explícitamente para no reclasificarlos por error (caso
    # confirmado: unidad PN1269C con "T.PREVENTIVO LP" el 14-sep-2026).
    CONCEPTOS_NO_CLIENTE = {
        "TRASLADO",
        "T.CORRECTIVO CP", "T.CORRECTIVO LP",
        "T.PREVENTIVO CP", "T.PREVENTIVO LP",
        "TALLER", "TALLER EXTERNO", "TALLER FORANEO", "EXT. TALLER",
        "USO INTERNO", "USO INTERNO MECANICOS", "USO INTERNO GESTORIA", "USO INTERNO ALMACEN",
        "SEMINUEVOS", "PERDIDA TOTAL", "VENDIDO", "ROBADO", "RELEVOS",
        "ABUSO DE CONFIANZA", "SERVICIO EXTERNO",
    }
    cliente = df["Cliente Actual"].fillna("").str.strip()
    mask_otros_con_cliente = (
        (df["Segmento"] == "OTROS")
        & (cliente != "")
        & (~cliente.str.upper().isin(CONCEPTOS_NO_CLIENTE))
    )
    if mask_otros_con_cliente.any():
        clientes_lp = _obtener_clientes_rentas_lp()
        df.loc[mask_otros_con_cliente, "Segmento"] = cliente[mask_otros_con_cliente].str.upper().map(
            lambda c: "EN RENTA CLIENTE LP" if c in clientes_lp else "EN RENTA CLIENTE CP"
        )

    return df


def conectar_sheet():
    creds = service_account.Credentials.from_service_account_file(
        os.environ["GOOGLE_CREDS_PATH"],
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    gc = gspread.authorize(creds)
    sh = gc.open_by_key(os.environ["SPREADSHEET_ID"])
    return sh.worksheet(os.environ["WORKSHEET_NAME"])


# Rango fijo de datos: encabezados reales en fila 1 (NUNCA se tocan), datos
# desde la fila 2 (inmediatamente debajo del encabezado, sin renglón en
# blanco de por medio). La columna A y todo lo que esté a la derecha de AP
# tiene fórmulas propias del Sheet y NUNCA debe tocarse.
COL_INICIO = "B"
COL_FIN = "AP"
FILA_INICIO_DATOS = 2
# Buffer de filas a limpiar antes de escribir, por si el reporte de hoy
# trae menos filas que el de ayer (evita dejar datos viejos "pegados" abajo)
MAX_FILAS_BUFFER = 5000


def actualizar_sheet(worksheet, df_nuevo: pd.DataFrame):
    """
    Sobrescribe el bloque de datos (B2:AP...) con la información nueva del día,
    sin tocar la columna A ni las columnas a la derecha de AP (que tienen
    fórmulas propias del Sheet). No se toca la fila de encabezados (fila 1):
    modificarla altera la estructura del archivo, que debe mantenerse fija
    tal como la definió el usuario, sin importar el orden/nombre de columnas
    que venga en el reporte de Maxinet.
    """
    n_filas = len(df_nuevo)

    # 1. Limpiar todo el rango de datos posible (por si hoy hay menos filas
    #    que ayer, para no dejar residuos de días anteriores)
    rango_limpiar = f"{COL_INICIO}{FILA_INICIO_DATOS}:{COL_FIN}{FILA_INICIO_DATOS + MAX_FILAS_BUFFER}"
    worksheet.batch_clear([rango_limpiar])

    # 2. Escribir los datos nuevos
    # fillna("") antes de astype(str): de lo contrario los valores nulos
    # quedan como float NaN, que no es JSON válido y la API de Sheets
    # rechaza la petición (confirmado contra los datos reales).
    fila_final = FILA_INICIO_DATOS + n_filas - 1
    rango_datos = f"{COL_INICIO}{FILA_INICIO_DATOS}:{COL_FIN}{fila_final}"
    worksheet.update(values=df_nuevo[COLUMNAS_BLOQUE].fillna("").astype(str).values.tolist(), range_name=rango_datos)

    log.info("Sheet actualizado: %d filas escritas en %s", n_filas, rango_datos)


def _letra_de_encabezado(encabezados: list, nombre: str) -> str:
    """Letra de la columna cuyo encabezado es `nombre` (sin importar mayúsculas ni espacios), o None."""
    for i, h in enumerate(encabezados):
        if str(h).strip().lower() == nombre.lower():
            return _indice_a_col_letra(i)
    return None


def _numero_o_texto(valor):
    """Número si el valor lo es ("159" -> 159, "12.5" -> 12.5); si no, el texto tal cual. Las columnas fuera del
    bloque son medidas (se suman, promedian o comparan), así que se guardan como número; el bloque B:AP guarda
    todo como texto, igual que el reporte."""
    texto = "" if valor is None or valor != valor else str(valor).strip()
    try:
        numero = float(texto)
    except ValueError:
        return texto
    return int(numero) if numero.is_integer() else numero


def actualizar_columnas_fuera_del_bloque(worksheet, df_nuevo: pd.DataFrame):
    """Escribe las columnas del reporte que no caben en el bloque B:AP ("Meses uso" y las siete
    columnas de precio y depreciación) en la columna de la base con ese encabezado, en el mismo
    orden de filas que el bloque, de modo que cada placa queda alineada con su fila, y como número.
    Cada columna es independiente: una a la que no se le puede escribir (el encabezado no existe, cae
    dentro de A:AP porque ahí manda el bloque, o ya trae fórmulas, que nunca se pisan) no impide
    escribir las demás. Al final, si hubo alguna, se avisa con un solo error que las nombra a todas.
    Es un paso auxiliar: la base ya está al día cuando corre."""
    encabezados = worksheet.row_values(1)
    limite = _col_letra_a_indice(COL_FIN)
    n_filas = len(df_nuevo)
    sin_encabezado, otros = [], []
    for nombre in COLUMNAS_FUERA_DE_BLOQUE:
        letra = _letra_de_encabezado(encabezados, nombre)
        if letra is None:
            sin_encabezado.append(nombre)
            continue
        if _col_letra_a_indice(letra) <= limite:
            otros.append(f"'{nombre}' está en la columna {letra}, dentro de A:{COL_FIN} (el bloque del reporte)")
            continue
        existentes = worksheet.get(
            f"{letra}{FILA_INICIO_DATOS}:{letra}{FILA_INICIO_DATOS + MAX_FILAS_BUFFER}", value_render_option="FORMULA")
        if any(str(f[0]).startswith("=") for f in existentes if f):
            otros.append(f"la columna {letra} ('{nombre}') tiene fórmulas: no se sobrescribe")
            continue
        worksheet.batch_clear([f"{letra}{FILA_INICIO_DATOS}:{letra}{FILA_INICIO_DATOS + MAX_FILAS_BUFFER}"])
        valores = [[_numero_o_texto(v)] for v in df_nuevo[nombre].tolist()]
        worksheet.update(values=valores, range_name=f"{letra}{FILA_INICIO_DATOS}:{letra}{FILA_INICIO_DATOS + n_filas - 1}")
        log.info("'%s': %d filas escritas en la columna %s", nombre, n_filas, letra)
    if sin_encabezado:
        otros.insert(0, "la base no tiene columnas con estos encabezados en la fila 1: " + ", ".join(f"'{n}'" for n in sin_encabezado)
                     + " (se agregan a la derecha de la tabla, sin fórmulas, y el siguiente sync las llena)")
    if otros:
        raise RuntimeError("; ".join(otros))


# SEGUNDO ARCHIVO DE GOOGLE SHEETS
# Contiene las pestañas "FLOTA LP" y "UTILIZACION V3"

# Nombres por defecto de las dos pestañas diarias del tablero. Los secrets
# WORKSHEET_UTILIZACION y WORKSHEET_GRUPO_AUTOS los sobrescriben y pueden
# llevar el nombre o el gid (el número tras "#gid=" en la URL, que no cambia
# aunque renombren la pestaña). Si el nombre no existe se prueba el alias
# (el nombre de antes o el de ahora) antes de fallar.
PESTANA_UTILIZACION = "REPORTE DE FLOTA"   # antes "UTILIZACION V3"
PESTANA_GRUPO_AUTOS = "FLOTA POR GRUPO"    # antes "UTI. GRUPO DE AUTOS V1"
ALIAS_PESTANAS = {
    "REPORTE DE FLOTA": ("UTILIZACION V3",),
    "UTILIZACION V3": ("REPORTE DE FLOTA",),
    "FLOTA POR GRUPO": ("UTI. GRUPO DE AUTOS V1",),
    "UTI. GRUPO DE AUTOS V1": ("FLOTA POR GRUPO",),
}


def _libro_secundario():
    """Libro del tablero (SPREADSHEET_ID_SECUNDARIO), sin depender de que
    exista una pestaña concreta."""
    creds = service_account.Credentials.from_service_account_file(
        os.environ["GOOGLE_CREDS_PATH"],
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    return gspread.authorize(creds).open_by_key(os.environ["SPREADSHEET_ID_SECUNDARIO"])


def _normalizar(texto) -> str:
    """Minúsculas, sin acentos y con espacios simples: 'Duración  Retornos' == 'duracion retornos'."""
    sin_acentos = "".join(c for c in unicodedata.normalize("NFD", str(texto)) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", sin_acentos).strip().casefold()


def _resolver_pestana(libro, referencia: str):
    """La pestaña `referencia` del libro: por gid (si es un número), por
    nombre o por su alias conocido. Si no existe, el error dice cuántas
    pestañas tiene el libro y cuáles se parecen al nombre pedido."""
    nombre = str(referencia).strip()
    if nombre.isdigit():
        return libro.get_worksheet_by_id(int(nombre))
    try:
        return libro.worksheet(nombre)
    except gspread.exceptions.WorksheetNotFound:
        for alias in ALIAS_PESTANAS.get(nombre, ()):
            try:
                hoja = libro.worksheet(alias)
            except gspread.exceptions.WorksheetNotFound:
                continue
            log.warning("La pestaña '%s' no existe; se usa '%s'", nombre, alias)
            return hoja
        # Mismo nombre salvo mayúsculas, acentos o espacios ("Duracion" / "Duración").
        for hoja in libro.worksheets():
            if _normalizar(hoja.title) == _normalizar(nombre):
                log.warning("La pestaña '%s' no existe; se usa '%s'", nombre, hoja.title)
                return hoja
        # El repositorio y sus logs son públicos: no se vuelca el inventario de
        # pestañas, sólo cuántas hay y hasta tres nombres parecidos.
        titulos = [w.title for w in libro.worksheets()]
        parecidos = difflib.get_close_matches(nombre, titulos, n=3, cutoff=0.4)
        raise gspread.exceptions.WorksheetNotFound(
            f"{nombre} (el libro tiene {len(titulos)} pestañas; nombres parecidos: {', '.join(parecidos) or 'ninguno'})")


def conectar_sheet_secundario(nombre_pestana: str):
    """Conecta al segundo archivo de Sheets (distinto del primero) y devuelve
    la pestaña solicitada (nombre, alias o gid, ver _resolver_pestana)."""
    return _resolver_pestana(_libro_secundario(), nombre_pestana)


def conectar_sheet_por_nombre(nombre_pestana: str):
    """Conecta al primer archivo de Sheets (SPREADSHEET_ID, el mismo de
    'RESERVAS CP&LP') pero a una pestaña distinta a WORKSHEET_NAME."""
    creds = service_account.Credentials.from_service_account_file(
        os.environ["GOOGLE_CREDS_PATH"],
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    gc = gspread.authorize(creds)
    sh = gc.open_by_key(os.environ["SPREADSHEET_ID"])
    return sh.worksheet(nombre_pestana)


def actualizar_sheet_flota_lp(worksheet, df_nuevo: pd.DataFrame):
    """
    Pega el bloque completo (incluyendo la columna A, tal como viene el
    reporte original) en la pestaña 'FLOTA LP': datos desde A2 (inmediatamente
    debajo del encabezado real, fila 1) hasta la fila final. La fila 1
    (encabezados) NUNCA se toca -- modificarla altera la estructura del
    archivo, que se mantiene fija sin importar el orden/nombre de columnas
    que venga en el reporte de Maxinet.
    """
    # La columna A del reporte original viene vacía (placeholder de
    # checkbox/acciones en la tabla web) -> la reproducimos aquí tal cual.
    df_con_columna_a = df_nuevo[COLUMNAS_BLOQUE].copy()
    df_con_columna_a.insert(0, "", "")

    n_filas = len(df_con_columna_a)
    fila_inicio = 2
    fila_final = fila_inicio + n_filas - 1

    # Limpiar todo el rango de datos posible primero (por si el reporte de
    # hoy trae menos filas que el de ayer, para no dejar residuos pegados
    # abajo -- misma razón que en actualizar_sheet).
    rango_limpiar = f"A{fila_inicio}:AP{fila_inicio + MAX_FILAS_BUFFER}"
    worksheet.batch_clear([rango_limpiar])

    # Datos (fillna("") por la misma razón que en actualizar_sheet: NaN no
    # es JSON válido)
    worksheet.update(
        values=df_con_columna_a.fillna("").astype(str).values.tolist(),
        range_name=f"A{fila_inicio}:AP{fila_final}",
    )

    log.info("FLOTA LP actualizado: %d filas escritas (A%d:AP%d)", n_filas, fila_inicio, fila_final)


# "UTILIZACION V3": avance diario de la columna de fórmulas

FILA_FECHA_CALENDARIO = 2

# Fila 3 ("TOTAL ON HIRE", =IFERROR(SUM(B4:B6),"")) y filas 4-57 (métricas +
# agregados + VOR Cliente). NO es un simple corte "3 vs 4-39 vs 40-56": hay
# filas de agregado (sumas/porcentajes que referencian OTRAS filas de su
# propia columna, ej. fila 19 "=SUM(AZC8:AZC18)" o fila 25
# "=AZC22+AZC19+AZC3") MEZCLADAS entre las filas 4-39, no solo a partir de
# la 40 (confirmado contra el sheet real: filas 19, 24, 25, 28, 37 también
# son agregados). Por eso qué filas se congelan a valores se decide en
# tiempo real (ver _filas_a_congelar), no con un rango fijo -- congelar una
# fila de agregado por error deja un valor incorrecto para siempre y rompe
# en cascada cualquier otra fórmula que la referencie (ej. fila 46
# "=AZC22/AZC25").
FILA_TOTAL_ON_HIRE = 3
FILA_FORMULA_INICIO = 4
# 57 = "TOTAL DE VOR". Era 56 hasta que se insertó la fila 21 ("NUEVAS",
# segmento PREVIA) igual que en el tablero original: todo lo de abajo se
# recorrió una fila. Si se vuelve a insertar/borrar una fila en esta hoja,
# hay que mover estas constantes y las FILA_VOR_* de más abajo.
FILA_FORMULA_FIN = 57


MESES_ABREVIADOS = [
    "ene", "feb", "mar", "abr", "may", "jun",
    "jul", "ago", "sep", "oct", "nov", "dic",
]


def _formatear_fecha_calendario(fecha) -> str:
    """Formatea la fecha como 'd-mmm' en español, sin año y sin cero a la
    izquierda (ej. 9-sep), tal como aparece realmente en la fila 2 de
    'UTILIZACION V3' (confirmado contra el sheet real: la columna AYT
    contiene '7-sep', no 'd/m/aaaa' como se asumía originalmente)."""
    return f"{fecha.day}-{MESES_ABREVIADOS[fecha.month - 1]}"


def _col_letra_a_indice(col_letra: str) -> int:
    """Convierte 'A' -> 0, 'B' -> 1, ..., 'AYT' -> índice correspondiente (0-based)."""
    indice = 0
    for char in col_letra.upper():
        indice = indice * 26 + (ord(char) - ord("A") + 1)
    return indice - 1


def _indice_a_col_letra(indice: int) -> str:
    """Convierte un índice 0-based de vuelta a letra de columna."""
    indice += 1
    letras = ""
    while indice > 0:
        indice, resto = divmod(indice - 1, 26)
        letras = chr(65 + resto) + letras
    return letras


def _fecha_de_serial(valor):
    return EPOCH_SHEETS + timedelta(days=int(valor))


def _extender_columnas_calendario(worksheet, hasta: date) -> int:
    """Agrega columnas al final del calendario (fila 1 = día de la semana,
    fila 2 = fecha) hasta `hasta`, copiando el formato de la última columna.
    El proceso manual ya lo hacía: el calendario se precarga por mes. Si
    se acaba, las corridas diarias no tienen dónde avanzar."""
    fila2 = worksheet.row_values(FILA_FECHA_CALENDARIO, value_render_option="UNFORMATTED_VALUE")
    n_ult = len(fila2)  # columnas con fecha (1-based de la última)
    ultima_fecha = _fecha_de_serial(fila2[-1])
    nuevas = (hasta - ultima_fecha).days
    if nuevas <= 0:
        return 0
    necesarias = n_ult + nuevas
    if worksheet.col_count < necesarias:
        worksheet.add_cols(necesarias - worksheet.col_count)

    sheet_id = worksheet.id
    ult_idx = n_ult - 1  # 0-based
    def rango(fila_ini, fila_fin, col_ini, col_fin):
        return {"sheetId": sheet_id, "startRowIndex": fila_ini, "endRowIndex": fila_fin,
                "startColumnIndex": col_ini, "endColumnIndex": col_fin}
    filas = worksheet.row_count
    worksheet.spreadsheet.batch_update({"requests": [
        {"copyPaste": {"source": rango(0, filas, ult_idx, ult_idx + 1),
                       "destination": rango(0, filas, ult_idx + 1, ult_idx + 1 + nuevas),
                       "pasteType": "PASTE_FORMAT"}},
        {"copyPaste": {"source": rango(0, 1, ult_idx, ult_idx + 1),
                       "destination": rango(0, 1, ult_idx + 1, ult_idx + 1 + nuevas),
                       "pasteType": "PASTE_FORMULA"}},
    ]})
    seriales = [[(ultima_fecha + timedelta(days=i + 1) - EPOCH_SHEETS).days for i in range(nuevas)]]
    col_ini = _indice_a_col_letra(ult_idx + 1)
    col_fin = _indice_a_col_letra(ult_idx + nuevas)
    worksheet.update(values=seriales, range_name=f"{col_ini}{FILA_FECHA_CALENDARIO}:{col_fin}{FILA_FECHA_CALENDARIO}",
                     value_input_option="RAW")
    log.info("Calendario de la hoja %d extendido %d columnas (%s a %s)", sheet_id, nuevas,
             ultima_fecha + timedelta(days=1), hasta)
    return nuevas


def _encontrar_columna_por_fecha(worksheet, fecha_objetivo, col_referencia="AYT", rango_busqueda=10) -> int:
    """
    Busca en la fila 2 la columna cuya fecha es EXACTAMENTE fecha_objetivo.

    Dos errores reales en producción dieron forma a esto:
    - 2026-09-19/20: la versión original solo exploraba +-10 columnas
      alrededor de una letra fija, que expira con los días.
    - 2026-10-02: el arreglo comparaba el TEXTO "d-mmm" ("1-oct"), que se
      repite entre 2025 y 2026. Al acabarse el calendario (terminaba el
      30-sep) escogió "1-oct" de 2025 y VOR Cliente se escribió sobre el
      histórico de otro año.
    Ahora se compara el número de serie de la fecha (único). Si la fecha
    no existe y es continuación del calendario, se extiende el calendario
    hasta fin de mes; si no, falla fuerte -- nunca se escribe en otra fecha.
    `col_referencia` y `rango_busqueda` se conservan sólo por compatibilidad.
    """
    serial = (fecha_objetivo - EPOCH_SHEETS).days

    def buscar():
        fila = worksheet.row_values(FILA_FECHA_CALENDARIO, value_render_option="UNFORMATTED_VALUE")
        return fila, [i for i, v in enumerate(fila) if isinstance(v, (int, float)) and int(v) == serial]

    fila, coincidencias = buscar()
    if not coincidencias:
        ultima = _fecha_de_serial(fila[-1]) if fila and isinstance(fila[-1], (int, float)) else None
        if ultima is not None and 0 < (fecha_objetivo - ultima).days <= 40:
            _extender_columnas_calendario(worksheet, _fin_de_mes(fecha_objetivo))
            fila, coincidencias = buscar()
    if not coincidencias:
        raise RuntimeError(
            f"No existe la columna del {fecha_objetivo} en la fila {FILA_FECHA_CALENDARIO} de la hoja "
            f"'{worksheet.title}' y no se pudo extender el calendario."
        )
    return coincidencias[0]


def _es_autoreferencia(formula, col_letra: str, fila_fecha: int = FILA_FECHA_CALENDARIO) -> bool:
    """True si la fórmula referencia OTRA fila de su misma columna (aparte de
    la fila de fecha, que casi todos los COUNTIFS usan como criterio de
    filtro). Ese tipo de fórmula (sumas/porcentajes agregados dentro de la
    misma columna, ej. "=IFERROR(AYT3/AYT40,0)") nunca se debe congelar a
    valores -- su resultado depende de otras filas de la columna, no de un
    conteo directo contra FLOTA LP."""
    formula = str(formula) if formula else ""
    if not formula.startswith("="):
        return False
    refs = re.findall(rf"{re.escape(col_letra)}(\d+)", formula)
    return any(int(r) != fila_fecha for r in refs)


def _rangos_contiguos(filas) -> list:
    """Convierte una lista de números de fila en rangos (inicio, fin) contiguos."""
    rangos = []
    for fila in sorted(filas):
        if rangos and fila == rangos[-1][1] + 1:
            rangos[-1] = (rangos[-1][0], fila)
        else:
            rangos.append((fila, fila))
    return rangos


def _filas_a_congelar(worksheet, col_origen: str, fila_inicio: int, fila_fin: int) -> list:
    """De fila_inicio a fila_fin (columna col_origen), regresa los números de
    fila que son conteos genuinos (se deben congelar a valores) -- excluye
    las que se auto-referencian a otra fila de su propia columna."""
    formulas = worksheet.get(f"{col_origen}{fila_inicio}:{col_origen}{fila_fin}", value_render_option="FORMULA")
    filas_congelar = []
    for i in range(fila_fin - fila_inicio + 1):
        fila = fila_inicio + i
        formula = formulas[i][0] if i < len(formulas) and formulas[i] else ""
        if not _es_autoreferencia(formula, col_origen):
            filas_congelar.append(fila)
    return filas_congelar


def _columna_origen_viva(worksheet, idx_destino: int, fila_prueba: int, fecha, max_hueco: int = 7) -> int:
    """Índice de la última columna ANTERIOR a la del día nuevo que sigue con fórmula viva en `fila_prueba`.
    Normalmente es la del día anterior. Si Maxinet no generó la foto de un día (30-oct-2026: no existió la del 29),
    la columna viva se quedó en el último día procesado: se cierra esa con sus propios datos (la base aún los
    tiene, porque el avance va antes de escribirla) y las columnas de los días sin foto quedan vacías, en vez de
    copiar una columna vacía al día nuevo y dejar la viva sin cerrar para siempre. Si no hay ninguna viva en
    `max_hueco` columnas, falla sin escribir: el avance se hace a mano."""
    fila = worksheet.row_values(fila_prueba, value_render_option="FORMULA")
    for idx in range(idx_destino - 1, max(idx_destino - 1 - max_hueco, 0), -1):
        valor = fila[idx] if idx < len(fila) else ""
        if isinstance(valor, str) and valor.startswith("="):
            saltados = idx_destino - idx - 1
            if saltados:
                log.warning(
                    "%s: no hay columna viva el día anterior a %s; la última es %s, así que %d día(s) sin foto de flota "
                    "quedan vacíos (sin dato).", worksheet.title, fecha, _indice_a_col_letra(idx), saltados)
            return idx
    raise RuntimeError(
        f"{worksheet.title}: ninguna de las {max_hueco} columnas anteriores a la del {fecha} tiene fórmula viva en la "
        f"fila {fila_prueba}; no se avanzó nada (hay que avanzar la hoja a mano antes de escribir la base).")


def avanzar_columna_formulas(worksheet, col_referencia="AYT", fecha_objetivo=None):
    """
    Cada día: encuentra la columna correspondiente a 'ayer' (columna destino),
    copia las fórmulas desde la columna inmediatamente anterior (columna
    origen, que ya tiene fórmulas activas) hacia la destino, y luego convierte
    a valores fijos SOLO las filas de la columna origen que son conteos
    genuinos -- las que se auto-referencian a otra fila de su propia columna
    (agregados/porcentajes) se quedan vivas para siempre, igual que en el
    archivo original (esas filas están dispersas, no son un bloque
    contiguo -- ver _es_autoreferencia).

    fecha_objetivo: normalmente None (usa "ayer" real, para la corrida diaria).
    Se puede pasar una fecha explícita para ponerse al día si la
    automatización dejó de correr uno o más días (procesar un día a la vez,
    en orden, para que la columna origen de cada llamada ya tenga la fórmula
    recién copiada de la llamada anterior).
    """
    fecha_ayer = fecha_objetivo or (_hoy_cdmx() - timedelta(days=1))
    idx_destino = _encontrar_columna_por_fecha(worksheet, fecha_ayer, col_referencia=col_referencia)
    col_destino = _indice_a_col_letra(idx_destino)

    # Salvaguarda: si la columna destino ya tiene contenido, probablemente ya
    # se procesó (ej. la automatización corrió dos veces el mismo día). Copiar
    # de nuevo sobrescribiría la fórmula viva con el valor ya congelado de la
    # columna origen -- mejor no hacer nada y avisar.
    celda_destino = worksheet.get(f"{col_destino}{FILA_FORMULA_INICIO}", value_render_option="FORMULA")
    if celda_destino and celda_destino[0] and celda_destino[0][0] not in ("", None):
        log.warning(
            "UTILIZACION V3: la columna %s (fecha %s) ya tiene contenido -- "
            "no se repite el avance para evitar corromper la fórmula viva.",
            col_destino, fecha_ayer,
        )
        return

    idx_origen = _columna_origen_viva(worksheet, idx_destino, FILA_FORMULA_INICIO, fecha_ayer)
    col_origen = _indice_a_col_letra(idx_origen)
    filas_congelar = _filas_a_congelar(worksheet, col_origen, FILA_FORMULA_INICIO, FILA_FORMULA_FIN)

    sheet_id = worksheet.id
    spreadsheet = worksheet.spreadsheet

    def _rango(fila_inicio, fila_fin, col_idx):
        return {
            "sheetId": sheet_id,
            "startRowIndex": fila_inicio - 1,
            "endRowIndex": fila_fin,
            "startColumnIndex": col_idx,
            "endColumnIndex": col_idx + 1,
        }

    # 1. Copiar TODO el bloque (fila 3 + filas 4-56) a la columna nueva.
    requests_body = {
        "requests": [
            {
                "copyPaste": {
                    "source": _rango(FILA_TOTAL_ON_HIRE, FILA_FORMULA_FIN, idx_origen),
                    "destination": _rango(FILA_TOTAL_ON_HIRE, FILA_FORMULA_FIN, idx_destino),
                    "pasteType": "PASTE_FORMULA",
                }
            }
        ]
    }

    # 2. Congelar a valores SOLO las filas de conteo genuino (nunca las de
    # auto-referencia), un request por cada tramo contiguo detectado.
    for fila_ini, fila_fin in _rangos_contiguos(filas_congelar):
        requests_body["requests"].append(
            {
                "copyPaste": {
                    "source": _rango(fila_ini, fila_fin, idx_origen),
                    "destination": _rango(fila_ini, fila_fin, idx_origen),
                    "pasteType": "PASTE_VALUES",
                }
            }
        )

    spreadsheet.batch_update(requests_body)

    log.info(
        "UTILIZACION V3: fórmulas avanzadas de columna %s a %s (fecha %s), %d filas congeladas",
        col_origen, col_destino, fecha_ayer, len(filas_congelar),
    )


# "UTI. GRUPO DE AUTOS V1": avance diario de la columna de fórmulas
# Mismo mecanismo de calendario que UTILIZACION V3 (fila 2 = fechas "d-mmm"),
# y el mismo problema: NO es un simple corte "fila 3 | 4-83 | 84-115".
# Confirmado contra el sheet real: las filas 20, 36 y TODO el bloque 52-83
# también son fórmulas de agregado (ej. fila 20 "=SUM(XA21:XA35)", fila 68
# "=SUM(XA3,XA20,XA36)") mezcladas dentro de lo que se asumía era "4-83,
# congelar siempre". Igual que en UTILIZACION V3, qué filas se congelan se
# decide en tiempo real con _filas_a_congelar (ver _es_autoreferencia).

FILA_GRUPO_FLOTA_ACTIVA = 3
FILA_GRUPO_METRICAS_INICIO = 4
FILA_GRUPO_RATIOS_FIN = 115


def avanzar_columna_grupo_autos(worksheet, col_referencia="WX", fecha_objetivo=None):
    """
    Avanza un día la pestaña 'UTI. GRUPO DE AUTOS V1'. Copia toda la columna
    (fila 3 a 115) a la columna nueva, y congela a valores fijos SOLO las
    filas de la columna origen que son conteos genuinos -- las que se
    auto-referencian a otra fila de su propia columna (fila 3, y varias
    filas dispersas entre la 4 y la 115) se quedan vivas para siempre.
    """
    fecha_ayer = fecha_objetivo or (_hoy_cdmx() - timedelta(days=1))
    idx_destino = _encontrar_columna_por_fecha(worksheet, fecha_ayer, col_referencia=col_referencia)
    col_destino = _indice_a_col_letra(idx_destino)

    # Salvaguarda: misma razón que en avanzar_columna_formulas -- si la
    # columna destino ya tiene contenido, no repetir el avance.
    celda_destino = worksheet.get(f"{col_destino}{FILA_GRUPO_METRICAS_INICIO}", value_render_option="FORMULA")
    if celda_destino and celda_destino[0] and celda_destino[0][0] not in ("", None):
        log.warning(
            "UTI. GRUPO DE AUTOS V1: la columna %s (fecha %s) ya tiene contenido -- "
            "no se repite el avance para evitar corromper la fórmula viva.",
            col_destino, fecha_ayer,
        )
        return

    idx_origen = _columna_origen_viva(worksheet, idx_destino, FILA_GRUPO_METRICAS_INICIO, fecha_ayer)
    col_origen = _indice_a_col_letra(idx_origen)
    filas_congelar = _filas_a_congelar(worksheet, col_origen, FILA_GRUPO_METRICAS_INICIO, FILA_GRUPO_RATIOS_FIN)

    sheet_id = worksheet.id
    spreadsheet = worksheet.spreadsheet

    def _rango(fila_inicio, fila_fin, col_idx):
        return {
            "sheetId": sheet_id,
            "startRowIndex": fila_inicio - 1,
            "endRowIndex": fila_fin,
            "startColumnIndex": col_idx,
            "endColumnIndex": col_idx + 1,
        }

    # 1. Copiar TODO el bloque (fila 3 + filas 4-115) a la columna nueva.
    requests_body = {
        "requests": [
            {
                "copyPaste": {
                    "source": _rango(FILA_GRUPO_FLOTA_ACTIVA, FILA_GRUPO_RATIOS_FIN, idx_origen),
                    "destination": _rango(FILA_GRUPO_FLOTA_ACTIVA, FILA_GRUPO_RATIOS_FIN, idx_destino),
                    "pasteType": "PASTE_FORMULA",
                }
            }
        ]
    }

    # 2. Congelar a valores SOLO las filas de conteo genuino.
    for fila_ini, fila_fin in _rangos_contiguos(filas_congelar):
        requests_body["requests"].append(
            {
                "copyPaste": {
                    "source": _rango(fila_ini, fila_fin, idx_origen),
                    "destination": _rango(fila_ini, fila_fin, idx_origen),
                    "pasteType": "PASTE_VALUES",
                }
            }
        )

    spreadsheet.batch_update(requests_body)

    log.info(
        "UTI. GRUPO DE AUTOS V1: fórmulas avanzadas de columna %s a %s (fecha %s), %d filas congeladas",
        col_origen, col_destino, fecha_ayer, len(filas_congelar),
    )


# "UTILIZACION V3": indicador VOR Cliente (filas 50-56)
# Fuente de datos distinta a la del resto del Sheet: no viene del reporte de
# flota (reporte-flota-maxirent.php / COLUMNAS), sino de la tabla "VOR
# Cliente" del portal (dashboard-flota-lp.php), endpoint confirmado a partir
# del JS real de esa página:
#   POST {MAXINET_BASE_URL}/includes/flotaLP/historico-vor-cliente-data.php
#   body: Fecha=YYYY-MM-DD
#   respuesta: JSON estilo DataTables (procesamiento del lado del cliente,
#   sin paginar) con "data" = lista de filas:
#   [Fecha, Folio Mtto, Tipo Servicio, Placa, Grupo, Modelo, Reserva,
#    No Cliente, Cliente, Fecha Ingreso, Fecha Salida, Estatus Actual]
# Igual que el resto de la hoja: la fila que se escribe es la del día
# "ayer" (misma columna que ya dejó lista avanzar_columna_formulas).

FILA_VOR_CORRECTIVO_LOCAL = 51
FILA_VOR_PREVENTIVO_LOCAL = 52
FILA_VOR_CORRECTIVO_FORANEO = 54
FILA_VOR_PREVENTIVO_FORANEO = 55


def descargar_vor_cliente(session: requests.Session, fecha_str: str) -> list:
    """Pide al endpoint de VOR Cliente todos los registros de una fecha."""
    base_url = os.environ["MAXINET_BASE_URL"].rstrip("/")
    resp = _post_con_reintentos(
        session, f"{base_url}/includes/flotaLP/historico-vor-cliente-data.php",
        {"Fecha": fecha_str},
    )
    payload = _parse_json_bom(resp)
    return payload["data"]


def actualizar_vor_cliente(worksheet, session: requests.Session, col_referencia="AYT", fecha_objetivo=None):
    """
    Cuenta los registros de VOR Cliente del día "ayer" por Tipo Servicio y
    los escribe en la misma columna "viva" que avanzar_columna_formulas ya
    dejó lista para ese día (filas 51, 52, 54, 55). Las filas 53/56/57 son
    fórmulas de suma dentro de la misma columna -- ya se copiaron solas con
    el avance de columna, no se tocan aquí.
    """
    fecha_ayer = fecha_objetivo or (_hoy_cdmx() - timedelta(days=1))
    fecha_str = fecha_ayer.strftime("%Y-%m-%d")
    idx_col = _encontrar_columna_por_fecha(worksheet, fecha_ayer, col_referencia=col_referencia)
    col_letra = _indice_a_col_letra(idx_col)

    filas = descargar_vor_cliente(session, fecha_str)
    # Tipo Servicio viene con espacios de relleno inconsistentes desde
    # Maxinet (ej. "Preventivo Foráneo "), misma situación que Segmento en
    # el reporte de flota -> se limpia antes de contar.
    conteos = Counter(fila[2].strip() for fila in filas if len(fila) > 2)

    worksheet.update(
        values=[
            [conteos.get("Correctivo Local", 0)],
            [conteos.get("Preventivo Local", 0)],
        ],
        range_name=f"{col_letra}{FILA_VOR_CORRECTIVO_LOCAL}:{col_letra}{FILA_VOR_PREVENTIVO_LOCAL}",
    )
    worksheet.update(
        values=[
            [conteos.get("Correctivo Foráneo", 0)],
            [conteos.get("Preventivo Foráneo", 0)],
        ],
        range_name=f"{col_letra}{FILA_VOR_CORRECTIVO_FORANEO}:{col_letra}{FILA_VOR_PREVENTIVO_FORANEO}",
    )

    log.info(
        "VOR Cliente actualizado en columna %s (fecha %s): CorrectivoLocal=%d PreventivoLocal=%d "
        "CorrectivoForaneo=%d PreventivoForaneo=%d",
        col_letra, fecha_str,
        conteos.get("Correctivo Local", 0), conteos.get("Preventivo Local", 0),
        conteos.get("Correctivo Foráneo", 0), conteos.get("Preventivo Foráneo", 0),
    )


# "RESUMEN": columna E ("PERIODO") -- agrupa cada fecha en su quincena
# Confirmado contra el archivo original manual: cada fecha de la columna A
# se agrupa en "1-15" o "16-fin de mes". PERO solo se colapsa a un único
# valor ancla (día 1 del mes, o +1 si es la segunda quincena, usando SIEMPRE
# el calendario de 2026 como año fijo de la etiqueta -- el año real se
# filtra aparte con la columna Z) una vez que esa quincena YA TERMINÓ por
# completo respecto a hoy. Mientras la quincena sigue en curso, cada día se
# deja con su propio número de día (16, 17, 18...) sin agrupar -- así se
# ve también en el archivo original mientras el periodo no ha cerrado
# (confirmado visualmente: "UTILIZACION POR GRUPO" muestra filas sueltas
# por día para la quincena actual, y una sola fila con el nombre del mes
# para las quincenas ya cerradas). Antes esto se hacía a mano; se
# automatiza aquí para que ya no dependa de que alguien lo actualice.
EPOCH_SHEETS = date(1899, 12, 30)


def _fin_de_quincena(anio: int, mes: int, es_primera_mitad: bool) -> date:
    """Último día de la quincena (1-15 o 16-fin de mes) de ese mes/año."""
    if es_primera_mitad:
        return date(anio, mes, 15)
    primer_dia_sig_mes = date(anio + 1, 1, 1) if mes == 12 else date(anio, mes + 1, 1)
    return primer_dia_sig_mes - timedelta(days=1)


def actualizar_periodo_resumen(worksheet) -> None:
    """Recalcula toda la columna E de 'RESUMEN' a partir de las fechas de
    la columna A. Depende de la fecha de hoy (para saber qué quincenas ya
    cerraron), así que recalcular todo cada día la mantiene siempre al día."""
    col_a = worksheet.col_values(1, value_render_option="UNFORMATTED_VALUE")
    hoy = _hoy_cdmx()

    valores = []
    estados = []  # "ancla" | "numero" | "vacio", por fila
    for valor in col_a[1:]:
        if not isinstance(valor, (int, float)):
            valores.append([""])
            estados.append("vacio")
            continue

        fecha = EPOCH_SHEETS + timedelta(days=int(valor))
        es_primera_mitad = fecha.day <= 15

        # Regla del archivo original (confirmada el 2026-10-02 contra todos
        # los años), igual para TODOS los años y relativa a la quincena en
        # curso: las quincenas anteriores se colapsan a un ancla ("septiembre
        # 2"), la quincena en curso deja cada día con su número, y las
        # posteriores quedan vacías. (Antes estaba amarrada a "septiembre" y
        # a "año anterior": se quedó atrás cuando Nuvia avanzó a octubre.)
        quincena_fecha = (fecha.month, 1 if es_primera_mitad else 2)
        quincena_hoy = (hoy.month, 1 if hoy.day <= 15 else 2)
        if quincena_fecha < quincena_hoy:
            estado = "ancla"
        elif quincena_fecha == quincena_hoy:
            estado = "numero"
        else:
            estado = "vacio"

        if estado == "ancla":
            ancla = date(2026, fecha.month, 1)
            serial_ancla = (ancla - EPOCH_SHEETS).days
            valor_e = serial_ancla if fecha.day <= 15 else serial_ancla + 1
        elif estado == "numero":
            valor_e = fecha.day
        else:
            valor_e = ""

        valores.append([valor_e])
        estados.append(estado)

    ultima_fila = len(col_a)
    worksheet.update(values=valores, range_name=f"E2:E{ultima_fila}", value_input_option="USER_ENTERED")

    # Formato: quincenas cerradas se muestran como fecha ("septiembre 1"),
    # los días sueltos (de la quincena en curso, o los de septiembre en años
    # anteriores) como número plano -- igual que en el archivo original. Las
    # filas "vacío" no necesitan formato.
    sheet_id = worksheet.id
    spreadsheet = worksheet.spreadsheet
    filas_ancla = [i + 2 for i, v in enumerate(estados) if v == "ancla"]
    filas_numero = [i + 2 for i, v in enumerate(estados) if v == "numero"]

    requests_formato = []
    for fila_ini, fila_fin in _rangos_contiguos(filas_ancla):
        requests_formato.append({
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id, "startRowIndex": fila_ini - 1, "endRowIndex": fila_fin,
                    "startColumnIndex": 4, "endColumnIndex": 5,
                },
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "DATE", "pattern": "mmmm d"}}},
                "fields": "userEnteredFormat.numberFormat",
            }
        })
    for fila_ini, fila_fin in _rangos_contiguos(filas_numero):
        requests_formato.append({
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id, "startRowIndex": fila_ini - 1, "endRowIndex": fila_fin,
                    "startColumnIndex": 4, "endColumnIndex": 5,
                },
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "0"}}},
                "fields": "userEnteredFormat.numberFormat",
            }
        })
    if requests_formato:
        spreadsheet.batch_update({"requests": requests_formato})

    log.info(
        "RESUMEN: columna PERIODO recalculada (%d filas: %d cerradas, %d sueltas, %d vacías)",
        len(valores), len(filas_ancla), len(filas_numero),
        len(estados) - len(filas_ancla) - len(filas_numero),
    )


# Extensión segura de fórmulas hacia abajo (RESUMEN y TABLAS): las filas de
# origen con fórmulas de derrame no se copian y nunca se pega sobre celdas
# que ya tienen contenido. IMPORTRANGE y QUERY también se derraman (varias
# filas y columnas): el 22-oct-2026 el equipo puso un IMPORTRANGE en
# TABLAS!BR2 y el sync lo copió 35 filas hacia abajo; las 36 copias chocaron
# entre sí y todas dieron #REF!.
FORMULAS_DE_DERRAME = (
    "TRANSPOSE(", "UNIQUE(", "FILTER(", "SORT(", "ARRAYFORMULA(",
    "IMPORTRANGE(", "QUERY(", "FLATTEN(", "SPLIT(", "SEQUENCE(",
)


def _tiene_derrame(celdas) -> bool:
    return any(f in str(c) for c in celdas for f in FORMULAS_DE_DERRAME)


def _tramos_libres(destino: list, n_cols: int) -> tuple:
    """(tramos, omitidas): tramos [(c_ini, c_fin)] de columnas (relativas al
    bloque) cuyo destino está VACÍO y cuántas columnas se omiten por tener
    contenido."""
    libres = [all(str(fila[c]) == "" for fila in destino if c < len(fila)) for c in range(n_cols)]
    tramos, c = [], 0
    while c < n_cols:
        if not libres[c]:
            c += 1
            continue
        c_fin = c
        while c_fin + 1 < n_cols and libres[c_fin + 1]:
            c_fin += 1
        tramos.append((c, c_fin))
        c = c_fin + 1
    return tramos, libres.count(False)


# Bloques pivote de "RESUMEN": cada uno tiene una columna GUÍA de fechas que se
# autoextiende sola (=TRANSPOSE(UNIQUE('UTI. GRUPO DE AUTOS V1'!2:2)) en la
# fila 1) y, a su derecha, las fórmulas por fila (año, periodo y promedio por
# grupo) que NO se autoextienden. Había dos bloques, uno por cada tabla de
# "UTILIZACION POR GRUPO" (comercial: filas 84-99 de 'UTI. GRUPO DE AUTOS V1';
# operativa: filas 100-115). Antes las letras estaban fijas (Y:AP y AS:BJ,
# las del archivo de Nuvia); el 17-oct-2026 el RESUMEN del tablero se movió 3
# columnas a la izquierda y el sync copió la fila 1 sobre ~650 filas,
# pisando fórmulas de 14 modelos y creando copias de la guía. Ahora los
# bloques se buscan por su fórmula guía y, además, nunca se escribe sobre
# celdas con contenido ni se copia una fila de encabezados o una fórmula de
# derrame.
GUIA_PIVOTE_RESUMEN = re.compile(r"^=TRANSPOSE\(UNIQUE\('[^']+'!2:2\)\)")


def _bloques_pivote_resumen(worksheet) -> list:
    """[(col_guia, col_ini, col_fin), ...] de los bloques pivote de RESUMEN:
    la guía es la celda de la fila 1 con GUIA_PIVOTE_RESUMEN y el bloque
    cubre las columnas contiguas con algo en la fila 2 a su derecha."""
    fila1 = worksheet.row_values(1, value_render_option="FORMULA")
    fila2 = worksheet.row_values(2, value_render_option="FORMULA")
    bloques = []
    for g, x in enumerate(fila1):
        if not GUIA_PIVOTE_RESUMEN.match(str(x)):
            continue
        fin = g
        while fin + 1 < len(fila2) and str(fila2[fin + 1]) != "":
            fin += 1
        if fin > g:
            bloques.append((_indice_a_col_letra(g), _indice_a_col_letra(g + 1), _indice_a_col_letra(fin)))
    return bloques


def extender_formulas_resumen(worksheet, aplicar: bool = True) -> list:
    """Las columnas de fecha de los bloques pivote de 'RESUMEN' crecen solas
    cada día porque 'UTI. GRUPO DE AUTOS V1' avanza su calendario, pero las
    fórmulas de año/periodo/promedio por grupo que las acompañan NO se
    extienden solas -- confirmado: en el archivo original alguien las
    arrastra hacia abajo a mano cada vez. Se automatiza copiando la fórmula
    de la última fila que ya la tiene hacia las filas nuevas.

    Seguridades (todas ellas se avisan en el log y no detienen el sync):
    - los bloques se buscan por su fórmula guía, no por letras fijas;
    - no se copia la fila 1 (encabezados) ni una fila con fórmulas de
      derrame (TRANSPOSE/UNIQUE);
    - sólo se pega en columnas cuyo destino está VACÍO: nunca se sobrescribe.
    Devuelve las peticiones de copia (con aplicar=False no escribe)."""
    sheet_id = worksheet.id
    spreadsheet = worksheet.spreadsheet
    requests_body = []

    bloques = _bloques_pivote_resumen(worksheet)
    if not bloques:
        log.warning("RESUMEN: no encontré ninguna columna guía de fechas en la fila 1; no se extienden fórmulas")
        return []

    for col_fecha, col_ini, col_fin in bloques:
        idx_fecha = _col_letra_a_indice(col_fecha)
        col_fecha_vals = worksheet.col_values(idx_fecha + 1, value_render_option="UNFORMATTED_VALUE")
        ultima_fila_fecha = len(col_fecha_vals)

        # Se revisa la ÚLTIMA columna del bloque (col_fin), no la primera --
        # si alguna vez el rango se copia incompleto, revisar solo la primera
        # columna haría creer que el bloque completo ya está al día.
        col_formula = worksheet.get(f"{col_fin}1:{col_fin}{ultima_fila_fecha}", value_render_option="FORMULA")
        ultima_fila_formula = 0
        for i, fila in enumerate(col_formula, start=1):
            if fila and str(fila[0]).startswith("="):
                ultima_fila_formula = i

        if ultima_fila_fecha <= ultima_fila_formula:
            log.info("RESUMEN: fórmulas %s:%s ya al día (fila %d)", col_ini, col_fin, ultima_fila_formula)
            continue
        if ultima_fila_formula < 2:
            log.warning(
                "RESUMEN: bloque %s:%s sin filas con fórmula debajo de los encabezados; no se extiende "
                "(copiaría la fila 1)", col_ini, col_fin,
            )
            continue

        origen = worksheet.get(
            f"{col_ini}{ultima_fila_formula}:{col_fin}{ultima_fila_formula}", value_render_option="FORMULA")
        if _tiene_derrame(origen[0] if origen else []):
            log.warning("RESUMEN: la fila %d del bloque %s:%s tiene fórmulas de derrame; no se extiende",
                        ultima_fila_formula, col_ini, col_fin)
            continue

        # Sólo columnas cuyo destino está vacío (nunca se pisa contenido)
        destino = worksheet.get(
            f"{col_ini}{ultima_fila_formula + 1}:{col_fin}{ultima_fila_fecha}", value_render_option="FORMULA")
        idx_ini = _col_letra_a_indice(col_ini)
        idx_fin = _col_letra_a_indice(col_fin)
        tramos, omitidas = _tramos_libres(destino, idx_fin - idx_ini + 1)
        if omitidas:
            log.info("RESUMEN: %d columnas del bloque %s:%s ya tienen contenido en las filas nuevas y no se tocan",
                     omitidas, col_ini, col_fin)
        for c, c_fin in tramos:
            requests_body.append({
                "copyPaste": {
                    "source": {
                        "sheetId": sheet_id,
                        "startRowIndex": ultima_fila_formula - 1, "endRowIndex": ultima_fila_formula,
                        "startColumnIndex": idx_ini + c, "endColumnIndex": idx_ini + c_fin + 1,
                    },
                    "destination": {
                        "sheetId": sheet_id,
                        "startRowIndex": ultima_fila_formula, "endRowIndex": ultima_fila_fecha,
                        "startColumnIndex": idx_ini + c, "endColumnIndex": idx_ini + c_fin + 1,
                    },
                    "pasteType": "PASTE_FORMULA",
                }
            })
        log.info(
            "RESUMEN: fórmulas %s:%s extendidas de fila %d a %d",
            col_ini, col_fin, ultima_fila_formula, ultima_fila_fecha,
        )

    if requests_body and aplicar:
        spreadsheet.batch_update({"requests": requests_body})
    return requests_body


# "TABLAS": fuente de las gráficas de la presentación
# Confirmado contra el archivo original: a diferencia de RESUMEN!E (que ya
# trae precargadas las fechas de todo el año), acá Nuvia escribe a mano,
# periódicamente, el mismo listado de quincenas -- pero SOLO hasta la
# quincena que está en curso, sin adelantar meses futuros. Lo pega en TRES
# columnas independientes (A, BI, BQ; las demás columnas "PERIODO" de cada
# bloque son fórmulas que encadenan de vuelta a estas tres, ej. F3="=A3",
# AD3="=Y3", etc. -- confirmado leyendo las fórmulas de cada bloque). Cada
# bloque de valores (2024/2025/2026 por métrica) es un AVERAGEIFS por fila
# contra RESUMEN, y esas filas tampoco se arrastran solas hacia abajo.
MESES_QUINCENA = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]

# (columna donde empiezan las fórmulas por fila que dependen del periodo,
# columna donde terminan) -- para cada uno de los 11 bloques cuya columna
# "PERIODO" es una fórmula encadenada (no necesitan que les escribamos el
# periodo directamente, solo que se les arrastren las fórmulas hacia abajo).
BLOQUES_TABLAS_ENCADENADOS = [
    ("B", "E"),    # ONHIRE (2024/2025/2026/SIN LOCSA)
    ("F", "I"),    # DISPONIBLES
    ("K", "N"),    # EN TALLER LOCAL
    ("P", "R"),    # GESTORIA
    ("T", "W"),    # SEMINUEVOS
    ("Y", "AB"),   # USO INTERNO
    ("AD", "AG"),  # Uti LP vs Inv. Operativo
    ("AH", "AK"),  # Uti LP vs Inv. Disponible (comer)
    ("AM", "AP"),  # UTILIZACIÓN CLIENTE
    ("AR", "AU"),  # VOR LP TALLER LOCAL
    ("AV", "AY"),  # VOR LP DISPONIBLE
]
# Estos dos bloques tienen su propia columna PERIODO escrita a mano (BI, BQ
# -- no encadenan a A), así que solo hace falta arrastrar sus valores.
BLOQUES_TABLAS_VALORES_SUELTOS = [
    ("BJ", "BK"),  # INVENTARIO OPERATIVO (periodo en BI)
    ("BR", "BR"),  # bloque final para la presentación (periodo en BQ)
]


def _generar_lista_periodos_acotada(hoy: date) -> list:
    """Igual que la columna PERIODO de RESUMEN, pero en vez de una fila por
    fecha, una fila por quincena ÚNICA -- y se detiene en la quincena que
    está en curso (no adelanta meses que todavía no empiezan), que es
    exactamente como se ve la columna A de 'TABLAS' en el archivo original."""
    filas = []  # (valor, es_ancla)
    for mes in range(1, 13):
        for es_primera_mitad in (True, False):
            fin_periodo = _fin_de_quincena(hoy.year, mes, es_primera_mitad)
            if fin_periodo < hoy:
                ancla = date(2026, mes, 1)
                serial_ancla = (ancla - EPOCH_SHEETS).days
                valor = serial_ancla if es_primera_mitad else serial_ancla + 1
                filas.append((valor, True))
            else:
                dia_ini = 1 if es_primera_mitad else 16
                for dia in range(dia_ini, fin_periodo.day + 1):
                    filas.append((dia, False))
                return filas
    return filas


def _extender_bloques_formulas(worksheet, sheet_id, spreadsheet, bloques, ultima_fila) -> list:
    """Arrastra hacia abajo, desde la última fila que ya tiene fórmula hasta
    `ultima_fila`, cada bloque (col_ini, col_fin) de la lista. Devuelve las
    requests de copyPaste armadas (no las ejecuta). Las letras son las del
    diseño de 'TABLAS' y pueden dejar de coincidir si se mueven columnas, así
    que: un bloque fuera de la hoja se omite, no se copia una fila con
    fórmulas de derrame y sólo se pega en columnas con el destino vacío."""
    requests_body = []
    for col_ini, col_fin in bloques:
        idx_ini = _col_letra_a_indice(col_ini)
        idx_fin = _col_letra_a_indice(col_fin)
        if idx_fin >= worksheet.col_count:
            log.warning("TABLAS: el bloque %s:%s queda fuera de la hoja (%d columnas); no se extiende",
                        col_ini, col_fin, worksheet.col_count)
            continue
        col_formula = worksheet.get(f"{col_fin}1:{col_fin}{ultima_fila}", value_render_option="FORMULA")
        ultima_fila_formula = 0
        for i, fila in enumerate(col_formula, start=1):
            if fila and str(fila[0]).startswith("="):
                ultima_fila_formula = i

        if ultima_fila_formula == 0 or ultima_fila <= ultima_fila_formula:
            log.info("TABLAS: fórmulas %s:%s ya al día (fila %d)", col_ini, col_fin, ultima_fila_formula)
            continue

        origen = worksheet.get(
            f"{col_ini}{ultima_fila_formula}:{col_fin}{ultima_fila_formula}", value_render_option="FORMULA")
        if _tiene_derrame(origen[0] if origen else []):
            log.warning("TABLAS: la fila %d del bloque %s:%s tiene fórmulas de derrame; no se extiende",
                        ultima_fila_formula, col_ini, col_fin)
            continue
        destino = worksheet.get(
            f"{col_ini}{ultima_fila_formula + 1}:{col_fin}{ultima_fila}", value_render_option="FORMULA")
        tramos, omitidas = _tramos_libres(destino, idx_fin - idx_ini + 1)
        if omitidas:
            log.info("TABLAS: %d columnas del bloque %s:%s ya tienen contenido en las filas nuevas y no se tocan",
                     omitidas, col_ini, col_fin)
        for c, c_fin in tramos:
            requests_body.append({
                "copyPaste": {
                    "source": {
                        "sheetId": sheet_id,
                        "startRowIndex": ultima_fila_formula - 1, "endRowIndex": ultima_fila_formula,
                        "startColumnIndex": idx_ini + c, "endColumnIndex": idx_ini + c_fin + 1,
                    },
                    "destination": {
                        "sheetId": sheet_id,
                        "startRowIndex": ultima_fila_formula, "endRowIndex": ultima_fila,
                        "startColumnIndex": idx_ini + c, "endColumnIndex": idx_ini + c_fin + 1,
                    },
                    "pasteType": "PASTE_FORMULA",
                }
            })
        if tramos:
            log.info(
                "TABLAS: fórmulas %s:%s extendidas de fila %d a %d",
                col_ini, col_fin, ultima_fila_formula, ultima_fila,
            )
    return requests_body


def actualizar_tablas(worksheet) -> None:
    """Automatiza lo que Nuvia hace a mano en 'TABLAS': escribe el listado
    de periodos en A, y arrastra hacia abajo las fórmulas de todos
    los bloques de valores para que alcancen la fila nueva."""
    hoy = _hoy_cdmx()
    filas = _generar_lista_periodos_acotada(hoy)
    total_filas = len(filas)
    ultima_fila = 2 + total_filas

    sheet_id = worksheet.id
    spreadsheet = worksheet.spreadsheet

    valores = [[v] for v, _ in filas]
    # Sólo A: en el original BI2 y BQ2 son =UNIQUE(...) que se derraman hacia
    # abajo; escribir ahí una lista las bloquea (#REF!) y rompe BJ (#DIV/0!).
    columnas_periodo = ["A"]
    for columna in columnas_periodo:
        worksheet.update(
            values=valores, range_name=f"{columna}3:{columna}{ultima_fila}", value_input_option="USER_ENTERED"
        )

    # Limpiar cualquier residuo que haya quedado más abajo del nuevo final
    # (ej. BI/BQ en el automatizado tenían filas viejas de sobra).
    filas_a_limpiar = [
        f"{columna}{ultima_fila + 1}:{columna}{worksheet.row_count}"
        for columna in columnas_periodo
        if worksheet.row_count > ultima_fila
    ]
    if filas_a_limpiar:
        worksheet.batch_clear(filas_a_limpiar)

    # Formato: quincenas cerradas como fecha ("septiembre 1"), días sueltos
    # de la quincena en curso como número plano -- igual que RESUMEN!E.
    filas_ancla = [3 + i for i, (_, es_ancla) in enumerate(filas) if es_ancla]
    filas_numero = [3 + i for i, (_, es_ancla) in enumerate(filas) if not es_ancla]

    requests_formato = []
    for columna in columnas_periodo:
        idx_col = _col_letra_a_indice(columna)
        for fila_ini, fila_fin in _rangos_contiguos(filas_ancla):
            requests_formato.append({
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id, "startRowIndex": fila_ini - 1, "endRowIndex": fila_fin,
                        "startColumnIndex": idx_col, "endColumnIndex": idx_col + 1,
                    },
                    "cell": {"userEnteredFormat": {"numberFormat": {"type": "DATE", "pattern": "mmmm d"}}},
                    "fields": "userEnteredFormat.numberFormat",
                }
            })
        for fila_ini, fila_fin in _rangos_contiguos(filas_numero):
            requests_formato.append({
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id, "startRowIndex": fila_ini - 1, "endRowIndex": fila_fin,
                        "startColumnIndex": idx_col, "endColumnIndex": idx_col + 1,
                    },
                    "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "0"}}},
                    "fields": "userEnteredFormat.numberFormat",
                }
            })
    if requests_formato:
        spreadsheet.batch_update({"requests": requests_formato})

    log.info(
        "TABLAS: periodo actualizado (%d filas, %d cerradas, %d en curso)",
        total_filas, len(filas_ancla), len(filas_numero),
    )

    requests_extender = _extender_bloques_formulas(
        worksheet, sheet_id, spreadsheet, BLOQUES_TABLAS_ENCADENADOS, ultima_fila
    )
    requests_extender += _extender_bloques_formulas(
        worksheet, sheet_id, spreadsheet, BLOQUES_TABLAS_VALORES_SUELTOS, ultima_fila
    )
    if requests_extender:
        spreadsheet.batch_update({"requests": requests_extender})


# Duración de rentas. Hasta el 21-oct-2026 era una sola pestaña ("Duración
# rentas") con el promedio mensual de ACTIVAS y de RETORNOS arriba y la tabla
# detalle debajo. El 22-oct el equipo la dividió en dos y el sync pasó a leer
# el diseño por etiquetas, no por números de fila:
# - "Duracion de rentas" (ACTIVAS): promedio mensual de las rentas activas por
#   año ("TIEMPO DE VIDA (ACTIVAS)") y la lista ON HIRE, una sola fórmula
#   matricial en la columna A, justo debajo de los encabezados, que lee
#   'TARIFA DETALLE' de la copia del Query. Cada mes lleva un AVERAGEIFS vivo
#   sobre las filas "on hire" y hay que congelarlo a valor fijo cuando el mes
#   cierra: "on hire" es un estado que cambia con el tiempo, así que el valor
#   sólo es correcto en el momento en que el mes terminó.
# - "Duración retornos" (RETORNOS): promedio mensual de las devoluciones por
#   año y la tabla detalle (RETURNED) ordenada por fecha de retorno; el sync
#   agrega ahí las devoluciones nuevas de Maxinet.
# Los bloques de año se reconocen por la fila con el año en la columna A y la
# etiqueta debajo; la tabla detalle, por sus encabezados UNIFICADO / Reg No.
PESTANA_DURACION_ACTIVAS = "Duracion de rentas"
PESTANA_DURACION_RETORNOS = "Duración retornos"
ETIQUETA_ACTIVAS = "TIEMPO DE VIDA (ACTIVAS)"
ETIQUETA_RETORNOS = "TIEMPO DE VIDA (RETORNOS)"
FILAS_ENCABEZADO_MAX = 40  # los bloques de año y los encabezados están en las primeras filas


def formula_on_hire_desde_tarifa_detalle(id_query: str) -> str:
    """Fórmula matricial de la lista ON HIRE de 'Duracion de rentas' (la misma
    idea que usa Nuvia): una sola fórmula en la columna A que lee 'TARIFA
    DETALLE' de la copia del Query y derrama las 14 columnas del detalle
    (UNIFICADO, placa, PU, retorno, DIA, MES, status, cliente, ejecutivo,
    grupo, modelo, periodo, tarifa diaria y mensual). Sin pestañas
    intermedias en el tablero. Columnas de TARIFA DETALLE que usa: A placa,
    E ejecutivo, F PU Date, G Return Date, K modelo, L grupo, O precio sin
    IVA, P mensual, T cliente, U agrupado."""
    url = f"https://docs.google.com/spreadsheets/d/{id_query}/edit"
    return (
        '=ARRAYFORMULA(LET('
        f't,IMPORTRANGE("{url}","\'{HOJA_TARIFA_DETALLE}\'!A2:AA"),'
        'r,FILTER(t,CHOOSECOLS(t,1)<>""),hoy,TODAY(),pu,CHOOSECOLS(r,6),dias,hoy-pu,'
        '{CHOOSECOLS(r,21),CHOOSECOLS(r,1),pu,CHOOSECOLS(r,7),dias,dias/30,IF(pu<>"","ON HIRE",""),'
        'CHOOSECOLS(r,20),CHOOSECOLS(r,5),CHOOSECOLS(r,12),CHOOSECOLS(r,11),'
        'IF(pu<>"",EOMONTH(hoy,-1)+1,""),CHOOSECOLS(r,15),CHOOSECOLS(r,16)}))'
    )


def _fila_encabezado_detalle(worksheet) -> int:
    """Fila (1-based) de los encabezados de la tabla detalle: UNIFICADO | Reg No."""
    filas = worksheet.get(f"A1:B{FILAS_ENCABEZADO_MAX}", value_render_option="UNFORMATTED_VALUE")
    for i, fila in enumerate(filas, start=1):
        if len(fila) > 1 and _normalizar(fila[0]) == "unificado" and _normalizar(fila[1]) == "reg no":
            return i
    raise LookupError(
        f"no encontré los encabezados UNIFICADO / Reg No de la tabla detalle en las primeras {FILAS_ENCABEZADO_MAX} filas")


def _bloques_por_anio(worksheet, etiqueta: str) -> dict:
    """{año: (fila_meses, fila_valores)}. Cada año ocupa una fila con el año en
    A y el primer día de cada mes en B:M, y debajo la fila `etiqueta` con el
    valor de cada mes."""
    filas = worksheet.get(f"A1:A{FILAS_ENCABEZADO_MAX}", value_render_option="UNFORMATTED_VALUE")
    celdas = [fila[0] if fila else "" for fila in filas]
    bloques = {}
    for i in range(len(celdas) - 1):
        anio = celdas[i]
        if isinstance(anio, float) and anio.is_integer():
            anio = int(anio)
        if _normalizar(celdas[i + 1]) == _normalizar(etiqueta) and str(anio).strip().isdigit():
            bloques[int(str(anio).strip())] = (i + 1, i + 2)
    return bloques


def verificar_lista_on_hire(worksheet) -> int:
    """La lista ON HIRE es una fórmula matricial en la columna A, debajo de los
    encabezados. El sync no escribe ahí (pisaría el derrame): sólo avisa si
    falta o da error. Devuelve cuántas rentas lista."""
    ancla = _fila_encabezado_detalle(worksheet) + 1
    formula = worksheet.get(f"A{ancla}", value_render_option="FORMULA")
    formula = str(formula[0][0]) if formula and formula[0] else ""
    if not (formula.startswith("=ARRAYFORMULA(") and "ON HIRE" in formula):
        log.warning("%s: no hay fórmula matricial de la lista ON HIRE en A%d; la lista no se calcula sola",
                    worksheet.title, ancla)
        return 0
    valores = worksheet.get(f"A{ancla}:B", value_render_option="UNFORMATTED_VALUE")
    primero = valores[0][0] if valores and valores[0] else ""
    if isinstance(primero, str) and primero in ERRORES_SHEETS:
        log.warning("%s: la fórmula matricial de la lista ON HIRE da error (%s)", worksheet.title, primero)
        return 0
    rentas = sum(1 for fila in valores if len(fila) > 1 and fila[1] != "")
    log.info("%s: lista ON HIRE con %d rentas (fórmula matricial; el sync no la toca)", worksheet.title, rentas)
    return rentas


def _promedio_activas_hoy(worksheet, ancla: int):
    """Promedio de MES (columna F) de las rentas ON HIRE de la lista, o None si
    no hay ninguna. Es el mismo cálculo que el AVERAGEIFS del mes en curso,
    sin el criterio de PERIODO (que la fórmula matricial deja siempre en el
    mes actual)."""
    filas = worksheet.get(f"F{ancla}:G", value_render_option="UNFORMATTED_VALUE")
    valores = [
        f[0] for f in filas
        if len(f) > 1 and str(f[1]).strip().upper() == "ON HIRE"
        and isinstance(f[0], (int, float)) and not isinstance(f[0], bool)
    ]
    return sum(valores) / len(valores) if valores else None


def _hoja_duracion_retornos():
    return conectar_sheet_secundario(os.environ.get("WORKSHEET_DURACION_RETORNOS") or PESTANA_DURACION_RETORNOS)


def avanzar_activas_duracion_rentas(worksheet, hoy: date = None) -> None:
    """Fila ACTIVAS de cada año de 'Duracion de rentas':
    1. Congela a valor fijo el mes que cerró y todavía tiene fórmula viva. La
       fórmula matricial pone PERIODO = mes actual en todas las rentas ON
       HIRE, así que desde el día 1 la fórmula del mes anterior ya no
       encuentra filas y da error: el valor sale del promedio de MES de la
       lista de hoy (lo mismo que calculaba cuando PERIODO se recorría
       después de congelar). Sólo se congela el mes inmediato anterior; uno
       más viejo ya no tiene de dónde salir y se avisa para resolverlo a mano.
    2. Crea la fórmula viva del mes en curso si su celda está vacía."""
    hoy = hoy or _hoy_cdmx()
    fila_encabezado = _fila_encabezado_detalle(worksheet)
    ancla = fila_encabezado + 1
    bloques = _bloques_por_anio(worksheet, ETIQUETA_ACTIVAS)
    mes_actual = hoy.year * 12 + hoy.month - 1
    celdas_por_anio = {}
    promedio = None
    for anio in sorted(bloques):
        _, fila_valores = bloques[anio]
        fila = worksheet.get(f"B{fila_valores}:M{fila_valores}", value_render_option="FORMULA")
        fila = fila[0] if fila else []
        celdas_por_anio[anio] = fila
        for idx, valor in enumerate(fila):
            indice_mes = anio * 12 + idx
            if indice_mes >= mes_actual or not (isinstance(valor, str) and valor.startswith("=")):
                continue
            col = _indice_a_col_letra(_col_letra_a_indice("B") + idx)
            if indice_mes != mes_actual - 1:
                log.warning(
                    "%s: ACTIVAS %s%d es de un mes que cerró hace más de uno y sigue con fórmula; "
                    "no se congela (ya no hay datos para calcularlo): resolverlo a mano",
                    worksheet.title, col, fila_valores)
                continue
            if promedio is None:
                promedio = _promedio_activas_hoy(worksheet, ancla)
            if promedio is None:
                log.warning("%s: ACTIVAS %s%d no se congela porque la lista ON HIRE no tiene rentas con MES",
                            worksheet.title, col, fila_valores)
                continue
            worksheet.update(values=[[promedio]], range_name=f"{col}{fila_valores}", value_input_option="USER_ENTERED")
            log.info("%s: ACTIVAS %s%d congelado a %.4f (promedio de la lista ON HIRE del %s)",
                     worksheet.title, col, fila_valores, promedio, hoy.isoformat())

    if hoy.year not in bloques:
        log.warning("%s: no hay bloque del año %d (fila de meses y fila %s); no se crea la fórmula del mes en curso",
                    worksheet.title, hoy.year, ETIQUETA_ACTIVAS)
        return
    fila_meses, fila_valores = bloques[hoy.year]
    idx = hoy.month - 1
    fila = celdas_por_anio[hoy.year]
    if idx < len(fila) and fila[idx] != "":
        log.info("%s: ACTIVAS del mes en curso ya tiene fórmula viva (fila %d)", worksheet.title, fila_valores)
        return
    col = _indice_a_col_letra(_col_letra_a_indice("B") + idx)
    formula = (
        f'=AVERAGEIFS($F{fila_encabezado}:$F,$L{fila_encabezado}:$L,{col}${fila_meses},'
        f'$G{fila_encabezado}:$G,"on hire")'
    )
    worksheet.update(values=[[formula]], range_name=f"{col}{fila_valores}", value_input_option="USER_ENTERED")
    log.info("%s: ACTIVAS %s%d creado con fórmula viva", worksheet.title, col, fila_valores)


HOJA_TARIFA_DETALLE = "TARIFA DETALLE"
HOJA_HISTORIAL_ACTIVAS = "HISTORIAL ACTIVAS"
ENCABEZADO_HISTORIAL_ACTIVAS = ["PLACA", "PU Date", "UNIFICADO", "CLIENTE", "EJECUTIVO", "TARIFA", "ULTIMA VEZ ACTIVA"]
VENTANA_DEVOLUCIONES_DIAS = 10

# Columnas del reporte LP > Entregas / Retornos (includes/reportesLP/
# reporte-entregas-retornos.php). Es la misma fuente que la pestaña RETORNOS
# del BALANCE.
IDX_RER_CLIENTE = 1
IDX_RER_ESTATUS = 3
IDX_RER_PU = 4
IDX_RER_RETORNO = 5
IDX_RER_EFECTO = 7
IDX_RER_PLACA = 12
IDX_RER_GRUPO = 13
IDX_RER_MODELO = 14

# Columnas de "TARIFA DETALLE" (copia del Query) que usa el sync, con el
# encabezado que se espera en la fila 1 de cada una.
IDX_RAD_PLACA = 0
IDX_RAD_EJECUTIVO = 4
IDX_RAD_PU = 5
IDX_RAD_PRECIO = 14
IDX_RAD_CLIENTE = 19
IDX_RAD_AGRUPADO = 20
ENCABEZADOS_TARIFA_DETALLE = {
    IDX_RAD_PLACA: "PLACA", IDX_RAD_EJECUTIVO: "EJECUTIVO", IDX_RAD_PU: "PU Date",
    IDX_RAD_PRECIO: "PRECIO SIN IVA", IDX_RAD_CLIENTE: "CLIENTES", IDX_RAD_AGRUPADO: "AGRUPADO",
}


def _a_serial(valor):
    """Fecha de Maxinet o de Sheets -> número de serie de Sheets (o None)."""
    if isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return int(valor)
    texto = str(valor).strip()
    for formato in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return (datetime.strptime(texto, formato).date() - EPOCH_SHEETS).days
        except ValueError:
            continue
    return None


def descargar_entregas_retornos(session: requests.Session, desde: date, hasta: date, tipo: str) -> list:
    base_url = os.environ["MAXINET_BASE_URL"].rstrip("/")
    resp = _post_con_reintentos(
        session, f"{base_url}/includes/reportesLP/reporte-entregas-retornos.php",
        {"Desde": desde.isoformat(), "Hasta": hasta.isoformat(), "Tipo": tipo},
    )
    return _parse_json_bom(resp)["data"]


def _devoluciones_validas(retornos: list, entregas: list) -> list:
    """Devoluciones que entran al detalle de 'Duración retornos': estatus
    RETURNED, efecto SI APLICA y que no sean la renovación de un contrato
    del mismo cliente (la misma placa vuelve a abrir contrato con ese
    cliente el día de la devolución, +-1 día). Contra el detalle de Nuvia
    de las últimas semanas acierta ~97%; el criterio exacto de ella sigue
    por confirmar."""
    inicios = {}
    for fila in list(retornos) + list(entregas):
        placa = str(fila[IDX_RER_PLACA]).strip()
        inicios.setdefault(placa, []).append((_a_serial(fila[IDX_RER_PU]), str(fila[IDX_RER_CLIENTE]).strip()))

    validas = []
    for fila in retornos:
        if str(fila[IDX_RER_ESTATUS]).strip() != "RETURNED" or fila[IDX_RER_EFECTO] != "SI APLICA":
            continue
        placa = str(fila[IDX_RER_PLACA]).strip()
        pu = _a_serial(fila[IDX_RER_PU])
        retorno = _a_serial(fila[IDX_RER_RETORNO])
        cliente = str(fila[IDX_RER_CLIENTE]).strip()
        if pu is None or retorno is None or not placa:
            continue
        renovacion = any(
            abs(otro_pu - retorno) <= 1 and otro_pu != pu and otro_cliente == cliente
            for otro_pu, otro_cliente in inicios.get(placa, [])
            if otro_pu is not None
        )
        if not renovacion:
            validas.append(fila)
    return validas


def _obtener_historial_activas(libro):
    try:
        return libro.worksheet(HOJA_HISTORIAL_ACTIVAS)
    except gspread.WorksheetNotFound:
        hoja = libro.add_worksheet(title=HOJA_HISTORIAL_ACTIVAS, rows=3000, cols=len(ENCABEZADO_HISTORIAL_ACTIVAS))
        hoja.update(values=[ENCABEZADO_HISTORIAL_ACTIVAS], range_name="A1", value_input_option="RAW")
        libro.batch_update({"requests": [{
            "updateSheetProperties": {"properties": {"sheetId": hoja.id, "hidden": True}, "fields": "hidden"},
        }]})
        log.info("HISTORIAL ACTIVAS: creada la pestaña oculta %s", HOJA_HISTORIAL_ACTIVAS)
        return hoja


def _actualizar_historial_activas(libro, hoy: date) -> dict:
    """Guarda, por (placa, fecha de recogida), los datos de cada renta mientras
    sigue activa: UNIFICADO, cliente, ejecutivo y tarifa solo existen en
    'TARIFA DETALLE' (copia del Query) y desaparecen cuando la unidad se devuelve.
    Nunca borra filas; devuelve el historial completo."""
    hoja = _obtener_historial_activas(libro)
    guardado = hoja.get(f"A2:G", value_render_option="UNFORMATTED_VALUE")
    historial = {}
    for fila in guardado:
        fila = list(fila) + [""] * (len(ENCABEZADO_HISTORIAL_ACTIVAS) - len(fila))
        if str(fila[0]).strip() and fila[1] != "":
            historial[(str(fila[0]).strip(), int(fila[1]))] = fila[:len(ENCABEZADO_HISTORIAL_ACTIVAS)]

    activas = _leer_tarifa_detalle()
    serial_hoy = (hoy - EPOCH_SHEETS).days
    cambios = 0
    for fila in activas:
        fila = list(fila) + [""] * (IDX_RAD_AGRUPADO + 1 - len(fila))
        placa = str(fila[IDX_RAD_PLACA]).strip()
        pu = _a_serial(fila[IDX_RAD_PU])
        if not placa or pu is None:
            continue
        tarifa = fila[IDX_RAD_PRECIO] if isinstance(fila[IDX_RAD_PRECIO], (int, float)) else ""
        nuevo = [placa, pu, fila[IDX_RAD_AGRUPADO], fila[IDX_RAD_CLIENTE], fila[IDX_RAD_EJECUTIVO], tarifa, serial_hoy]
        if historial.get((placa, pu)) != nuevo:
            historial[(placa, pu)] = nuevo
            cambios += 1

    if cambios:
        filas = sorted(historial.values(), key=lambda f: (f[1], f[0]))
        if len(filas) + 1 > hoja.row_count:
            hoja.add_rows(len(filas) + 1 - hoja.row_count + 500)
        hoja.update(values=filas, range_name=f"A2:G{len(filas) + 1}", value_input_option="RAW")
    log.info("HISTORIAL ACTIVAS: %d rentas guardadas (%d actualizadas)", len(historial), cambios)
    return historial


def _fila_detalle_devolucion(devolucion: list, historial: dict, ultimo_por_placa: dict) -> tuple:
    """Valores A:M de una devolución nueva (N lleva fórmula). Devuelve
    (valores, completa)."""
    placa = str(devolucion[IDX_RER_PLACA]).strip()
    pu = _a_serial(devolucion[IDX_RER_PU])
    retorno = _a_serial(devolucion[IDX_RER_RETORNO])
    nombre = str(devolucion[IDX_RER_CLIENTE]).strip()
    datos = historial.get((placa, pu))
    if datos:
        unificado, ejecutivo, tarifa = datos[2], datos[4], datos[5]
    else:
        previo = ultimo_por_placa.get(placa)
        if previo and str(previo[7]).strip() == nombre:
            unificado, ejecutivo, tarifa = previo[0], previo[8], previo[12]
        else:
            unificado, ejecutivo, tarifa = nombre, "", ""
    primer_dia_mes = (date.fromordinal(EPOCH_SHEETS.toordinal() + retorno)).replace(day=1)
    periodo = (primer_dia_mes - EPOCH_SHEETS).days
    completa = bool(ejecutivo) and tarifa != ""
    valores = [
        unificado, placa, pu, retorno, None, None, "RETURNED", nombre, ejecutivo,
        str(devolucion[IDX_RER_GRUPO] or "").strip(), str(devolucion[IDX_RER_MODELO] or "").strip(),
        periodo, tarifa,
    ]
    return valores, completa


def actualizar_detalle_retornos(
        worksheet, session: requests.Session, historial: dict, hoy: date = None, aplicar: bool = True) -> list:
    """Agrega al detalle de 'Duración retornos' las devoluciones nuevas de
    Maxinet (reporte Entregas/Retornos, Tipo=RETORNOS), en orden de fecha de
    retorno, con la misma estructura que Nuvia (UNIFICADO, placa, PU,
    retorno, DIA, MES, status, cliente, ejecutivo, grupo, modelo, periodo,
    tarifa, mensual). Solo mira desde 10 días antes de la última devolución
    cargada, no reescribe filas existentes y es idempotente (se reconoce una
    devolución por placa+retorno o placa+PU). Ejecutivo, tarifa y UNIFICADO
    salen del historial de rentas activas (pestaña oculta HISTORIAL ACTIVAS)
    que se alimenta en cada corrida."""
    hoy = hoy or _hoy_cdmx()
    libro = worksheet.spreadsheet
    fila_encabezado = _fila_encabezado_detalle(worksheet)
    primera = fila_encabezado + 1
    filas = worksheet.get(f"A{primera}:N", value_render_option="FORMULA")

    existentes = [list(f) + [""] * (14 - len(f)) for f in filas]
    while existentes and not str(existentes[-1][1]).strip():
        existentes.pop()
    claves = set()
    retornos_existentes = []
    ultimo_por_placa = {}
    for f in existentes:
        placa = str(f[1]).strip()
        if isinstance(f[3], (int, float)):
            retornos_existentes.append(f[3])
        if placa:
            claves.add((placa, f[3]))
            claves.add((placa, f[2]))
            ultimo_por_placa[placa] = f
    if not retornos_existentes:
        log.warning("%s: el detalle no tiene devoluciones con fecha -- no se agregan devoluciones", worksheet.title)
        return []

    ultimo_retorno = max(retornos_existentes)
    desde = EPOCH_SHEETS + timedelta(days=ultimo_retorno - VENTANA_DEVOLUCIONES_DIAS)
    retornos = descargar_entregas_retornos(session, desde - timedelta(days=2), hoy, "RETORNOS")
    entregas = descargar_entregas_retornos(session, desde - timedelta(days=2), hoy + timedelta(days=2), "ENTREGAS")

    nuevas = []
    for devolucion in _devoluciones_validas(retornos, entregas):
        placa = str(devolucion[IDX_RER_PLACA]).strip()
        pu = _a_serial(devolucion[IDX_RER_PU])
        retorno = _a_serial(devolucion[IDX_RER_RETORNO])
        if retorno < ultimo_retorno - VENTANA_DEVOLUCIONES_DIAS:
            continue
        if (placa, retorno) in claves or (placa, pu) in claves:
            continue
        valores, completa = _fila_detalle_devolucion(devolucion, historial, ultimo_por_placa)
        nuevas.append((retorno, valores, completa))
        claves.add((placa, retorno))
    if not nuevas:
        log.info("%s: sin devoluciones nuevas (última cargada: %s)",
                 worksheet.title, EPOCH_SHEETS + timedelta(days=ultimo_retorno))
        return []

    nuevas.sort(key=lambda n: n[0])
    incompletas = sum(1 for n in nuevas if not n[2])
    if incompletas:
        log.warning(
            "%s: %d de %d devoluciones nuevas sin ejecutivo o tarifa (la renta no estaba en el "
            "historial de activas); se agregan con esos campos vacíos para completarlos a mano",
            worksheet.title, incompletas, len(nuevas),
        )
    if not aplicar:
        return nuevas

    grupos = {}
    for retorno, valores, _ in nuevas:
        posicion = bisect_right(sorted(retornos_existentes), retorno)
        grupos.setdefault(posicion, []).append(valores)

    for posicion in sorted(grupos, reverse=True):
        lote = grupos[posicion]
        primera_fila = primera + posicion
        libro.batch_update({"requests": [{"insertDimension": {
            "range": {"sheetId": worksheet.id, "dimension": "ROWS",
                      "startIndex": primera_fila - 1, "endIndex": primera_fila - 1 + len(lote)},
            "inheritFromBefore": True,
        }}]})
        filas_nuevas = []
        for k, valores in enumerate(lote):
            fila = primera_fila + k
            valores = list(valores)
            valores[4] = f"=D{fila}-C{fila}"
            valores[5] = f"=E{fila}/30"
            filas_nuevas.append(valores + [f"=M{fila}*MIN(E{fila},30)"])
        worksheet.update(
            values=filas_nuevas, range_name=f"A{primera_fila}:N{primera_fila + len(lote) - 1}",
            value_input_option="USER_ENTERED",
        )
    log.info("%s: %d devoluciones nuevas agregadas al detalle", worksheet.title, len(nuevas))
    return nuevas


def completar_retornos_mes_duracion_rentas(worksheet, hoy: date = None) -> None:
    """Crea la fórmula TIEMPO DE VIDA (RETORNOS) del mes en curso si su celda
    está vacía (Nuvia la escribe a mano cada mes)."""
    hoy = hoy or _hoy_cdmx()
    fila_encabezado = _fila_encabezado_detalle(worksheet)
    bloque = _bloques_por_anio(worksheet, ETIQUETA_RETORNOS).get(hoy.year)
    if bloque is None:
        log.warning("%s: no hay bloque del año %d (fila de meses y fila %s); no se crea la fórmula del mes en curso",
                    worksheet.title, hoy.year, ETIQUETA_RETORNOS)
        return
    fila_meses, fila_valores = bloque
    idx = hoy.month - 1
    fila = worksheet.get(f"B{fila_valores}:M{fila_valores}", value_render_option="FORMULA")
    fila = fila[0] if fila else []
    if idx < len(fila) and fila[idx] != "":
        return
    col = _indice_a_col_letra(_col_letra_a_indice("B") + idx)
    formula = (
        f'=IFERROR(AVERAGEIFS($F${fila_encabezado}:$F,$L${fila_encabezado}:$L,'
        f'{col}{fila_meses},$G${fila_encabezado}:$G,"RETURNED"),0)'
    )
    worksheet.update(values=[[formula]], range_name=f"{col}{fila_valores}", value_input_option="USER_ENTERED")
    log.info("%s: RETORNOS %s%d creado con fórmula viva", worksheet.title, col, fila_valores)


# Hojas de solo fórmulas del tablero: mantener las fórmulas por fila
# Estas hojas listan algo con una fórmula que se derrama (UNIQUE/SORT/FILTER)
# en una columna "guía", y al lado llevan fórmulas por fila (COUNTIFS,
# XLOOKUP...) que Nuvia arrastra hacia abajo a mano cuando la lista crece.
# Si la lista pasa de la última fila con fórmulas, esas filas se quedan sin
# cálculo. Cada bloque dice cuál es su columna guía, desde qué fila y qué
# columnas de fórmulas la acompañan; cada corrida:
#   1. extiende las fórmulas hasta la última fila de la lista + holgura
#      (agrega filas a la hoja si hace falta, copiando fórmula y formato),
#   2. rellena huecos (una fórmula suelta que falta en medio),
#   3. avisa (sin fallar) si la guía o el bloque tienen errores (#REF!...),
#      por ejemplo un derrame bloqueado por datos escritos debajo,
#   4. si no se puede escribir (rango protegido, etc.) avisa y sigue con lo
#      demás: estas hojas son secundarias y no deben detener el sync.
# Nunca borra ni sobrescribe contenido existente.
# Vacío desde el 20-oct-2026: "UTILIZACION POR GRUPO" desapareció del tablero y
# "RESUMEN RENTA ACTIVAS" (antes "RESUMEN DE RENTAS ACTIVAS") y "PROXIMOS
# RETORNOS" pasaron a fórmulas matriciales / IMPORTRANGE que se autoextienden,
# así que no hay fórmulas por fila que arrastrar. Si una hoja nueva lista algo
# con una fórmula de derrame y fórmulas por fila al lado, se agrega aquí con su
# nombre actual: {"NOMBRE": [{"guia": "A", "desde": 4, "cols": ("B", "F"), "holgura": 10}]}
BLOQUES_FORMULAS_TABLERO = {}
ERRORES_SHEETS = {"#REF!", "#VALUE!", "#N/A", "#DIV/0!", "#NAME?", "#NUM!", "#NULL!", "#ERROR!"}
MESES_MAYUSCULAS = [
    "ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO",
    "JULIO", "AGOSTO", "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE",
]


def _mantener_bloque_formulas(worksheet, bloque: dict) -> dict:
    col_guia = bloque["guia"]
    c_ini = _col_letra_a_indice(bloque["cols"][0])
    c_fin = _col_letra_a_indice(bloque["cols"][1])
    desde = bloque["desde"]
    holgura = bloque.get("holgura", 10)
    filas_hoja = worksheet.row_count

    letra_ini, letra_fin = bloque["cols"]
    rango_bloque = f"{letra_ini}{desde}:{letra_fin}{filas_hoja}"
    # Una sola petición para la guía y el bloque (la cuota de lecturas es escasa).
    guia, valores_bloque = worksheet.batch_get(
        [f"{col_guia}{desde}:{col_guia}{filas_hoja}", rango_bloque], value_render_option="FORMATTED_VALUE")
    ultima_guia = desde - 1
    errores_guia = 0
    for i, fila in enumerate(guia):
        valor = fila[0] if fila else ""
        if valor not in ("", None):
            ultima_guia = desde + i
            if valor in ERRORES_SHEETS:
                errores_guia += 1

    formulas = worksheet.get(rango_bloque, value_render_option="FORMULA")
    valores = valores_bloque[: max(ultima_guia - desde + 1, 0)]
    errores_bloque = sum(1 for fila in valores for c in fila if c in ERRORES_SHEETS)

    objetivo = ultima_guia + holgura
    if objetivo > filas_hoja:
        worksheet.add_rows(objetivo - filas_hoja)

    sheet_id = worksheet.id

    def rango(fila_ini, fila_fin, col):
        return {"sheetId": sheet_id, "startRowIndex": fila_ini - 1, "endRowIndex": fila_fin,
                "startColumnIndex": col, "endColumnIndex": col + 1}

    requests_copia = []
    extendidas = huecos = 0
    for k in range(c_ini, c_fin + 1):
        col_formulas = [(fila[k - c_ini] if k - c_ini < len(fila) else "") for fila in formulas]
        filas_con_formula = [desde + i for i, v in enumerate(col_formulas) if isinstance(v, str) and v.startswith("=")]
        if not filas_con_formula:
            continue  # sin plantilla en esta columna
        plantilla = filas_con_formula[-1]
        hasta_hueco = min(plantilla, objetivo)
        for fila_h in range(desde, hasta_hueco + 1):
            v = col_formulas[fila_h - desde]
            if not (isinstance(v, str) and v.startswith("=")) and fila_h <= ultima_guia + holgura:
                if v in ("", None):  # nunca se pisa contenido existente
                    huecos += 1
                    for tipo in ("PASTE_FORMULA", "PASTE_FORMAT"):
                        requests_copia.append({"copyPaste": {
                            "source": rango(plantilla, plantilla, k), "destination": rango(fila_h, fila_h, k),
                            "pasteType": tipo}})
        if plantilla < objetivo:
            extendidas += objetivo - plantilla
            for tipo in ("PASTE_FORMULA", "PASTE_FORMAT"):
                requests_copia.append({"copyPaste": {
                    "source": rango(plantilla, plantilla, k), "destination": rango(plantilla + 1, objetivo, k),
                    "pasteType": tipo}})
    if requests_copia:
        worksheet.spreadsheet.batch_update({"requests": requests_copia})

    log.info(
        "Fórmulas de '%s' (guía %s): lista hasta la fila %d, %d celdas extendidas, %d huecos rellenados, %d errores",
        worksheet.title, col_guia, ultima_guia, extendidas, huecos, errores_guia + errores_bloque,
    )
    if errores_guia + errores_bloque:
        log.warning(
            "Fórmulas de '%s' (guía %s): %d celdas con error -- revisar (¿derrame bloqueado por datos debajo?)",
            worksheet.title, col_guia, errores_guia + errores_bloque,
        )
    return {"extendidas": extendidas, "huecos": huecos, "errores": errores_guia + errores_bloque}


def _mantener_formulas_libro(libro, bloques_por_hoja: dict, etiqueta: str) -> None:
    """Corre _mantener_bloque_formulas en cada hoja de bloques_por_hoja.
    Una falla (hoja protegida, API, etc.) se avisa y no detiene lo demás."""
    try:
        hojas = {w.title: w for w in libro.worksheets()}  # una sola petición para todas
    except Exception as e:
        log.warning("Fórmulas %s: no se pudo abrir el libro (%s)", etiqueta, type(e).__name__)
        return
    for nombre, bloques in bloques_por_hoja.items():
        worksheet = hojas.get(nombre)
        if worksheet is None:
            log.warning("Fórmulas de '%s': la hoja no existe en el libro", nombre)
            continue
        for bloque in bloques:
            try:
                _mantener_bloque_formulas(worksheet, bloque)
            except Exception as e:
                log.warning(
                    "Fórmulas de '%s' (guía %s): no se pudo mantener (%s: %s)",
                    nombre, bloque["guia"], type(e).__name__, str(e)[:120],
                )


def mantener_formulas_tablero() -> None:
    """Hojas de solo fórmulas del libro del tablero (BLOQUES_FORMULAS_TABLERO)."""
    if not BLOQUES_FORMULAS_TABLERO:
        log.info("Fórmulas del tablero: no hay hojas por mantener")
        return
    try:
        libro = _libro_secundario()
    except Exception as e:
        log.warning("Fórmulas del tablero: no se pudo abrir el libro (%s)", type(e).__name__)
        return
    _mantener_formulas_libro(libro, BLOQUES_FORMULAS_TABLERO, "del tablero")


# Libro base (el de SPREADSHEET_ID). "RESERVAS CP&LP"!A (GRUPO) es una fórmula por
# fila a la izquierda del bloque B:AN que el sync reescribe cada día: se
# arrastraba a mano cuando había más reservaciones que fórmulas (el 2026-10-12
# las fórmulas terminaban en la fila 1705 y ya había reservaciones hasta la
# 1707, así que esas filas salían sin GRUPO). La guía es la columna B (el
# bloque de datos), con holgura para que el crecimiento del día no la rebase.
# No se incluyen ONHIRE ni UBICACIONES: sus fórmulas ya cubren con mucha
# holgura (ONHIRE llega a la fila 1673 con datos hasta la 797; UBICACIONES
# tiene totales hasta la 1056 con 31 ubicaciones).
BLOQUES_FORMULAS_BASE = {
    "RESERVAS CP&LP": [
        {"guia": "B", "desde": 2, "cols": ("A", "A"), "holgura": 40},
    ],
}
# "Proyección de Mantenimientos": F es un derrame (UNIQUE de PERIODO) y G su
# promedio por fila (AVERAGEIFS). Al empezar una quincena el calendario se
# precarga completo y F gana ~15 filas de golpe (en la quincena en curso cada
# día es su propia fila, ver _fin_de_quincena); G se arrastraba a mano y se
# quedaba atrás (el 2026-10-12 terminaba en la fila 33 con F ya en la 34).
# Corre al final de actualizar_proyeccion_mantenimientos, ya con PERIODO al día.
BLOQUE_FORMULAS_PROYECCION_MTTO = {"guia": "F", "desde": 2, "cols": ("G", "G"), "holgura": 20}


HOJA_UBICACIONES = "UBICACIONES"
# Primera columna de la tabla UBICACIONES de la base: A placa, B último mensaje,
# C kilometraje, D localización (dirección), E GPS, F ubicación (estado),
# G días sin reportar (fórmula =TODAY()-B). I:J llevan los totales por
# ubicación y no se tocan.
COLUMNAS_UBICACIONES = 6
# El ranking de unidades por estado de "RESUMEN DE RENTAS ACTIVAS" cuenta con
# UNIQUE: Maxinet y la tabla histórica escriben distinto estos estados y se
# contarían por separado.
ESTADOS_NOMBRE_UBICACIONES = {
    "Coahuila": "Coahuila De Zaragoza",
    "Michoacán": "Michoacán De Ocampo",
    "Ciudad de México": "Ciudad De México",
}


def _serial_de_texto_fecha(texto):
    try:
        return (datetime.strptime(str(texto).strip()[:10], "%Y-%m-%d").date() - EPOCH_SHEETS).days
    except ValueError:
        return ""


def _numero_de_texto(texto):
    try:
        return float(str(texto).replace(",", "").replace("$", "").strip())
    except ValueError:
        return ""


def calcular_ubicaciones(existentes: list, df: pd.DataFrame) -> tuple:
    """Une la tabla UBICACIONES (A:F, valores sin formato) con el reporte de
    flota de hoy. Por placa: B (último mensaje) y C (kilometraje = odómetro)
    salen del reporte; E (GPS) se llena con "RT" sólo si estaba vacío y el
    reporte marca RT; F (estado) sale del reporte ya con el nombre de la
    tabla, y si Maxinet no trae estado se CONSERVA el que ya hay (es el
    glosario propio: lo sembró la tabla de Nuvia y se completa a mano hasta
    tener la extracción de los proveedores de GPS). D (localización) nunca se
    toca. Las placas nuevas se agregan al final; si una placa está en dos filas
    (GPS RT y VIRTUAL) se actualizan las dos. Devuelve (filas, conteos)."""
    filas = [(list(f) + [""] * COLUMNAS_UBICACIONES)[:COLUMNAS_UBICACIONES] for f in existentes]
    por_placa = {}
    for i, f in enumerate(filas):
        if str(f[0]).strip():
            por_placa.setdefault(str(f[0]).strip(), []).append(i)
    nuevas = actualizadas = con_estado = 0
    for _, r in df.iterrows():
        placa = str(r["Placa"]).strip()
        if not placa:
            continue
        if placa not in por_placa:
            filas.append([placa] + [""] * (COLUMNAS_UBICACIONES - 1))
            por_placa[placa] = [len(filas) - 1]
            nuevas += 1
        mensaje = _serial_de_texto_fecha(r["Ultimo Msj"])
        km = _numero_de_texto(r["Odometro"])
        estado = str(r["Estado"]).strip()
        if estado:
            con_estado += 1
        cambio = False
        # una placa puede salir en dos filas (GPS RT y GPS VIRTUAL): se actualizan todas
        for i in por_placa[placa]:
            fila = filas[i]
            antes = list(fila)
            if mensaje != "":
                fila[1] = mensaje
            if km != "":
                fila[2] = km
            if fila[4] == "" and str(r["RT"]).strip() == "1":
                fila[4] = "RT"
            if estado:
                fila[5] = ESTADOS_NOMBRE_UBICACIONES.get(estado, estado)
            cambio = cambio or fila != antes
        if cambio:
            actualizadas += 1
    en_reporte = {str(p).strip() for p in df["Placa"]}
    sin_estado = sum(
        1 for placa, idx in por_placa.items()
        if placa in en_reporte and all(str(filas[i][5]).strip() == "" for i in idx)
    )
    return filas, {"nuevas": nuevas, "actualizadas": actualizadas, "con_estado_maxinet": con_estado, "sin_estado": sin_estado}


def actualizar_ubicaciones(libro, df: pd.DataFrame) -> None:
    """Mantiene la tabla UBICACIONES de la base con el reporte de flota que ya
    se descarga (antes se pegaba a mano). Sólo toca A:F (y la fórmula de G en
    las filas nuevas); si nada cambió no escribe."""
    hoja = libro.worksheet(HOJA_UBICACIONES)
    existentes = hoja.get("A2:F", value_render_option="UNFORMATTED_VALUE")
    filas, conteos = calcular_ubicaciones(existentes, df)
    previas = len(existentes)
    if filas != [(list(f) + [""] * COLUMNAS_UBICACIONES)[:COLUMNAS_UBICACIONES] for f in existentes]:
        ultima = len(filas) + 1
        if hoja.row_count < ultima:
            hoja.add_rows(ultima - hoja.row_count + 50)
        hoja.update(values=filas, range_name=f"A2:F{ultima}", value_input_option="RAW")
        if len(filas) > previas:
            hoja.update(
                values=[[f"=TODAY()-B{r}"] for r in range(previas + 2, ultima + 1)],
                range_name=f"G{previas + 2}:G{ultima}", value_input_option="USER_ENTERED",
            )
    log.info(
        "UBICACIONES: %d placas (%d nuevas, %d actualizadas); %d con estado de Maxinet; %d del reporte sin estado en el glosario",
        len(filas), conteos["nuevas"], conteos["actualizadas"], conteos["con_estado_maxinet"], conteos["sin_estado"],
    )


def mantener_formulas_base(libro) -> None:
    """Hojas del libro base que listan algo con fórmulas por fila (BLOQUES_FORMULAS_BASE)."""
    _mantener_formulas_libro(libro, BLOQUES_FORMULAS_BASE, "de la base")


def actualizar_mes_resumen_afectaciones(worksheet, hoy: date = None) -> None:
    """B2 de 'RESUMEN AFECTACIONES' es el selector de mes (lo que Nuvia
    cambia a mano el día 1). Si todavía muestra el mes ANTERIOR lo pasa al mes
    en curso; si alguien eligió a propósito otro mes, se respeta."""
    hoy = hoy or _hoy_cdmx()
    actual = MESES_MAYUSCULAS[hoy.month - 1]
    anterior = MESES_MAYUSCULAS[(hoy.month - 2) % 12]
    valor = (worksheet.acell("B2").value or "").strip().upper()
    if valor == anterior:
        worksheet.update(values=[[actual]], range_name="B2", value_input_option="USER_ENTERED")
        log.info("RESUMEN AFECTACIONES: selector de mes B2 pasó de %s a %s", anterior, actual)
    elif valor != actual:
        log.info("RESUMEN AFECTACIONES: B2 muestra otro mes elegido a mano; se respeta")


# Gráficos: mantener los rangos de datos al día
# Cada mes Nuvia "estira" a mano el rango de datos de cada gráfico de series
# de tiempo una fila (o columna) para que incluya el periodo nuevo; si se
# olvida, la gráfica se queda corta (la lista de TABLAS pasa de la fila 35
# este mismo mes). Cada corrida revisa los gráficos de GRAFICOS_CRECIENTES:
# toma el eje (dominio) del gráfico y, si inmediatamente después de su último
# dato siguen celdas con contenido SIN huecos, extiende todos los rangos del
# gráfico (en esa hoja y con esa orientación) hasta ahí. Sólo agranda, nunca
# encoge, y se detiene en la primera celda vacía. Si una hoja está protegida
# (la cuenta de servicio no es editora) avisa y sigue con el siguiente.
GRAFICOS_CRECIENTES = {
    "tablero": {
        "COMPORTAMIENTO DE CUENTAS": {},
        "FALLAS DE ENTREGAS": {},
        "HISTORICO NUEVA MES": {},
        "SINIESTROS": {},
        "OPERACIONES": {"excluir": ["AVG DIAS TALLER"]},
    },
    "base": {
        "Proyección de Mantenimientos": {},
    },
}
# Gráfico cuyo rango termina en el último mes COMPLETO (no por contenido, porque
# la lista de meses ya trae todo el año): hoja -> (título, fila donde empieza).
GRAFICOS_POR_MES_COMPLETO = {"RESUMEN AFECTACIONES": ("Total de afectación frente a periodo", 4)}
VENTANA_ESCANEO_GRAFICOS = 40


def _a1_rango(titulo_hoja: str, fila_ini: int, fila_fin: int, col_ini: int, col_fin: int) -> str:
    """Índices 0-based (fin exclusivo) -> 'Hoja'!A1:B2."""
    inicio = f"{_indice_a_col_letra(col_ini)}{fila_ini + 1}"
    fin = f"{_indice_a_col_letra(col_fin - 1)}{fila_fin}"
    return "'" + titulo_hoja.replace("'", "''") + "'!" + f"{inicio}:{fin}"


def _fuentes_basic_chart(spec: dict) -> tuple:
    """(rangos del dominio, rangos de series) de un basicChart, como dicts vivos."""
    basico = spec.get("basicChart") or {}
    dominio = [rg for d in basico.get("domains", []) for rg in d.get("domain", {}).get("sourceRange", {}).get("sources", [])]
    series = [rg for s in basico.get("series", []) for rg in s.get("series", {}).get("sourceRange", {}).get("sources", [])]
    return dominio, series


def _aplicar_spec_grafico(libro, chart: dict, spec_nuevo: dict, nombre_hoja: str, detalle: str) -> bool:
    # La API devuelve lineSmoothing en gráficos de área/combinados pero lo rechaza
    # al escribirlos ("not supported when chartType is AREA/COMBO"): sólo aplica a LINE.
    basico = spec_nuevo.get("basicChart")
    if basico and basico.get("chartType") != "LINE":
        basico.pop("lineSmoothing", None)
    try:
        libro.batch_update({"requests": [{"updateChartSpec": {"chartId": chart["chartId"], "spec": spec_nuevo}}]})
        log.info("Gráfico '%s' (%s): %s", spec_nuevo.get("title", ""), nombre_hoja, detalle)
        return True
    except gspread.exceptions.APIError as e:
        log.warning("Gráfico '%s' (%s): no se pudo ajustar (%s)", spec_nuevo.get("title", ""), nombre_hoja,
                    "hoja protegida" if "protected" in str(e) else type(e).__name__)
        return False


def _mantener_graficos_libro(libro, config_hojas: dict, hoy: date) -> None:
    meta = libro.fetch_sheet_metadata()
    titulo_por_id = {s["properties"]["sheetId"]: s["properties"]["title"] for s in meta["sheets"]}
    cuadricula = {s["properties"]["sheetId"]: s["properties"].get("gridProperties", {}) for s in meta["sheets"]}

    # 1. qué escanear: para cada gráfico, las celdas siguientes al último dato de su dominio
    candidatos = []  # (hoja, chart, spec, orientacion, rango_dominio, escaneo_a1)
    for hoja in meta["sheets"]:
        nombre = hoja["properties"]["title"]
        if nombre not in config_hojas:
            continue
        excluir = config_hojas[nombre].get("excluir", [])
        for chart in hoja.get("charts", []):
            spec = chart.get("spec", {})
            titulo = spec.get("title", "")
            if "basicChart" not in spec or not titulo or "*" in excluir or titulo in excluir:
                continue
            dominio, _ = _fuentes_basic_chart(spec)
            if not dominio:
                continue
            d = dominio[0]
            f0, f1, c0, c1 = d.get("startRowIndex"), d.get("endRowIndex"), d.get("startColumnIndex"), d.get("endColumnIndex")
            if None in (f0, f1, c0, c1) or d.get("sheetId") not in titulo_por_id:
                continue
            hoja_dom = titulo_por_id[d["sheetId"]]
            max_filas = cuadricula[d["sheetId"]].get("rowCount", f1)
            max_cols = cuadricula[d["sheetId"]].get("columnCount", c1)
            # el escaneo no puede salirse de la cuadrícula de la hoja
            if c1 - c0 == 1 and f1 - f0 > 1:
                if f1 >= max_filas:
                    continue
                orient, escaneo = "v", _a1_rango(hoja_dom, f1, min(f1 + VENTANA_ESCANEO_GRAFICOS, max_filas), c0, c1)
            elif f1 - f0 == 1 and c1 - c0 > 1:
                if c1 >= max_cols:
                    continue
                orient, escaneo = "h", _a1_rango(hoja_dom, f0, f1, c1, min(c1 + VENTANA_ESCANEO_GRAFICOS, max_cols))
            else:
                continue
            candidatos.append((nombre, chart, spec, orient, d, escaneo))

    # 2. una sola lectura para todos los escaneos del libro
    extra_por_escaneo = {}
    if candidatos:
        lote = libro.values_batch_get(
            [c[5] for c in candidatos], params={"valueRenderOption": "FORMATTED_VALUE"}).get("valueRanges", [])
        for c, vr in zip(candidatos, lote):
            filas = vr.get("values", [])
            celdas = [(fila[0] if fila else "") for fila in filas] if c[3] == "v" else (list(filas[0]) if filas else [])
            n = 0
            for v in celdas:
                if v in ("", None):
                    break
                n += 1
            extra_por_escaneo[c[5]] = n

    ajustados = bloqueados = sin_cambio = 0
    for nombre, chart, spec, orient, d, escaneo in candidatos:
        extra = extra_por_escaneo.get(escaneo, 0)
        if extra <= 0:
            sin_cambio += 1
            continue
        nuevo = copy.deepcopy(spec)
        dominio, series = _fuentes_basic_chart(nuevo)
        if orient == "v":
            fin_nuevo, llave = dominio[0]["endRowIndex"] + extra, "endRowIndex"
            propios = [r for r in dominio + series if r.get("sheetId") == d["sheetId"]
                       and (r.get("endColumnIndex", 0) - r.get("startColumnIndex", 0)) == 1]
        else:
            fin_nuevo, llave = dominio[0]["endColumnIndex"] + extra, "endColumnIndex"
            propios = [r for r in dominio + series if r.get("sheetId") == d["sheetId"]
                       and (r.get("endRowIndex", 0) - r.get("startRowIndex", 0)) == 1]
        cambio = False
        for r in propios:
            if r.get(llave, 0) < fin_nuevo:
                r[llave] = fin_nuevo
                cambio = True
        if not cambio:
            sin_cambio += 1
        elif _aplicar_spec_grafico(libro, chart, nuevo, nombre,
                                   f"rango extendido {extra} {'filas' if orient == 'v' else 'columnas'}"):
            ajustados += 1
        else:
            bloqueados += 1
    log.info("Gráficos: %d ajustados, %d sin cambio, %d bloqueados", ajustados, sin_cambio, bloqueados)

    # 3. gráficos que terminan en el último mes completo
    for nombre_hoja, (titulo_grafico, fila_ini) in GRAFICOS_POR_MES_COMPLETO.items():
        if nombre_hoja not in config_hojas:
            continue
        for hoja in meta["sheets"]:
            if hoja["properties"]["title"] != nombre_hoja:
                continue
            for chart in hoja.get("charts", []):
                spec = chart.get("spec", {})
                if spec.get("title") != titulo_grafico or "basicChart" not in spec:
                    continue
                nuevo = copy.deepcopy(spec)
                dominio, series = _fuentes_basic_chart(nuevo)
                fin = fila_ini + max(hoy.month - 1, 1)
                cambio = False
                for r in dominio + series:
                    if r.get("sheetId") == hoja["properties"]["sheetId"] and r.get("startRowIndex") == fila_ini - 1 \
                            and r.get("endRowIndex", 0) != fin:
                        r["endRowIndex"] = fin
                        cambio = True
                if cambio:
                    _aplicar_spec_grafico(libro, chart, nuevo, nombre_hoja, f"termina en la fila {fin} (último mes completo)")


def mantener_graficos(hoy: date = None) -> None:
    """Mantiene los rangos de los gráficos del tablero y de la base. Una
    falla (hoja protegida, API...) se avisa y no detiene el sync."""
    hoy = hoy or _hoy_cdmx()
    try:
        libro = _libro_secundario()
        config = dict(GRAFICOS_CRECIENTES["tablero"])
        config["RESUMEN AFECTACIONES"] = {"excluir": ["*"]}  # sólo la regla por mes (sección 3)
        _mantener_graficos_libro(libro, config, hoy)
    except Exception as e:
        log.warning("Gráficos del tablero: no se pudieron mantener (%s: %s)", type(e).__name__, str(e)[:120])
    try:
        libro = conectar_sheet_por_nombre(HOJA_PROYECCION_MTTO).spreadsheet
        _mantener_graficos_libro(libro, GRAFICOS_CRECIENTES["base"], hoy)
    except Exception as e:
        log.warning("Gráficos de la base: no se pudieron mantener (%s: %s)", type(e).__name__, str(e)[:120])


# Libro "Proyección de Mantenimientos" (mismo archivo de SPREADSHEET_ID,
# pestaña "Proyección de Mantenimientos")
# Fuente del % de cada día: el histórico que Maxinet guarda para la gráfica
# "% Vencimiento y Meta" de su página "Proyección de Mtto" (lp-mtto-
# proyector-mtto.php):
#   POST {MAXINET_BASE_URL}/includes/mttoLP/charMttosVencidos.php
#   body: Desde, Hasta  -> JS de Highcharts con categories (fechas) y la
#   serie '% Vencimiento' (en %, ej. 6.55). Nuvia copia de ahí: el
#   2026-10-02 coincidía en 31 de 31 días. El valor de un día se publica a la
#   mañana siguiente, por eso la fila de hoy queda vacía hasta mañana.
# (Una versión anterior contaba los vencidos en la tabla EN VIVO de
# lp-mtto-proyeccionmtto-data.php en el momento de la corrida; ese conteo
# cambia durante el día y daba 27 de 31 días iguales.)
# El archivo de Nuvia NO es fuente de nada: sólo se usó para comparar.
# La tabla en vivo sólo se usa para las celdas informativas J1:J2
# ("UNIDADES EN RENTA" y "VENCIDOS"), que Nuvia llena a mano.
# En la tabla en vivo cada fila trae 16 valores; el índice 12 vale
# literalmente "VENCIDO" cuando el % de Vencimiento (índice 11) es >= 100.
#
# Patrón de columnas igual al de "RESUMEN" (ver _fin_de_quincena): quincena
# YA CERRADA -> columna B como fórmula de texto "mes N"; quincena EN CURSO
# -> número de día suelto. La columna C (FECHA) se precarga sólo hasta el
# fin de la quincena en curso (igual que el archivo original).
HOJA_PROYECCION_MTTO = "Proyección de Mantenimientos"
IDX_ESTATUS_VENCIMIENTO_MTTO = 12  # "VENCIDO" / "MAYOR A 1 MES" / "KMS EN 0" / fecha
VENTANA_FORZAR_DIAS = 45  # con forzar=True sólo se reescriben los últimos N días
# Cada corrida contrasta los últimos N días ya escritos contra la serie de Maxinet: Maxinet publica a veces
# un valor provisional (el 6, 9 y 15-oct-2026 quedó a la mitad) y lo corrige después.
VENTANA_REVISION_DIAS = 10
TOLERANCIA_REVISION = 0.00005  # el Sheet guarda la fracción con 4 decimales


def _post_con_reintentos(session: requests.Session, url: str, data: dict, intentos: int = 3):
    """Maxinet a veces corta la conexión (ConnectionResetError el 2026-10-02; RemoteDisconnected el 2026-12-11 en
    VOR Cliente, que tiró la corrida completa). Un reintento corto suele bastar. Sólo se usa con consultas de lectura
    (reportes y el inicio de sesión), por lo que repetirlas no duplica nada."""
    for n in range(1, intentos + 1):
        try:
            return session.post(url, data=data, timeout=120)
        except (requests.ConnectionError, requests.Timeout):
            if n == intentos:
                raise
            log.warning("Maxinet cortó la conexión (intento %d de %d); reintentando", n, intentos)
            time.sleep(5 * n)


def descargar_proyeccion_mantenimientos(session: requests.Session) -> list:
    base_url = os.environ["MAXINET_BASE_URL"].rstrip("/")
    resp = _post_con_reintentos(session, f"{base_url}/includes/mttoLP/lp-mtto-proyeccionmtto-data.php", {})
    return _parse_json_bom(resp)["dataReservas"]


def descargar_serie_vencimiento(session: requests.Session, desde: date, hasta: date) -> dict:
    """{fecha: % de vencimiento} que Maxinet guardó para cada día del rango
    (en %, ej. 6.55). Los días que Maxinet aún no publica no aparecen."""
    base_url = os.environ["MAXINET_BASE_URL"].rstrip("/")
    resp = _post_con_reintentos(
        session, f"{base_url}/includes/mttoLP/charMttosVencidos.php",
        {"Desde": desde.strftime("%Y-%m-%d"), "Hasta": hasta.strftime("%Y-%m-%d")},
    )
    texto = resp.content.decode("utf-8-sig")
    cats = re.search(r"categories:\s*\[(.*?)\]", texto, re.S)
    serie = re.search(r"name:\s*'% Vencimiento'.*?data:\s*\[(.*?)\]", texto, re.S)
    if not cats or not serie:
        raise RuntimeError("charMttosVencidos.php ya no regresa categories/serie '% Vencimiento'; el formato cambió")
    fechas = re.findall(r"\d{4}-\d{2}-\d{2}", cats.group(1))
    valores = re.findall(r"-?\d+(?:\.\d+)?|null", serie.group(1))
    if len(fechas) != len(valores):
        raise RuntimeError(f"charMttosVencidos.php: {len(fechas)} fechas pero {len(valores)} valores")
    return {date.fromisoformat(f): float(v) for f, v in zip(fechas, valores) if v != "null"}


def _calcular_pct_vencimiento(filas: list) -> float:
    total = len(filas)
    vencidos = sum(1 for f in filas if f[IDX_ESTATUS_VENCIMIENTO_MTTO] == "VENCIDO")
    return vencidos / total


def _fin_de_mes(fecha: date) -> date:
    primer_dia_sig_mes = date(fecha.year + 1, 1, 1) if fecha.month == 12 else date(fecha.year, fecha.month + 1, 1)
    return primer_dia_sig_mes - timedelta(days=1)


def _extender_calendario_proyeccion_mtto(worksheet, hoy: date) -> int:
    """Si la última fecha en C es anterior al fin de la quincena de 'hoy',
    agrega filas hasta completarla. El proceso manual precarga sólo hasta
    el fin de la quincena en curso (el 2-oct el original llegaba al
    15-oct): las filas de una quincena futura harían aparecer sus números
    de día en la tabla F:G antes de tiempo."""
    col_c = worksheet.col_values(3, value_render_option="UNFORMATTED_VALUE")
    ultima_fila = len(col_c)
    ultima_fecha = EPOCH_SHEETS + timedelta(days=int(col_c[-1]))
    fin_mes = _fin_de_quincena(hoy.year, hoy.month, hoy.day <= 15)
    if ultima_fecha >= fin_mes:
        return 0

    nuevas_fechas = []
    fecha = ultima_fecha + timedelta(days=1)
    while fecha <= fin_mes:
        nuevas_fechas.append(fecha)
        fecha += timedelta(days=1)

    fila_inicio = ultima_fila + 1
    fila_fin = fila_inicio + len(nuevas_fechas) - 1
    valores_a = [[f'=TEXT(C{fila_inicio + i},"MMMM")'] for i in range(len(nuevas_fechas))]
    valores_c = [[(f - EPOCH_SHEETS).days] for f in nuevas_fechas]
    worksheet.update(values=valores_a, range_name=f"A{fila_inicio}:A{fila_fin}", value_input_option="USER_ENTERED")
    worksheet.update(values=valores_c, range_name=f"C{fila_inicio}:C{fila_fin}", value_input_option="USER_ENTERED")

    sheet_id = worksheet.id
    worksheet.spreadsheet.batch_update({"requests": [
        {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id, "startRowIndex": fila_inicio - 1, "endRowIndex": fila_fin,
                    "startColumnIndex": 2, "endColumnIndex": 3,
                },
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "DATE", "pattern": "yyyy-mm-dd"}}},
                "fields": "userEnteredFormat.numberFormat",
            }
        },
        {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id, "startRowIndex": fila_inicio - 1, "endRowIndex": fila_fin,
                    "startColumnIndex": 3, "endColumnIndex": 4,
                },
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "PERCENT", "pattern": "0.00%"}}},
                "fields": "userEnteredFormat.numberFormat",
            }
        },
    ]})

    log.info(
        "Proyección de Mantenimientos: calendario extendido con %d filas nuevas (%s a %s)",
        len(nuevas_fechas), nuevas_fechas[0], nuevas_fechas[-1],
    )
    return len(nuevas_fechas)


def actualizar_periodo_proyeccion_mtto(worksheet, hoy: date = None) -> None:
    """Recalcula toda la columna B (PERIODO): quincena ya cerrada respecto a
    hoy -> fórmula de texto "mes N" (igual que las filas ya cerradas del
    archivo original); quincena en curso -> número de día suelto. Mismo
    criterio de cierre que RESUMEN (_fin_de_quincena), pero aquí el ancla es
    texto plano (no una fecha), porque así lo usa AVERAGEIFS de F:G."""
    hoy = hoy or _hoy_cdmx()
    col_c = worksheet.col_values(3, value_render_option="UNFORMATTED_VALUE")[1:]

    valores = []
    filas_numero = []
    for i, valor in enumerate(col_c):
        numero_fila = i + 2
        if not isinstance(valor, (int, float)):
            valores.append([""])
            continue
        fecha = EPOCH_SHEETS + timedelta(days=int(valor))
        es_primera_mitad = fecha.day <= 15
        fin_periodo = _fin_de_quincena(fecha.year, fecha.month, es_primera_mitad)
        if fin_periodo < hoy:
            valores.append([f'=TEXT(C{numero_fila},"mmmm")&" "&IF(DAY(C{numero_fila})<=15,1,2)'])
        else:
            valores.append([fecha.day])
            filas_numero.append(numero_fila)

    ultima_fila = len(col_c) + 1
    worksheet.update(values=valores, range_name=f"B2:B{ultima_fila}", value_input_option="USER_ENTERED")

    # Asegurar formato NUMBER plano en las filas "número" -- si la celda
    # hereda formato de fecha (pasa al insertar filas nuevas), un entero
    # como 16 se muestra como "enero 15" en vez de "16" (ya nos pasó una vez).
    if filas_numero:
        sheet_id = worksheet.id
        requests_formato = [
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id, "startRowIndex": fila_ini - 1, "endRowIndex": fila_fin,
                        "startColumnIndex": 1, "endColumnIndex": 2,
                    },
                    "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "0"}}},
                    "fields": "userEnteredFormat.numberFormat",
                }
            }
            for fila_ini, fila_fin in _rangos_contiguos(filas_numero)
        ]
        worksheet.spreadsheet.batch_update({"requests": requests_formato})

    log.info("Proyección de Mantenimientos: PERIODO recalculado (%d filas)", len(valores))


def actualizar_proyeccion_mantenimientos(
    worksheet, session: requests.Session, hoy: date = None, forzar: bool = False
) -> None:
    """Llena en D el % de vencimiento de cada día ya cerrado (hasta ayer)
    que esté vacío, con el histórico que guarda Maxinet (la fuente de
    Nuvia), extendiendo el calendario si hace falta, y recalcula PERIODO
    para que la tabla quincenal (F:G, UNIQUE/AVERAGEIFS) quede al día,
    y extiende las fórmulas de G hasta el final de la lista de F. También actualiza J1:J2 (unidades y vencidos de hoy).

    Los últimos VENTANA_REVISION_DIAS días ya escritos se contrastan contra la
    serie de Maxinet y se corrigen si difieren (Maxinet corrige después un valor
    provisional); los más antiguos no se tocan, ni la fila de hoy, que Maxinet
    publica hasta mañana. forzar=True (--forzar-mtto) reescribe los últimos
    VENTANA_FORZAR_DIAS días con la serie de Maxinet."""
    hoy = hoy or _hoy_cdmx()
    ayer = hoy - timedelta(days=1)
    _extender_calendario_proyeccion_mtto(worksheet, hoy)

    filas_hoja = worksheet.get("C2:D2000", value_render_option="UNFORMATTED_VALUE")
    pendientes = {}  # fecha -> número de fila
    revisables = {}  # fecha -> (número de fila, valor actual) de los últimos días ya escritos
    for i, fila in enumerate(filas_hoja):
        if not fila or not isinstance(fila[0], (int, float)):
            continue
        fecha = _fecha_de_serial(fila[0])
        if fecha > ayer:
            continue
        valor_d = fila[1] if len(fila) > 1 else ""
        if valor_d in ("", None) or (forzar and (ayer - fecha).days < VENTANA_FORZAR_DIAS):
            pendientes[fecha] = i + 2
        elif (ayer - fecha).days < VENTANA_REVISION_DIAS and isinstance(valor_d, (int, float)):
            revisables[fecha] = (i + 2, valor_d)

    if pendientes or revisables:
        fechas = list(pendientes) + list(revisables)
        serie = descargar_serie_vencimiento(session, min(fechas), max(fechas))
        cambios = [
            {"range": f"D{fila}", "values": [[round(serie[fecha] / 100, 4)]]}
            for fecha, fila in sorted(pendientes.items()) if fecha in serie
        ]
        n_nuevos = len(cambios)
        corregidos = {
            fecha: (valor, round(serie[fecha] / 100, 4))
            for fecha, (fila, valor) in sorted(revisables.items())
            if fecha in serie and abs(round(serie[fecha] / 100, 4) - valor) > TOLERANCIA_REVISION
        }
        cambios += [
            {"range": f"D{revisables[fecha][0]}", "values": [[nuevo]]}
            for fecha, (_, nuevo) in corregidos.items()
        ]
        if cambios:
            worksheet.batch_update(cambios, value_input_option="USER_ENTERED")
        if pendientes:
            log.info(
                "Proyección de Mantenimientos: %d días escritos desde el histórico de Maxinet "
                "(%d pendientes sin publicar)", n_nuevos, len(pendientes) - n_nuevos,
            )
        if corregidos:
            log.warning(
                "Proyección de Mantenimientos: %d días corregidos al revisar los últimos %d contra Maxinet: %s",
                len(corregidos), VENTANA_REVISION_DIAS,
                ", ".join(f"{f.isoformat()} {v:.2%} -> {n:.2%}" for f, (v, n) in corregidos.items()),
            )
        elif revisables:
            log.info("Proyección de Mantenimientos: los últimos %d días coinciden con Maxinet", len(revisables))
    else:
        log.info("Proyección de Mantenimientos: no hay días pendientes en D")

    # J1:J2 son sólo informativas: si falla la consulta en vivo no debe
    # detener el resto (el % de D y PERIODO ya son lo importante).
    try:
        filas_vivo = descargar_proyeccion_mantenimientos(session)
        vencidos = sum(1 for f in filas_vivo if f[IDX_ESTATUS_VENCIMIENTO_MTTO] == "VENCIDO")
        worksheet.update(values=[[len(filas_vivo)], [vencidos]], range_name="J1:J2", value_input_option="USER_ENTERED")
        log.info("Proyección de Mantenimientos: J1:J2 = %d unidades, %d vencidos", len(filas_vivo), vencidos)
    except Exception as e:
        log.warning("Proyección de Mantenimientos: no se pudo actualizar J1:J2 (%s)", type(e).__name__)

    actualizar_periodo_proyeccion_mtto(worksheet, hoy)

    # Promedios por periodo (G): se extienden hasta el final de la lista de F.
    # Secundario: una falla se avisa y no cuenta como falla de la captura.
    try:
        _mantener_bloque_formulas(worksheet, BLOQUE_FORMULAS_PROYECCION_MTTO)
    except Exception as e:
        log.warning(
            "Proyección de Mantenimientos: no se pudieron mantener los promedios de G (%s: %s)",
            type(e).__name__, str(e)[:120],
        )


def _paso_auxiliar(nombre: str, paso) -> None:
    """Corre un paso auxiliar del sync. Si falla (hoja movida o renombrada,
    cuota, protección...) lo avisa en el log y como anotación de la corrida y
    el sync sigue: lo crítico (base y columnas diarias) ya está hecho."""
    try:
        paso()
    except Exception as e:
        log.warning("%s: no se pudo completar (%s: %s)", nombre, type(e).__name__, str(e)[:420])
        print(f"::warning title=Maxinet Sync::{nombre} no se pudo completar ({type(e).__name__})", flush=True)


def main():
    try:
        session = login_maxinet()
        espera = int(os.environ.get("ESPERAR_FOTO_MIN") or 0)
        df_nuevo, session = descargar_datos_flota_esperando(session, espera)
        df_nuevo = leer_datos(df_nuevo)

        # IMPORTANTE: avanzar_columna_formulas() va ANTES de actualizar_sheet().
        # avanzar_columna_formulas copia la fórmula viva a la columna de mañana
        # y congela a valores fijos la columna de hoy -- usando los datos de
        # FLOTA LP tal como están AHORA (todavía los de ayer). Si actualizamos
        # el Sheet primero, FLOTA LP ya tendría los datos nuevos del día y la
        # columna que se está por congelar recalcularía contra la fecha
        # equivocada, dando 0 en vez del valor histórico real (confirmado con
        # el equipo). Este orden preserva el histórico correctamente.
        worksheet_util = conectar_sheet_secundario(os.environ.get("WORKSHEET_UTILIZACION") or PESTANA_UTILIZACION)
        avanzar_columna_formulas(worksheet_util)
        actualizar_vor_cliente(worksheet_util, session)

        worksheet_grupo_autos = conectar_sheet_secundario(os.environ.get("WORKSHEET_GRUPO_AUTOS") or PESTANA_GRUPO_AUTOS)
        avanzar_columna_grupo_autos(worksheet_grupo_autos)

        # La base se escribe en cuanto avanzaron las columnas diarias (el orden
        # de arriba se respeta): es lo que alimenta todo el tablero y no puede
        # depender de que las hojas auxiliares de abajo estén como se esperaba.
        worksheet = conectar_sheet()
        actualizar_sheet(worksheet, df_nuevo)
        _paso_auxiliar("Columnas fuera del bloque (base)", lambda: actualizar_columnas_fuera_del_bloque(worksheet, df_nuevo))

        # Fórmulas por fila de la base (GRUPO en RESERVAS CP&LP): después de
        # reescribir el bloque de datos, para cubrir las filas de hoy. No debe
        # detener el sync si algo falla.
        try:
            mantener_formulas_base(worksheet.spreadsheet)
        except Exception as e:
            log.warning("Fórmulas de la base: no se pudieron mantener (%s: %s)", type(e).__name__, str(e)[:120])

        # Tabla UBICACIONES (estado, km y último mensaje por placa) desde el
        # mismo reporte de flota; no detiene el sync si algo falla.
        try:
            actualizar_ubicaciones(worksheet.spreadsheet, df_nuevo)
        except Exception as e:
            log.warning("UBICACIONES: no se pudo actualizar (%s: %s)", type(e).__name__, str(e)[:120])

        # Todo lo que sigue son hojas auxiliares del tablero (periodos, fórmulas
        # por fila, gráficos, duración de rentas): si el equipo mueve o renombra
        # algo, cada paso avisa en el log y en el resumen de la corrida y el
        # sync sigue, en vez de caerse antes de actualizar la base (así pasó
        # el 20-oct-2026 con TABLAS).
        _paso_auxiliar("RESUMEN (periodo)", lambda: actualizar_periodo_resumen(conectar_sheet_secundario("RESUMEN")))
        _paso_auxiliar("RESUMEN (fórmulas)", lambda: extender_formulas_resumen(conectar_sheet_secundario("RESUMEN")))
        _paso_auxiliar("TABLAS", lambda: actualizar_tablas(conectar_sheet_secundario("TABLAS")))

        # Hojas de solo fórmulas: no deben detener el sync si algo falla.
        mantener_formulas_tablero()
        mantener_graficos()
        _paso_auxiliar(
            "RESUMEN AFECTACIONES (mes)",
            lambda: actualizar_mes_resumen_afectaciones(conectar_sheet_secundario("RESUMEN AFECTACIONES")))

        # Duración de rentas (dos pestañas desde el 22-oct-2026): primero el
        # historial de rentas activas, que alimenta ejecutivo y tarifa de las
        # devoluciones nuevas; si no se pudo actualizar, no se agregan
        # devoluciones (quedarían incompletas y ya no se completarían solas).
        historial = {}

        def _historial_activas():
            historial.update(_actualizar_historial_activas(_libro_secundario(), _hoy_cdmx()))

        def _detalle_retornos():
            if not historial:
                raise RuntimeError("sin historial de rentas activas; no se agregan devoluciones")
            actualizar_detalle_retornos(_hoja_duracion_retornos(), session, historial)

        _paso_auxiliar("HISTORIAL ACTIVAS", _historial_activas)
        _paso_auxiliar("Duración retornos (detalle)", _detalle_retornos)
        _paso_auxiliar(
            "Duración retornos (mes)", lambda: completar_retornos_mes_duracion_rentas(_hoja_duracion_retornos()))

        def _duracion_activas():
            worksheet_activas = conectar_sheet_secundario(
                os.environ.get("WORKSHEET_DURACION_ACTIVAS") or PESTANA_DURACION_ACTIVAS)
            verificar_lista_on_hire(worksheet_activas)
            avanzar_activas_duracion_rentas(worksheet_activas)
        _paso_auxiliar("Duración de rentas (activas)", _duracion_activas)

        # "Proyección de Mantenimientos" YA NO se actualiza aquí -- corre
        # aparte a las 8:10 am (10 minutos después de este sync). El % de cada
        # día sale del histórico que Maxinet publica después de su corte
        # nocturno (entre las 7:00 y las 7:30), así que la hora exacta no
        # cambia el valor; si a esa hora aún no estuviera publicado, el día
        # queda vacío y se llena en la corrida siguiente. Ver
        # main_proyeccion_mtto().

        # FLOTA LP ya NO se escribe desde aquí: esa pestaña se alimenta con
        # un IMPORTRANGE en vivo desde "RESERVAS CP&LP" (decisión del
        # usuario). Escribir aquí choca con el array del IMPORTRANGE y lo
        # rompe (#REF!). actualizar_sheet_flota_lp() se deja definida por si
        # se necesita en el futuro, pero no se llama.

        log.info("Automatización completada con éxito")
    except Exception:
        log.exception("Error en la automatización diaria de Maxinet")
        sys.exit(1)


def main_proyeccion_mtto(forzar: bool = False):
    """Corre sola, a las 8:10 am -- 10 minutos después de main() -- ya con el
    histórico de Maxinet del día anterior publicado (ver comentario en main())."""
    try:
        session = login_maxinet()
        worksheet_proyeccion_mtto = conectar_sheet_por_nombre(HOJA_PROYECCION_MTTO)
        actualizar_proyeccion_mantenimientos(worksheet_proyeccion_mtto, session, forzar=forzar)
        log.info("Proyección de Mantenimientos: actualización completada con éxito")
    except Exception:
        log.exception("Error en la actualización de Proyección de Mantenimientos")
        sys.exit(1)


if __name__ == "__main__":
    if "--solo-proyeccion-mtto" in sys.argv:
        main_proyeccion_mtto(forzar="--forzar-mtto" in sys.argv)
    else:
        main()
