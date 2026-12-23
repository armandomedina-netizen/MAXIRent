"""Informe en Markdown y JSON. Antes de escribirse pasa por un control que rechaza teléfonos, correos y RFC."""
from __future__ import annotations

import json
import re

from .base import Resultado

_PERSONALES = {
    "correo": re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", re.I),
    "teléfono": re.compile(r"(?<![\d.])\d{10}(?![\d.])"),
    "RFC": re.compile(r"\b[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}\b"),
}
NOMBRES = {"leads_cp": "Leads de Corto Plazo", "clientes_nuevos": "Clientes nuevos CP", "entregas": "Entregas CP", "encuestas": "Encuestas CP",
           "abandono": "Clientes en abandono CP", "bitacora": "Bitácora de entregas CP", "facturacion": "Facturación CP", "flota": "Flota",
           "mtto": "Órdenes de mantenimiento", "leads_lp": "Leads de Largo Plazo", "oportunidades_lp": "Oportunidades LP", "rentas_lp": "Rentas activas LP",
           "identidad": "Cruces entre sistemas", "atribucion": "Atribución lead a renta"}


def sin_datos_personales(texto: str) -> str:
    for nombre, patron in _PERSONALES.items():
        if patron.search(texto):
            raise RuntimeError(f"El informe contiene algo con forma de {nombre}: no se escribe")
    return texto


def armar(fecha, auditoria: dict, resultados: list[Resultado], identidad: dict, atribucion: dict, alertas: list, comercial: dict, jugadas: list) -> dict:
    return {"fecha": fecha.isoformat(), "fuentes": auditoria["fuentes"], "reglas": [r.dict() for r in resultados], "identidad": identidad,
            "atribucion": atribucion, "alertas": alertas, "comercial": comercial, "jugadas": jugadas}


def _p(x, d=1) -> str:
    return "sin dato" if x is None else f"{100 * x:.{d}f} %"


def markdown(i: dict) -> str:
    regla = {r["id"]: r for r in i["reglas"]}
    s = [f"# Calidad de datos y oportunidad comercial — {i['fecha']}", "", "## Qué se puede ejecutar hoy", "", "| Jugada | Estado | Qué falta |", "|---|---|---|"]
    for j in i["jugadas"]:
        falta = [f"{regla[x]['descripcion']} ({regla[x]['nota'] or _p(regla[x]['tasa'])}; mínimo {_p(regla[x]['minimo'], 0)})" for x in j["bloquean"] + j["reservas"]]
        s.append(f"| {j['nombre']} | **{j['estado']}** | {'; '.join(falta) or 'Nada'} |")
    s += ["", "## Calificación por fuente", "", "| Fuente | Renglones | Calificación | Reglas críticas incumplidas |", "|---|---:|---:|---|"]
    for f, d in sorted(i["fuentes"].items(), key=lambda x: x[1]["calificacion"] or 0):
        s.append(f"| {NOMBRES.get(f, f)} | {d['renglones']:,} | {d['calificacion'] if d['calificacion'] is not None else 'sin dato'} | {len(d['criticas_incumplidas'])} |")
    s += ["", "## Reglas incumplidas", "", "| Fuente | Regla | Cumple | Mínimo | Casos con falla |", "|---|---|---:|---:|---:|"]
    for r in sorted((r for r in i["reglas"] if not r["cumple"]), key=lambda r: (-r["peso"], r["tasa"] or 0)):
        s.append(f"| {NOMBRES.get(r['fuente'], r['fuente'])} | {r['descripcion']} | {r['nota'] or _p(r['tasa'])} | {_p(r['minimo'], 0)} | {r['evaluadas'] - r['correctas']:,} de {r['evaluadas']:,} |")
    a = i["atribucion"]
    s += ["", f"## Del lead a la renta (leads con {a['ventana_dias']} días cumplidos: {a['leads_maduros']:,})", "",
          "| Canal | Leads | Cierres en el sistema | Rentas encontradas | Tasa real | Fuera de plaza | Datos falsos | Ilocalizables |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for c, d in a["canales"].items():
        s.append(f"| {c} | {d['leads']:,} | {d['cierres_crm']} | {d['rentas_reales']} | {_p(d['tasa_real'])} | {d['fuera_de_plaza']} | {d['datos_falsos']} | {d['ilocalizables']} |")
    s += ["", "Una renta encontrada es una entrega dentro de la ventana, con el mismo teléfono o correo. Indica que ocurrió después del lead, no que el anuncio la causó.",
          "", "## Conclusiones puestas a prueba", ""]
    for x in i["alertas"]:
        s.append(f"- **{x['afirmacion']}: {x['veredicto']}.** {x['porque']}" + (f" Cobertura: {_p(x['cobertura'])}." if "cobertura" in x else ""))
    c = i["comercial"]
    s += ["", "## Dónde está la oportunidad", "",
          f"- Segunda renta: {_p(c['repeticion_90d']['tasa'])} de los clientes nuevos vuelve en 90 días ({c['repeticion_90d']['repiten']:,} de {c['repeticion_90d']['clientes_nuevos_maduros']:,}).",
          f"- Recuperables: {c['recuperables']['clientes']:,} clientes con {c['recuperables']['min_rentas']} rentas o más y entre {c['recuperables']['dias'][0]} y {c['recuperables']['dias'][1]} días sin rentar. Sin campaña, {_p(c['recuperables']['regreso_espontaneo_30d']['tasa'])} vuelve solo en 30 días.",
          f"- Fuera de su ritmo: {c['recuperables']['fuera_de_su_ritmo']:,} clientes frecuentes del año llevan sin rentar más del doble de su intervalo habitual.",
          f"- Largo Plazo: los 5 grupos mayores son {_p(c['concentracion_lp']['top5'])} de la renta mensual y los 10 mayores, {_p(c['concentracion_lp']['top10'])}.",
          f"- Con fecha de retorno en 90 días: {c['retornos_90d']['unidades']} de {c['retornos_90d']['de']} unidades, {_p(c['retornos_90d']['parte_de_la_renta'])} de la renta mensual. La fecha puede ser tope de cargo y no fin de contrato.",
          "", "| Origen del lead LP | Leads | Califica | Oportunidad | Ganada | Renta corta fuera de plaza |", "|---|---:|---:|---:|---:|---:|"]
    for k, v in c["embudo_lp"].items():
        s.append(f"| {k} | {v['leads']} | {v.get('califica', 0)} | {v.get('oportunidad', 0)} | {v.get('ganada', 0)} | {v.get('corto_fuera_de_plaza', 0)} |")
    return "\n".join(s) + "\n"


def escribir(informe: dict, carpeta) -> list:
    textos = {f"calidad_{informe['fecha']}.md": markdown(informe), f"calidad_{informe['fecha']}.json": json.dumps(informe, ensure_ascii=False, indent=1)}
    for t in textos.values():
        sin_datos_personales(t)
    carpeta.mkdir(parents=True, exist_ok=True)
    for nombre, t in textos.items():
        (carpeta / nombre).write_text(t, encoding="utf-8")
    return [carpeta / n for n in textos]
