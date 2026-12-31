import datetime as dt

import pytest

import guardia as g

AYER = dt.date(2026, 10, 25)

# Muestras reales de las corridas en seco del 26-oct-2026
NUEVOS_FALTAN_7 = """2026-10-26 12:08:46,826 INFO Datos descargados de Maxinet: 296 filas (Desde=2026-10-01, Hasta=2026-10-26)
2026-10-26 12:08:48,529 INFO Filas omitidas por ClientNo/BookingNo ya existente en el Sheet: 289
2026-10-26 12:08:48,767 INFO DRY_RUN: se agregarían 7 filas en B3206:Q3212 (no se escribió nada)
2026-10-26 12:08:49,146 INFO Validación OK: sin ClientNo ni BookingNo repetidos en el Sheet
2026-10-26 12:08:49,146 INFO Automatización completada con éxito (0 filas nuevas)"""
NUEVOS_AL_DIA = """2026-10-26 14:26:01,351 INFO Filas omitidas por ClientNo/BookingNo ya existente en el Sheet: 249
2026-10-26 14:26:01,352 INFO No hay filas nuevas que agregar.
2026-10-26 14:26:02,176 INFO Automatización completada con éxito (0 filas nuevas)"""
ENCUESTAS_FALTAN_2 = """2026-10-26 14:26:14,547 INFO DRY_RUN: se agregarían 2 encuestas en C1112:Z1113 (no se escribió nada). Primera: 2026-10-22 | Última: 2026-10-22
2026-10-26 14:26:14,548 INFO Automatización completada con éxito (0 encuestas nuevas)"""
ENTREGAS = """2026-10-26 14:26:36,071 INFO Bloque desde 2026-10-01: filas 1825 -> 1825 | altas 0, bajas 0, estatus cambiados 52 | ON HIRE 256 -> 237
2026-10-26 14:26:36,072 INFO DRY_RUN: se reescribirían A21938:P23762 (1825 filas) (no se escribió nada).
2026-10-26 14:26:36,587 INFO Automatización completada con éxito (bloque de 1825 entregas desde 2026-10-01)"""
ENTREGAS_CON_ALTAS = ENTREGAS.replace("altas 0, bajas 0", "altas 3, bajas 1")
ENTREGAS_DOS_BLOQUES = ENTREGAS + "\n2026-10-02 INFO Bloque desde 2026-09-01: filas 10 -> 12 | altas 2, bajas 0, estatus cambiados 1 | ON HIRE 1 -> 2"
FRECUENTES_AL_DIA = """2026-10-22 14:25:53,977 INFO Sin cambios: la pestaña ya refleja la semana 193 (2026-10-10) de Maxinet (769 clientes).
2026-10-22 14:25:54,643 INFO Revisión completada con éxito (semana 193, 2026-10-10)"""
FRECUENTES_CAMBIA = """2026-10-26 INFO Semana 194 descargada de Maxinet: 766 clientes
2026-10-26 INFO DRY_RUN: se reemplazarían 769 filas por 766 (no se escribió nada).
2026-10-26 INFO Revisión completada con éxito (semana 194, 2026-10-17)"""
CIERRE_AL_DIA = """2026-10-26 INFO Fecha de los datos de FLOTA CP: 2026-10-25 (1702 filas)
2026-10-26 INFO UNIDADES CP: datos del 2026-10-25 -> columna YN (ya viva) | crear columna viva: no | columnas a congelar: ninguna | filas de la foto: 32
2026-10-26 INFO Cierre diario completado con éxito"""
CIERRE_PENDIENTE = """2026-10-26 INFO Fecha de los datos de FLOTA CP: 2026-10-25 (1702 filas)
2026-10-26 INFO UNIDADES CP: datos del 2026-10-25 -> columna YN (nueva) | crear columna viva: sí | columnas a congelar: ['2026-10-22'] | filas de la foto: 32
2026-10-26 INFO Cierre diario completado con éxito"""
CIERRE_CON_ERROR = """2026-10-26 INFO Fecha de los datos de FLOTA CP: 2026-10-25 (1702 filas)
2026-10-26 ERROR UNIDADES CP: no hay foto de cierre del 2026-10-22; esa columna no se congela
2026-10-26 ERROR Cierre diario con pendientes: 1 de 3 pestañas con aviso"""


