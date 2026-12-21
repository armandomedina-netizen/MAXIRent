"""Lecturas automáticas ("lo que hay que atender"): frases calculadas con los mismos datos del dashboard, ordenadas por
urgencia. Son reglas simples y deterministas (nada de modelos): cada una dice el número, la comparación y el umbral usado.
Sin datos personales."""
from __future__ import annotations

from .config import Config

NIVELES = {"alerta": 0, "atencion": 1, "info": 2, "ok": 3}
ESTATUS_LISTOS = {"TRABAJO TERMINADO", "EN ESPERA PARA ENTREGA"}


def _n(v) -> str:
    return f"{round(v):,}"


def _pp(v: float) -> str:
    return f"{abs(v):.1f}".rstrip("0").rstrip(".")


def generar(ordenes: list[dict], datos: dict, cfg: Config) -> list[dict]:
    """`datos` es el diccionario ya calculado por construir_datos (resumen, proyector, vencimiento, ...)."""
    r, p, v = datos["resumen"], datos["proyector"], datos["vencimiento"]
    salida: list[dict] = []

    # 1) Órdenes abiertas viejas y, dentro de ellas, las que ya están listas y sólo falta cerrar.
    viejas = [o for o in ordenes if o["abierta"] and o["dias"] > cfg.umbral_antiguedad_dias]
    if viejas:
        listas = [o for o in viejas if o["estatus"] in ESTATUS_LISTOS]
        detalle = f"Antigüedad mayor a {cfg.umbral_antiguedad_dias} días; la más antigua lleva {_n(max(o['dias'] for o in viejas))}."
        if listas:
            detalle += f" {_n(len(listas))} ya están en trabajo terminado o en espera para entrega: pueden estar listas para cerrar."
        salida.append({"nivel": "alerta", "titulo": f"{_n(len(viejas))} órdenes abiertas llevan más de {cfg.umbral_antiguedad_dias} días",
                       "detalle": detalle, "seccion": "abiertas"})

    # 2) Vencimiento contra la meta.
    if v["ultimo"]:
        gap = v["ultimo"]["valor"] - cfg.meta_vencimiento_pct
        if gap > 0:
            salida.append({"nivel": "alerta", "titulo": f"Vencimiento de mantenimiento en {v['ultimo']['valor']:.2f}%",
                           "detalle": f"{_pp(gap)} puntos arriba de la meta de {cfg.meta_vencimiento_pct:g}%. Hoy hay {_n(p['vencidas'])} unidades vencidas.",
                           "seccion": "proyector"})
        else:
            salida.append({"nivel": "ok", "titulo": f"Vencimiento dentro de la meta ({v['ultimo']['valor']:.2f}%)",
                           "detalle": f"La meta es {cfg.meta_vencimiento_pct:g}%.", "seccion": "proyector"})

    # 3) Demanda de los próximos días (para planear capacidad en taller).
    dem = datos.get("demanda")
    if dem and dem["total"]:
        pico = max(dem["semanas"], key=lambda s: s["unidades"])
        salida.append({"nivel": "info", "titulo": f"{_n(dem['total'])} unidades llegan a su mantenimiento en los próximos {cfg.horizonte_demanda_dias} días",
                       "detalle": f"La semana de más carga es {pico['etiqueta']} con {_n(pico['unidades'])} unidades.", "seccion": "proyector"})

    # 4) Mezcla correctiva: mes en curso contra el promedio de los tres meses anteriores.
    pc = datos.get("pctCorrectivo")
    if pc:
        vals = [x for x in pc["valores"] if x is not None]
        if len(vals) >= 4:
            previo = sum(vals[-4:-1]) / 3
            dif = vals[-1] - previo
            if abs(dif) >= 3:
                salida.append({"nivel": "atencion" if dif > 0 else "info",
                               "titulo": f"Correctivos: {vals[-1]:.1f}% de las órdenes del mes",
                               "detalle": f"{'Sube' if dif > 0 else 'Baja'} {_pp(dif)} puntos contra el promedio de los tres meses anteriores ({previo:.1f}%).",
                               "seccion": "flujo"})

    # 5) Taller con más órdenes abiertas.
    abiertas = [o for o in ordenes if o["abierta"]]
    if abiertas:
        por: dict[str, int] = {}
        for o in abiertas:
            por[o["taller"]] = por.get(o["taller"], 0) + 1
        taller, n = max(por.items(), key=lambda kv: (kv[1], kv[0]))
        salida.append({"nivel": "info", "titulo": f"{taller} concentra {_n(n)} órdenes abiertas",
                       "detalle": f"Es el {n / len(abiertas) * 100:.0f}% de las {_n(len(abiertas))} abiertas.", "seccion": "talleres"})

    # 6) Resolución el mismo día.
    md = datos.get("mismoDia")
    if md and md["actual"] is not None:
        salida.append({"nivel": "ok" if md["actual"] >= 50 else "info", "titulo": f"{md['actual']:.0f}% de las órdenes cerradas del mes se resolvió el mismo día",
                       "detalle": f"El promedio es {r['dias_taller_mes']:.1f} días porque las órdenes largas pesan." if r.get("dias_taller_mes") is not None else "",
                       "seccion": "tiempo"})

    return sorted(salida, key=lambda s: NIVELES[s["nivel"]])
