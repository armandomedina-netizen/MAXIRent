import datetime as dt
import json
import logging

import gspread
import pytest

import maxinet_clientes_abandono_cp as m
from tests.fakes import HojaFalsa, Libro, fila_maxinet

I = m.IDX


def serie(texto):
    return m._serie(texto, "x")


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    for v in ("FECHA_DESDE", "FECHA_HASTA", "ANIO_ULTIMA_RENTA", "DRY_RUN", "FORZAR", "NO_RENTAS", "WORKSHEET_CLIENTES_ABANDONO_NAME"):
        monkeypatch.delenv(v, raising=False)


# ---------------------------------------------------------------- estructura
def test_hay_18_columnas_y_la_hoja_termina_en_R():
    assert len(m.COLUMNAS) == 18 and m.ULTIMA_COL == "R"
    assert m.COLUMNAS[0] == "No. Cliente" and m.COLUMNAS[2] == "Fecha registro" and m.COLUMNAS[-1] == "Email"
    assert m.COLUMNAS[5] == "Dias sin rentar" and m.COLUMNAS[6] == "Sin rentar desde"


# ---------------------------------------------------------------- tipos
def test_fecha_a_numero_de_serie():
    assert m._serie("2026-11-03", "x") == float((dt.date(2026, 11, 3) - m.BASE_SERIAL).days)


def test_una_fecha_con_otra_forma_detiene_la_corrida_sin_citar_el_valor():
    with pytest.raises(RuntimeError) as e:
        m._serie("03/11/2026", "Fecha registro")
    assert "Fecha registro" in str(e.value) and "03/11" not in str(e.value)


def test_telefonos_numero_si_son_digitos_y_texto_si_no():
    assert m._telefono("8115169750") == 8115169750 and isinstance(m._telefono("8115169750"), int)
    assert m._telefono("0123456789") == "0123456789"
    assert m._telefono("81-1516-9750") == "81-1516-9750"
    assert m._telefono("1234567890123456") == "1234567890123456"


def test_los_enteros_invalidos_detienen_la_corrida():
    with pytest.raises(RuntimeError):
        m._entero("dos", "No.Rentas")


# ---------------------------------------------------------------- normalizar
def test_normaliza_tipos_y_recorta_espacios():
    f = m.normalizar_filas([fila_maxinet(" #1 ", "2026-11-04", **{"No.Rentas": 18, "Dias sin rentar": 3, "Email": " A@B.COM ",
                                                                  "MobileNo": "2222011202", "Cliente": "FUSSION SA DE CV "})])[0]
    assert len(f) == 18
    assert f[I["No. Cliente"]] == "#1" and f[I["Email"]] == "A@B.COM" and f[I["Cliente"]] == "FUSSION SA DE CV"
    assert f[I["No.Rentas"]] == 18 and f[I["Dias sin rentar"]] == 3                 # números aunque Maxinet los mande como número
    assert f[I["Fecha registro"]] == serie("2026-11-04") and f[I["Fecha ult.renta"]] == serie("2026-11-04")
    assert f[I["MobileNo"]] == 2222011202 and f[I["TelNo"]] == "" and f[I["Sin rentar desde"]] == "-30 DIAS"


def test_los_numeros_como_texto_tambien_funcionan():
    f = m.normalizar_filas([fila_maxinet("#1", "2026-11-04", **{"No.Rentas": "2", "Dias sin rentar": "15"})])[0]
    assert f[I["No.Rentas"]] == 2 and f[I["Dias sin rentar"]] == 15


def test_none_se_trata_como_vacio():
    f = m.normalizar_filas([fila_maxinet("#1", "2026-11-04", TelNo=None, ContactFaxNo=None)])[0]
    assert f[I["TelNo"]] == "" and f[I["ContactFaxNo"]] == ""


def test_ordena_por_fecha_de_registro_y_cliente():
    filas = m.normalizar_filas([fila_maxinet("#9", "2026-11-05"), fila_maxinet("#2", "2026-11-04"),
                                fila_maxinet("#1", "2026-11-05")])
    assert [f[I["No. Cliente"]] for f in filas] == ["#2", "#1", "#9"]


def test_quita_clientes_repetidos(caplog):
    with caplog.at_level(logging.WARNING):
        filas = m.normalizar_filas([fila_maxinet("#1", "2026-11-10"), fila_maxinet("#1", "2026-11-10")])
    assert len(filas) == 1 and "repitió 1 clientes" in caplog.text


def test_un_ancho_distinto_detiene_la_corrida():
    with pytest.raises(RuntimeError, match="cambió el ancho"):
        m.normalizar_filas([fila_maxinet("#1", "2026-11-10") + ["nueva"]])