# ---------------------------------------------------------------- lectores de salida
def test_pendientes_filas():
    assert g.pendientes_filas(NUEVOS_FALTAN_7) == 7
    assert g.pendientes_filas(NUEVOS_AL_DIA) == 0
    assert g.pendientes_filas(ENCUESTAS_FALTAN_2) == 2
    assert g.pendientes_filas("2026 INFO Login en Maxinet exitoso\nTraceback ...") is None          # no terminó: no se asume que esté al día


def test_pendientes_entregas_cuenta_altas_y_bajas_pero_no_estatus():
    assert g.pendientes_entregas(ENTREGAS) == 0
    assert g.pendientes_entregas(ENTREGAS_CON_ALTAS) == 4
    assert g.pendientes_entregas(ENTREGAS_DOS_BLOQUES) == 2
    assert g.pendientes_entregas("INFO Automatización completada con éxito (x)") is None           # sin línea del bloque


def test_pendientes_frecuentes():
    assert g.pendientes_frecuentes(FRECUENTES_AL_DIA) == 0
    assert g.pendientes_frecuentes(FRECUENTES_CAMBIA) == 1
    assert g.pendientes_frecuentes("Sin cambios") is None


CIERRE_SIN_FOTO = """2026-10-26 INFO Fecha de los datos de FLOTA CP: 2026-10-25 (1702 filas)
2026-10-26 INFO UNIDADES CP: datos del 2026-10-25 -> columna YN (ya viva) | crear columna viva: no | columnas a congelar: ninguna | filas de la foto: 32
2026-10-26 WARNING UNIDADES CP: SIN FOTO DE MAXINET: 2026-10-21; ese día queda vacío y se reintenta en cada corrida mientras esté a 14 días o menos
2026-10-26 WARNING UTILIZACION POR GRUPO: SIN FOTO DE MAXINET: 2026-10-21, 2026-10-22; ese día queda vacío y se reintenta
2026-10-26 INFO Cierre diario completado con éxito"""
CIERRE_PENDIENTE_Y_SIN_FOTO = CIERRE_PENDIENTE.replace("2026-10-26 INFO Cierre diario completado", CIERRE_SIN_FOTO.splitlines()[2] + "\n2026-10-26 INFO Cierre diario completado")


def test_leer_cierre():
    assert g.leer_cierre(CIERRE_AL_DIA) == {"fecha": AYER, "pendientes": 0, "sin_foto": []}
    assert g.leer_cierre(CIERRE_PENDIENTE)["pendientes"] == 2          # columna por crear y columna por congelar
    assert g.leer_cierre(CIERRE_CON_ERROR)["pendientes"] == 2          # dos líneas ERROR
    assert g.leer_cierre("nada") == {}


# ---------------------------------------------------------------- revisar una automatización
class Ejecutor:
    """Devuelve las salidas en orden, una por llamada, y registra qué se ejecutó."""

    def __init__(self, *salidas):
        self.salidas, self.llamadas = list(salidas), []

    def __call__(self, rev):
        self.llamadas.append(rev.nombre)
        salida = self.salidas.pop(0)
        return salida if isinstance(salida, tuple) else (0, salida)


class Relanzador:
    def __init__(self, conclusion="success"):
        self.conclusion, self.llamadas = conclusion, []

    def __call__(self, workflow):
        self.llamadas.append(workflow)
        return self.conclusion


NUEVOS = g.REVISIONES[0]


