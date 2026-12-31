"""Piezas comunes: normalización de valores y el resultado de una regla."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

CRITICA, IMPORTANTE, MENOR = 3, 2, 1
DIMENSIONES = ("completitud", "validez", "unicidad", "consistencia", "frescura", "cobertura")
_FORMATOS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y")
_TELEFONOS_FALSOS = {"1234567890", "0123456789"}


def vacio(v) -> bool:
    return v is None or str(v).strip() == ""


def numero(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def importe(v) -> float | None:
    """Número aunque la hoja lo entregue como texto; None si no hay ninguno."""
    if numero(v):
        return float(v)
    try:
        return float(re.sub(r"[$,\s]", "", str(v)))
    except ValueError:
        return None


def fecha(v) -> dt.datetime | None:
    s = str(v or "").strip().replace("T", " ")[:19]
    for f in _FORMATOS:
        try:
            return dt.datetime.strptime(s if "%H" in f else s[:10], f)
        except ValueError:
            continue
    return None


def telefono(v) -> str:
    """Últimos 10 dígitos, o vacío si no puede ser un teléfono mexicano real."""
    d = re.sub(r"\D", "", str(int(v)) if isinstance(v, float) else str(v or ""))[-10:]
    return "" if len(d) != 10 or len(set(d)) == 1 or d in _TELEFONOS_FALSOS else d


def correo(v) -> str:
    s = str(v or "").strip().lower()
    return s if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", s) else ""


def filas(matriz: list[list], encabezado: int = 0) -> list[dict]:
    """Matriz de la hoja a diccionarios. Con encabezados repetidos manda el primero, que es el que viene del sistema."""
    if len(matriz) <= encabezado:
        return []
    nombres = [str(x).strip() for x in matriz[encabezado]]
    salida = []
    for f in matriz[encabezado + 1:]:
        if all(vacio(x) for x in f):
            continue
        r: dict = {}
        for j, n in enumerate(nombres):
            if n and n not in r:
                r[n] = f[j] if j < len(f) else ""
        salida.append(r)
    return salida


@dataclass
class Resultado:
    id: str
    fuente: str
    dimension: str
    descripcion: str
    peso: int
    minimo: float
    evaluadas: int
    correctas: int
    nota: str = ""

    @property
    def tasa(self) -> float | None:
        return self.correctas / self.evaluadas if self.evaluadas else None

    @property
    def cumple(self) -> bool:
        return self.tasa is not None and self.tasa >= self.minimo

    def dict(self) -> dict:
        return {"id": self.id, "fuente": self.fuente, "dimension": self.dimension, "descripcion": self.descripcion,
                "peso": self.peso, "minimo": self.minimo, "evaluadas": self.evaluadas, "correctas": self.correctas,
                "tasa": None if self.tasa is None else round(self.tasa, 4), "cumple": self.cumple, "nota": self.nota}


@dataclass
class Contexto:
    hoy: dt.date
    datos: dict[str, list[dict]] = field(default_factory=dict)

    def __getitem__(self, fuente: str) -> list[dict]:
        return self.datos.get(fuente, [])
