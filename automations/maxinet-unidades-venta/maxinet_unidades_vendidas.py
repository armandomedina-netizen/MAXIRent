"""
Automatización: unidades vendidas (estatus Cerrado) del reporte "Unidades en Proceso de Venta" de Maxinet
(Unidades-Venta.php), acumuladas en un archivo de Sheets propio ("Unidades en Proceso de Venta", pestaña de datos).

Usa el mismo endpoint y la misma limpieza que maxinet_unidades_venta.py (login, 45 columnas, tipos):
    Datos:  POST {MAXINET_BASE_URL}/json/unidades-venta-all.php   body: Estatus=0 (Cerrado), Desde, Hasta (yyyy-mm-dd,
            por Fecha Venta, ambos inclusive; confirmado el 3-dic-2026 contra la página).

Qué se carga: las unidades cerradas con Fecha Venta del mes corriente (del día 1 a hoy, hora de Ciudad de México). Los
primeros 3 días del mes también se pide el mes anterior, por ventas que se capturan con unos días de atraso. DESDE y
HASTA (yyyy-mm-dd) permiten otro rango para una carga manual.

Cómo se escribe: la hoja acumula el histórico y nada se borra. La llave es el Id del reporte:
    - un Id que no está en la hoja se agrega al final (ordenados por Fecha Venta y luego Id);
    - un Id que ya está se reescribe en su misma fila sólo si algún valor cambió en Maxinet;
    - un Id de la hoja que ya no aparece en Maxinet se deja como está (el log sólo lo cuenta).
Con RETIPAR_TODO=1 se reescriben además todas las filas de la hoja con los tipos de la automatización (precios como
número en lugar de texto "$ 208,000.00"); es una corrida única para emparejar las filas que se cargaron a mano.

Salvaguardas: la corrida se detiene SIN escribir si el encabezado de la pestaña no es el de la tabla, si la hoja trae un
Id repetido, si Maxinet regresa una unidad que no está Cerrada o con Fecha Venta fuera del rango pedido (señal de que
ignoró el filtro), además de las de normalizar_filas (ancho, columnas recorridas, Id vacío o repetido). Que Maxinet no
traiga ninguna venta en el rango es normal (por ejemplo, el día 1): sólo se actualiza la hora de la última corrida.

Los logs sólo llevan conteos: la tabla trae clientes, RFC y placas.

Variables de entorno:
    MAXINET_BASE_URL, MAXINET_USER, MAXINET_PASS, GOOGLE_CREDS_PATH,
    SPREADSHEET_ID_UNIDADES_VENDIDAS (el archivo destino),
    WORKSHEET_UNIDADES_VENDIDAS (gid o nombre de la pestaña; por omisión el gid 0, la primera pestaña del archivo),
    DESDE, HASTA, RETIPAR_TODO, DRY_RUN (opcionales)
"""

import os
import sys
import datetime as dt

import gspread
from google.oauth2 import service_account

import maxinet_unidades_venta as base

log = base.log.getChild("vendidas")

ESTATUS_CERRADO = "0"
TEXTO_CERRADO = "Cerrado"
DIAS_CON_MES_ANTERIOR = 3
PESTANA_POR_DEFECTO = "0"
COL_FECHA_VENTA = base.ENCABEZADO.index("Fecha Venta")
COL_ESTATUS_A = base.ENCABEZADO.index("Estatus A")


# ------------------------------------------------------------------ rango
def rango_fechas(hoy: dt.date) -> tuple:
    """(desde, hasta) del mes corriente hasta hoy; los primeros días del mes arranca en el día 1 del mes anterior."""
    desde = hoy.replace(day=1)
    if hoy.day <= DIAS_CON_MES_ANTERIOR:
        desde = (desde - dt.timedelta(days=1)).replace(day=1)
    return desde, hoy


def rango_a_consultar() -> tuple:
    """El rango por omisión o el de DESDE/HASTA. Un rango inválido detiene la corrida antes de consultar."""
    hoy = dt.datetime.now(base.ZONA).date()
    desde, hasta = rango_fechas(hoy)
    try:
        if (os.environ.get("DESDE") or "").strip():
            desde = dt.date.fromisoformat(os.environ["DESDE"].strip())
        if (os.environ.get("HASTA") or "").strip():
            hasta = dt.date.fromisoformat(os.environ["HASTA"].strip())
    except ValueError:
        raise RuntimeError("DESDE y HASTA deben ser fechas yyyy-mm-dd.") from None
    if desde > hasta:
        raise RuntimeError(f"Rango inválido: DESDE {desde} es posterior a HASTA {hasta}.")
    return desde, hasta