def test_al_dia_no_relanza_nada():
    rel = Relanzador()
    r = g.revisar(NUEVOS, Ejecutor(NUEVOS_AL_DIA), rel)
    assert r.estado == "ok" and rel.llamadas == []


def test_si_falta_relanza_espera_y_comprueba_otra_vez():
    ej, rel = Ejecutor(NUEVOS_FALTAN_7, NUEVOS_AL_DIA), Relanzador("success")
    r = g.revisar(NUEVOS, ej, rel)
    assert r.estado == "recuperado" and rel.llamadas == ["maxinet-clientes-nuevos-cp.yml"] and len(ej.llamadas) == 2
    assert "7" in r.detalle


def test_si_tras_relanzar_aun_falta_queda_pendiente():
    r = g.revisar(NUEVOS, Ejecutor(NUEVOS_FALTAN_7, NUEVOS_FALTAN_7), Relanzador("success"))
    assert r.estado == "pendiente" and "aún falta" in r.detalle


@pytest.mark.parametrize("conclusion", ["failure", "timeout", "no disponible", "no se pudo lanzar (HTTP 403)"])
def test_si_el_relanzado_no_termina_bien_queda_pendiente_sin_volver_a_ejecutar(conclusion):
    ej = Ejecutor(NUEVOS_FALTAN_7)
    r = g.revisar(NUEVOS, ej, Relanzador(conclusion))
    assert r.estado == "pendiente" and conclusion in r.detalle and len(ej.llamadas) == 1


def test_una_salida_que_no_se_entiende_no_se_da_por_buena():
    assert g.revisar(NUEVOS, Ejecutor((1, "Traceback")), Relanzador()).estado == "no verificado"
    assert g.revisar(NUEVOS, Ejecutor((0, "salida rara sin el mensaje final")), Relanzador()).estado == "no verificado"


def test_cada_automatizacion_tiene_su_lector_y_su_workflow():
    nombres = [r.nombre for r in g.REVISIONES]
    assert nombres == ["Clientes Nuevos", "Clientes Potenciales", "Encuestas", "Entregas", "Frecuentes Activos", "MKT Leads"]
    assert all(r.workflow.endswith(".yml") and (g.RAIZ / r.directorio / r.script).exists() for r in g.REVISIONES + (g.CIERRE,))
    assert all((g.RAIZ.parent / ".github" / "workflows" / r.workflow).exists() for r in g.REVISIONES + (g.CIERRE,))


# ---------------------------------------------------------------- el Tablero
TARDE = dt.datetime(2026, 10, 26, 10, 30, tzinfo=g.ZONA)
MADRUGADA = dt.datetime(2026, 10, 26, 0, 45, tzinfo=g.ZONA)


def test_tablero_al_dia():
    out = g.revisar_tablero(AYER, Ejecutor(CIERRE_AL_DIA), Relanzador(), TARDE)
    assert [r.estado for r in out] == ["ok", "ok"]


def test_tablero_sin_los_datos_del_dia_no_se_relanza_el_cierre():
    rel = Relanzador()
    out = g.revisar_tablero(dt.date(2026, 10, 26), Ejecutor(CIERRE_AL_DIA), rel, TARDE)
    assert out[0].estado == "sin datos" and "2026-10-25" in out[0].detalle and rel.llamadas == []


def test_tablero_antes_de_la_hora_del_sync_no_es_falla(monkeypatch):
    monkeypatch.delenv("GUARDIA_HORA_DATOS_TABLERO", raising=False)
    rel = Relanzador()
    out = g.revisar_tablero(dt.date(2026, 10, 26), Ejecutor(CIERRE_AL_DIA), rel, MADRUGADA)
    assert [r.estado for r in out] == ["aún no", "aún no"] and all(r.bien for r in out) and rel.llamadas == []
    assert "00:45" in out[0].detalle and "AÚN NO" in g.resumen(out)


