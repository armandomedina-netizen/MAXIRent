"""
Guardia de actualización: segundo corte después del matutino.

Que un workflow termine en éxito no demuestra que la información se actualizó: el 26-oct la corrida
de las 8:18 de Clientes Nuevos terminó bien con 0 filas porque Maxinet aún no publicaba el reporte.
La guardia comprueba el resultado, no la corrida:

1. Para cada automatización del Tablero CP (Clientes Nuevos, Clientes Potenciales, Encuestas, Entregas,
   Frecuentes Activos, MKT Leads y el cierre diario del Tablero) corre su modo DRY_RUN, que calcula qué le falta a
   la hoja frente a Maxinet sin escribir nada, y lee cuántas filas, columnas o semanas faltan.
2. Si falta algo, relanza el workflow de esa automatización (así se serializa con su grupo de
   concurrencia y nunca hay dos procesos agregando filas al mismo tiempo), espera a que termine y
   vuelve a comprobar.
3. Comprueba que los datos del día lleguen al Tablero (FLOTA CP trae la fecha de ayer) y que las
   pestañas clave del Tablero no tengan celdas con error. Si Nuvia elimina o renombra una pestaña que sólo
   vigilamos por cortesía (PESTANAS_OPCIONALES) se anota; si falta una de las que usan las automatizaciones
   (PESTANAS_CRITICAS) la guardia falla.

Termina con código 1 si al final algo sigue sin actualizarse o no se pudo verificar: el Vigilante de
Apps Script lo avisa por correo. No escribe en las hojas por su cuenta y no registra datos de
clientes; sólo nombres, conteos y fechas.

Variables de entorno: las de las automatizaciones de CP (MAXINET_*, GOOGLE_CREDS_PATH,
SPREADSHEET_ID_CLIENTES_NUEVOS, SPREADSHEET_ID_TABLERO_CP y los WORKSHEET_*), y GITHUB_TOKEN con permiso
actions:write más GITHUB_REPOSITORY para relanzar. Opcional: SIN_RELANZAR=1 (sólo verifica) y
GUARDIA_HORA_DATOS_TABLERO=HH:MM (hora de CDMX antes de la cual aún no se espera que FLOTA CP traiga los datos del día;
por defecto 08:30, cuando termina el sync matutino).
"""
import os
import re
import sys
import time
import logging
import subprocess
import datetime as dt
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("guardia_actualizacion")

RAIZ = Path(__file__).resolve().parents[1]
ZONA = ZoneInfo("America/Mexico_City")
TIMEOUT_SECO = 900
ESPERA_MAX_RELANZAR = 900
SONDEO_SEG = 15
# La corrida entera tiene un presupuesto de tiempo menor al timeout del workflow (45 min): cada paso recibe sólo lo que
# queda, y lo que no alcance se reporta como "no verificado" en el resumen. Así una guardia lenta (cuota de Google Sheets,
# Maxinet lento) termina con su informe en vez de que GitHub la cancele sin decir nada (2-dic: 45 min y 1 sola línea de log).
PRESUPUESTO_TOTAL_SEG = 38 * 60
# GitHub llega a retrasar el cron de respaldo hasta ~14 h (13 y 14-dic: corrió de madrugada). Antes de esta hora de CDMX el
# sync matutino aún no carga los datos del día en FLOTA CP, así que verlos atrasados no es una falla: se informa "aún no".
HORA_DATOS_TABLERO_DEFECTO = "08:30"
_INICIO = time.monotonic()
# Nuvia renombra pestañas de nuestro Tablero: se acepta el nombre de siempre o el que ya se le conoce
ALIAS_PESTANAS = {"UNIDADES CP": ("REPORTE FLOTA CP",), "DETALLE": ("GRAFICOS",)}
# Pestañas de las que dependen nuestras automatizaciones: si ya no existen o traen celdas con error, la guardia falla
PESTANAS_CRITICAS = ("FLOTA CP", "UNIDADES CP", "UTILIZACION TODOS LOS GRUPO", "UTILIZACION POR GRUPO")
# Pestañas de Nuvia que sólo se vigilan por si traen errores: si ella las elimina o renombra, se anota y no falla
PESTANAS_OPCIONALES = ("DETALLE", "GRAFICAS", "Bitácora Entregas / Recolecciones CP", "BITACORA CP", "BITACORA CP Mes Corriente")
# "Ticket Sac/Maxiemergencia" ya no se vigila (7-dic): su IMPORTRANGE perdió el libro de origen (#REF!) y la pestaña se conserva sin alimentar
PESTANAS_SIN_ERRORES = PESTANAS_CRITICAS + PESTANAS_OPCIONALES
NO_ENCONTRADA = "no se encontró la pestaña (¿la renombraron?)"
ERROR_CELDA = re.compile(r"^#(REF!|N/A|VALUE!|NAME\?|ERROR!|DIV/0!)|^Please use")


