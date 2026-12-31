"""Prepara y mide pruebas comerciales con grupo de control. No contacta a nadie ni modifica ninguna hoja.

    python experimento.py preparar recuperar_clientes --inicio 2027-01-12 --vetados no_contactar.csv
    python experimento.py oleada segunda_renta --inicio 2027-02-09 --vetados no_contactar.csv
    python experimento.py medir recuperar_clientes

Una lista preparada antes del día de inicio es un borrador: ese día se vuelve a correr "preparar" para fijarla.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

from auditar import RAIZ, correr
from calidad import config, experimentos as ex, fuentes
from calidad.base import Contexto

CARPETA = RAIZ / "private" / "pruebas"
COLUMNAS = ("cliente", "grupo", "estrato", "inicio")


def leer_vetados(ruta: Path | None) -> set[str]:
    """Primera columna del archivo de no contactar: número de cliente. Lo que no trae dígitos se toma como encabezado."""
    if ruta is None:
        return set()
    with ruta.open(encoding="utf-8-sig", newline="") as f:
        return {r[0].strip() for r in csv.reader(f) if r and any(c.isdigit() for c in r[0])}


def huella(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def leer_lista(carpeta: Path) -> tuple[list[dict], dict]:
    ficha = json.loads((carpeta / "prueba.json").read_text(encoding="utf-8"))
    if huella(carpeta / "lista.csv") != ficha["huella"]:
        raise ValueError("La lista cambió después del sorteo. Con grupos alterados el resultado no es válido.")
    with (carpeta / "lista.csv").open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f)), ficha


def guardar(carpeta: Path, lista: list[dict], ficha: dict) -> dict:
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / "lista.csv"
    with ruta.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, COLUMNAS)
        w.writeheader()
        w.writerows(lista)
    ruta.chmod(0o600)
    ficha = {**ficha, "grupos": dict(Counter(x["grupo"] for x in lista)), "huella": huella(ruta)}
    (carpeta / "prueba.json").write_text(json.dumps(ficha, ensure_ascii=False, indent=2), encoding="utf-8")
    return ficha


def en_otra_prueba(carpeta: Path) -> set[str]:
    """Clientes ya sorteados en las demás pruebas en marcha. Nadie participa en dos: no se sabría cuál lo hizo volver."""
    salida = set()
    for ruta in carpeta.parent.glob("*/prueba.json"):
        if ruta.parent != carpeta:
            lista, ficha = leer_lista(ruta.parent)
            salida |= {x["cliente"] for x in lista} if ficha["estado"] == "FIJA" else set()
    return salida


def preparar(e: ex.Experimento, ctx: Contexto, cfg: config.Config, inicio: dt.date, vetados: set[str], carpeta: Path,
             oleada: bool = False, dias: int = 5) -> dict:
    if dias < 1 or inicio.weekday() > 4:
        raise ValueError("El inicio debe ser un día hábil y los envíos necesitan al menos un día.")
    if inicio < ctx.hoy:
        raise ValueError("El inicio ya pasó: el sorteo tiene que ser anterior al primer mensaje.")
    previa, ficha_previa = leer_lista(carpeta) if (carpeta / "prueba.json").exists() else ([], None)
    fija = bool(ficha_previa) and ficha_previa["estado"] == "FIJA"
    if oleada and not fija:
        raise ValueError("Una oleada se suma a una lista ya fija. Primero corre preparar el día de inicio.")
    if fija and not oleada:
        raise ValueError("Esta prueba ya tiene su lista fija. Rehacerla mezclaría los grupos; para sumar clientes usa oleada.")
    if oleada and inicio > ctx.hoy:
        raise ValueError("Una oleada se prepara el mismo día en que empieza.")
    jugada = next(j for j in correr(ctx.datos, ctx.hoy, cfg)["jugadas"] if j["id"] == e.id)
    if jugada["estado"] == "BLOQUEADA":
        raise ValueError(f"La compuerta la tiene bloqueada por: {', '.join(jugada['bloquean'])}")

    clientes, embudo = ex.elegibles(e, ctx, cfg, vetados)
    ya = en_otra_prueba(carpeta) | ({x["cliente"] for x in previa} if oleada else set())
    nuevos = {n: s for n, s in clientes.items() if n not in ya}
    lista = (previa if oleada else []) + ex.repartir(ex.sortear(nuevos, e.semilla), inicio, dias)
    ultimo = max((dt.date.fromisoformat(x["inicio"]) for x in lista), default=inicio)
    base = ex.tasa_historica(e, ctx, cfg)
    por_grupo = min(Counter(x["grupo"] for x in lista).values(), default=0)
    return guardar(carpeta, lista, {
        "id": e.id, "nombre": e.nombre, "estado": "FIJA" if inicio == ctx.hoy else "BORRADOR", "preparada": ctx.hoy.isoformat(),
        "oleadas": (ficha_previa["oleadas"] if oleada else []) + [{"inicio": inicio.isoformat(), "vetados": len(vetados), **embudo, "entraron": len(nuevos), "dias_de_envio": dias}],
        "ventana_dias": e.ventana, "se_puede_medir_desde": (ultimo + dt.timedelta(days=e.ventana + 1)).isoformat(), "efecto_util": e.efecto_util,
        "referencia_historica": base, "necesarios_por_grupo": ex.muestra_por_grupo(base["tasa"], e.efecto_util) if base["tasa"] else None,
        "efecto_detectable": ex.efecto_detectable(base["tasa"], por_grupo) if base["tasa"] else None, "compuerta": jugada["estado"]})


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("accion", choices=("preparar", "oleada", "medir"))
    p.add_argument("prueba", choices=sorted(ex.EXPERIMENTOS))
    p.add_argument("--inicio", type=dt.date.fromisoformat)
    p.add_argument("--vetados", type=Path, help="CSV con los números de cliente que no se deben contactar")
    p.add_argument("--dias", type=int, default=5, help="días hábiles en que se reparten los envíos")
    p.add_argument("--config", type=Path)
    a = p.parse_args()
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).with_name(".env"))
    cfg = config.cargar(a.config.read_text(encoding="utf-8") if a.config else os.environ.get("CALIDAD_CONFIG_JSON"))
    e, carpeta = ex.EXPERIMENTOS[a.prueba], CARPETA / a.prueba
    hoy = dt.datetime.now(ZoneInfo("America/Mexico_City")).date()
    try:
        if a.accion == "medir":
            lista, ficha = leer_lista(carpeta)
            if ficha["estado"] != "FIJA":
                raise ValueError("La lista es un borrador: esa prueba no ha empezado.")
            salida = ex.medir(e, Contexto(hoy, fuentes.leer()), lista)
            (carpeta / "resultado.json").write_text(json.dumps(salida, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            if a.inicio is None:
                p.error("falta --inicio")
            salida = preparar(e, Contexto(hoy, fuentes.leer()), cfg, a.inicio, leer_vetados(a.vetados), carpeta, a.accion == "oleada", a.dias)
    except (ValueError, FileNotFoundError) as error:
        print(f"No se hizo: {error}")
        return 1
    print(json.dumps(salida, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