def test_tablero_despues_de_la_hora_sin_datos_si_falla(monkeypatch):
    monkeypatch.delenv("GUARDIA_HORA_DATOS_TABLERO", raising=False)
    out = g.revisar_tablero(dt.date(2026, 10, 26), Ejecutor(CIERRE_AL_DIA), Relanzador(), TARDE)
    assert out[0].estado == "sin datos" and not out[0].bien


def test_la_hora_del_sync_es_configurable(monkeypatch):
    monkeypatch.setenv("GUARDIA_HORA_DATOS_TABLERO", "12:00")
    assert g.hora_datos_tablero() == dt.time(12, 0)
    out = g.revisar_tablero(dt.date(2026, 10, 26), Ejecutor(CIERRE_AL_DIA), Relanzador(), TARDE)
    assert out[0].estado == "aún no"
    monkeypatch.setenv("GUARDIA_HORA_DATOS_TABLERO", "basura")
    assert g.hora_datos_tablero() == dt.time(8, 30)


def test_antes_de_la_hora_pero_con_los_datos_del_dia_se_revisa_normal():
    out = g.revisar_tablero(AYER, Ejecutor(CIERRE_AL_DIA), Relanzador(), MADRUGADA)
    assert [r.estado for r in out] == ["ok", "ok"]


def test_tablero_con_cierre_pendiente_se_relanza_y_se_recupera():
    rel = Relanzador("success")
    out = g.revisar_tablero(AYER, Ejecutor(CIERRE_PENDIENTE, CIERRE_AL_DIA), rel)
    assert [r.estado for r in out] == ["ok", "recuperado"] and rel.llamadas == ["tablero-cp-cierre-diario.yml"]


def test_tablero_con_cierre_que_sigue_pendiente():
    out = g.revisar_tablero(AYER, Ejecutor(CIERRE_PENDIENTE, CIERRE_PENDIENTE), Relanzador("success"))
    assert out[-1].estado == "pendiente"


def test_leer_cierre_reconoce_los_dias_sin_foto_de_maxinet():
    e = g.leer_cierre(CIERRE_SIN_FOTO)
    assert e["sin_foto"] == ["2026-10-21", "2026-10-22"] and e["pendientes"] == 0      # no son acciones de cierre: relanzar no las arregla


def test_tablero_con_un_dia_sin_foto_avisa_y_no_relanza_el_cierre():
    rel = Relanzador("success")
    out = g.revisar_tablero(AYER, Ejecutor(CIERRE_SIN_FOTO), rel, TARDE)
    assert [r.estado for r in out] == ["ok", "pendiente"] and rel.llamadas == []
    assert "2026-10-21" in out[-1].detalle and "Maxinet" in out[-1].detalle and not out[-1].bien


def test_tablero_cierra_lo_pendiente_y_sigue_avisando_del_dia_sin_foto():
    rel = Relanzador("success")
    out = g.revisar_tablero(AYER, Ejecutor(CIERRE_PENDIENTE_Y_SIN_FOTO, CIERRE_SIN_FOTO), rel)
    assert [r.estado for r in out] == ["ok", "pendiente"] and rel.llamadas == ["tablero-cp-cierre-diario.yml"]
    assert "se cerró lo que había" in out[-1].detalle and "2026-10-21" in out[-1].detalle


def test_tablero_con_salida_ilegible():
    assert g.revisar_tablero(AYER, Ejecutor((1, "Traceback")), Relanzador())[0].estado == "no verificado"


# ---------------------------------------------------------------- errores en pestañas
def test_errores_en_el_tablero():
    assert g.revisar_errores(lambda: {}).estado == "ok"
    r = g.revisar_errores(lambda: {"FLOTA CP": 2, "GRAFICAS": 1})
    assert r.estado == "pendiente" and "FLOTA CP: 2" in r.detalle and "GRAFICAS: 1" in r.detalle