# ---------------------------------------------------------------- lectura de la salida de las corridas en seco
def _termino_bien(salida: str) -> bool:
    return bool(re.search(r"completad[ao] con éxito", salida))


def pendientes_filas(salida: str):
    """Clientes Nuevos, Clientes Potenciales y Encuestas: filas que el DRY_RUN agregaría. None si no terminó bien."""
    if not _termino_bien(salida):
        return None
    return sum(int(n) for n in re.findall(r"se agregarían (\d+)", salida))


def pendientes_entregas(salida: str):
    """Entregas: altas más bajas del bloque del mes. Los estatus cambiados no cuentan: cambian durante el día."""
    if not _termino_bien(salida):
        return None
    bloques = re.findall(r"altas (\d+), bajas (\d+)", salida)
    if not bloques:
        return None
    return sum(int(a) + int(b) for a, b in bloques)


def pendientes_bloque(salida: str):
    """MKT Leads: filas que el bloque del mes tendría de más (la línea "Bloque desde ... nuevas N"). None si no terminó bien."""
    if not _termino_bien(salida):
        return None
    bloques = re.findall(r"Bloque desde \S+: filas \d+ -> \d+ \| nuevas (\d+)", salida)
    if not bloques:
        return None
    return sum(int(n) for n in bloques)


def pendientes_frecuentes(salida: str):
    """Frecuentes Activos: 0 si la hoja ya refleja la semana más reciente de Maxinet, 1 si hay algo que reemplazar."""
    if not re.search(r"Revisión completada con éxito", salida):
        return None
    return 0 if "Sin cambios" in salida else 1


def leer_cierre(salida: str) -> dict:
    """Cierre diario del Tablero: fecha de los datos de FLOTA CP y acciones que quedarían pendientes."""
    m = re.search(r"Fecha de los datos de FLOTA CP: (\d{4}-\d{2}-\d{2})", salida)
    if not m or not re.search(r"Cierre diario (completado con éxito|con pendientes)", salida):
        return {}
    pendientes = (len(re.findall(r"crear columna viva: sí", salida)) + len(re.findall(r"columnas a congelar: \[", salida))
                  + len(re.findall(r"se rellenan \[", salida)) + len(re.findall(r" ERROR ", salida)))
    # Días que Maxinet no tiene (su servidor estuvo caído cuando generaba la foto): el cierre los omite sin fallar, pero siguen
    # faltando en las columnas por día hasta que Maxinet los regenere. No cuentan como acción de cierre (relanzar no los arregla).
    sin_foto = sorted({d for lista in re.findall(r"SIN FOTO DE MAXINET: ([^;]+);", salida)
                       for d in re.findall(r"\d{4}-\d{2}-\d{2}", lista)})
    return {"fecha": dt.date.fromisoformat(m[1]), "pendientes": pendientes, "sin_foto": sin_foto}


# ---------------------------------------------------------------- qué se revisa
@dataclass(frozen=True)
class Revision:
    nombre: str
    directorio: str
    script: str
    workflow: str
    leer: object          # función salida -> pendientes (int) o None si no se pudo verificar


