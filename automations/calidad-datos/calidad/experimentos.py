"""Pruebas comerciales con grupo de control: a quién incluir, cómo sortear y cómo leer el resultado.

La lista sólo lleva número de cliente, grupo y estrato. El nombre y el teléfono se consultan en el tablero, no se copian.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import math
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import NormalDist

from .agentes import _entregas_por_cliente, _id, fuera_de_ritmo
from .base import Contexto, correo, fecha, numero, telefono, vacio
from .config import Config

CONTACTO, CONTROL = "CONTACTO", "CONTROL"


@dataclass(frozen=True)
class Experimento:
    id: str
    nombre: str
    # Días que se observan después del inicio para saber si el cliente rentó.
    ventana: int
    # Diferencia más chica, en proporción, que valdría la pena operar.
    efecto_util: float
    semilla: str


EXPERIMENTOS = {e.id: e for e in (
    Experimento("recuperar_clientes", "Recuperar clientes frecuentes que dejaron de rentar", 30, .05, "maxirent-recuperar-2026"),
    Experimento("segunda_renta", "Segunda renta de clientes nuevos", 90, .07, "maxirent-segunda-2026"),
)}


# Elegibilidad

def _nombre(v) -> str:
    s = unicodedata.normalize("NFKD", str(v or "")).encode("ascii", "ignore").decode()
    return " ".join(s.upper().split())


class Exclusiones:
    """Motivos por los que a un cliente no se le escribe. Se aplica el primero que se cumpla, así la suma cuadra."""

    def __init__(self, ctx: Contexto, cfg: Config, vetados: set[str] = frozenset()):
        self.vetados = {_id(v) for v in vetados}
        self.activos = {_id(r["# Cliente Actual"]) for r in ctx["flota"] if not vacio(r.get("# Cliente Actual"))}
        self.con_reserva = {_nombre(r["Cliente Prox. Reserva"]) for r in ctx["flota"] if not vacio(r.get("Cliente Prox. Reserva"))}
        self.inconformes = {_id(r["No. Cliente"]) for r in ctx["encuestas"] if str(r["Categoría"]).strip().lower() == "detractor"}
        desde = ctx.hoy - dt.timedelta(days=cfg.lead_reciente_dias)
        recientes = [r for r in ctx["leads_cp"] if (f := fecha(r["Fecha Registro"])) and f.date() >= desde]
        self.en_gestion = ({telefono(r["Teléfono"]) for r in recientes} | {correo(r["Email"]) for r in recientes}) - {""}
        self.usos: Counter = Counter()
        for r in ctx["abandono"]:
            self.usos.update(self.contactos(r))

    @staticmethod
    def contactos(r: dict) -> set[str]:
        return ({telefono(r.get(c)) for c in ("ContactTelNo", "TelNo", "MobileNo")} | {correo(r.get("Email"))}) - {""}

    def motivo(self, r: dict) -> str | None:
        n, medios = _id(r["No. Cliente"]), self.contactos(r)
        if n in self.vetados:
            return "En la lista de no contactar"
        if n in self.activos:
            return "Tiene una unidad en renta"
        if _nombre(r["Cliente"]) in self.con_reserva:
            return "Tiene una reserva próxima"
        if n in self.inconformes:
            return "Dejó una encuesta negativa: le toca a SAC"
        if medios & self.en_gestion:
            return "Ya lo atiende un asesor por un lead reciente"
        if not any(telefono(r.get(c)) for c in ("ContactTelNo", "TelNo", "MobileNo")):
            return "Sin teléfono válido"
        if any(self.usos[m] > 1 for m in medios):
            return "Comparte teléfono o correo con otro cliente"
        return None


def _recuperar(ctx: Contexto, cfg: Config) -> dict[str, str]:
    entregas = _entregas_por_cliente(ctx)
    perdiendo = fuera_de_ritmo(entregas, ctx.hoy, cfg.recuperar_min_rentas, cfg.veces_su_ritmo)
    desde, hasta = cfg.recuperar_dias
    salida = {}
    for r in ctx["abandono"]:
        rentas, dias = r["No.Rentas"], r["Dias sin rentar"]
        if numero(rentas) and numero(dias) and rentas >= cfg.recuperar_min_rentas and desde <= dias <= hasta:
            n = _id(r["No. Cliente"])
            salida[n] = " / ".join(("fuera de ritmo" if n in perdiendo else "en su ritmo o sin historia",
                                    "10 o más rentas" if rentas >= 10 else "5 a 9 rentas", "hasta 120 días" if dias <= 120 else "más de 120 días"))
    return salida


def _primeras(ctx: Contexto) -> dict[str, dt.date]:
    """Primera entrega de los clientes que el sistema dio de alta como nuevos."""
    entregas = _entregas_por_cliente(ctx)
    nuevos = {_id(r["ClientNo"]) for r in ctx["clientes_nuevos"]}
    return {n: entregas[n][0] for n in nuevos if entregas.get(n)}


def _segunda(ctx: Contexto, cfg: Config) -> dict[str, str]:
    entregas = _entregas_por_cliente(ctx)
    salida = {}
    for n, primera in _primeras(ctx).items():
        dias = (ctx.hoy - primera).days
        if len(entregas[n]) == 1 and 0 <= dias <= cfg.segunda_renta_dias:
            salida[n] = "primera renta hace 45 días o menos" if dias <= 45 else "primera renta hace más de 45 días"
    return salida


POBLACION = {"recuperar_clientes": _recuperar, "segunda_renta": _segunda}


def elegibles(e: Experimento, ctx: Contexto, cfg: Config, vetados: set[str] = frozenset()) -> tuple[dict[str, str], dict]:
    """Clientes que entran a la prueba, con su estrato, y el embudo de por qué salieron los demás."""
    poblacion = POBLACION[e.id](ctx, cfg)
    catalogo = {_id(r["No. Cliente"]): r for r in ctx["abandono"]}
    reglas, fuera, entran = Exclusiones(ctx, cfg, vetados), Counter(), {}
    for n, estrato in poblacion.items():
        motivo = reglas.motivo(catalogo[n]) if n in catalogo else "No está en el catálogo con contacto"
        if motivo:
            fuera[motivo] += 1
        else:
            entran[n] = estrato
    return entran, {"poblacion": len(poblacion), "excluidos": dict(fuera.most_common()), "elegibles": len(entran)}


# Sorteo

def sortear(clientes: dict[str, str], semilla: str) -> list[dict]:
    """Mitad y mitad dentro de cada estrato. La misma semilla y los mismos clientes dan siempre los mismos grupos."""
    def orden(texto: str) -> str:
        return hashlib.sha256(f"{semilla}|{texto}".encode()).hexdigest()

    estratos = defaultdict(list)
    for n, estrato in clientes.items():
        estratos[estrato].append(n)
    salida = []
    for estrato, numeros in sorted(estratos.items()):
        empieza = int(orden(estrato), 16) % 2
        for i, n in enumerate(sorted(numeros, key=orden)):
            salida.append({"cliente": n, "grupo": (CONTACTO, CONTROL)[(i + empieza) % 2], "estrato": estrato})
    return sorted(salida, key=lambda x: orden(x["cliente"]))


def repartir(lista: list[dict], inicio: dt.date, dias: int) -> list[dict]:
    """Reparte los envíos en días hábiles. El control también recibe fecha, para que ambos grupos se midan en los mismos días."""
    habiles = [d for i in range(dias * 2 + 5) if (d := inicio + dt.timedelta(days=i)).weekday() < 5][:dias]
    turno: Counter = Counter()
    salida = []
    for x in lista:
        salida.append({**x, "inicio": habiles[turno[x["grupo"]] % dias].isoformat()})
        turno[x["grupo"]] += 1
    return salida


# Estadística

def _z(p: float) -> float:
    return NormalDist().inv_cdf(p)


def muestra_por_grupo(base: float, efecto: float, alfa: float = .05, potencia: float = .80) -> int:
    p2, media = base + efecto, base + efecto / 2
    a = _z(1 - alfa / 2) * math.sqrt(2 * media * (1 - media))
    b = _z(potencia) * math.sqrt(base * (1 - base) + p2 * (1 - p2))
    return math.ceil((a + b) ** 2 / efecto ** 2)


def efecto_detectable(base: float, por_grupo: int) -> float | None:
    """La mejora más chica que este tamaño de grupo alcanza a distinguir del azar."""
    return next((d / 1000 for d in range(5, int((1 - base) * 1000)) if muestra_por_grupo(base, d / 1000) <= por_grupo), None)


def _wilson(x: int, n: int, z: float) -> tuple[float, float]:
    p, c = x / n, 1 + z * z / n
    centro, medio = (p + z * z / (2 * n)) / c, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / c
    return centro - medio, centro + medio


def comparar(x1: int, n1: int, x0: int, n0: int) -> dict:
    """Diferencia entre contacto y control con su intervalo de 95 % (Newcombe)."""
    if not n1 or not n0:
        raise ValueError("Falta gente en alguno de los dos grupos")
    z, p1, p0 = _z(.975), x1 / n1, x0 / n0
    (b1, a1), (b0, a0), d = _wilson(x1, n1, z), _wilson(x0, n0, z), p1 - p0
    return {"tasa_contacto": p1, "tasa_control": p0, "diferencia": d,
            "desde": d - math.hypot(p1 - b1, a0 - p0), "hasta": d + math.hypot(a1 - p1, p0 - b0)}


def veredicto(c: dict, efecto_util: float) -> str:
    """Una mejora real pero menor a la útil no cuenta como éxito, por eso se revisa antes que FUNCIONÓ."""
    if c["hasta"] < 0:
        return "PERJUDICÓ"
    if c["hasta"] < efecto_util:
        return "NO ALCANZA LO QUE VALE LA PENA"
    return "FUNCIONÓ" if c["desde"] > 0 else "NO CONCLUYENTE"


# Referencia y lectura

def rentaron(ctx: Contexto, inicios: dict[str, dt.date], ventana: int) -> set[str]:
    """Clientes con una entrega dentro de su ventana, contada desde el inicio de su propia oleada."""
    entregas = _entregas_por_cliente(ctx)
    return {n for n, inicio in inicios.items() if any(0 <= (f - inicio).days < ventana for f in entregas.get(n, ()))}


def tasa_historica(e: Experimento, ctx: Contexto, cfg: Config) -> dict:
    """Qué habría pasado sin hacer nada: los mismos criterios, aplicados en el último corte con la ventana ya completa.

    No descuenta a quien tenía una unidad en renta ese día, porque la flota no guarda historia: la tasa real puede ser menor.
    """
    corte = ctx.hoy - dt.timedelta(days=e.ventana + 1)
    pasado = _al_corte(ctx, corte)
    grupo = set(elegibles(e, pasado, cfg)[0])
    si = rentaron(ctx, dict.fromkeys(grupo, corte), e.ventana)
    return {"corte": corte.isoformat(), "clientes": len(grupo), "rentaron": len(si), "tasa": len(si) / len(grupo) if grupo else None}


def _al_corte(ctx: Contexto, corte: dt.date) -> Contexto:
    """Reconstruye las fuentes como estaban en el corte, sin nada posterior. La flota va vacía porque sólo existe la de hoy."""
    def antes(fuente, columna):
        return [r for r in ctx[fuente] if (f := fecha(r[columna])) and f.date() < corte]

    entregas = antes("entregas", "Fecha")
    ultimas = {n: f[-1] for n, f in _entregas_por_cliente(Contexto(corte, {"entregas": entregas})).items()}
    despues = Counter(_id(r["# Cliente"]) for r in ctx["entregas"] if (f := fecha(r["Fecha"])) and f.date() >= corte)
    catalogo = [{**r, "No.Rentas": r["No.Rentas"] - despues[n], "Dias sin rentar": (corte - ultimas[n]).days}
                for r in ctx["abandono"] if (n := _id(r["No. Cliente"])) in ultimas and numero(r["No.Rentas"])]
    return Contexto(corte, {**ctx.datos, "entregas": entregas, "abandono": catalogo, "flota": [],
                            "leads_cp": antes("leads_cp", "Fecha Registro"), "encuestas": antes("encuestas", "Fecha resp.")})


def medir(e: Experimento, ctx: Contexto, lista: list[dict]) -> dict:
    """Compara a todos los sorteados, se les haya podido contactar o no. Quitar a quien no contestó inflaría el resultado."""
    inicios = {x["cliente"]: dt.date.fromisoformat(x["inicio"]) for x in lista}
    fin = max(inicios.values()) + dt.timedelta(days=e.ventana)
    ultima = max((f.date() for r in ctx["entregas"] if (f := fecha(r["Fecha"]))), default=None)
    if ctx.hoy <= fin or ultima is None or ultima < fin - dt.timedelta(days=1):
        raise ValueError(f"La ventana cierra el {fin:%Y-%m-%d} y las entregas llegan al {ultima}. Leer antes daría un resultado falso.")
    si = rentaron(ctx, inicios, e.ventana)

    def leer(parte):
        g = {k: [x["cliente"] in si for x in parte if x["grupo"] == k] for k in (CONTACTO, CONTROL)}
        return {"contacto": len(g[CONTACTO]), "control": len(g[CONTROL]), "rentaron_contacto": sum(g[CONTACTO]), "rentaron_control": sum(g[CONTROL]),
                **comparar(sum(g[CONTACTO]), len(g[CONTACTO]), sum(g[CONTROL]), len(g[CONTROL]))}

    total = leer(lista)
    por_estrato = {}
    for estrato in sorted({x["estrato"] for x in lista}):
        parte = [x for x in lista if x["estrato"] == estrato]
        if len({x["grupo"] for x in parte}) == 2:
            por_estrato[estrato] = leer(parte)
    return {**total, "veredicto": veredicto(total, e.efecto_util), "mejora_util_demostrada": total["desde"] >= e.efecto_util, "rentas_adicionales": total["diferencia"] * total["contacto"], "por_estrato": por_estrato}
