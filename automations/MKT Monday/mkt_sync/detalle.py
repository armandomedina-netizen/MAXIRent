"""Detalle de leads y oportunidades de monday copiado a pestañas propias del libro, para que el tablero
calcule por ejecutivo (recibidos, calificados, cotizaciones, cierres, seguimiento y origen) sin consultar
monday. Sólo lee monday; en el libro sólo escribe en sus dos pestañas."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

import gspread

from .conteo import ZONA
from .errores import ErrorHoja, ErrorMonday

log = logging.getLogger("mkt_sync.detalle")

TAM_PAGINA = 500
# Encabezados fijos que van antes de las columnas de la configuración.
FIJOS = ("ID", "Nombre", "Creado", "Grupo", "Liga")

_CAMPOS_ITEM = """
      id name created_at url group { title }
      column_values(ids: $ids) {
        id text
        ... on BoardRelationValue { linked_item_ids }
        ... on MirrorValue { display_value }
      }
"""

PRIMERA_PAGINA = """
query ($tablero: ID!, $limite: Int!, $ids: [String!]) {
  boards(ids: [$tablero]) {
    columns { id }
    items_page(limit: $limite) { cursor items {""" + _CAMPOS_ITEM + """} }
  }
}
"""

SIGUIENTE_PAGINA = """
query ($cursor: String!, $limite: Int!, $ids: [String!]) {
  next_items_page(limit: $limite, cursor: $cursor) { cursor items {""" + _CAMPOS_ITEM + """} }
}
"""


@dataclass(frozen=True)
class Tabla:
    """Qué tablero copiar a qué pestaña: encabezado de la hoja -> id de columna de monday, en orden."""

    tablero_id: int
    hoja: str
    columnas: tuple[tuple[str, str], ...]


def valor_columna(cv: dict) -> str:
    """Texto de una columna: los ids ligados en una relación (para cruzar tableros), lo que muestra un
    espejo y el texto de monday en las demás."""
    if cv.get("linked_item_ids") is not None:
        return ",".join(str(i) for i in cv["linked_item_ids"])
    if cv.get("display_value") is not None:
        return cv["display_value"] or ""
    return cv.get("text") or ""


def creado_local(creado: str) -> str:
    """Fecha y hora de creación en hora de Ciudad de México como AAAA-MM-DD HH:MM."""
    momento = datetime.fromisoformat(creado.replace("Z", "+00:00")).astimezone(ZONA)
    return momento.strftime("%Y-%m-%d %H:%M")


def filas(items: list[dict], tabla: Tabla) -> list[list[str]]:
    """Encabezado y una fila por elemento, ordenadas por fecha de creación y después por id."""
    encabezado = list(FIJOS) + [titulo for titulo, _ in tabla.columnas]
    cuerpo = []
    for item in items:
        por_id = {cv["id"]: valor_columna(cv) for cv in item.get("column_values") or []}
        cuerpo.append([str(item["id"]), item.get("name") or "", creado_local(item["created_at"]),
                       (item.get("group") or {}).get("title") or "", item.get("url") or ""]
                      + [por_id.get(id_columna, "") for _, id_columna in tabla.columnas])
    cuerpo.sort(key=lambda f: (f[2], int(f[0])))
    return [encabezado] + cuerpo


def leer_tablero(cliente, tabla: Tabla) -> list[dict]:
    """Todos los elementos del tablero con las columnas de la configuración, paginando por cursor. Falla
    si alguna columna configurada ya no existe, para no copiar una columna vacía en silencio."""
    ids = [id_columna for _, id_columna in tabla.columnas]
    datos = cliente._consultar(PRIMERA_PAGINA, {"tablero": tabla.tablero_id, "limite": TAM_PAGINA, "ids": ids})
    tableros = datos.get("boards") or []
    if not tableros:
        raise ErrorMonday(f"el token no ve el tablero de la pestaña {tabla.hoja}")
    existentes = {c["id"] for c in tableros[0]["columns"]}
    faltan = [titulo for titulo, id_columna in tabla.columnas if id_columna not in existentes]
    if faltan:
        raise ErrorMonday(f"{len(faltan)} columnas de la pestaña {tabla.hoja} ya no existen en monday")
    pagina = tableros[0]["items_page"]
    items, vistos = [], set()
    while True:
        for item in pagina.get("items") or []:
            if item["id"] not in vistos:
                vistos.add(item["id"])
                items.append(item)
        cursor = pagina.get("cursor")
        if not cursor:
            return items
        pagina = cliente._consultar(SIGUIENTE_PAGINA, {"cursor": cursor, "limite": TAM_PAGINA, "ids": ids})["next_items_page"]


def _sin_vacios_al_final(valores: list[list[str]]) -> list[list[str]]:
    """Filas sin las celdas vacías del final ni las filas vacías del final: así lee Sheets una pestaña,
    y así se comparan lo leído y lo que se va a escribir."""
    filas_limpias = []
    for fila in valores:
        fila = [str(c) for c in fila]
        while fila and fila[-1] == "":
            fila.pop()
        filas_limpias.append(fila)
    while filas_limpias and not filas_limpias[-1]:
        filas_limpias.pop()
    return filas_limpias


def escribir(libro: gspread.Spreadsheet, hoja: str, valores: list[list[str]], *, simular: bool = False,
             minimo: int = 1) -> bool:
    """Reemplaza el contenido de la pestaña por `valores` (la crea si no existe). No escribe si nada
    cambió ni si monday devolvió menos de `minimo` filas, porque una lectura vacía suele ser una falla y
    dejaría al tablero sin datos. Devuelve si escribió."""
    if len(valores) - 1 < minimo:
        raise ErrorHoja(f"monday devolvió {len(valores) - 1} filas para la pestaña {hoja}; no se escribe")
    try:
        pestana = libro.worksheet(hoja)
        actuales = pestana.get_all_values()
    except gspread.exceptions.WorksheetNotFound:
        pestana, actuales = None, []
    # Sólo se reescribe una pestaña creada por este script (su encabezado empieza con los campos fijos);
    # cualquier otra pestaña con el mismo nombre se deja intacta.
    if pestana is not None and any(any(c for c in f) for f in actuales) and tuple(actuales[0][:len(FIJOS)]) != FIJOS:
        raise ErrorHoja(f"la pestaña {hoja} ya existe y no la creó esta automatización; no se toca")
    if _sin_vacios_al_final(actuales) == _sin_vacios_al_final(valores):
        return False
    if simular:
        return True
    if pestana is None:
        pestana = libro.add_worksheet(title=hoja, rows=len(valores) + 50, cols=len(valores[0]))
    pestana.resize(rows=max(len(valores), 2), cols=len(valores[0]))
    pestana.update(values=valores, range_name="A1", value_input_option="RAW")
    pestana.freeze(rows=1)
    return True
