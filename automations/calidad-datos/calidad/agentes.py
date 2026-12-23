"""Los agentes. Cada uno responde una pregunta y entrega sólo conteos y porcentajes, nunca nombres ni teléfonos.

Orden: auditor (¿el dato está bien?) -> identidad (¿quién es quién entre sistemas?) -> atribución (¿qué lead terminó en
renta?) -> escéptico (¿la conclusión aguanta?) -> comercial (¿dónde está la oportunidad?) -> compuerta (¿ya se puede usar?).
"""
from __future__ import annotations

import datetime as dt
import statistics as st
from collections import Counter, defaultdict

from . import reglas
from .base import CRITICA, IMPORTANTE, Contexto, Resultado, correo, fecha, numero, telefono, vacio
from .config import Config

CANAL = {"Fanatic": "Formularios de Meta", "2chat": "WhatsApp / chat", "cotizaciones": "Cotizador web",
         "Prohire": "Reserva en línea", "formulario_contacto": "Contacto web"}


def _pct(a, b):
    return round(a / b, 4) if b else None


def _id(v) -> str:
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v).strip()


def _entregas_por_cliente(ctx: Contexto) -> dict[str, list[dt.date]]:
    salida: dict[str, set] = defaultdict(set)
    for r in ctx["entregas"]:
        f = fecha(r["Fecha"])
        if f:
            salida[_id(r["# Cliente"])].add(f.date())
    return {k: sorted(v) for k, v in salida.items()}


# 1. auditor

def auditor(ctx: Contexto, cfg: Config) -> dict:
    resultados = reglas.evaluar(ctx, cfg.minimos)
    fuentes = {}
    for f in sorted({r.fuente for r in resultados}):
        propias = [r for r in resultados if r.fuente == f]
        fuentes[f] = {"renglones": len(ctx[f]), "calificacion": reglas.calificacion(propias),
                      "criticas_incumplidas": [r.id for r in propias if r.peso == CRITICA and not r.cumple]}
    return {"resultados": resultados, "fuentes": fuentes}


# 2. identidad

class Directorio:
    """Une un teléfono o correo con un solo número de cliente. Lo ambiguo se descarta en vez de adivinarse."""

    def __init__(self, ctx: Contexto):
        tel, mail = defaultdict(set), defaultdict(set)
        self.alta: dict[str, dt.date] = {}
        for r in ctx["abandono"]:
            n = _id(r["No. Cliente"])
            if f := fecha(r.get("Fecha registro")):
                self.alta[n] = f.date()
            for c in ("ContactTelNo", "TelNo", "MobileNo"):
                if t := telefono(r.get(c)):
                    tel[t].add(n)
            if m := correo(r.get("Email")):
                mail[m].add(n)
        self.ambiguos = sum(len(v) > 1 for v in tel.values())
        self._tel = {k: next(iter(v)) for k, v in tel.items() if len(v) == 1}
        self._mail = {k: next(iter(v)) for k, v in mail.items() if len(v) == 1}

    def cliente(self, tel, mail) -> str | None:
        return self._tel.get(telefono(tel)) or self._mail.get(correo(mail))


def identidad(ctx: Contexto, directorio: Directorio) -> tuple[dict, list[Resultado]]:
    catalogo = {_id(r["No. Cliente"]) for r in ctx["abandono"]}
    anio = {_id(r["# Cliente"]) for r in ctx["entregas"]}
    reservas = {_id(r["Reserva"]) for r in ctx["entregas"]}
    encuestas = [_id(r["Reserva"]) for r in ctx["encuestas"]]
    leads = {_id(r["ID"]) for r in ctx["leads_lp"]}
    enlazadas = [_id(r["Lead"]) for r in ctx["oportunidades_lp"] if not vacio(r["Lead"])]
    grupos = defaultdict(set)
    for r in ctx["rentas_lp"]:
        grupos[str(r["AGRUPADO"]).strip()].add(str(r["CLIENTES"]).strip())
    cruces = [
        Resultado("identidad.catalogo", "identidad", "consistencia", "El cliente con entregas en el año está en el catálogo con contacto",
                  CRITICA, .90, len(anio), len(anio & catalogo)),
        Resultado("identidad.encuesta_entrega", "identidad", "consistencia", "La encuesta corresponde a una entrega registrada",
                  IMPORTANTE, .97, len(encuestas), sum(x in reservas for x in encuestas)),
        Resultado("identidad.oportunidad_lead", "identidad", "consistencia", "El lead de la oportunidad existe en la lista de leads",
                  CRITICA, .95, len(enlazadas), sum(x in leads for x in enlazadas)),
    ]
    return {"telefonos_de_varios_clientes": directorio.ambiguos, "razones_sociales_lp": sum(len(v) for v in grupos.values()),
            "grupos_lp": len(grupos), "grupos_con_filiales": sum(len(v) > 1 for v in grupos.values())}, cruces


