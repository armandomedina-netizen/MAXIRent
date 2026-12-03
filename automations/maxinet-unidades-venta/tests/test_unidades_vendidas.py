"""Unidades vendidas (Cerrado) acumuladas por Id: rango del mes, filtro de Maxinet y escritura sin borrar."""
import datetime as dt

import pytest

import maxinet_unidades_venta as base
import maxinet_unidades_vendidas as v
from tests.fakes import HojaFalsa, fila_reporte

DESDE, HASTA = dt.date(2026, 12, 1), dt.date(2026, 12, 10)


def _cerrada(ident, fecha="2026-12-05", **extra):
    return fila_reporte(ident, **{"Estatus A": "Cerrado", "Fecha Venta": fecha, **extra})


def _tipadas(*crudas):
    return [base.a_fila_hoja(f) for f in base.normalizar_filas(list(crudas))]


def _como_texto(fila):
    """Una fila como quedó al pegarla a mano desde el Excel de Maxinet: precios como texto con signo de pesos."""
    out = list(fila)
    for k, nombre in enumerate(base.ENCABEZADO):
        if nombre in base.DINERO and isinstance(out[k], (int, float)):
            out[k] = f"$ {out[k]:,.2f}" if out[k] >= 0 else f"-$ {-out[k]:,.2f}"
    return out


def _hoja(*filas):
    hoja = HojaFalsa([base.ENCABEZADO, *filas], titulo="Hoja 1")
    hoja.col_count = 45
    return hoja


# ------------------------------------------------------------------- rango
@pytest.mark.parametrize("hoy, desde", [
    (dt.date(2026, 12, 15), dt.date(2026, 12, 1)),
    (dt.date(2026, 12, 4), dt.date(2026, 12, 1)),
    (dt.date(2026, 12, 3), dt.date(2026, 11, 1)),
    (dt.date(2027, 1, 1), dt.date(2026, 12, 1)),
])
def test_rango_es_el_mes_corriente_y_los_primeros_3_dias_incluye_el_anterior(hoy, desde):
    assert v.rango_fechas(hoy) == (desde, hoy)


def test_desde_y_hasta_permiten_una_carga_manual(monkeypatch):
    monkeypatch.setenv("DESDE", "2026-11-01")
    monkeypatch.setenv("HASTA", "2026-11-30")
    assert v.rango_a_consultar() == (dt.date(2026, 11, 1), dt.date(2026, 11, 30))


@pytest.mark.parametrize("desde, hasta", [("01/11/2026", ""), ("2026-11-30", "2026-11-01")])
def test_un_rango_invalido_detiene_antes_de_consultar(monkeypatch, desde, hasta):
    monkeypatch.setenv("DESDE", desde)
    monkeypatch.setenv("HASTA", hasta)
    with pytest.raises(RuntimeError):
        v.rango_a_consultar()


# ----------------------------------------------------------------- Maxinet
class _Resp:
    def __init__(self, cuerpo):
        self.content = ("﻿" + __import__("json").dumps(cuerpo)).encode()


class _Sesion:
    def __init__(self, cuerpo):
        self.cuerpo, self.llamadas = cuerpo, []

    def post(self, url, data=None, timeout=None):
        self.llamadas.append((url, data))
        return _Resp(self.cuerpo)


def test_pide_estatus_cerrado_con_el_rango_en_formato_iso(monkeypatch):
    monkeypatch.setenv("MAXINET_BASE_URL", "http://maxinet.test/")
    s = _Sesion({"data": []})
    assert v.consultar_cerradas(s, DESDE, HASTA) == []
    url, data = s.llamadas[0]
    assert url == "http://maxinet.test/json/unidades-venta-all.php"
    assert data == {"Estatus": "0", "Desde": "2026-12-01", "Hasta": "2026-12-10"}


def test_respuesta_sin_data_falla(monkeypatch):
    monkeypatch.setenv("MAXINET_BASE_URL", "http://maxinet.test")
    with pytest.raises(RuntimeError):
        v.consultar_cerradas(_Sesion({"otra": 1}), DESDE, HASTA)


def test_una_unidad_no_cerrada_detiene_sin_escribir():
    limpias = base.normalizar_filas([_cerrada(1), fila_reporte(2, **{"Fecha Venta": "2026-12-05"})])
    with pytest.raises(RuntimeError, match="no están Cerradas"):
        v.validar_filtro(limpias, DESDE, HASTA)


@pytest.mark.parametrize("fecha", ["2026-11-30", "2026-12-11", None])
def test_una_fecha_de_venta_fuera_del_rango_o_vacia_detiene_sin_escribir(fecha):
    limpias = base.normalizar_filas([_cerrada(1), _cerrada(2, fecha=fecha)])
    with pytest.raises(RuntimeError, match="fuera de"):
        v.validar_filtro(limpias, DESDE, HASTA)


def test_cerradas_del_rango_pasan_el_filtro_incluidos_los_extremos():
    v.validar_filtro(base.normalizar_filas([_cerrada(1, "2026-12-01"), _cerrada(2, "2026-12-10")]), DESDE, HASTA)


# ------------------------------------------------------------------- hoja
def test_las_nuevas_se_agregan_al_final_ordenadas_por_fecha_de_venta_y_nada_se_borra():
    historico = _tipadas(_cerrada(10, "2025-03-01"), _cerrada(11, "2026-10-27"))
    hoja = _hoja(*historico)
    nuevas = _tipadas(_cerrada(31, "2026-12-08"), _cerrada(30, "2026-12-02"))
    r = v.acumular(hoja, hoja.spreadsheet, nuevas, DESDE, HASTA)
    assert (r["nuevas"], r["cambios"]) == (2, 0)
    assert [f[0] for f in hoja.celdas[1:5]] == [10, 11, 30, 31]
    assert hoja.celdas[1][:45] == historico[0] and hoja.celdas[2][:45] == historico[1]
    assert hoja.limpiezas == []