REVISIONES = (
    Revision("Clientes Nuevos", "maxinet-clientes-nuevos-cp", "maxinet_clientes_nuevos_cp.py", "maxinet-clientes-nuevos-cp.yml", pendientes_filas),
    Revision("Clientes Potenciales", "maxinet-clientes-potenciales-cp", "maxinet_clientes_potenciales_cp.py", "maxinet-clientes-potenciales-cp.yml", pendientes_filas),
    Revision("Encuestas", "maxinet-encuestas-cp", "maxinet_encuestas_cp.py", "maxinet-encuestas-cp.yml", pendientes_filas),
    Revision("Entregas", "maxinet-entregas-cp", "maxinet_entregas_cp.py", "maxinet-entregas-cp.yml", pendientes_entregas),
    Revision("Frecuentes Activos", "maxinet-frecuentes-activos-cp", "maxinet_frecuentes_activos_cp.py", "maxinet-frecuentes-activos-cp.yml", pendientes_frecuentes),
    Revision("MKT Leads", "maxinet-mkt-leads-cp", "maxinet_mkt_leads_cp.py", "maxinet-mkt-leads-cp.yml", pendientes_bloque),
)
CIERRE = Revision("Cierre diario del Tablero", "tablero-cp-cierre-diario", "cierre_diario.py", "tablero-cp-cierre-diario.yml", None)


@dataclass
class Resultado:
    nombre: str
    estado: str           # ok | recuperado | pendiente | sin datos | no verificado | aún no
    detalle: str = ""

    @property
    def bien(self) -> bool:
        return self.estado in ("ok", "recuperado", "aún no")


# ---------------------------------------------------------------- ejecución real
def tiempo_restante() -> float:
    """Segundos que le quedan a la guardia de su presupuesto total."""
    return PRESUPUESTO_TOTAL_SEG - (time.monotonic() - _INICIO)


def ejecutar_en_seco(rev: Revision) -> tuple:
    """(código, salida) de la corrida en seco de la automatización; no escribe en ninguna hoja. El código 124 es que
    se acabó el tiempo (el del paso o el presupuesto total de la guardia)."""
    limite = min(TIMEOUT_SECO, tiempo_restante())
    if limite <= 0:
        log.warning("%s: sin tiempo en el presupuesto de la guardia; no se revisa", rev.nombre)
        return 124, ""
    try:
        r = subprocess.run([sys.executable, rev.script], cwd=RAIZ / rev.directorio, capture_output=True, text=True,
                           env={**os.environ, "DRY_RUN": "1"}, timeout=limite)
        return r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        log.warning("%s: la corrida en seco no terminó en %.0f s", rev.nombre, limite)
        return 124, ""


def relanzar_workflow(archivo: str) -> str:
    """Lanza el workflow por workflow_dispatch y espera su conclusión; success, failure, timeout o no disponible."""
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo or os.environ.get("SIN_RELANZAR"):
        return "no disponible"
    cab = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    desde = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=10)
    r = requests.post(f"https://api.github.com/repos/{repo}/actions/workflows/{archivo}/dispatches", headers=cab,
                      json={"ref": os.environ.get("GITHUB_REF_NAME") or "main"}, timeout=60)
    if r.status_code != 204:
        return f"no se pudo lanzar (HTTP {r.status_code})"
    limite = time.time() + min(ESPERA_MAX_RELANZAR, max(tiempo_restante(), 0))
    while time.time() < limite:
        time.sleep(SONDEO_SEG)
        runs = requests.get(f"https://api.github.com/repos/{repo}/actions/workflows/{archivo}/runs",
                            params={"event": "workflow_dispatch", "per_page": 10}, headers=cab, timeout=60).json().get("workflow_runs", [])
        nuevas = [x for x in runs if dt.datetime.fromisoformat(x["created_at"].replace("Z", "+00:00")) >= desde]
        if nuevas and nuevas[0]["status"] == "completed":
            return nuevas[0]["conclusion"] or "desconocida"
    return "timeout"


def con_reintentos(fn, *args, **kwargs):
    """Llama a Sheets y reintenta con espera creciente ante 429 (la cuota por minuto se comparte) o 5xx."""
    import gspread
    for n in range(6):
        try:
            return fn(*args, **kwargs)
        except gspread.exceptions.APIError as e:
            if getattr(e.response, "status_code", 0) in (429, 500, 502, 503) and n < 5:
                log.warning("Google Sheets respondió %s; reintento %d de 5 en %d s", e.response.status_code, n + 1, 20 * (n + 1))
                time.sleep(20 * (n + 1))
                continue
            raise