# 3. atribución

def atribucion(ctx: Contexto, cfg: Config, directorio: Directorio) -> tuple[dict, list[Resultado], list[dict]]:
    """Compara los cierres que dice el CRM con las rentas que de verdad ocurrieron después del lead.

    Sólo entran leads con la ventana completa: uno de ayer todavía no tuvo tiempo de rentar.
    """
    ventana = dt.timedelta(days=cfg.ventana_atribucion_dias)
    entregas = _entregas_por_cliente(ctx)
    casos = []
    for r in ctx["leads_cp"]:
        alta = fecha(r["Fecha Registro"])
        if not alta or alta.date() + ventana > ctx.hoy:
            continue
        cliente = directorio.cliente(r["Teléfono"], r["Email"])
        fechas = entregas.get(cliente, []) if cliente else []
        rento = any(alta.date() <= f <= alta.date() + ventana for f in fechas)
        previo = any(f < alta.date() for f in fechas) or bool(cliente and directorio.alta.get(cliente, alta.date()) < alta.date())
        atendido = fecha(r["Fecha Atendido"])
        casos.append({
            "canal": CANAL.get(str(r["Base"]).strip(), str(r["Base"]).strip() or "(vacío)"), "anuncio": str(r["Anuncio"]).strip(),
            "cierre": str(r["Cierre"]).strip() == "SI", "rento": rento, "nuevo": rento and not previo, "cliente": cliente,
            "fuera_de_plaza": str(r["Motivo No Califica"]).strip() in cfg.motivos_fuera_de_plaza,
            "falso": str(r["Contactado"]).strip() == "DATOS FALSOS/INCOMPLETOS", "ilocalizable": str(r["Contactado"]).strip() == "ILOCALIZABLE",
            "minutos": (atendido - alta).total_seconds() / 60 if atendido else None,
            "habil": alta.weekday() < 5 and cfg.hora_abre <= alta.hour < cfg.hora_cierra})
    por_canal = {}
    for canal, n in Counter(c["canal"] for c in casos).most_common():
        g = [c for c in casos if c["canal"] == canal]
        real = sum(c["rento"] or c["cierre"] for c in g)
        por_canal[canal] = {"leads": n, "cierres_crm": sum(c["cierre"] for c in g), "rentas_reales": real, "tasa_real": _pct(real, n),
                            "clientes_nuevos": len({c["cliente"] for c in g if c["nuevo"]}), "fuera_de_plaza": sum(c["fuera_de_plaza"] for c in g),
                            "datos_falsos": sum(c["falso"] for c in g), "ilocalizables": sum(c["ilocalizable"] for c in g)}
    real = [c for c in casos if c["rento"] or c["cierre"]]
    cruce = Resultado("atribucion.cierre_registrado", "atribucion", "consistencia", "La renta que siguió a un lead quedó registrada como cierre",
                      CRITICA, .90, len(real), sum(c["cierre"] for c in real))
    return {"leads_maduros": len(casos), "ventana_dias": cfg.ventana_atribucion_dias, "canales": por_canal,
            "fuera_de_horario": _pct(sum(not c["habil"] for c in casos), len(casos))}, [cruce], casos


# 4. escéptico