def test_una_venta_que_ya_esta_y_cambio_se_reescribe_en_su_misma_fila():
    hoja = _hoja(*_tipadas(_cerrada(10, "2025-03-01"), _cerrada(30, "2026-12-02")))
    cambiada = _tipadas(_cerrada(30, "2026-12-02", **{"Precio Final Venta": "$ 205,000.00"}))
    r = v.acumular(hoja, hoja.spreadsheet, cambiada, DESDE, HASTA)
    assert (r["nuevas"], r["cambios"]) == (0, 1)
    assert len([f for f in hoja.celdas[1:] if f and f[0] != ""]) == 2
    assert hoja.celdas[2][base.ENCABEZADO.index("Precio Final Venta")] == 205000
    assert any(e[0] == "A3:AS3" for e in hoja.escrituras)


def test_precio_como_texto_en_la_hoja_y_numero_en_maxinet_no_es_un_cambio():
    fila = _tipadas(_cerrada(30, "2026-12-02"))[0]
    hoja = _hoja(_como_texto(fila))
    r = v.acumular(hoja, hoja.spreadsheet, [fila], DESDE, HASTA)
    assert (r["nuevas"], r["cambios"], r["sin_cambio"]) == (0, 0, 1)
    assert not any(e[0].startswith("A2:") for e in hoja.escrituras)


def test_una_venta_del_rango_que_maxinet_ya_no_regresa_se_queda_y_se_cuenta():
    hoja = _hoja(*_tipadas(_cerrada(30, "2026-12-02"), _cerrada(10, "2025-03-01")))
    r = v.acumular(hoja, hoja.spreadsheet, [], DESDE, HASTA)
    assert r["solo_en_hoja"] == 1
    assert [f[0] for f in hoja.celdas[1:3]] == [30, 10]


def test_sin_ventas_en_el_rango_solo_actualiza_la_hora():
    hoja = _hoja(*_tipadas(_cerrada(10, "2025-03-01")))
    v.acumular(hoja, hoja.spreadsheet, [], DESDE, HASTA)
    assert [e[0] for e in hoja.escrituras] == ["AU1:AU2"]
    assert hoja.columnas_agregadas == 2


def test_encabezado_distinto_detiene_sin_escribir():
    hoja = HojaFalsa([["Id", "Placa"], [1, "X"]])
    with pytest.raises(RuntimeError, match="encabezado"):
        v.acumular(hoja, hoja.spreadsheet, _tipadas(_cerrada(1)), DESDE, HASTA)
    assert hoja.escrituras == []


def test_un_id_repetido_en_la_hoja_detiene_sin_escribir():
    fila = _tipadas(_cerrada(10, "2025-03-01"))[0]
    hoja = _hoja(fila, fila)
    with pytest.raises(RuntimeError, match="repetidos"):
        v.acumular(hoja, hoja.spreadsheet, _tipadas(_cerrada(30)), DESDE, HASTA)
    assert hoja.escrituras == []


def test_dry_run_no_escribe(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    hoja = _hoja(*_tipadas(_cerrada(10, "2025-03-01")))
    r = v.acumular(hoja, hoja.spreadsheet, _tipadas(_cerrada(30)), DESDE, HASTA)
    assert r["nuevas"] == 1 and hoja.escrituras == []


def test_amplia_la_hoja_si_las_nuevas_no_caben():
    hoja = _hoja(*_tipadas(_cerrada(10, "2025-03-01")))
    hoja.row_count = 2
    v.acumular(hoja, hoja.spreadsheet, _tipadas(_cerrada(30), _cerrada(31)), DESDE, HASTA)
    assert hoja.row_count >= 4


def test_retipar_todo_convierte_los_precios_de_texto_sin_cambiar_valores(monkeypatch):
    monkeypatch.setenv("RETIPAR_TODO", "1")
    fila = _tipadas(_cerrada(10, "2025-03-01"))[0]
    hoja = _hoja(_como_texto(fila), fila[:])
    hoja.celdas[2][0] = 11
    r = v.acumular(hoja, hoja.spreadsheet, [], DESDE, HASTA)
    assert r["retipadas"] == 1
    assert hoja.celdas[1][:45] == fila


def test_sin_retipar_las_filas_viejas_no_se_tocan():
    fila = _tipadas(_cerrada(10, "2025-03-01"))[0]
    texto = _como_texto(fila)
    hoja = _hoja(texto)
    v.acumular(hoja, hoja.spreadsheet, [], DESDE, HASTA)
    assert hoja.celdas[1][:45] == texto


def test_la_pestana_se_busca_por_gid_por_omision(monkeypatch):
    class Libro:
        def get_worksheet_by_id(self, gid):
            return ("gid", gid)

        def worksheet(self, nombre):
            return ("nombre", nombre)

    monkeypatch.delenv("WORKSHEET_UNIDADES_VENDIDAS", raising=False)
    assert v.obtener_hoja(Libro()) == ("gid", 0)
    monkeypatch.setenv("WORKSHEET_UNIDADES_VENDIDAS", "Ventas")
    assert v.obtener_hoja(Libro()) == ("nombre", "Ventas")