def contar_errores_tablero() -> dict:
    """Celdas con error por pestaña clave del Tablero CP, sólo las que tienen alguna o ya no se encuentran."""
    import gspread
    from google.oauth2 import service_account
    creds = service_account.Credentials.from_service_account_file(
        os.environ["GOOGLE_CREDS_PATH"], scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    libro = con_reintentos(gspread.authorize(creds).open_by_key, os.environ["SPREADSHEET_ID_TABLERO_CP"])
    existentes = {w.title: w for w in con_reintentos(libro.worksheets)}
    con_error = {}
    for nombre in PESTANAS_SIN_ERRORES:
        ws = next((existentes[n] for n in (nombre,) + ALIAS_PESTANAS.get(nombre, ()) if n in existentes), None)
        if ws is None:
            con_error[nombre] = NO_ENCONTRADA
            continue
        valores = con_reintentos(ws.get_all_values)
        n = sum(1 for fila in valores for x in fila if ERROR_CELDA.match(x))
        if n:
            con_error[nombre] = n
        time.sleep(1.2)
    return con_error


# ---------------------------------------------------------------- lógica de la guardia (sin red: recibe ejecutor y relanzador)
def revisar(rev: Revision, ejecutar=ejecutar_en_seco, relanzar=relanzar_workflow) -> Resultado:
    codigo, salida = ejecutar(rev)
    antes = rev.leer(salida) if codigo == 0 else None
    if antes is None:
        return Resultado(rev.nombre, "no verificado", f"la corrida en seco no terminó bien (código {codigo})")
    if antes == 0:
        return Resultado(rev.nombre, "ok")
    conclusion = relanzar(rev.workflow)
    if conclusion != "success":
        return Resultado(rev.nombre, "pendiente", f"faltaban {antes}; el relanzado terminó como: {conclusion}")
    codigo, salida = ejecutar(rev)
    despues = rev.leer(salida) if codigo == 0 else None
    if despues == 0:
        return Resultado(rev.nombre, "recuperado", f"faltaban {antes}; se relanzó y quedó al día")
    return Resultado(rev.nombre, "pendiente", f"faltaban {antes}; tras relanzar aún falta: {despues}")


def _detalle_sin_foto(dias: list) -> str:
    return (f"Maxinet no tiene la foto de flota de {', '.join(dias)}: esos días quedan vacíos en las columnas por día; "
            f"pedir a Sistemas de Maxinet que la regeneren (el cierre las llena solo en la siguiente corrida)")


def hora_datos_tablero() -> dt.time:
    """Hora de CDMX a partir de la cual se exige que FLOTA CP traiga los datos del día (configurable)."""
    texto = os.environ.get("GUARDIA_HORA_DATOS_TABLERO", HORA_DATOS_TABLERO_DEFECTO)
    try:
        return dt.time.fromisoformat(texto)
    except ValueError:
        log.warning("GUARDIA_HORA_DATOS_TABLERO=%r no es una hora HH:MM; se usa %s", texto, HORA_DATOS_TABLERO_DEFECTO)
        return dt.time.fromisoformat(HORA_DATOS_TABLERO_DEFECTO)


def revisar_tablero(ayer: dt.date, ejecutar=ejecutar_en_seco, relanzar=relanzar_workflow, ahora=None) -> list:
    """FLOTA CP con la fecha de ayer y cierre diario al día. `ahora` (hora de CDMX) sólo se pasa en las pruebas."""
    ahora = ahora or dt.datetime.now(ZONA)
    codigo, salida = ejecutar(CIERRE)
    estado = leer_cierre(salida)
    if not estado:
        return [Resultado(CIERRE.nombre, "no verificado", f"no se pudo leer la corrida en seco (código {codigo})")]
    if estado["fecha"] != ayer and ahora.time() < hora_datos_tablero():
        aviso = f"FLOTA CP trae {estado['fecha']}; son las {ahora:%H:%M} (CDMX) y el sync matutino aún no carga los datos de {ayer}"
        return [Resultado("Datos del día en el Tablero", "aún no", aviso),
                Resultado(CIERRE.nombre, "aún no", "se revisa cuando FLOTA CP tenga los datos del día (la guardia de las 10:30 lo comprueba)")]
    if estado["fecha"] != ayer:
        return [Resultado("Datos del día en el Tablero", "sin datos", f"FLOTA CP trae {estado['fecha']} y se esperaba {ayer}"),
                Resultado(CIERRE.nombre, "no verificado", "no se revisa mientras FLOTA CP no tenga los datos del día")]
    out = [Resultado("Datos del día en el Tablero", "ok", f"FLOTA CP trae {ayer}")]
    sin_foto = estado.get("sin_foto") or []
    if estado["pendientes"] == 0 and not sin_foto:
        return out + [Resultado(CIERRE.nombre, "ok")]
    if estado["pendientes"] == 0:
        return out + [Resultado(CIERRE.nombre, "pendiente", _detalle_sin_foto(sin_foto))]
    conclusion = relanzar(CIERRE.workflow)
    codigo, salida = ejecutar(CIERRE)
    despues = leer_cierre(salida)
    if conclusion == "success" and despues and despues["pendientes"] == 0:
        if despues.get("sin_foto"):
            return out + [Resultado(CIERRE.nombre, "pendiente", "se cerró lo que había; " + _detalle_sin_foto(despues["sin_foto"]))]
        return out + [Resultado(CIERRE.nombre, "recuperado", "tenía columnas por cerrar; se relanzó y quedó al día")]
    return out + [Resultado(CIERRE.nombre, "pendiente", f"relanzado: {conclusion}; pendientes: {despues.get('pendientes') if despues else '?'}")]


def revisar_errores(contar=contar_errores_tablero) -> Resultado:
    """Celdas con error en las pestañas vigiladas. Una pestaña opcional que ya no se encuentra (Nuvia la eliminó o renombró)
    sólo se anota; una crítica que falta, o cualquier pestaña con celdas con error, hace fallar la revisión."""
    try:
        con_error = contar()
    except Exception as e:                                       # hoja renombrada, cuota o permisos
        return Resultado("Errores en el Tablero", "no verificado", f"{type(e).__name__}")
    ausentes = [k for k, v in con_error.items() if v == NO_ENCONTRADA and k in PESTANAS_OPCIONALES]
    graves = {k: v for k, v in con_error.items() if k not in ausentes}
    nota = f"; sin encontrar (opcionales): {', '.join(ausentes)}" if ausentes else ""
    if graves:
        return Resultado("Errores en el Tablero", "pendiente", ", ".join(f"{k}: {v}" for k, v in graves.items()) + nota)
    return Resultado("Errores en el Tablero", "ok", f"{len(PESTANAS_SIN_ERRORES) - len(ausentes)} pestañas sin celdas con error{nota}")


def resumen(resultados: list) -> str:
    marcas = {"ok": "OK         ", "recuperado": "RECUPERADO ", "pendiente": "PENDIENTE  ", "sin datos": "SIN DATOS  ", "no verificado": "NO VERIFICADO", "aún no": "AÚN NO     "}
    return "\n".join(f"{marcas[r.estado]} {r.nombre}" + (f" — {r.detalle}" if r.detalle else "") for r in resultados)


def medido(nombre: str, fn, *args):
    """Corre un paso de la guardia y registra cuánto tardó y cómo terminó: sin esto una guardia lenta sólo deja la primera
    línea del log."""
    t0 = time.monotonic()
    out = fn(*args)
    lista = out if isinstance(out, list) else [out]
    log.info("Paso %s: %s (%.0f s; quedan %.0f s del presupuesto)", nombre, ", ".join(r.estado for r in lista),
             time.monotonic() - t0, max(tiempo_restante(), 0))
    return lista


def main() -> int:
    ayer = dt.datetime.now(ZONA).date() - dt.timedelta(days=1)
    log.info("Guardia de actualización: se espera información hasta el %s", ayer)
    resultados = []
    for r in REVISIONES:
        resultados += medido(r.nombre, revisar, r)
    resultados += medido("Tablero", revisar_tablero, ayer)
    resultados += medido("Errores en el Tablero", revisar_errores)
    texto = resumen(resultados)
    log.info("Resultado:\n%s", texto)
    ruta = os.environ.get("GITHUB_STEP_SUMMARY")
    if ruta:
        with open(ruta, "a", encoding="utf-8") as f:
            f.write(f"### Guardia de actualización (datos hasta {ayer})\n\n```\n{texto}\n```\n")
    malos = [r for r in resultados if not r.bien]
    if malos:
        log.error("La guardia encontró %d punto(s) sin actualizar o sin verificar", len(malos))
        return 1
    log.info("Todo actualizado")
    return 0


if __name__ == "__main__":
    sys.exit(main())