def test_una_pestana_opcional_que_nuvia_elimino_se_anota_y_no_falla():
    r = g.revisar_errores(lambda: {"Bitácora Entregas / Recolecciones CP": g.NO_ENCONTRADA, "DETALLE": g.NO_ENCONTRADA})
    assert r.estado == "ok" and "sin encontrar (opcionales): Bitácora Entregas / Recolecciones CP, DETALLE" in r.detalle
    assert str(len(g.PESTANAS_SIN_ERRORES) - 2) in r.detalle


def test_una_pestana_critica_que_falta_si_hace_fallar():
    r = g.revisar_errores(lambda: {"UTILIZACION TODOS LOS GRUPO": g.NO_ENCONTRADA, "GRAFICAS": g.NO_ENCONTRADA})
    assert r.estado == "pendiente" and "UTILIZACION TODOS LOS GRUPO: no se encontró" in r.detalle
    assert "sin encontrar (opcionales): GRAFICAS" in r.detalle and "GRAFICAS: no se encontró" not in r.detalle


def test_una_pestana_opcional_con_celdas_con_error_si_hace_fallar():
    r = g.revisar_errores(lambda: {"DETALLE": 1})
    assert r.estado == "pendiente" and "DETALLE: 1" in r.detalle


def test_ticket_sac_ya_no_se_vigila():
    # su libro de origen se borró (#REF! en A13); la pestaña se conserva pero no debe hacer fallar a la guardia
    assert "Ticket Sac/Maxiemergencia" not in g.PESTANAS_SIN_ERRORES


def test_las_criticas_incluyen_lo_que_usan_las_automatizaciones_y_no_hay_repetidas():
    assert {"FLOTA CP", "UNIDADES CP", "UTILIZACION TODOS LOS GRUPO", "UTILIZACION POR GRUPO"} <= set(g.PESTANAS_CRITICAS)
    assert len(set(g.PESTANAS_SIN_ERRORES)) == len(g.PESTANAS_SIN_ERRORES)
    assert not set(g.PESTANAS_CRITICAS) & set(g.PESTANAS_OPCIONALES)


def test_la_bitacora_cp_no_se_vigila_ni_se_avisa_por_ella():
    """ADR 0029: la Bitácora CP sigue corriendo a su hora, pero la guardia no la revisa ni falla por sus pestañas."""
    assert not any("bitacora" in r.directorio for r in g.REVISIONES + (g.CIERRE,))
    for pestana in ("BITACORA CP", "BITACORA CP Mes Corriente"):
        assert pestana in g.PESTANAS_OPCIONALES and pestana not in g.PESTANAS_CRITICAS
    r = g.revisar_errores(lambda: {"BITACORA CP Mes Corriente": g.NO_ENCONTRADA})
    assert r.estado == "ok" and "sin encontrar (opcionales): BITACORA CP Mes Corriente" in r.detalle


# ---------------------------------------------------------------- MKT Leads (bloque del mes)
BLOQUE_AL_DIA = """2026-10-30 08:20:05,123 INFO Bloque desde 2026-10-01: filas 1994 -> 1994 | nuevas 0
2026-10-30 08:20:05,124 INFO DRY_RUN: se reescribirían A2:AN1995 (1994 filas) (no se escribió nada).
2026-10-30 08:20:05,125 INFO Automatización completada con éxito (bloque de 1994 leads desde 2026-10-01)"""
BLOQUE_FALTAN_38 = BLOQUE_AL_DIA.replace("filas 1994 -> 1994 | nuevas 0", "filas 962 -> 1000 | nuevas 38")
DOS_BLOQUES = ("2026-11-02 INFO Bloque desde 2026-10-01: filas 900 -> 905 | nuevas 5\n"
               "2026-11-02 INFO Bloque desde 2026-11-01: filas 10 -> 13 | nuevas 3\n"
               "2026-11-02 INFO Automatización completada con éxito (bloque de 918 servicios desde 2026-10-01)")


def test_el_bloque_al_dia_no_tiene_pendientes():
    assert g.pendientes_bloque(BLOQUE_AL_DIA) == 0