def esceptico(ctx: Contexto, cfg: Config, casos: list[dict]) -> list[dict]:
    """Pone a prueba tres conclusiones que un tablero sugiere a simple vista."""
    alertas = []

    def tasas(g):
        rapido = [c for c in g if c["minutos"] is not None and c["minutos"] <= cfg.minutos_respuesta_rapida]
        lento = [c for c in g if c["minutos"] is not None and c["minutos"] > cfg.minutos_respuesta_rapida]
        return len(rapido), len(lento), *(_pct(sum(c["rento"] or c["cierre"] for c in x), len(x)) for x in (rapido, lento))

    n1, n2, t1, t2 = tasas(casos)
    dentro = {}
    for canal in sorted({c["canal"] for c in casos}):
        a, b, x, y = tasas([c for c in casos if c["canal"] == canal])
        if min(a, b) >= cfg.muestra_minima:
            dentro[canal] = {"rapidos": a, "lentos": b, "tasa_rapidos": x, "tasa_lentos": y, "diferencia": round(x - y, 4)}
    if t1 is not None and t2 is not None:
        a_favor = sum(v["diferencia"] > 0 for v in dentro.values())
        alertas.append({"id": "respuesta_rapida", "afirmacion": "Contestar más rápido cierra más",
                        "global": {"tasa_rapidos": t1, "tasa_lentos": t2}, "dentro_del_canal": dentro,
                        "veredicto": "se sostiene" if dentro and t1 > t2 and a_favor == len(dentro) else "no demostrada",
                        "porque": "La diferencia global mezcla canales. Sólo cuenta si se repite dentro de cada canal con muestra suficiente."})

    entregadas = sum(1 for r in ctx["entregas"] if (f := fecha(r["Fecha"])) and f.date() >= cfg.encuestas_desde)
    notas = [r["Calificación (NPS)"] for r in ctx["encuestas"] if numero(r["Calificación (NPS)"])]
    if notas and entregadas:
        nps = 100 * (sum(n >= 9 for n in notas) - sum(n <= 6 for n in notas)) / len(notas)
        cob = len(notas) / entregadas
        alertas.append({"id": "nps", "afirmacion": f"NPS de {nps:.0f}", "cobertura": round(cob, 4),
                        "veredicto": "se sostiene" if cob >= cfg.cobertura_minima_encuesta else "no demostrada",
                        "porque": "Con poca cobertura, el resultado describe a quien quiso o pudo contestar, no a todos los clientes."})
    return alertas


# 5. comercial

def fuera_de_ritmo(entregas: dict[str, list[dt.date]], hoy: dt.date, minimo_entregas: int, veces: float) -> set[str]:
    """Clientes que llevan sin rentar mucho más de lo que acostumbran. Quien renta cada seis meses no está perdido a los 60 días."""
    salida = set()
    for cliente, fechas in entregas.items():
        if len(fechas) >= minimo_entregas:
            habitual = st.median((b - a).days for a, b in zip(fechas, fechas[1:]))
            if (hoy - fechas[-1]).days > max(30, veces * habitual):
                salida.add(cliente)
    return salida


def regreso_espontaneo(ctx: Contexto, cfg: Config) -> dict:
    """Cuántos clientes inactivos volvieron por su cuenta en 30 días: es contra lo que se mide cualquier campaña."""
    corte = ctx.hoy - dt.timedelta(days=31)
    previas: dict[str, tuple] = {}
    volvio = set()
    for r in ctx["entregas"]:
        f = fecha(r["Fecha"])
        if not f:
            continue
        n = _id(r["# Cliente"])
        if f.date() < corte:
            if n not in previas or f.date() > previas[n][0]:
                previas[n] = (f.date(), r.get("No. Rentas"))
        elif f.date() < corte + dt.timedelta(days=30):
            volvio.add(n)
    inactivos = {n for n, (f, rentas) in previas.items()
                 if numero(rentas) and rentas >= cfg.recuperar_min_rentas and (corte - f).days >= cfg.recuperar_dias[0]}
    return {"inactivos": len(inactivos), "volvieron": len(inactivos & volvio), "tasa": _pct(len(inactivos & volvio), len(inactivos))}