# ---------------------------------------------------------------- Maxinet
def consultar_cerradas(session, desde: dt.date, hasta: dt.date) -> list:
    """Filas crudas del reporte con estatus Cerrado y Fecha Venta en el rango."""
    url = os.environ["MAXINET_BASE_URL"].rstrip("/") + "/json/unidades-venta-all.php"
    resp = session.post(url, data={"Estatus": ESTATUS_CERRADO, "Desde": desde.isoformat(), "Hasta": hasta.isoformat()},
                        timeout=base.TIMEOUT_SEG)
    cuerpo = base._parse_json_bom(resp)
    if not isinstance(cuerpo, dict) or "data" not in cuerpo:
        raise RuntimeError("Maxinet cambió la respuesta del reporte de unidades en venta (ya no trae 'data'); "
                           "no se escribió nada.")
    data = cuerpo["data"]
    if data in ("", None):
        return []
    if not isinstance(data, list):
        raise RuntimeError(f"Maxinet devolvió un 'data' inesperado ({type(data).__name__}); no se escribió nada.")
    return data


def validar_filtro(limpias: list, desde: dt.date, hasta: dt.date):
    """Toda fila debe venir Cerrada y con Fecha Venta dentro del rango; si no, Maxinet ignoró el filtro."""
    fuera_estatus = sum(1 for f in limpias if f[COL_ESTATUS_A] != TEXTO_CERRADO)
    fuera_rango = 0
    for f in limpias:
        try:
            fecha = dt.date.fromisoformat(f[COL_FECHA_VENTA])
        except ValueError:
            fuera_rango += 1
            continue
        if not desde <= fecha <= hasta:
            fuera_rango += 1
    if fuera_estatus or fuera_rango:
        raise RuntimeError(
            f"Maxinet regresó {fuera_estatus} unidades que no están Cerradas y {fuera_rango} con Fecha Venta fuera de "
            f"{desde}..{hasta}: el filtro del reporte no se aplicó como se esperaba. No se escribió nada.")


