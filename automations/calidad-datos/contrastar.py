"""Pide a Codex una segunda opinión sobre el último informe.

Codex recibe sólo porcentajes y conteos del JSON (ya sin datos personales), sin nombres de cuentas ni importes, en una
carpeta temporal y sin permiso de escritura. Su respuesta es una opinión: no cambia el estado de ninguna jugada.

    python contrastar.py --modelo gpt-6.2-sol
"""
from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from calidad.informe import sin_datos_personales

CARPETA = Path(__file__).resolve().parents[2] / "private" / "calidad"
ENCARGO = """Eres el revisor escéptico de una arrendadora mexicana de vehículos. Otro analista preparó el informe agregado que sigue.
Responde en español, en menos de {palabras} palabras, sin herramientas y sólo con lo que trae el informe:
1. Qué conclusión está mal sustentada o tiene otra explicación, y qué dato la resolvería.
2. Qué jugada ejecutarías primero, cuál no, y por qué.
3. Para las dos primeras: prueba de 30 días con grupo de control, tamaño de muestra razonado, indicador y condición para abandonarla.
4. Qué regla de calidad falta o tiene un mínimo mal puesto.
Distingue lo que muestra el dato de lo que tú infieres. No inventes cifras.
{extra}
INFORME
{informe}
"""


def resumen(informe: dict) -> dict:
    """Lo mínimo para opinar. La concentración y los retornos viajan como proporción, nunca en pesos."""
    return {"jugadas": informe["jugadas"], "alertas": informe["alertas"], "atribucion": informe["atribucion"], "comercial": informe["comercial"],
            "reglas_incumplidas": [{k: r[k] for k in ("id", "descripcion", "tasa", "minimo", "evaluadas", "nota")} for r in informe["reglas"] if not r["cumple"]]}


def orden(modelo: str, carpeta: str, salida: Path) -> list[str]:
    return ["codex", "exec", "--ignore-user-config", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "-C", carpeta,
            "-m", modelo, "-c", 'model_reasoning_effort="high"', "-o", str(salida), "-"]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--informe", type=Path)
    p.add_argument("--modelo", default="gpt-6.2-sol")
    p.add_argument("--extra", default="", help="texto adicional para el encargo")
    p.add_argument("--palabras", type=int, default=900)
    p.add_argument("--ver", action="store_true", help="muestra lo que se enviaría y no llama a Codex")
    a = p.parse_args()
    ruta = a.informe or max(CARPETA.glob("calidad_*.json"), default=None)
    if ruta is None:
        p.error("no hay informe: corre primero auditar.py")
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    texto = sin_datos_personales(ENCARGO.format(palabras=a.palabras, extra=a.extra, informe=json.dumps(resumen(datos), ensure_ascii=False)))
    if a.ver:
        print(texto)
        return 0
    salida = ruta.with_name(f"contraste_{datos['fecha']}.md")
    with tempfile.TemporaryDirectory() as carpeta:
        r = subprocess.run(orden(a.modelo, carpeta, salida), input=texto, text=True, capture_output=True, timeout=900)
    if r.returncode or not salida.exists():
        print("Codex no respondió:", (r.stderr or r.stdout)[-400:])
        return 1
    print(salida)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
