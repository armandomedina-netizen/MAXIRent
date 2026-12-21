"""Indicadores de mantenimiento a partir de las órdenes de Maxinet (reporte lp-mtto-ordenes.php) y del proyector de
mantenimientos (lp-mtto-proyector-mtto.php). Funciones puras: no leen red ni hojas, reciben datos y devuelven datos
listos para el dashboard. Nunca sacan datos de contacto de clientes (nombre, teléfono, correo).

Reglas de datos aprendidas del reporte real (2026-12-21):
* `Dias Taller` viene vacío en más de la mitad de las órdenes cerradas, así que los días se calculan con las fechas:
  entrega al cliente (o trabajo terminado, o cierre) menos ingreso a taller. Donde ambos existen coinciden con
  `Dias Taller` con una diferencia de 0 a 1 día.
* Hay fechas imposibles (2060, 2006) en entrega y promesa: toda fecha fuera de 2025-2027 o anterior al ingreso se ignora.
* Los costos sólo existen desde octubre de 2026; antes están vacíos (no son cero).
* La columna `Fecha Reingreso` viene vacía en Maxinet, por lo que aquí no se calculan reingresos.
"""
from __future__ import annotations

import datetime as dt
import re
import statistics
from collections import Counter, defaultdict

from . import insights
from .config import Config

MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
MESES_LARGO = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
               "noviembre", "diciembre"]
FAMILIAS = ["Preventivo", "Correctivo", "Llantas", "Hojalatería y pintura", "Gestoría", "Otros"]
ESTATUS_CERRADOS = {"CERRADO", "CANCELADO"}
# Orden en que una orden avanza en el taller; lo que no esté aquí se agrega al final.
ORDEN_ESTATUS = ["CITA RECHAZADA", "DIAGNOSTICO", "AUTORIZACION GTE OPERACIONES", "AUTORIZACION JEFE OPERATIVO",
                 "EN TALLER", "TRABAJO TERMINADO", "EN ESPERA PARA ENTREGA"]
ENCABEZADOS_ORDENES = ["Id", "Tipo ticket", "Estatus", "Tipo Servicio", "No.Placa", "Grupo", "Taller", "Ciudad",
                       "Fecha Alta", "Fecha Ingreso Taller", "Fecha T.Terminado", "Fecha Entrega Cliente",
                       "Fecha Cierre", "Costo Total"]
ANIO_MIN, ANIO_MAX = 2025, 2027


# ---------------------------------------------------------------- normalización

def _fecha(valor) -> dt.date | None:
    if isinstance(valor, dt.datetime):
        valor = valor.date()
    if isinstance(valor, dt.date):
        fecha = valor
    else:
        texto = str(valor or "").strip()[:10]
        try:
            fecha = dt.date.fromisoformat(texto)
        except ValueError:
            return None
    return fecha if ANIO_MIN <= fecha.year <= ANIO_MAX else None


def _numero(valor) -> float | None:
    if isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    texto = str(valor or "").strip().replace(",", "").replace("$", "")
    if not texto:
        return None
    try:
        return float(texto)
    except ValueError:
        return None


def familia(tipo_servicio: str) -> str:
    t = (tipo_servicio or "").strip().lower()
    if t.startswith("preventivo"):
        return "Preventivo"
    if t.startswith("correctivo"):
        return "Correctivo"
    if "llanta" in t:
        return "Llantas"
    if t.startswith("hyp") or "hojalat" in t:
        return "Hojalatería y pintura"
    if t.startswith("gestor"):
        return "Gestoría"
    return "Otros"


def filas_a_dicts(valores: list[list]) -> list[dict]:
    """Convierte la matriz de la hoja (fila 1 = encabezados) en dicts por nombre de columna. Se detiene si falta una
    columna que el dashboard usa, para no mostrar números inventados si Maxinet cambia el reporte."""
    if not valores:
        raise ValueError("La hoja de órdenes llegó vacía")
    encabezado = [str(c).strip() for c in valores[0]]
    faltan = [c for c in ENCABEZADOS_ORDENES if c not in encabezado]
    if faltan:
        raise ValueError(f"A la hoja de órdenes le faltan columnas: {', '.join(faltan)}")
    return [dict(zip(encabezado, fila)) for fila in valores[1:] if any(str(c).strip() for c in fila)]