# ------------------------------------------------------------------ Sheet
def conectar_libro():
    creds = service_account.Credentials.from_service_account_file(
        os.environ["GOOGLE_CREDS_PATH"], scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return gspread.authorize(creds).open_by_key(os.environ["SPREADSHEET_ID_UNIDADES_VENDIDAS"])


def obtener_hoja(libro):
    """La pestaña por gid (si el valor es un número) o por nombre. No se crea."""
    valor = (os.environ.get("WORKSHEET_UNIDADES_VENDIDAS") or "").strip().strip("\"'").strip() or PESTANA_POR_DEFECTO
    try:
        if valor.isdigit():
            return base._con_reintento(lambda: libro.get_worksheet_by_id(int(valor)))
        return base._con_reintento(lambda: libro.worksheet(valor))
    except gspread.exceptions.WorksheetNotFound:
        raise RuntimeError(f"No existe la pestaña {valor!r} en el archivo de unidades vendidas; no se escribió nada "
                           f"(la automatización no la crea). Revisar WORKSHEET_UNIDADES_VENDIDAS.") from None


def _tipar(fila: list) -> list:
    """Una fila leída de la hoja con los tipos de la automatización: el texto se interpreta como lo haría a_fila_hoja
    y lo que ya es número se conserva."""
    fila = list(fila) + [""] * (base.ANCHO_TABLA - len(fila))
    return [base._valor(base.ENCABEZADO[k], v.strip()) if isinstance(v, str) else v
            for k, v in enumerate(fila[:base.ANCHO_TABLA])]


def _leer(hoja) -> tuple:
    """(encabezado, {Id: (número de fila, fila)}, última fila con Id). Un Id repetido detiene la corrida."""
    todo = base._con_reintento(lambda: hoja.get(f"A1:{base.ULT_COL}", value_render_option="UNFORMATTED_VALUE"))
    if not todo:
        return [], {}, 1
    por_id, ultima, repetidos = {}, 1, 0
    for i, f in enumerate(todo[1:], start=2):
        clave = base._clave(f[base.COL_ID]) if f else ""
        if clave == "":
            continue
        if clave in por_id:
            repetidos += 1
        por_id[clave] = (i, list(f))
        ultima = i
    if repetidos:
        raise RuntimeError(f"La hoja de unidades vendidas tiene {repetidos} Id repetidos; no se escribió nada. "
                           f"Corregir la hoja antes de la siguiente corrida.")
    return list(todo[0]), por_id, ultima


def _misma(a: list, b: list) -> bool:
    return [base._clave(x) for x in _tipar(a)] == [base._clave(x) for x in _tipar(b)]


def _solo_en_hoja(por_id: dict, vistos: set, desde: dt.date, hasta: dt.date) -> int:
    """Ventas de la hoja con Fecha Venta en el rango que Maxinet ya no regresa como cerradas."""
    a, b = (desde - base.BASE_SERIAL).days, (hasta - base.BASE_SERIAL).days
    n = 0
    for clave, (_, f) in por_id.items():
        fecha = _tipar(f)[COL_FECHA_VENTA]
        if isinstance(fecha, (int, float)) and a <= fecha <= b and clave not in vistos:
            n += 1
    return n


def acumular(hoja, libro, filas: list, desde: dt.date, hasta: dt.date) -> dict:
    """Agrega las ventas nuevas al final y actualiza en su lugar las que cambiaron. Nunca borra."""
    encabezado, por_id, ultima = _leer(hoja)
    if encabezado and [str(h).strip() for h in encabezado[:base.ANCHO_TABLA]] != base.ENCABEZADO:
        raise RuntimeError("La pestaña de unidades vendidas tiene un encabezado distinto al de la tabla de Maxinet "
                           "(alguien movió o cambió columnas); no se escribió nada.")
    nuevas, cambios = [], []
    for f in filas:
        actual = por_id.get(base._clave(f[base.COL_ID]))
        if actual is None:
            nuevas.append(f)
        elif not _misma(actual[1], f):
            cambios.append((actual[0], f))
    nuevas.sort(key=lambda f: (f[COL_FECHA_VENTA] if isinstance(f[COL_FECHA_VENTA], int) else 0,
                               f[base.COL_ID] if isinstance(f[base.COL_ID], int) else 0))
    retipar = bool(os.environ.get("RETIPAR_TODO"))
    vistos = {base._clave(f[base.COL_ID]) for f in filas}
    r = {"en_hoja": len(por_id), "maxinet": len(filas), "nuevas": len(nuevas), "cambios": len(cambios),
         "sin_cambio": len(filas) - len(nuevas) - len(cambios),
         "solo_en_hoja": _solo_en_hoja(por_id, vistos, desde, hasta)}
    log.info("Hoja: %d ventas | Maxinet: %d en el rango | nuevas %d, con cambios %d, sin cambio %d",
             r["en_hoja"], r["maxinet"], r["nuevas"], r["cambios"], r["sin_cambio"])
    if r["solo_en_hoja"]:
        log.warning("%d ventas del rango están en la hoja y Maxinet ya no las regresa como cerradas; se dejan como "
                    "están", r["solo_en_hoja"])
    if os.environ.get("DRY_RUN"):
        log.info("DRY_RUN: no se escribió nada.")
        return r

    primera_nueva = ultima + 1
    fin = ultima + len(nuevas)
    if fin > hoja.row_count:
        base._con_reintento(lambda: hoja.add_rows(fin - hoja.row_count + 200))
    if hoja.col_count < base.COL_ESTADO:
        base._con_reintento(lambda: hoja.add_cols(base.COL_ESTADO - hoja.col_count))
    if not encabezado:
        base._con_reintento(lambda: hoja.update(range_name=f"A1:{base.ULT_COL}1", values=[base.ENCABEZADO],
                                                value_input_option="RAW"))
    for fila_n, f in cambios:
        base._con_reintento(lambda: hoja.update(range_name=f"A{fila_n}:{base.ULT_COL}{fila_n}", values=[f],
                                                value_input_option="RAW"))
    if nuevas:
        base._con_reintento(lambda: hoja.update(range_name=f"A{primera_nueva}:{base.ULT_COL}{fin}", values=nuevas,
                                                value_input_option="RAW"))
    if retipar:
        r["retipadas"] = retipar_todo(hoja, por_id, vistos)
    ahora = dt.datetime.now(base.ZONA).strftime("%Y-%m-%d %H:%M")
    col = base._col_a1(base.COL_ESTADO)
    base._con_reintento(lambda: hoja.update(range_name=f"{col}1:{col}2", value_input_option="RAW",
                                            values=[["ACTUALIZADO (hora CDMX)"], [ahora]]))
    base._con_reintento(lambda: libro.batch_update({"requests": base._formatos(hoja, hoja.row_count)}))
    log.info("Hoja actualizada: %d ventas nuevas al final y %d actualizadas en su fila", len(nuevas), len(cambios))
    return r


def retipar_todo(hoja, por_id: dict, ya_escritas: set) -> int:
    """Reescribe con tipos las filas de la hoja que no venían en esta corrida y tienen algún valor como texto que debía
    ser número o fecha. Mismos valores; cambia sólo el tipo."""
    n = 0
    for clave, (fila_n, f) in sorted(por_id.items(), key=lambda kv: kv[1][0]):
        if clave in ya_escritas:
            continue
        tipada = _tipar(f)
        original = (list(f) + [""] * base.ANCHO_TABLA)[:base.ANCHO_TABLA]
        if [type(x) for x in tipada] == [type(x) for x in original]:
            continue
        base._con_reintento(lambda: hoja.update(range_name=f"A{fila_n}:{base.ULT_COL}{fila_n}", values=[tipada],
                                                value_input_option="RAW"))
        n += 1
    log.info("RETIPAR_TODO: %d filas anteriores reescritas con tipos", n)
    return n


def main():
    """Descarga las ventas cerradas del rango y las acumula en la hoja."""
    try:
        desde, hasta = rango_a_consultar()
        session = base.login_maxinet()
        limpias = base.normalizar_filas(consultar_cerradas(session, desde, hasta))
        validar_filtro(limpias, desde, hasta)
        log.info("Maxinet: %d unidades cerradas con Fecha Venta de %s a %s", len(limpias), desde, hasta)
        filas = [base.a_fila_hoja(f) for f in limpias]
        libro = conectar_libro()
        hoja = obtener_hoja(libro)
        acumular(hoja, libro, filas, desde, hasta)
        if not os.environ.get("DRY_RUN"):
            _leer(hoja)
        log.info("Automatización completada con éxito")
    except Exception:
        log.exception("Error en la automatización de unidades vendidas")
        sys.exit(1)


if __name__ == "__main__":
    main()