def test_el_bloque_cuenta_las_filas_nuevas_y_suma_los_dos_meses():
    assert g.pendientes_bloque(BLOQUE_FALTAN_38) == 38
    assert g.pendientes_bloque(DOS_BLOQUES) == 8


def test_el_bloque_sin_exito_o_sin_su_linea_no_se_da_por_bueno():
    assert g.pendientes_bloque("Traceback (most recent call last)") is None
    assert g.pendientes_bloque("2026-10-30 INFO Automatización completada con éxito (0 filas nuevas)") is None
    assert g.pendientes_bloque(BLOQUE_FALTAN_38.replace("completada con éxito", "terminada")) is None


def test_mkt_se_relanza_si_faltan_filas_y_se_recupera():
    mkt = next(r for r in g.REVISIONES if r.nombre == "MKT Leads")
    rel = Relanzador("success")
    out = g.revisar(mkt, Ejecutor(BLOQUE_FALTAN_38, BLOQUE_AL_DIA), rel)
    assert out.estado == "recuperado" and rel.llamadas == ["maxinet-mkt-leads-cp.yml"] and "faltaban 38" in out.detalle


def test_si_no_se_puede_leer_el_tablero_no_se_da_por_bueno():
    def falla():
        raise RuntimeError("cuota")
    assert g.revisar_errores(falla).estado == "no verificado"


# ---------------------------------------------------------------- resumen y código de salida
def test_resumen_y_codigo_de_salida(monkeypatch, capsys):
    ok = g.Resultado("A", "ok")
    mal = g.Resultado("B", "pendiente", "faltaban 3")
    monkeypatch.setattr(g, "revisar", lambda rev, *a, **k: ok)
    monkeypatch.setattr(g, "revisar_tablero", lambda ayer, *a, **k: [ok])
    monkeypatch.setattr(g, "revisar_errores", lambda *a, **k: ok)
    assert g.main() == 0
    monkeypatch.setattr(g, "revisar_errores", lambda *a, **k: mal)
    assert g.main() == 1
    assert "PENDIENTE" in g.resumen([ok, mal]) and "faltaban 3" in g.resumen([ok, mal])