def normalizar(filas: list[dict], hoy: dt.date) -> list[dict]:
    """Una orden normalizada por fila con ingreso a taller válido. Sin datos de contacto."""
    ordenes = []
    for f in filas:
        ing = _fecha(f.get("Fecha Ingreso Taller")) or _fecha(f.get("Fecha Alta"))
        if ing is None or ing > hoy:
            continue
        estatus = str(f.get("Estatus") or "").strip().upper()
        abierta = estatus not in ESTATUS_CERRADOS
        fin = None
        for col in ("Fecha Entrega Cliente", "Fecha T.Terminado", "Fecha Cierre"):
            candidata = _fecha(f.get(col))
            if candidata and ing <= candidata <= hoy:
                fin = candidata
                break
        if abierta:
            dias = (hoy - ing).days
        else:
            # Maxinet calcula "Dias Taller" con horas y escribe 0.5 cuando el servicio fue de menos de un día. Es la cifra
            # que ve el taller en Maxinet, así que manda; las fechas sólo sirven si la columna viene vacía o inválida.
            maxinet = _numero(f.get("Dias Taller"))
            if maxinet is not None and 0 <= maxinet <= 1000:
                dias = maxinet
            else:
                dias = (fin - ing).days if fin else None
        costo = _numero(f.get("Costo Total"))
        ordenes.append({
            "id": f.get("Id"),
            "ticket": str(f.get("Tipo ticket") or "").strip() or "—",
            "estatus": estatus,
            "familia": familia(str(f.get("Tipo Servicio") or "")),
            "placa": str(f.get("No.Placa") or "").strip(),
            "grupo": str(f.get("Grupo") or "").strip() or "—",
            "taller": str(f.get("Taller") or "").strip() or "—",
            "ciudad": str(f.get("Ciudad") or "").strip() or "—",
            "ing": ing,
            "dias": dias,
            "abierta": abierta,
            "cancelada": estatus == "CANCELADO",
            "costo": costo if costo and costo > 0 else None,
        })
    return ordenes


def _vigentes(ordenes: list[dict]) -> list[dict]:
    return [o for o in ordenes if not o["cancelada"]]


def _mes(fecha: dt.date) -> str:
    return fecha.strftime("%Y-%m")


def _mes_anterior(fecha: dt.date) -> dt.date:
    return (fecha.replace(day=1) - dt.timedelta(days=1)).replace(day=1)


def _prom(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 1) if xs else None


def _mediana(xs: list[float]) -> float | None:
    return round(statistics.median(xs), 1) if xs else None


def _dias_cerradas(ordenes: list[dict]) -> list[float]:
    return [o["dias"] for o in ordenes if not o["abierta"] and o["dias"] is not None]


# ---------------------------------------------------------------- series

def ingresos_por_mes(ordenes: list[dict], hoy: dt.date) -> dict:
    """Órdenes que ingresaron a taller por mes del año en curso, por tipo de servicio (sin canceladas)."""
    meses = list(range(1, hoy.month + 1))
    cuenta = defaultdict(Counter)
    for o in _vigentes(ordenes):
        if o["ing"].year == hoy.year:
            cuenta[o["ing"].month][o["familia"]] += 1
    series = {f: [cuenta[m][f] for m in meses] for f in FAMILIAS}
    series = {f: v for f, v in series.items() if any(v)}
    return {"meses": [MESES[m - 1] for m in meses], "series": series,
            "total": [sum(cuenta[m].values()) for m in meses]}


def dias_por_mes(ordenes: list[dict], hoy: dt.date) -> dict:
    """Días en taller de las órdenes ya cerradas, por mes de ingreso. El mes en curso sólo incluye las que ya cerraron,
    por lo que tiende a verse más corto de lo que será."""
    meses = list(range(1, hoy.month + 1))
    por_mes = defaultdict(list)
    for o in _vigentes(ordenes):
        if o["ing"].year == hoy.year and not o["abierta"] and o["dias"] is not None:
            por_mes[o["ing"].month].append(o["dias"])
    return {"meses": [MESES[m - 1] for m in meses],
            "promedio": [_prom(por_mes[m]) for m in meses],
            "mediana": [_mediana(por_mes[m]) for m in meses],
            "ordenes": [len(por_mes[m]) for m in meses]}


