"""PRONÓSTICO ENTREGAS: fecha del movimiento y reposición de A3 y F3 (sin red ni Sheets reales)."""
import maxinet_balance as mb
from tests.fakes import HojaFalsa, LibroFalso

S = "'SOLICITUDES ENTREGAS / RECOLECCIONES'!"
# Fórmula anterior al 7-dic: sólo filtraba por Fecha Rec. (R).
FORMULA_VIEJA_R = (
    f"=IFERROR(QUERY(FILTER({{{S}K2:K,{S}L2:L,{S}R2:R}}, TRIM(UPPER({S}E2:E))=\"ENTREGA (NUEVO)\", "
    f"TRIM(UPPER({S}H2:H))<>\"TRASLADO CANCELADO\", {S}R2:R>=TODAY(), {S}R2:R<=TODAY()+7), "
    "\"select Col1, Col2, count(Col1), Col3 group by Col1, Col2, Col3 order by Col3, Col1 label count(Col1) ''\", 0),"
    "\"Sin movimientos\")"
)


class HojaConLote(HojaFalsa):
    def batch_get(self, rangos, value_render_option=None):
        return [self.get(r) for r in rangos]


def _libro():
    libro = LibroFalso()
    libro.add_worksheet(mb.HOJA_REPORTE, 1000, 43)
    libro.hojas[mb.HOJA_PRONOSTICO] = HojaConLote(mb.HOJA_PRONOSTICO)
    return libro, libro.hojas[mb.HOJA_PRONOSTICO]


def test_la_fecha_es_Q_y_si_viene_vacia_R():
    for celda in ("A3", "F3"):
        f = mb.PRONOSTICO_CELDAS[celda]
        assert f"IF({S}Q2:Q<>\"\",{S}Q2:Q,{S}R2:R)" in f
        assert f"{S}R2:R>=TODAY()" not in f          # ya no filtra sólo por R
        assert "f>=TODAY(), f<=TODAY()+7" in f
        assert "{" not in f.replace("{" + S, "").replace(",f}", "")  # sin llaves de .format sin resolver


def test_el_tipo_de_cada_bloque():
    assert 'ENTREGA (NUEVO)' in mb.PRONOSTICO_CELDAS["A3"]
    assert 'RECOLECCION' in mb.PRONOSTICO_CELDAS["F3"]


def test_repone_la_formula_vieja_por_R_con_la_de_Q():
    libro, hoja = _libro()
    hoja.celdas[(3, 1)] = FORMULA_VIEJA_R
    mb.asegurar_pronostico(libro)
    assert hoja.celdas[(3, 1)] == mb.PRONOSTICO_CELDAS["A3"]
    assert hoja.celdas[(3, 6)] == mb.PRONOSTICO_CELDAS["F3"]


def test_la_segunda_corrida_no_reescribe():
    libro, hoja = _libro()
    mb.asegurar_pronostico(libro)
    escrituras = len(hoja.escrituras)
    mb.asegurar_pronostico(libro)
    assert len(hoja.escrituras) == escrituras