def test_sin_token_no_se_relanza(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert g.relanzar_workflow("x.yml") == "no disponible"
    monkeypatch.setenv("GITHUB_TOKEN", "t"); monkeypatch.setenv("GITHUB_REPOSITORY", "o/r"); monkeypatch.setenv("SIN_RELANZAR", "1")
    assert g.relanzar_workflow("x.yml") == "no disponible"


# ---------------------------------------------------------------- reintentos ante 429
class _Resp:
    def __init__(self, codigo):
        self.status_code = codigo
        self.text = '{"error": {"code": %d, "message": "cuota", "status": "RESOURCE_EXHAUSTED"}}' % codigo

    def json(self):
        return {"error": {"code": self.status_code, "message": "cuota", "status": "RESOURCE_EXHAUSTED"}}


def test_con_reintentos_espera_y_reintenta_ante_429(monkeypatch):
    import gspread
    esperas, llamadas = [], []
    monkeypatch.setattr(g.time, "sleep", lambda s: esperas.append(s))

    def fn():
        llamadas.append(1)
        if len(llamadas) < 3:
            raise gspread.exceptions.APIError(_Resp(429))
        return "ok"
    assert g.con_reintentos(fn) == "ok" and esperas == [20, 40]


def test_con_reintentos_no_oculta_otros_errores(monkeypatch):
    import gspread
    monkeypatch.setattr(g.time, "sleep", lambda s: None)

    def fn():
        raise gspread.exceptions.APIError(_Resp(403))
    with pytest.raises(gspread.exceptions.APIError):
        g.con_reintentos(fn)


# ---------------------------------------------------------------- pestañas renombradas
def test_errores_acepta_el_nombre_conocido_de_una_pestana_renombrada(monkeypatch):
    class Hoja:
        def __init__(self, valores): self.valores = valores
        def get_all_values(self): return self.valores

    class Libro:
        def worksheets(self):
            out = []
            for n in g.PESTANAS_SIN_ERRORES:
                nombre = g.ALIAS_PESTANAS.get(n, (n,))[0]                      # todas con su nombre nuevo si lo tienen
                h = Hoja([["#REF!"]] if n == "DETALLE" else [["ok"]]); h.title = nombre
                out.append(h)
            return out

        def open_by_key(self, k): return self
    import gspread
    from google.oauth2 import service_account
    monkeypatch.setattr(service_account.Credentials, "from_service_account_file", lambda *a, **k: None)
    monkeypatch.setattr(gspread, "authorize", lambda c: Libro())
    monkeypatch.setattr(g.time, "sleep", lambda s: None)
    monkeypatch.setenv("GOOGLE_CREDS_PATH", "x"); monkeypatch.setenv("SPREADSHEET_ID_TABLERO_CP", "y")
    assert g.contar_errores_tablero() == {"DETALLE": 1}                         # la encontró como GRAFICOS y vio su error


def test_errores_avisa_si_una_pestana_ya_no_se_encuentra(monkeypatch):
    class Libro:
        def worksheets(self): return []
        def open_by_key(self, k): return self
    import gspread
    from google.oauth2 import service_account
    monkeypatch.setattr(service_account.Credentials, "from_service_account_file", lambda *a, **k: None)
    monkeypatch.setattr(gspread, "authorize", lambda c: Libro())
    monkeypatch.setenv("GOOGLE_CREDS_PATH", "x"); monkeypatch.setenv("SPREADSHEET_ID_TABLERO_CP", "y")
    r = g.contar_errores_tablero()
    assert len(r) == len(g.PESTANAS_SIN_ERRORES) and all("renombraron" in v for v in r.values())


# ---------------------------------------------------------------- presupuesto de tiempo (2-dic: la guardia se atoró 45 min)
def test_la_corrida_en_seco_no_pasa_del_tiempo_que_queda(monkeypatch):
    vistos = []

    class R:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(g.subprocess, "run", lambda *a, **k: vistos.append(k["timeout"]) or R())
    monkeypatch.setattr(g, "tiempo_restante", lambda: 120.0)
    assert g.ejecutar_en_seco(g.REVISIONES[0])[0] == 0
    assert vistos == [120.0]                                   # el tope del paso (900 s) se recorta a lo que queda


def test_sin_tiempo_en_el_presupuesto_no_se_corre_nada_y_queda_no_verificado(monkeypatch):
    monkeypatch.setattr(g, "tiempo_restante", lambda: 0.0)
    monkeypatch.setattr(g.subprocess, "run", lambda *a, **k: pytest.fail("no debía ejecutar nada"))
    assert g.ejecutar_en_seco(g.REVISIONES[0]) == (124, "")
    r = g.revisar(g.REVISIONES[0])
    assert r.estado == "no verificado" and "124" in r.detalle


def test_sin_tiempo_el_relanzado_no_espera(monkeypatch):
    class Resp:
        status_code = 204

    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.delenv("SIN_RELANZAR", raising=False)
    monkeypatch.setattr(g.requests, "post", lambda *a, **k: Resp())
    monkeypatch.setattr(g.requests, "get", lambda *a, **k: pytest.fail("no debía sondear"))
    monkeypatch.setattr(g, "tiempo_restante", lambda: 0.0)
    assert g.relanzar_workflow("x.yml") == "timeout"


def test_cada_paso_deja_su_duracion_en_el_log(caplog):
    caplog.set_level("INFO")
    out = g.medido("Prueba", lambda: g.Resultado("Prueba", "ok"))
    assert [r.estado for r in out] == ["ok"] and "Paso Prueba: ok" in caplog.text
