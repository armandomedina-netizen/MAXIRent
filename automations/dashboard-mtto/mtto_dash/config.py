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
    # Ventana (días) de las vistas "recientes": carga por taller, ciudad y grupo.
    ventana_reciente_dias: int = 30
    # Ventana (días) de las vistas de desempeño: distribución de días en taller y costo promedio por tipo de servicio.
    ventana_desempeno_dias: int = 90
    # Horizonte (días) de la demanda proyectada de mantenimiento (unidades que llegan a su servicio por kilometraje).
    horizonte_demanda_dias: int = 35
    # Mínimo de órdenes con costo para mostrar el costo promedio de un tipo de servicio.
    minimo_ordenes_costo: int = 5
    # Filas de las tablas de la presentación (caben sin scroll en 1920x1080).
    filas_tabla: int = 12
    # Milisegundos que dura cada diapositiva (el dashboard de oficina usa 50 000).
    diapositiva_ms: int = 50_000
    # Cada cuánto la pantalla revisa si hay una versión nueva publicada (minutos).
    revisar_version_min: int = 5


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