def comercial(ctx: Contexto, cfg: Config) -> dict:
    hoy, entregas = ctx.hoy, _entregas_por_cliente(ctx)
    activos = {_id(r["# Cliente Actual"]) for r in ctx["flota"] if not vacio(r.get("# Cliente Actual"))}

    cohortes = defaultdict(lambda: [0, 0])
    for r in ctx["clientes_nuevos"]:
        f = fecha(r["CreationDate"])
        fechas = entregas.get(_id(r["ClientNo"]), [])
        if f and fechas and fechas[0] + dt.timedelta(days=90) <= hoy:
            c = cohortes[f"{f:%Y-%m}"]
            c[0] += 1
            c[1] += any(0 < (x - fechas[0]).days <= 90 for x in fechas[1:])
    nuevos, repiten = (sum(v[i] for v in cohortes.values()) for i in (0, 1))

    recuperables = [r for r in ctx["abandono"] if numero(r["No.Rentas"]) and numero(r["Dias sin rentar"])
                    and r["No.Rentas"] >= cfg.recuperar_min_rentas and cfg.recuperar_dias[0] <= r["Dias sin rentar"] <= cfg.recuperar_dias[1]
                    and _id(r["No. Cliente"]) not in activos]

    perdiendo = fuera_de_ritmo(entregas, hoy, cfg.recuperar_min_rentas, cfg.veces_su_ritmo) - activos

    renta_grupo, renta_giro, retornos = Counter(), Counter(), Counter()
    for r in ctx["rentas_lp"]:
        m = r["MENSUAL RENT + CDW"] if numero(r["MENSUAL RENT + CDW"]) else 0
        renta_grupo[str(r["AGRUPADO"]).strip()] += m
        renta_giro[str(r["GIRO"]).strip()] += m
        if (f := fecha(r["Return Date"])) and f.date() <= hoy + dt.timedelta(days=90):
            retornos["unidades"] += 1
            retornos["renta"] += m
    total = sum(renta_grupo.values())

    ops = {_id(r["ID"]): r for r in ctx["oportunidades_lp"]}
    por_lead = {_id(r["Lead"]): r for r in ops.values() if not vacio(r["Lead"])}
    landing = defaultdict(lambda: Counter())
    for r in ctx["leads_lp"]:
        o = por_lead.get(_id(r["ID"])) or ops.get(_id(r["Oportunidad"]))
        g = landing[str(r["Origen del form"]).strip() or "(sin origen)"]
        g["leads"] += 1
        g["califica"] += str(r["Estado"]).strip() == "Si califica"
        g["oportunidad"] += o is not None
        g["ganada"] += bool(o) and str(o["Grupo"]).strip() == "Cerrado: ganado"
        g["corto_fuera_de_plaza"] += str(r["Motivo no califica"]).strip() in cfg.motivos_fuera_de_plaza or str(r["Motivo no compra"]).strip() in cfg.motivos_fuera_de_plaza

    vencidas = [fecha(r["Fecha Ingreso Taller"]) for r in ctx["mtto"] if vacio(r["Fecha Cierre"])]
    edades = [(hoy - f.date()).days for f in vencidas if f]
    return {
        "repeticion_90d": {"clientes_nuevos_maduros": nuevos, "repiten": repiten, "tasa": _pct(repiten, nuevos),
                           "por_mes": {k: {"nuevos": a, "tasa": _pct(b, a)} for k, (a, b) in sorted(cohortes.items())}},
        "recuperables": {"clientes": len(recuperables), "min_rentas": cfg.recuperar_min_rentas, "dias": list(cfg.recuperar_dias),
                         "mediana_rentas": st.median(r["No.Rentas"] for r in recuperables) if recuperables else None,
                         "fuera_de_su_ritmo": len(perdiendo), "regreso_espontaneo_30d": regreso_espontaneo(ctx, cfg)},
        "concentracion_lp": {"grupos": len(renta_grupo), **{f"top{n}": _pct(sum(v for _, v in renta_grupo.most_common(n)), total) for n in (1, 5, 10)}},
        "giros_lp": {k: _pct(v, total) for k, v in renta_giro.most_common(6)},
        "retornos_90d": {"unidades": retornos["unidades"], "de": len(ctx["rentas_lp"]), "parte_de_la_renta": _pct(retornos["renta"], total)},
        "embudo_lp": {k: dict(v) for k, v in sorted(landing.items(), key=lambda x: -x[1]["leads"]) if v["leads"] >= cfg.muestra_minima},
        "taller": {"abiertas": len(edades), "mas_de_30_dias": sum(e > 30 for e in edades)}}


# 6. compuerta

def compuerta(resultados: list[Resultado], cfg: Config) -> list[dict]:
    """Una jugada se autoriza por sus propias reglas. Un promedio alto no compensa el dato que justo hace falta."""
    indice = {r.id: r for r in resultados}
    salida = []
    for j in cfg.jugadas:
        desconocidas = [x for x in (*j["exige"], *j.get("conviene", ())) if x not in indice]
        if desconocidas:
            raise ValueError(f"La jugada {j['id']} pide reglas que no existen: {', '.join(desconocidas)}")
        fallan = [indice[x] for x in j["exige"] if not indice[x].cumple]
        avisos = [indice[x] for x in j.get("conviene", ()) if not indice[x].cumple]
        salida.append({"id": j["id"], "nombre": j["nombre"], "estado": "BLOQUEADA" if fallan else "CON RESERVAS" if avisos else "LISTA",
                       "bloquean": [r.id for r in fallan], "reservas": [r.id for r in avisos]})
    return salida
