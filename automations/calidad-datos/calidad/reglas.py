"""Contrato de calidad de cada fuente: qué debe cumplir un renglón para servir a una decisión comercial.

Cada regla trae un filtro (a qué renglones aplica) y una prueba. El mínimo es el porcentaje con el que la regla se
da por cumplida; son valores iniciales y se ajustan en el JSON de configuración, no aquí.

`edad` limita la regla a renglones cuya fecha tiene entre X y Y días (negativo = futura). Las reglas de captura miran
sólo los últimos meses: muchos campos se empezaron a llenar a mitad de 2026 y esa historia ya no se puede corregir;
lo que interesa es si hoy se está capturando bien.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from dataclasses import dataclass
from typing import Callable

from .base import CRITICA, IMPORTANTE, MENOR, Contexto, Resultado, correo, fecha, importe, numero, telefono, vacio

FORMULARIOS_META = "Fanatic"
RFC_GENERICOS = {"XAXX010101000", "XEXX010101000"}
FUERA_DE_PLAZA = "Busca unidad en otro estado"
# Maxinet empezó a registrar costos en octubre de 2026 y el ROA necesita historia de renta para calcularse.
COSTOS_DESDE = dt.datetime(2026, 10, 1)
DIAS_PARA_ROA = 180
SIN_LIMITE = 100_000
_PLAZA = re.compile(
    r"cdmx|ciudad de m[eé]x|\bdf\b|edo\.? ?m[eé]x|estado de m[eé]x|toluca|aguascalientes|baja california|tijuana|mexicali|ensenada|los cabos|la paz|"
    r"campeche|chiapas|tuxtla|chihuahua|ju[aá]rez|coahuila|saltillo|torre[oó]n|monclova|colima|manzanillo|durango|guanajuato|le[oó]n|irapuato|celaya|"
    r"guerrero|acapulco|hidalgo|pachuca|jalisco|guadalajara|\bgdl\b|vallarta|michoac|morelia|morelos|cuernavaca|nayarit|tepic|oaxaca|puebla|"
    r"quer[eé]taro|\bqro\b|quintana roo|canc[uú]n|playa del carmen|tulum|san luis|\bslp\b|sinaloa|culiac|mazatl|sonora|hermosillo|obreg[oó]n|tabasco|"
    r"villahermosa|tamaulipas|reynosa|matamoros|tampico|laredo|ciudad victoria|tlaxcala|veracruz|xalapa|yucat|m[eé]rida|zacatecas", re.I)


@dataclass(frozen=True)
class Regla:
    id: str
    fuente: str
    dimension: str
    descripcion: str
    peso: int
    minimo: float
    prueba: Callable[[dict], bool]
    aplica: Callable[[dict], bool] = lambda r: True
    columnas: tuple[str, ...] = ()
    edad: tuple[str, int, int] | None = None

    def _vigente(self, r: dict, hoy: dt.date) -> bool:
        if not self.edad:
            return True
        f = fecha(r[self.edad[0]])
        return bool(f) and self.edad[1] <= (hoy - f.date()).days <= self.edad[2]

    def evaluar(self, ctx: Contexto, minimo: float | None = None) -> Resultado:
        renglones = ctx[self.fuente]
        faltan = [c for c in (*self.columnas, *(self.edad or ())[:1]) if renglones and c not in renglones[0]]
        universo = [] if faltan else [r for r in renglones if self._vigente(r, ctx.hoy) and self.aplica(r)]
        nota = f"no evaluada: faltan columnas {', '.join(faltan)}" if faltan else ("" if universo else "sin renglones que evaluar")
        return Resultado(self.id, self.fuente, self.dimension, self.descripcion, self.peso,
                         self.minimo if minimo is None else minimo, len(universo), sum(bool(self.prueba(r)) for r in universo), nota)


def _lleno(col):
    return lambda r: not vacio(r[col])


def _es(col, *valores):
    return lambda r: str(r[col]).strip() in valores


def _orden(antes, despues):
    def prueba(r):
        a, b = fecha(r[antes]), fecha(r[despues])
        return bool(a and b and a <= b)
    return prueba


def _ambas(a, b):
    return lambda r: not vacio(r[a]) and not vacio(r[b])


REGLAS: tuple[Regla, ...] = (
    Regla("leads_cp.telefono", "leads_cp", "validez", "Teléfono de 10 dígitos posible", CRITICA, .97,
          lambda r: telefono(r["Teléfono"]), columnas=("Teléfono",)),
    Regla("leads_cp.contacto_real", "leads_cp", "validez", "El lead no quedó marcado con datos falsos o incompletos", CRITICA, .90,
          lambda r: str(r["Contactado"]).strip() != "DATOS FALSOS/INCOMPLETOS", columnas=("Contactado",)),
    Regla("leads_cp.anuncio", "leads_cp", "completitud", "Los leads de formularios de Meta dicen qué anuncio los trajo", CRITICA, .95,
          _lleno("Anuncio"), _es("Base", FORMULARIOS_META), ("Anuncio", "Base"), edad=("Fecha Registro", 0, 90)),
    Regla("leads_cp.calificacion", "leads_cp", "completitud", "Un lead contactado tiene calificación", IMPORTANTE, .95,
          _lleno("Estatus"), _es("Contactado", "SI"), ("Estatus", "Contactado"), edad=("Fecha Registro", 0, 90)),
    Regla("leads_cp.motivo_no_cierre", "leads_cp", "completitud", "Un lead calificado que no cerró dice por qué", IMPORTANTE, .95,
          _lleno("Motivo No Cierre"), _es("Cierre", "NO"), ("Motivo No Cierre", "Cierre"), edad=("Fecha Registro", 0, 90)),
    Regla("leads_cp.cierre_con_reserva", "leads_cp", "consistencia", "Un cierre trae su número de reserva y su cliente", CRITICA, .98,
          _ambas("Reserva", "No.Cliente"), _es("Cierre", "SI"), ("Reserva", "No.Cliente", "Cierre")),
    Regla("leads_cp.plaza_pedida", "leads_cp", "completitud", "El lead fuera de plaza dice qué estado o ciudad pidió", CRITICA, .80,
          lambda r: _PLAZA.search(str(r["Comentarios"])), _es("Motivo No Califica", FUERA_DE_PLAZA), ("Comentarios", "Motivo No Califica")),
    Regla("clientes_nuevos.id", "clientes_nuevos", "completitud", "El alta trae número de cliente y reserva", CRITICA, .99,
          _ambas("ClientNo", "BookingNo"), columnas=("ClientNo", "BookingNo")),
    Regla("clientes_nuevos.importe", "clientes_nuevos", "validez", "La primera renta trae importe mayor a cero", IMPORTANTE, .95,
          lambda r: numero(r["SUB_TOTAL"]) and r["SUB_TOTAL"] > 0, columnas=("SUB_TOTAL",)),
    Regla("entregas.cliente", "entregas", "completitud", "La entrega trae cliente, sucursal y asesor", CRITICA, .99,
          lambda r: all(not vacio(r[c]) for c in ("# Cliente", "Sucursal", "Asesor")), columnas=("# Cliente", "Sucursal", "Asesor")),
    Regla("encuestas.escala", "encuestas", "validez", "La calificación está entre 0 y 10", CRITICA, .99,
          lambda r: numero(r["Calificación (NPS)"]) and 0 <= r["Calificación (NPS)"] <= 10, columnas=("Calificación (NPS)",)),
    Regla("encuestas.segmento", "encuestas", "completitud", "La encuesta dice si el cliente es nuevo o frecuente", IMPORTANTE, .90,
          _lleno("Tipo cliente"), columnas=("Tipo cliente",), edad=("Fecha resp.", 0, 90)),
    Regla("abandono.contacto", "abandono", "validez", "El cliente tiene un teléfono utilizable", CRITICA, .95,
          lambda r: any(telefono(r[c]) for c in ("ContactTelNo", "TelNo", "MobileNo")), columnas=("ContactTelNo", "TelNo", "MobileNo")),
    Regla("abandono.correo", "abandono", "validez", "El cliente tiene un correo con formato válido", MENOR, .90,
          lambda r: correo(r["Email"]), columnas=("Email",)),
    Regla("abandono.etiqueta", "abandono", "consistencia", "La pestaña de abandono sólo trae clientes con 30 días o más sin rentar", IMPORTANTE, .95,
          lambda r: numero(r["Dias sin rentar"]) and r["Dias sin rentar"] >= 30, columnas=("Dias sin rentar",)),
    Regla("leads_lp.origen", "leads_lp", "completitud", "El lead dice de qué formulario o canal llegó", CRITICA, .95,
          _lleno("Origen del form"), columnas=("Origen del form",), edad=("Creado", 0, 90)),
    Regla("leads_lp.clic", "leads_lp", "completitud", "Los leads de landing conservan el identificador de clic de Google", IMPORTANTE, .80,
          _lleno("gclid"), lambda r: str(r["Origen del form"]).startswith("LANDING"), ("gclid", "Origen del form"), edad=("Creado", 0, 90)),
    Regla("leads_lp.giro", "leads_lp", "completitud", "El lead calificado tiene giro", IMPORTANTE, .90,
          _lleno("Giro"), _es("Estado", "Si califica"), ("Giro", "Estado"), edad=("Creado", 0, 60)),
    Regla("leads_lp.calificado_despues", "leads_lp", "consistencia", "La fecha de calificación no es anterior a la creación", MENOR, .98,
          _orden("Creado", "Fecha calificado"), _lleno("Fecha calificado"), ("Creado", "Fecha calificado")),
    Regla("oportunidades_lp.monto", "oportunidades_lp", "completitud", "Una oportunidad ganada trae valor de acuerdo", CRITICA, .95,
          lambda r: (importe(r["Valor acuerdo"]) or 0) > 0, _es("Grupo", "Cerrado: ganado"), ("Valor acuerdo", "Grupo")),
    Regla("oportunidades_lp.lead", "oportunidades_lp", "consistencia", "La oportunidad conserva el lead del que nació", CRITICA, .90,
          _lleno("Lead"), columnas=("Lead",), edad=("Creado", 0, 90)),
    Regla("oportunidades_lp.motivo", "oportunidades_lp", "completitud", "Una venta perdida dice por qué", IMPORTANTE, .90,
          lambda r: not vacio(r["Motivo no compra"]) or not vacio(r["Motivo no venta"]), _es("Grupo", "5. No venta"),
          ("Motivo no compra", "Motivo no venta", "Grupo"), edad=("Creado", 0, 180)),
    Regla("rentas_lp.tarifa", "rentas_lp", "validez", "La unidad en renta tiene tarifa mensual mayor a cero", CRITICA, .99,
          lambda r: numero(r["MENSUAL RENT + CDW"]) and r["MENSUAL RENT + CDW"] > 0, columnas=("MENSUAL RENT + CDW",)),
    Regla("rentas_lp.segmento", "rentas_lp", "completitud", "La unidad en renta tiene giro, ejecutivo y grupo corporativo", CRITICA, .98,
          lambda r: all(not vacio(r[c]) for c in ("GIRO", "EJECUTIVO", "AGRUPADO")), columnas=("GIRO", "EJECUTIVO", "AGRUPADO")),
    Regla("rentas_lp.roa", "rentas_lp", "completitud", "La unidad con seis meses o más de contrato tiene ROA", IMPORTANTE, .90,
          lambda r: numero(r["ROA"]), columnas=("ROA",), edad=("PU Date", DIAS_PARA_ROA, SIN_LIMITE)),
    Regla("rentas_lp.roa_por_vencer", "rentas_lp", "completitud", "La unidad que vence en 90 días o menos tiene ROA", CRITICA, .90,
          lambda r: numero(r["ROA"]), columnas=("ROA",), edad=("Return Date", -90, SIN_LIMITE)),
    Regla("flota.vin", "flota", "validez", "VIN de 17 caracteres", MENOR, .99,
          lambda r: len(str(r["VIN"]).strip()) == 17, columnas=("VIN",)),
    Regla("flota.telemetria", "flota", "frescura", "La unidad rentada reporta posición al día", IMPORTANTE, .90,
          _es("Semáforo dias  s/reportar", "Verde"), lambda r: str(r["Segmento"]).startswith("EN RENTA"),
          ("Semáforo dias  s/reportar", "Segmento")),
    Regla("mtto.costo", "mtto", "completitud", "La orden cerrada desde octubre trae costo", IMPORTANTE, .80,
          lambda r: (importe(r["Costo Total"]) or 0) > 0,
          lambda r: not vacio(r["Fecha Cierre"]) and (fecha(r["Fecha Ingreso Taller"]) or dt.datetime.min) >= COSTOS_DESDE,
          ("Costo Total", "Fecha Cierre", "Fecha Ingreso Taller")),
    Regla("mtto.fechas", "mtto", "consistencia", "La entrega al cliente no es anterior al ingreso al taller", IMPORTANTE, .98,
          _orden("Fecha Ingreso Taller", "Fecha Entrega Cliente"), _lleno("Fecha Entrega Cliente"),
          ("Fecha Ingreso Taller", "Fecha Entrega Cliente")),
    Regla("bitacora.motivo", "bitacora", "completitud", "Un servicio tarde trae motivo de retraso", IMPORTANTE, .90,
          _lleno("Motivo retraso"), lambda r: str(r["Semáforo"]).strip().lower() == "rojo", ("Motivo retraso", "Semáforo")),
    Regla("facturacion.rfc", "facturacion", "validez", "La factura trae un RFC propio, no el genérico", IMPORTANTE, .90,
          lambda r: not vacio(r["R.F.C."]) and str(r["R.F.C."]).strip() not in RFC_GENERICOS, columnas=("R.F.C.",)),
    Regla("facturacion.asesor", "facturacion", "completitud", "La factura trae asesor", IMPORTANTE, .90,
          _lleno("ASESOR"), columnas=("ASESOR",)),
)

LLAVES = {"clientes_nuevos": "ClientNo", "entregas": "Reserva", "encuestas": "Reserva", "abandono": "No. Cliente",
          "leads_lp": "ID", "oportunidades_lp": "ID", "rentas_lp": "PLACA", "flota": "Placa", "mtto": "Id"}

# Columna de fecha y días de atraso tolerados. Cuenta el dato más reciente, no la hora en que corrió la automatización.
FRESCURA = {"leads_cp": ("Fecha Registro", 3), "clientes_nuevos": ("CreationDate", 3), "entregas": ("Fecha", 3),
            "encuestas": ("Fecha resp.", 4), "leads_lp": ("Creado", 4), "oportunidades_lp": ("Creado", 7),
            "flota": ("Fecha", 3), "mtto": ("Fecha Alta", 4), "facturacion": ("FECHA", 5)}


def _unicidad(ctx: Contexto, fuente: str, llave: str) -> Resultado:
    valores = [str(r.get(llave, "")).strip() for r in ctx[fuente] if not vacio(r.get(llave))]
    return Resultado(f"{fuente}.llave_unica", fuente, "unicidad", f"{llave} no se repite", CRITICA, .995, len(valores), len(Counter(valores)))


def _frescura(ctx: Contexto, fuente: str, columna: str, tolerancia: int) -> Resultado:
    fechas = [f for f in (fecha(r.get(columna)) for r in ctx[fuente]) if f and f.date() <= ctx.hoy + dt.timedelta(days=1)]
    atraso = (ctx.hoy - max(fechas).date()).days if fechas else None
    return Resultado(f"{fuente}.al_dia", fuente, "frescura", f"El dato más reciente tiene {tolerancia} días o menos", CRITICA, 1.0,
                     1 if fechas else 0, int(atraso is not None and atraso <= tolerancia),
                     "sin fechas legibles" if atraso is None else f"atraso de {max(atraso, 0)} días")


def evaluar(ctx: Contexto, minimos: dict[str, float] | None = None) -> list[Resultado]:
    minimos = minimos or {}
    salida = [g.evaluar(ctx, minimos.get(g.id)) for g in REGLAS]
    salida += [_unicidad(ctx, f, k) for f, k in LLAVES.items()]
    salida += [_frescura(ctx, f, c, t) for f, (c, t) in FRESCURA.items()]
    return salida


def calificacion(resultados: list[Resultado]) -> float | None:
    """Promedio ponderado de 0 a 100. Es un termómetro: quien autoriza una jugada son sus reglas, no este promedio."""
    utiles = [r for r in resultados if r.tasa is not None]
    peso = sum(r.peso for r in utiles)
    return round(100 * sum(r.tasa * r.peso for r in utiles) / peso, 1) if peso else None
