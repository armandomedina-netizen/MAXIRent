"""Parámetros de los agentes. Todo se puede cambiar con un JSON (CALIDAD_CONFIG_JSON o --config) sin tocar la lógica."""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field, fields

# "exige" bloquea la jugada; "conviene" sólo la marca con reservas.
JUGADAS = (
    {"id": "optimizar_pauta", "nombre": "Optimizar la pauta por renta real y no por lead",
     "exige": ("leads_cp.al_dia", "leads_cp.anuncio", "leads_cp.cierre_con_reserva", "atribucion.cierre_registrado"),
     "conviene": ("leads_cp.contacto_real", "leads_cp.calificacion", "leads_lp.clic")},
    {"id": "red_aliados", "nombre": "Convertir la demanda fuera de plaza con una red de aliados",
     "exige": ("leads_cp.al_dia", "leads_lp.al_dia", "leads_cp.telefono", "leads_cp.plaza_pedida"), "conviene": ("leads_lp.origen", "leads_cp.calificacion")},
    {"id": "segunda_renta", "nombre": "Programa de segunda renta en 90 días",
     "exige": ("clientes_nuevos.al_dia", "clientes_nuevos.id", "clientes_nuevos.llave_unica", "entregas.cliente", "entregas.llave_unica", "identidad.catalogo"),
     "conviene": ("clientes_nuevos.importe", "encuestas.segmento")},
    {"id": "recuperar_clientes", "nombre": "Recuperar clientes frecuentes que dejaron de rentar",
     "exige": ("abandono.contacto", "abandono.llave_unica", "entregas.al_dia"), "conviene": ("abandono.etiqueta", "abandono.correo")},
    {"id": "crecer_cuentas_lp", "nombre": "Renovar y diversificar cuentas de Largo Plazo por rentabilidad",
     "exige": ("rentas_lp.llave_unica", "rentas_lp.tarifa", "rentas_lp.segmento", "rentas_lp.roa_por_vencer"), "conviene": ("rentas_lp.roa", "mtto.costo", "leads_lp.giro")},
    {"id": "garantia_continuidad", "nombre": "Prometer y publicar disponibilidad de la flota",
     "exige": ("flota.al_dia", "flota.llave_unica", "flota.telemetria", "mtto.al_dia", "mtto.fechas", "bitacora.motivo"), "conviene": ("mtto.costo",)},
)


@dataclass(frozen=True)
class Config:
    ventana_atribucion_dias: int = 30
    minutos_respuesta_rapida: int = 30
    hora_abre: int = 9
    hora_cierra: int = 18
    # Grupos más chicos que esto no se comparan entre sí.
    muestra_minima: int = 30
    cobertura_minima_encuesta: float = .30
    encuestas_desde: dt.date = dt.date(2026, 7, 1)
    recuperar_min_rentas: int = 5
    recuperar_dias: tuple[int, int] = (60, 365)
    # Un cliente está fuera de su ritmo cuando lleva sin rentar más de estas veces su intervalo habitual.
    veces_su_ritmo: float = 2.0
    # Cliente nuevo que todavía puede entrar a la prueba de segunda renta.
    segunda_renta_dias: int = 90
    # Con un lead así de reciente ya lo atiende un asesor y no entra a ninguna prueba.
    lead_reciente_dias: int = 30
    motivos_fuera_de_plaza: tuple[str, ...] = ("Busca unidad en otro estado", "Corto plazo fuera de Nuevo León", "Cliente CP Foráneo")
    minimos: dict = field(default_factory=dict)
    jugadas: tuple = JUGADAS


def cargar(crudo: str | None) -> Config:
    if not (crudo or "").strip():
        return Config()
    datos = json.loads(crudo)
    sobran = sorted(set(datos) - {f.name for f in fields(Config)})
    if sobran:
        raise ValueError(f"La configuración trae claves que no existen: {', '.join(sobran)}")
    if "encuestas_desde" in datos:
        datos["encuestas_desde"] = dt.date.fromisoformat(datos["encuestas_desde"])
    for c in ("recuperar_dias", "motivos_fuera_de_plaza", "jugadas"):
        if c in datos:
            datos[c] = tuple(datos[c])
    return Config(**datos)
