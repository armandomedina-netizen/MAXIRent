"""Construye `dist/index.html` del Dashboard de Mantenimiento: una página HTML autocontenida (Chart.js inline) con los
datos del día. SÓLO LECTURA: no escribe en Sheets, Maxinet, monday ni Cloudflare; publicar es un paso aparte.

Principio de diseño: el diseño vive en `template/index.html` y los datos entran únicamente entre las marcas
`// ---------- DATA ----------` y `// ---------- HELPERS ----------`. Actualizar los datos nunca toca el diseño;
`verificar_solo_datos` lo comprueba en cada construcción.

Uso:
    python construir.py                      # lee la hoja de órdenes y Maxinet (necesita variables de entorno)
    python construir.py --ordenes o.json --proyector p.json --serie s.json   # sin red, con archivos locales
    python construir.py --hoy 2026-12-21     # fija la fecha de corte
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import logging
import os
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))

from mtto_dash import config, fuentes, metricas  # noqa: E402

log = logging.getLogger("construir")
ZONA = ZoneInfo("America/Mexico_City")
MARCA_DATOS = "// ---------- DATA ----------"
MARCA_AUXILIARES = "// ---------- HELPERS ----------"
PLANTILLA = AQUI / "template" / "index.html"
CHARTJS = AQUI / "vendor" / "chart.umd.min.js"
FUENTE = AQUI / "vendor" / "montserrat-latin-wght-normal.woff2"   # Montserrat (tipografía de la marca), OFL


def _fuera_de_datos(html: str) -> str:
    """El documento sin el bloque de datos: es lo que no puede cambiar entre un día y otro."""
    i, j = html.index(MARCA_DATOS), html.index(MARCA_AUXILIARES)
    return html[:i] + html[j:]


def cargar_recursos() -> dict:
    """Lo que se incrusta en la página para que sea autocontenida (sin CDN ni fuentes externas)."""
    return {"/*__CHARTJS__*/": CHARTJS.read_text(encoding="utf-8"),
            "__FONT_B64__": base64.b64encode(FUENTE.read_bytes()).decode("ascii")}


def renderizar(plantilla: str, recursos: dict, datos: dict) -> str:
    """Inserta los datos y los recursos en la plantilla. Lo único que varía con los datos es el bloque DATA y el sello
    de versión (`build`), que se calcula con el contenido de los datos."""
    if plantilla.count("__DATA__") != 1 or any(plantilla.count(m) != 1 for m in recursos):
        raise ValueError("La plantilla debe tener exactamente un __DATA__ y un marcador por cada recurso")
    # Un JSON dentro de <script> no puede contener "</"; se escapa para que ningún texto de la hoja cierre el script.
    cuerpo = json.dumps(datos, ensure_ascii=False, separators=(",", ":"), default=str).replace("</", "<\\/")
    sello = hashlib.sha256(cuerpo.encode()).hexdigest()[:12]
    html = plantilla.replace("__BUILD__", sello).replace("__DATA__", cuerpo)
    for marcador, contenido in recursos.items():
        html = html.replace(marcador, contenido)
    return html


def verificar_solo_datos(plantilla: str, recursos: dict, html: str) -> None:
    """Falla si, fuera del bloque de datos y del sello de versión, el resultado difiere de la plantilla."""
    esperado = plantilla.replace("__BUILD__", "X")
    for marcador, contenido in recursos.items():
        esperado = esperado.replace(marcador, contenido)
    # El sello es la primera ocurrencia (la del <head>); el resto del texto "build" pertenece al script.
    obtenido = re.sub(r'(<meta name="build" content=")[^"]*(")', r"\1X\2", html, count=1)
    if _fuera_de_datos(esperado.replace("__DATA__", "")) != _fuera_de_datos(obtenido):
        raise RuntimeError("El HTML generado cambió algo fuera del bloque de datos: el diseño no es el de la plantilla")


def verificar_datos(datos: dict) -> None:
    texto = json.dumps(datos, ensure_ascii=False, default=str)
    for malo in ("NaN", "undefined", "Infinity"):
        if malo in texto:
            raise ValueError(f"Los datos contienen '{malo}'")
    if datos["proyector"]["total"] == 0:
        raise ValueError("El proyector llegó sin placas; no se publica un dashboard a medias")
    if not datos["vencimiento"]["ultimo"]:
        raise ValueError("No hay serie de % de vencimiento de Maxinet")


def cargar_entradas(args, hoy: dt.date):
    if args.ordenes and args.proyector and args.serie:
        ordenes = fuentes.leer_json(args.ordenes)
        proy = fuentes.leer_json(args.proyector)
        serie = {dt.date.fromisoformat(k): v for k, v in fuentes.leer_json(args.serie).items()}
        return ordenes, proy, serie
    ordenes = fuentes.leer_ordenes_sheet()
    sesion = fuentes.login_maxinet()
    proy = fuentes.leer_proyector(sesion)
    serie = fuentes.leer_serie_vencimiento(sesion, hoy - dt.timedelta(days=200), hoy)
    return ordenes, proy, serie


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ordenes"); ap.add_argument("--proyector"); ap.add_argument("--serie")
    ap.add_argument("--hoy", help="AAAA-MM-DD (por defecto, hoy en Ciudad de México)")
    ap.add_argument("--salida", default=str(AQUI / "dist"))
    args = ap.parse_args(argv)
    ahora = dt.datetime.now(ZONA)
    hoy = dt.date.fromisoformat(args.hoy) if args.hoy else ahora.date()
    cfg = config.cargar()
    ordenes, proy, serie = cargar_entradas(args, hoy)
    datos = metricas.construir_datos(ordenes, proy, serie, hoy, cfg, ahora)
    verificar_datos(datos)
    plantilla = PLANTILLA.read_text(encoding="utf-8")
    recursos = cargar_recursos()
    html = renderizar(plantilla, recursos, datos)
    verificar_solo_datos(plantilla, recursos, html)
    salida = Path(args.salida)
    salida.mkdir(parents=True, exist_ok=True)
    destino = salida / "index.html"
    destino.write_text(html, encoding="utf-8")
    log.info("Dashboard generado: %s (%d KB, corte %s, %d órdenes)", destino, len(html) // 1024, hoy, datos["meta"]["ordenes"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