def abiertas_por_estatus(ordenes: list[dict]) -> list[dict]:
    cuenta = Counter(o["estatus"] for o in ordenes if o["abierta"])
    claves = [e for e in ORDEN_ESTATUS if e in cuenta] + sorted(e for e in cuenta if e not in ORDEN_ESTATUS)
    return [{"estatus": e, "ordenes": cuenta[e]} for e in claves]


def antiguedad_abiertas(ordenes: list[dict], umbral: int) -> list[dict]:
    cubetas = [("0 a 7 días", 0, 7), ("8 a 15 días", 8, 15), (f"16 a {umbral} días", 16, umbral),
               (f"Más de {umbral} días", umbral + 1, 10 ** 6)]
    abiertas = [o["dias"] for o in ordenes if o["abierta"]]
    return [{"rango": nombre, "ordenes": sum(1 for d in abiertas if lo <= d <= hi), "alerta": lo > umbral}
            for nombre, lo, hi in cubetas]


def abiertas_antiguas(ordenes: list[dict], n: int) -> list[dict]:
    abiertas = sorted((o for o in ordenes if o["abierta"]), key=lambda o: (-o["dias"], str(o["id"])))
    return [{"placa": o["placa"], "grupo": o["grupo"], "estatus": o["estatus"], "taller": o["taller"],
             "ciudad": o["ciudad"], "ticket": o["ticket"], "dias": o["dias"]} for o in abiertas[:n]]


def _reciente(ordenes: list[dict], hoy: dt.date, dias: int) -> list[dict]:
    desde = hoy - dt.timedelta(days=dias - 1)
    return [o for o in _vigentes(ordenes) if desde <= o["ing"] <= hoy]


def _ranking(ordenes: list[dict], clave: str, hoy: dt.date, cfg: Config, n: int) -> list[dict]:
    recientes = _reciente(ordenes, hoy, cfg.ventana_reciente_dias)
    por = defaultdict(list)
    for o in recientes:
        por[o[clave]].append(o)
    abiertas_hoy = Counter(o[clave] for o in ordenes if o["abierta"])
    filas = [{"nombre": k, "ordenes": len(v), "abiertas": abiertas_hoy[k], "dias": _prom(_dias_cerradas(v))}
             for k, v in por.items()]
    filas.sort(key=lambda f: (-f["ordenes"], f["nombre"]))
    return filas[:n]


def carga_talleres(ordenes, hoy, cfg, n=None):
    return _ranking(ordenes, "taller", hoy, cfg, n or cfg.filas_tabla)


def por_ciudad(ordenes, hoy, cfg, n=8):
    return _ranking(ordenes, "ciudad", hoy, cfg, n)


def por_grupo(ordenes, hoy, cfg, n=10):
    return _ranking(ordenes, "grupo", hoy, cfg, n)