def test_un_cliente_sin_fecha_de_registro_detiene_la_corrida():
    with pytest.raises(RuntimeError, match="sin Fecha registro"):
        m.normalizar_filas([fila_maxinet("#1", "")])


def test_sin_filas_devuelve_lista_vacia():
    assert m.normalizar_filas([]) == []


# ---------------------------------------------------------------- rango de la consulta y año de ult.renta
def _fijar_hoy(monkeypatch, fecha):
    class FalsoDT(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime.combine(fecha, dt.time(8, 35), tzinfo=tz)
    monkeypatch.setattr(m.dt, "datetime", FalsoDT)


def test_la_consulta_va_del_primero_de_enero_de_2016_al_dia_de_hoy(monkeypatch):
    _fijar_hoy(monkeypatch, dt.date(2026, 12, 7))
    assert m.rango_de_consulta() == ("2016-01-01", "2026-12-07")


def test_las_fechas_manuales_cambian_el_rango(monkeypatch):
    monkeypatch.setenv("FECHA_DESDE", "2026-10-01")
    monkeypatch.setenv("FECHA_HASTA", " 2026-11-18 ")
    assert m.rango_de_consulta() == ("2026-10-01", "2026-11-18")


def test_un_rango_invertido_o_mal_escrito_detiene_la_corrida(monkeypatch):
    monkeypatch.setenv("FECHA_DESDE", "2026-12-01")
    monkeypatch.setenv("FECHA_HASTA", "2026-11-01")
    with pytest.raises(RuntimeError, match="posterior"):
        m.rango_de_consulta()
    monkeypatch.setenv("FECHA_DESDE", "01/12/2026")
    with pytest.raises(RuntimeError, match="YYYY-MM-DD"):
        m.rango_de_consulta()


def test_el_anio_de_ult_renta_es_el_de_hoy_en_cdmx(monkeypatch):
    _fijar_hoy(monkeypatch, dt.date(2026, 12, 7))
    assert m.anio_ultima_renta() == 2026
    _fijar_hoy(monkeypatch, dt.date(2027, 1, 2))
    assert m.anio_ultima_renta() == 2027


def test_el_anio_se_puede_fijar_y_se_valida(monkeypatch):
    monkeypatch.setenv("ANIO_ULTIMA_RENTA", "2025")
    assert m.anio_ultima_renta() == 2025
    monkeypatch.setenv("ANIO_ULTIMA_RENTA", "25")
    with pytest.raises(RuntimeError, match="cuatro dígitos"):
        m.anio_ultima_renta()


def test_segundo_filtro_conserva_solo_la_ult_renta_del_anio(caplog):
    caplog.set_level(logging.INFO)
    filas = [fila_maxinet("#1", "2016-03-04", **{"Fecha ult.renta": "2025-12-31"}),
             fila_maxinet("#2", "2016-03-05", **{"Fecha ult.renta": "2026-01-01"}),
             fila_maxinet("#3", "2019-07-01", **{"Fecha ult.renta": "2026-12-07"}),
             fila_maxinet("#4", "2020-01-01", **{"Fecha ult.renta": ""}),
             fila_maxinet("#5", "2026-02-01", **{"Fecha ult.renta": "2026-02-01 10:30:00"})]
    r = m.normalizar_filas(filas, 2026)
    assert [f[I["No. Cliente"]] for f in r] == ["#2", "#3", "#5"]
    assert r[2][I["Fecha ult.renta"]] == serie("2026-02-01")
    assert "se conservan 3 clientes y se descartan 2" in caplog.text
    assert [f[I["No. Cliente"]] for f in m.normalizar_filas(filas)] == ["#1", "#2", "#3", "#4", "#5"]    # sin año: sin filtro


def test_el_filtro_valida_la_forma_de_la_fecha_de_ult_renta():
    with pytest.raises(RuntimeError, match="Fecha ult.renta"):
        m.normalizar_filas([fila_maxinet("#1", "2026-02-01", **{"Fecha ult.renta": "01/02/2026"})], 2026)


# ---------------------------------------------------------------- descarga y filtro de número de rentas
class RespuestaFalsa:
    def __init__(self, cuerpo):
        self.content = cuerpo.encode("utf-8")


class SesionFalsa:
    def __init__(self, cuerpo):
        self.cuerpo, self.llamadas = cuerpo, []

    def post(self, url, data=None, timeout=None):
        self.llamadas.append((url, data))
        return RespuestaFalsa(self.cuerpo)


def test_descarga_sin_filtro_de_rentas_trae_todas(monkeypatch):
    monkeypatch.setenv("MAXINET_BASE_URL", "http://ejemplo.test/maxinetv2/")
    ses = SesionFalsa(json.dumps({"data": [fila_maxinet("#1", "2026-11-10")]}))
    filas = m.descargar_clientes(ses, "2026-11-01", "2026-11-18")
    url, datos = ses.llamadas[0]
    assert url == "http://ejemplo.test/maxinetv2/includes/reportescp/clientes-norentas-data.php"
    assert datos == {"Desde": "2026-11-01", "Hasta": "2026-11-18"}            # sin NoRentas[]: todas
    assert len(filas) == 1


def test_el_filtro_de_numero_de_rentas_se_manda_como_casillas(monkeypatch):
    monkeypatch.setenv("MAXINET_BASE_URL", "http://ejemplo.test/maxinetv2")
    monkeypatch.setenv("NO_RENTAS", " 2, 1 ,2 ")
    ses = SesionFalsa(json.dumps({"data": []}))
    m.descargar_clientes(ses, "2026-11-01", "2026-11-18")
    assert ses.llamadas[0][1]["NoRentas[]"] == ["1", "2"]


def test_un_numero_de_rentas_invalido_detiene_la_corrida(monkeypatch):
    monkeypatch.setenv("NO_RENTAS", "1,9")
    with pytest.raises(RuntimeError, match="1 a 4"):
        m.filtro_no_rentas()


def test_una_respuesta_sin_data_detiene_la_corrida(monkeypatch):
    monkeypatch.setenv("MAXINET_BASE_URL", "http://ejemplo.test/maxinetv2")
    with pytest.raises(RuntimeError, match="lista 'data'"):
        m.descargar_clientes(SesionFalsa('{"error": 1}'), "2026-11-01", "2026-11-18")


# ---------------------------------------------------------------- reemplazar el reporte
def _bloque(*especificaciones):
    return m.normalizar_filas([fila_maxinet(c, r) for c, r in especificaciones])


ANIO = 2026
VIEJAS = [("#1", "2016-05-05"), ("#2", "2020-10-20")]


def test_hoja_vacia_escribe_desde_la_fila_2():
    hoja = HojaFalsa()
    nuevas = _bloque(("#3", "2026-11-02"), ("#4", "2026-11-03"))
    r = m.reemplazar_reporte(hoja, nuevas, ANIO)
    assert (r["antes"], r["despues"]) == (0, 2)
    assert hoja.escrituras[0][0] == "A2:R3" and hoja.filas == nuevas


def test_reemplaza_todo_incluso_registros_antiguos():
    hoja = HojaFalsa(_bloque(*VIEJAS))
    nuevas = _bloque(("#1", "2016-05-05"), ("#9", "2026-11-02"))
    m.reemplazar_reporte(hoja, nuevas, ANIO)
    assert hoja.filas == nuevas


def test_los_dias_sin_rentar_se_actualizan_cada_dia():
    hoja = HojaFalsa(_bloque(("#7", "2026-11-01")))
    hoy = m.normalizar_filas([fila_maxinet("#7", "2026-11-01", **{"Dias sin rentar": 18})])
    m.reemplazar_reporte(hoja, hoy, ANIO)
    assert hoja.filas[0][I["Dias sin rentar"]] == 18


def test_es_idempotente():
    hoja = HojaFalsa(_bloque(*VIEJAS))
    nuevas = _bloque(("#7", "2026-11-01"), ("#8", "2026-11-02"))
    m.reemplazar_reporte(hoja, nuevas, ANIO)
    despues_1 = [list(f) for f in hoja.filas]
    m.reemplazar_reporte(hoja, nuevas, ANIO)
    assert hoja.filas == despues_1 and hoja.limpiezas == []


def test_si_quedan_menos_filas_limpia_lo_que_sobra():
    hoja = HojaFalsa(_bloque(("#7", "2026-11-01"), ("#8", "2026-11-02"), ("#9", "2026-11-03")))
    m.reemplazar_reporte(hoja, _bloque(("#7", "2026-11-01")), ANIO)
    assert hoja.limpiezas == ["A3:R4"]
    assert hoja.col_values(1) == ["Encabezado", "#7"]


def test_salvaguarda_del_80_por_ciento_con_el_mismo_anio():
    hoja = HojaFalsa(_bloque(*[(f"#{i}", "2026-11-02") for i in range(40)]))
    with pytest.raises(RuntimeError, match="menos del 80%"):
        m.reemplazar_reporte(hoja, _bloque(*[(f"#{i}", "2026-11-02") for i in range(10)]), ANIO)
    assert hoja.escrituras == []


def test_al_cambiar_de_anio_no_aplica_la_salvaguarda(caplog):
    caplog.set_level(logging.INFO)
    viejas = m.normalizar_filas([fila_maxinet(f"#{i}", "2026-11-02") for i in range(40)])
    hoja = HojaFalsa(viejas)
    nuevas = m.normalizar_filas([fila_maxinet("#1", "2027-01-02")])
    m.reemplazar_reporte(hoja, nuevas, 2027)
    assert hoja.filas[0] == nuevas[0] and hoja.limpiezas == ["A3:R41"]
    assert "otro año" in caplog.text


def test_forzar_omite_la_salvaguarda(monkeypatch):
    monkeypatch.setenv("FORZAR", "1")
    hoja = HojaFalsa(_bloque(*[(f"#{i}", "2026-11-02") for i in range(40)]))
    m.reemplazar_reporte(hoja, _bloque(("#1", "2026-11-02")), ANIO)
    assert hoja.escrituras


def test_encabezados_distintos_detienen_la_corrida_sin_escribir():
    hoja = HojaFalsa(encabezados=m.COLUMNAS[:-1] + ["Correo"])
    with pytest.raises(RuntimeError, match="encabezados"):
        m.reemplazar_reporte(hoja, _bloque(("#1", "2026-11-02")), ANIO)
    assert hoja.escrituras == []


def test_dry_run_no_escribe(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    hoja = HojaFalsa()
    r = m.reemplazar_reporte(hoja, _bloque(("#1", "2026-11-02")), ANIO)
    assert r["despues"] == 1 and hoja.escrituras == [] and hoja.spreadsheet.peticiones == []


def test_sin_filas_de_maxinet_no_escribe_nada():
    hoja = HojaFalsa(_bloque(*VIEJAS))
    m.reemplazar_reporte(hoja, [], ANIO)
    assert hoja.escrituras == [] and hoja.limpiezas == []


def test_da_formato_de_fecha_a_las_dos_columnas_de_fecha():
    hoja = HojaFalsa()
    m.reemplazar_reporte(hoja, _bloque(("#1", "2026-11-02")), ANIO)
    formatos = [p["repeatCell"] for p in hoja.spreadsheet.peticiones if "repeatCell" in p]
    assert sorted(f["range"]["startColumnIndex"] for f in formatos) == [2, 4]
    assert all(f["cell"]["userEnteredFormat"]["numberFormat"]["pattern"] == "yyyy-mm-dd" for f in formatos)


def test_escribe_en_tandas_cuando_hay_muchas_filas(monkeypatch):
    monkeypatch.setattr(m, "FILAS_POR_ESCRITURA", 2)
    hoja = HojaFalsa()
    m.reemplazar_reporte(hoja, _bloque(*[(f"#{i}", "2026-11-02") for i in range(5)]), ANIO)
    assert [e[0] for e in hoja.escrituras] == ["A2:R3", "A4:R5", "A6:R6"]


def test_agrega_filas_a_la_hoja_cuando_los_datos_no_caben():
    hoja = HojaFalsa()
    hoja.row_count = 3
    m.reemplazar_reporte(hoja, _bloque(*[(f"#{i}", "2026-11-02") for i in range(5)]), ANIO)
    assert hoja.filas_agregadas and hoja.row_count >= 6


# ---------------------------------------------------------------- filtro de la hoja
def _filtro(fin, criterios=None):
    return {"range": {"sheetId": 7, "startRowIndex": 0, "endRowIndex": fin, "startColumnIndex": 0, "endColumnIndex": 26},
            "criteria": criterios or {"3": {}, "5": {}}, "filterSpecs": [{"columnIndex": 3, "filterCriteria": {}}]}


def test_el_filtro_se_amplia_hasta_el_final_de_los_datos_y_conserva_sus_criterios():
    hoja = HojaFalsa(filtro=_filtro(1000, {"5": {"condition": {"type": "NUMBER_GREATER", "values": [{"userEnteredValue": "60"}]}}}))
    m.reemplazar_reporte(hoja, _bloque(*[(f"#{i}", "2026-11-02") for i in range(1500)]), ANIO)
    nuevo = next(p["setBasicFilter"]["filter"] for p in hoja.spreadsheet.peticiones if "setBasicFilter" in p)
    assert nuevo["range"]["endRowIndex"] == hoja.row_count >= 1501
    assert nuevo["criteria"]["5"]["condition"]["type"] == "NUMBER_GREATER"


def test_si_el_filtro_ya_cubre_los_datos_no_se_toca():
    hoja = HojaFalsa(filtro=_filtro(1000))
    m.reemplazar_reporte(hoja, _bloque(("#1", "2026-11-02")), ANIO)
    assert not any("setBasicFilter" in p for p in hoja.spreadsheet.peticiones)


def test_sin_filtro_no_se_crea_uno():
    hoja = HojaFalsa()
    m.reemplazar_reporte(hoja, _bloque(*[(f"#{i}", "2026-11-02") for i in range(1500)]), ANIO)
    assert not any("setBasicFilter" in p for p in hoja.spreadsheet.peticiones)


def test_validar_reporte_detecta_filas_de_menos_o_fuera_de_orden():
    hoja = HojaFalsa(_bloque(("#1", "2026-11-05"), ("#2", "2026-11-06")))
    m.validar_reporte(hoja, 2)
    with pytest.raises(RuntimeError, match="se esperaban 3"):
        m.validar_reporte(hoja, 3)
    hoja.filas.reverse()
    with pytest.raises(RuntimeError, match="orden"):
        m.validar_reporte(hoja, 2)


# ---------------------------------------------------------------- pestaña
class LibroFalso:
    def __init__(self, existentes=()):
        self.hojas = {n: object() for n in existentes}
        self.creadas = []

    def worksheet(self, nombre):
        if nombre not in self.hojas:
            raise gspread.exceptions.WorksheetNotFound(nombre)
        return self.hojas[nombre]

    def get_worksheet_by_id(self, gid):
        raise gspread.exceptions.WorksheetNotFound(str(gid))

    def worksheets(self):
        return list(self.hojas.values())

    def add_worksheet(self, title, rows, cols):
        hoja = HojaCreada()
        self.creadas.append((title, rows, cols, hoja))
        self.hojas[title] = hoja
        return hoja


class HojaCreada:
    id = 99

    def __init__(self):
        self.llamadas = []
        self.spreadsheet = Libro()

    def update(self, range_name, values, value_input_option=None):
        self.llamadas.append(("update", range_name, values, value_input_option))


def test_si_la_pestana_no_existe_se_crea_con_los_encabezados_y_el_formato():
    libro = LibroFalso()
    hoja = m.resolver_pestana(libro, "Clientes en abandono")
    assert libro.creadas[0][:3] == ("Clientes en abandono", 2000, 18)
    assert ("update", "A1:R1", [m.COLUMNAS], "RAW") in hoja.llamadas
    assert hoja.spreadsheet.peticiones


def test_el_formato_de_la_hoja_sigue_el_de_las_demas_del_tablero():
    hoja = HojaCreada()
    m.dar_formato_hoja(hoja)
    pedidos = hoja.spreadsheet.peticiones
    props = next(p["updateSheetProperties"] for p in pedidos if "updateSheetProperties" in p)
    assert props["properties"]["gridProperties"] == {"frozenRowCount": 1, "hideGridlines": True}
    enc = next(p["repeatCell"] for p in pedidos if "repeatCell" in p and p["repeatCell"]["range"].get("endRowIndex") == 1)
    assert enc["cell"]["userEnteredFormat"]["textFormat"]["bold"] and enc["cell"]["userEnteredFormat"]["horizontalAlignment"] == "CENTER"
    anchos = [p["updateDimensionProperties"] for p in pedidos if "updateDimensionProperties" in p]
    assert len(anchos) == 18 and anchos[1]["properties"]["pixelSize"] == 300
    fechas = sorted(p["repeatCell"]["range"]["startColumnIndex"] for p in pedidos
                    if "repeatCell" in p and "numberFormat" in p["repeatCell"]["cell"]["userEnteredFormat"])
    assert fechas == [2, 4]


def test_si_la_pestana_existe_no_se_crea_otra():
    libro = LibroFalso(["Clientes en abandono"])
    m.resolver_pestana(libro, "Clientes en abandono")
    assert libro.creadas == []


def test_dry_run_no_crea_la_pestana(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    libro = LibroFalso()
    assert m.resolver_pestana(libro, "Clientes en abandono") is None and libro.creadas == []


def test_un_gid_que_no_existe_falla_sin_crear_nada():
    libro = LibroFalso()
    with pytest.raises(gspread.exceptions.WorksheetNotFound, match="actualiza el gid"):
        m.resolver_pestana(libro, "123456")
    assert libro.creadas == []


def test_nombre_de_pestana_por_defecto_y_por_secret(monkeypatch):
    assert m._nombre_pestana() == "Clientes en abandono"
    monkeypatch.setenv("WORKSHEET_CLIENTES_ABANDONO_NAME", ' "1193688097" ')
    assert m._nombre_pestana() == "1193688097"
