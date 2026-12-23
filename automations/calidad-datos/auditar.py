"""Corre los agentes de calidad y escribe el informe. No modifica ninguna hoja.

    python auditar.py                    informe del día en private/calidad/
    python auditar.py --fecha 2026-12-21 fija el día de corte (para repetir un resultado)
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from calidad import agentes, config, fuentes, informe
from calidad.base import Contexto

RAIZ = Path(__file__).resolve().parents[2]


def correr(datos: dict, hoy: dt.date, cfg: config.Config) -> dict:
    ctx = Contexto(hoy, datos)
    auditoria = agentes.auditor(ctx, cfg)
    directorio = agentes.Directorio(ctx)
    quien, cruces = agentes.identidad(ctx, directorio)
    origen, cruce, casos = agentes.atribucion(ctx, cfg, directorio)
    resultados = auditoria["resultados"] + cruces + cruce
    for r in cruces + cruce:
        r.minimo = cfg.minimos.get(r.id, r.minimo)
    return informe.armar(hoy, auditoria, resultados, quien, origen, agentes.esceptico(ctx, cfg, casos),
                         agentes.comercial(ctx, cfg), agentes.compuerta(resultados, cfg))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--fecha", type=dt.date.fromisoformat, default=dt.datetime.now(ZoneInfo("America/Mexico_City")).date())
    p.add_argument("--salida", type=Path, default=RAIZ / "private" / "calidad")
    p.add_argument("--config", type=Path)
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).with_name(".env"))
    cfg = config.cargar(a.config.read_text(encoding="utf-8") if a.config else os.environ.get("CALIDAD_CONFIG_JSON"))
    resultado = correr(fuentes.leer(), a.fecha, cfg)
    for ruta in informe.escribir(resultado, a.salida):
        print(ruta)
    for j in resultado["jugadas"]:
        print(f"{j['estado']:13} {j['nombre']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