def costo_por_mes(ordenes: list[dict], hoy: dt.date, cfg: Config) -> dict:
    """Costo registrado (Costo Total) por mes de ingreso desde `costo_desde`. Una orden abierta puede tener costo
    parcial, y las órdenes sin costo capturado no suman: es el costo registrado, no el costo real del mes."""
    meses = []
    cursor = dt.date(int(cfg.costo_desde[:4]), int(cfg.costo_desde[5:7]), 1)
    while cursor <= hoy:
        meses.append(cursor)
        cursor = (cursor.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    claves = [_mes(m) for m in meses]
    suma = defaultdict(lambda: defaultdict(float))
    con_costo = Counter()
    for o in _vigentes(ordenes):
        m = _mes(o["ing"])
        if m in claves and o["costo"]:
            suma[m][o["familia"]] += o["costo"]
            con_costo[m] += 1
    familias = [f for f in FAMILIAS if any(suma[m][f] for m in claves)]
    return {"meses": [f"{MESES[m.month - 1]} {str(m.year)[2:]}" for m in meses],
            "series": {f: [round(suma[m][f]) for m in claves] for f in familias},
            "total": [round(sum(suma[m].values())) for m in claves],
            "ordenes_con_costo": [con_costo[m] for m in claves],
            "promedio_orden": [round(sum(suma[m].values()) / con_costo[m]) if con_costo[m] else None for m in claves]}


def mix_ticket(ordenes: list[dict], hoy: dt.date) -> dict:
    """Mes en curso contra el mismo tramo (hasta el mismo día) del mes anterior, para comparar lo comparable."""
    actual, anterior = _mes(hoy), _mes(_mes_anterior(hoy))
    cuenta = {actual: Counter(), anterior: Counter()}
    for o in _vigentes(ordenes):
        m = _mes(o["ing"])
        if m in cuenta and o["ing"].day <= hoy.day:
            cuenta[m][o["ticket"]] += 1
    tickets = sorted(set(cuenta[actual]) | set(cuenta[anterior]), key=lambda t: -(cuenta[actual][t] + cuenta[anterior][t]))
    return {"tickets": tickets, "actual": [cuenta[actual][t] for t in tickets], "anterior": [cuenta[anterior][t] for t in tickets],
            "mes_actual": MESES_LARGO[hoy.month - 1], "mes_anterior": MESES_LARGO[_mes_anterior(hoy).month - 1]}


# ---------------------------------------------------------------- resumen

def _delta(actual, previo):
    if actual is None or previo in (None, 0):
        return None
    return round((actual - previo) / previo * 100, 1)


def resumen(ordenes: list[dict], hoy: dt.date, cfg: Config) -> dict:
    vig = _vigentes(ordenes)
    mes_a, mes_p = _mes(hoy), _mes(_mes_anterior(hoy))
    ult_dia_previo = min(hoy.day, (hoy.replace(day=1) - dt.timedelta(days=1)).day)
    ingresos_mes = [o for o in vig if _mes(o["ing"]) == mes_a]
    ingresos_prev_mismo_dia = [o for o in vig if _mes(o["ing"]) == mes_p and o["ing"].day <= ult_dia_previo]
    prev_completo = [o for o in vig if _mes(o["ing"]) == mes_p]
    abiertas = [o for o in ordenes if o["abierta"]]
    dias_a, dias_p = _prom(_dias_cerradas(ingresos_mes)), _prom(_dias_cerradas(prev_completo))
    corr_a = sum(1 for o in ingresos_mes if o["familia"] == "Correctivo")
    costo_mes = sum(o["costo"] for o in ingresos_mes if o["costo"])
    return {
        "abiertas": len(abiertas),
        "abiertas_antiguas": sum(1 for o in abiertas if o["dias"] > cfg.umbral_antiguedad_dias),
        "ingresos_mes": len(ingresos_mes),
        "ingresos_mes_previo_mismo_dia": len(ingresos_prev_mismo_dia),
        "ingresos_delta_pct": _delta(len(ingresos_mes), len(ingresos_prev_mismo_dia)),
        "dias_taller_mes": dias_a,
        "dias_taller_mes_previo": dias_p,
        "pct_correctivo_mes": round(corr_a / len(ingresos_mes) * 100, 1) if ingresos_mes else None,
        "costo_mes": round(costo_mes),
        "costo_disponible": mes_a >= cfg.costo_desde,
        "ordenes_cerradas_7d": sum(1 for o in vig if not o["abierta"] and o["dias"] is not None
                                   and o["ing"] + dt.timedelta(days=o["dias"]) >= hoy - dt.timedelta(days=6)),
    }


# ---------------------------------------------------------------- proyector de mantenimientos

IDX = {"grupo": 1, "placa": 2, "estatus": 3, "ubicacion": 6, "km_regla": 8, "km_recorridos": 10, "pct": 11, "sig": 12}
_ESTATUS_HTML = re.compile(r">([^<]+)<")


def _estatus_orden(celda) -> str:
    texto = str(celda or "")
    m = _ESTATUS_HTML.search(texto)
    return (m.group(1) if m else texto).strip().upper()


def proyector(filas: list[list], cfg: Config, n: int | None = None) -> dict:
    """Resumen del proyector (una fila por placa con regla de mantenimiento). `Fecha Sig. Mtto` es VENCIDO cuando el
    % de vencimiento llega a 100, una fecha cuando falta menos de un mes, y MAYOR A 1 MES o KMS EN 0 en los demás casos."""
    n = n or cfg.filas_tabla
    filas = [f for f in filas if len(f) > IDX["sig"]]
    cat = Counter()
    for f in filas:
        sig = str(f[IDX["sig"]]).strip().upper()
        cat["vencidas" if sig == "VENCIDO" else "mayor_1_mes" if sig == "MAYOR A 1 MES"
            else "kms_en_cero" if sig == "KMS EN 0" else "menos_1_mes"] += 1
    total = len(filas)
    vencidas = [f for f in filas if str(f[IDX["sig"]]).strip().upper() == "VENCIDO"]
    por_grupo = Counter(str(f[IDX["grupo"]]) for f in vencidas)

    def pct(f):
        return _numero(f[IDX["pct"]]) or 0.0

    peores = sorted(vencidas, key=lambda f: -pct(f))[:n]
    estatus = Counter(_estatus_orden(f[IDX["estatus"]]) for f in filas if str(f[IDX["estatus"]]).strip())
    return {
        "total": total, **{k: cat[k] for k in ("vencidas", "menos_1_mes", "mayor_1_mes", "kms_en_cero")},
        "pct_vencidas": round(cat["vencidas"] / total * 100, 2) if total else None,
        "vencidas_por_grupo": [{"grupo": g, "unidades": c} for g, c in sorted(por_grupo.items(), key=lambda x: (-x[1], x[0]))[:10]],
        "peores": [{"placa": str(f[IDX["placa"]]), "grupo": str(f[IDX["grupo"]]), "pct": round(pct(f), 1),
                    "km_recorridos": round(_numero(f[IDX["km_recorridos"]]) or 0), "km_regla": round(_numero(f[IDX["km_regla"]]) or 0),
                    "ubicacion": str(f[IDX["ubicacion"]])} for f in peores],
        "con_orden_abierta": dict(estatus),
    }


def serie_vencimiento(serie: dict[dt.date, float], hoy: dt.date, cfg: Config, dias: int = 180) -> dict:
    """% de vencimiento histórico que publica Maxinet (cada día se publica a la mañana siguiente)."""
    desde = hoy - dt.timedelta(days=dias)
    puntos = sorted((f, v) for f, v in serie.items() if f >= desde)
    ultimo = puntos[-1] if puntos else None
    previo = puntos[-2] if len(puntos) > 1 else None
    return {"fechas": [f.isoformat() for f, _ in puntos], "valores": [round(v, 2) for _, v in puntos],
            "meta": cfg.meta_vencimiento_pct,
            "ultimo": {"fecha": ultimo[0].isoformat(), "valor": round(ultimo[1], 2)} if ultimo else None,
            "previo": {"fecha": previo[0].isoformat(), "valor": round(previo[1], 2)} if previo else None}


# ---------------------------------------------------------------- todo junto

def construir_datos(valores_ordenes: list[list], filas_proyector: list[list], serie: dict, hoy: dt.date,
                    cfg: Config, generado: dt.datetime) -> dict:
    ordenes = normalizar(filas_a_dicts(valores_ordenes), hoy)
    if not ordenes:
        raise ValueError("No quedó ninguna orden válida; el dashboard no se genera sin datos")
    datos = {
        "meta": {"fecha": hoy.isoformat(), "fechaLabel": f"{hoy.day} {MESES[hoy.month - 1].lower()} {hoy.year}",
                 "generado": generado.strftime("%Y-%m-%d %H:%M"), "ordenes": len(ordenes)},
        "config": {"umbralAntiguedad": cfg.umbral_antiguedad_dias, "metaVencimiento": cfg.meta_vencimiento_pct,
                   "costoDesde": cfg.costo_desde, "diapositivaMs": cfg.diapositiva_ms,
                   "modoInicial": cfg.modo_inicial, "revisarVersionMin": cfg.revisar_version_min, "ventanaReciente": cfg.ventana_reciente_dias,
                   "horizonteDemanda": cfg.horizonte_demanda_dias},
        "resumen": resumen(ordenes, hoy, cfg),
        "ingresos": ingresos_por_mes(ordenes, hoy),
        "diasTaller": dias_por_mes(ordenes, hoy),
        "abiertasEstatus": abiertas_por_estatus(ordenes),
        "antiguedad": antiguedad_abiertas(ordenes, cfg.umbral_antiguedad_dias),
        "abiertasAntiguas": abiertas_antiguas(ordenes, cfg.filas_tabla),
        "talleres": carga_talleres(ordenes, hoy, cfg),
        "ciudades": por_ciudad(ordenes, hoy, cfg),
        "grupos": por_grupo(ordenes, hoy, cfg),
        "costos": costo_por_mes(ordenes, hoy, cfg),
        "tickets": mix_ticket(ordenes, hoy),
        "proyector": proyector(filas_proyector, cfg),
        "vencimiento": serie_vencimiento(serie, hoy, cfg),
        "ticketsDelta": delta_tickets(mix_ticket(ordenes, hoy)),
        "pctCorrectivo": pct_correctivo_por_mes(ordenes, hoy),
        "mismoDia": mismo_dia_por_mes(ordenes, hoy),
        "histograma": histograma_dias(ordenes, hoy, cfg),
        "calendario": calendario_ingresos(ordenes, hoy),
        "costoFamilia": costo_promedio_familia(ordenes, hoy, cfg),
        "demanda": demanda_proyectada(filas_proyector, hoy, cfg),
        "sparks": {"ingresos30": ingresos_diarios(ordenes, hoy), "diasSemanal": dias_por_semana(ordenes, hoy)},
    }
    datos["insights"] = insights.generar(ordenes, datos, cfg)
    return datos


# ---------------------------------------------------------------- vistas de desempeño (diseño v2)

def ingresos_diarios(ordenes: list[dict], hoy: dt.date, dias: int = 30) -> dict:
    """Ingresos por día de los últimos `dias` días (para la minigráfica del resumen), con los correctivos aparte."""
    fechas = [hoy - dt.timedelta(days=n) for n in range(dias - 1, -1, -1)]
    total, corr = Counter(), Counter()
    for o in _vigentes(ordenes):
        total[o["ing"]] += 1
        corr[o["ing"]] += o["familia"] == "Correctivo"
    return {"fechas": [f.isoformat() for f in fechas], "total": [total[f] for f in fechas], "correctivo": [corr[f] for f in fechas]}


def _meses_del_anio(hoy: dt.date) -> list[int]:
    return list(range(1, hoy.month + 1))


def pct_correctivo_por_mes(ordenes: list[dict], hoy: dt.date) -> dict:
    meses = _meses_del_anio(hoy)
    tot, cor = Counter(), Counter()
    for o in _vigentes(ordenes):
        if o["ing"].year == hoy.year:
            tot[o["ing"].month] += 1
            cor[o["ing"].month] += o["familia"] == "Correctivo"
    return {"meses": [MESES[m - 1] for m in meses],
            "valores": [round(cor[m] / tot[m] * 100, 1) if tot[m] else None for m in meses]}


def mismo_dia_por_mes(ordenes: list[dict], hoy: dt.date) -> dict:
    """% de las órdenes cerradas que se resolvieron el mismo día de su ingreso, por mes de ingreso."""
    meses = _meses_del_anio(hoy)
    tot, hoy0 = Counter(), Counter()
    for o in _vigentes(ordenes):
        if o["ing"].year == hoy.year and not o["abierta"] and o["dias"] is not None:
            tot[o["ing"].month] += 1
            hoy0[o["ing"].month] += o["dias"] < 1
    valores = [round(hoy0[m] / tot[m] * 100, 1) if tot[m] else None for m in meses]
    return {"meses": [MESES[m - 1] for m in meses], "valores": valores, "actual": valores[-1] if valores else None}


CUBETAS_DIAS = [("Mismo día", 0, 0), ("1 día", 1, 1), ("2 a 3 días", 2, 3), ("4 a 7 días", 4, 7), ("8 a 15 días", 8, 15),
                ("Más de 15 días", 16, 10 ** 6)]


def histograma_dias(ordenes: list[dict], hoy: dt.date, cfg: Config) -> dict:
    """Distribución de los días en taller de las órdenes cerradas que ingresaron en la ventana de desempeño."""
    desde = hoy - dt.timedelta(days=cfg.ventana_desempeno_dias - 1)
    dias = [o["dias"] for o in _vigentes(ordenes) if not o["abierta"] and o["dias"] is not None and desde <= o["ing"] <= hoy]
    total = len(dias)
    return {"ventana": cfg.ventana_desempeno_dias, "total": total,
            "cubetas": [{"rango": n, "ordenes": (c := sum(1 for d in dias if lo <= d < hi + 1)),
                         "pct": round(c / total * 100, 1) if total else None} for n, lo, hi in CUBETAS_DIAS]}


def calendario_ingresos(ordenes: list[dict], hoy: dt.date, semanas: int = 12) -> dict:
    """Mapa de calor de ingresos: filas lunes a domingo, columnas las últimas `semanas` semanas (la actual al final)."""
    lunes_actual = hoy - dt.timedelta(days=hoy.weekday())
    inicios = [lunes_actual - dt.timedelta(weeks=n) for n in range(semanas - 1, -1, -1)]
    cuenta = Counter(o["ing"] for o in _vigentes(ordenes))
    celdas = [[None if (i + dt.timedelta(days=d)) > hoy else cuenta[i + dt.timedelta(days=d)] for i in inicios] for d in range(7)]
    maximo = max((c for fila in celdas for c in fila if c is not None), default=0)
    return {"dias": ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"], "semanas": [f"{i.day} {MESES[i.month - 1].lower()}" for i in inicios],
            "celdas": celdas, "maximo": maximo}


def dias_por_semana(ordenes: list[dict], hoy: dt.date, semanas: int = 12) -> list[float]:
    """Promedio semanal de días en taller (órdenes cerradas, por semana de ingreso); sólo semanas con datos."""
    lunes_actual = hoy - dt.timedelta(days=hoy.weekday())
    por = defaultdict(list)
    for o in _vigentes(ordenes):
        if not o["abierta"] and o["dias"] is not None:
            por[o["ing"] - dt.timedelta(days=o["ing"].weekday())].append(o["dias"])
    return [v for v in (_prom(por[lunes_actual - dt.timedelta(weeks=n)]) for n in range(semanas - 1, -1, -1)) if v is not None]


def costo_promedio_familia(ordenes: list[dict], hoy: dt.date, cfg: Config) -> list[dict]:
    desde = hoy - dt.timedelta(days=cfg.ventana_desempeno_dias - 1)
    por = defaultdict(list)
    for o in _vigentes(ordenes):
        if o["costo"] and desde <= o["ing"] <= hoy and _mes(o["ing"]) >= cfg.costo_desde:
            por[o["familia"]].append(o["costo"])
    filas = [{"nombre": f, "promedio": round(sum(v) / len(v)), "ordenes": len(v)} for f, v in por.items() if len(v) >= cfg.minimo_ordenes_costo]
    return sorted(filas, key=lambda x: -x["promedio"])


def delta_tickets(mix: dict) -> list[dict]:
    return [{"ticket": t, "actual": a, "anterior": p, "delta_pct": _delta(a, p)} for t, a, p in zip(mix["tickets"], mix["actual"], mix["anterior"])]


def demanda_proyectada(filas: list[list], hoy: dt.date, cfg: Config) -> dict:
    """Unidades que llegan a su mantenimiento por kilometraje en las próximas semanas. Sólo `Fecha Sig. Mtto` trae fecha
    cuando falta menos de un mes; `Fecha Prox. Mtto` es una fecha por tiempo y no sirve para proyectar demanda."""
    semanas = -(-cfg.horizonte_demanda_dias // 7)
    cuenta = Counter()
    for f in filas:
        if len(f) <= IDX["sig"]:
            continue
        fecha = _fecha(f[IDX["sig"]])
        if fecha is None:
            continue
        s = max((fecha - hoy).days, 0) // 7
        if s < semanas:
            cuenta[s] += 1
    etiquetas = []
    for s in range(semanas):
        a, b = hoy + dt.timedelta(days=7 * s), hoy + dt.timedelta(days=7 * s + 6)
        etiquetas.append(f"{a.day}–{b.day} {MESES[b.month - 1].lower()}" if a.month == b.month else f"{a.day} {MESES[a.month - 1].lower()}–{b.day} {MESES[b.month - 1].lower()}")
    return {"semanas": [{"etiqueta": etiquetas[s], "unidades": cuenta[s]} for s in range(semanas)], "total": sum(cuenta.values())}
