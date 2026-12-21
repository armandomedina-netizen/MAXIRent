"""Parámetros del dashboard. Nada de esto es un SLA: son umbrales de presentación y se pueden cambiar sin tocar
la lógica, con un JSON opcional en la variable de entorno DASH_MTTO_CONFIG_JSON (ver config.example.json)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, fields


@dataclass(frozen=True)
class Config:
    # Una orden abierta con más días que esto se marca como "antigua" (alerta del resumen y de la tabla).
    umbral_antiguedad_dias: int = 30
    # Meta de % de vencimiento de mantenimiento (línea de la gráfica). Es la misma que usa el dashboard de oficina.
    meta_vencimiento_pct: float = 4.0
    # Maxinet empezó a registrar costos hasta octubre de 2026: antes de ese mes el costo está vacío, no es cero.
    costo_desde: str = "2026-10"
    # Carga por taller, ciudad y grupo.
    ventana_reciente_dias: int = 30
    # Distribución de días en taller y costo promedio por tipo de servicio.
    ventana_desempeno_dias: int = 90
    # Unidades que llegan a su servicio por kilometraje en los próximos días.
    horizonte_demanda_dias: int = 35
    minimo_ordenes_costo: int = 5
    filas_tabla: int = 12
    # Duración de cada diapositiva en el modo pantalla; ?seg=30 en la liga la cambia sin tocar esta configuración.
    diapositiva_ms: int = 50_000
    # Modo con que abre la liga sin parámetros; ?modo=panel y ?modo=pantalla siempre mandan.
    modo_inicial: str = "panel"
    revisar_version_min: int = 5

    def __post_init__(self):
        if self.modo_inicial not in ("panel", "pantalla"):
            raise ValueError('modo_inicial debe ser "panel" o "pantalla"')
        if self.diapositiva_ms < 5_000:
            raise ValueError("diapositiva_ms no puede ser menor a 5000 (5 segundos)")


def cargar(entorno=None) -> Config:
    entorno = os.environ if entorno is None else entorno
    crudo = (entorno.get("DASH_MTTO_CONFIG_JSON") or "").strip()
    if not crudo:
        return Config()
    try:
        datos = json.loads(crudo)
    except json.JSONDecodeError as e:
        raise ValueError(f"DASH_MTTO_CONFIG_JSON no es un JSON válido: {e.msg}") from None
    validos = {f.name for f in fields(Config)}
    desconocidos = sorted(set(datos) - validos)
    if desconocidos:
        raise ValueError(f"DASH_MTTO_CONFIG_JSON trae claves que no existen: {', '.join(desconocidos)}")
    return Config(**datos)
