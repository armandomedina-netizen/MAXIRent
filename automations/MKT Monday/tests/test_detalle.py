import gspread
import pytest

from mkt_sync.detalle import FIJOS, Tabla, creado_local, escribir, filas, leer_tablero, valor_columna
from mkt_sync.errores import ErrorHoja, ErrorMonday

TABLA = Tabla(tablero_id=1, hoja="DETALLE", columnas=(("Estado", "estado"), ("Liga lead", "rel")))


def item(id_, creado, estado="", rel=None, grupo="G"):
    """Elemento como lo devuelve monday con las dos columnas de TABLA."""
    return {"id": str(id_), "name": f"N{id_}", "created_at": creado, "url": f"u/{id_}", "group": {"title": grupo},
            "column_values": [{"id": "estado", "text": estado},
                              {"id": "rel", "text": None, "linked_item_ids": rel or []}]}


class ClienteFalso:
    def __init__(self, paginas, columnas=("estado", "rel"), sin_tablero=False):
        self.paginas, self.columnas, self.sin_tablero, self.llamadas = list(paginas), columnas, sin_tablero, []

    def _consultar(self, consulta, variables):
        self.llamadas.append(variables)
        items, cursor = self.paginas.pop(0)
        pagina = {"cursor": cursor, "items": items}
        if "tablero" in variables:
            if self.sin_tablero:
                return {"boards": []}
            return {"boards": [{"columns": [{"id": c} for c in self.columnas], "items_page": pagina}]}
        return {"next_items_page": pagina}


class PestanaFalsa:
    def __init__(self, valores):
        self.valores, self.escrito = valores, None

    def get_all_values(self):
        return self.valores

    def resize(self, rows, cols):
        pass

    def update(self, values, range_name, value_input_option=None):
        self.escrito = values

    def freeze(self, rows):
        pass


class LibroFalso:
    def __init__(self, pestanas=None):
        self.pestanas = pestanas or {}

    def worksheet(self, nombre):
        if nombre not in self.pestanas:
            raise gspread.exceptions.WorksheetNotFound(nombre)
        return self.pestanas[nombre]

    def add_worksheet(self, title, rows, cols):
        self.pestanas[title] = PestanaFalsa([])
        return self.pestanas[title]


def test_valor_columna_relacion_espejo_y_texto():
    assert valor_columna({"linked_item_ids": [5, 7], "text": "x"}) == "5,7"
    assert valor_columna({"display_value": "Ana", "text": ""}) == "Ana"
    assert valor_columna({"text": None}) == ""


def test_creado_local_en_hora_de_mexico():
    assert creado_local("2026-12-01T05:30:00Z") == "2026-11-30 23:30"


def test_filas_ordena_por_creacion_y_luego_por_id():
    valores = filas([item(9, "2026-12-02T18:00:00Z", "B"), item(3, "2026-12-01T18:00:00Z", "A", [11]),
                     item(2, "2026-12-02T18:00:00Z")], TABLA)
    assert valores[0] == list(FIJOS) + ["Estado", "Liga lead"]
    assert [f[0] for f in valores[1:]] == ["3", "2", "9"]
    assert valores[1] == ["3", "N3", "2026-12-01 12:00", "G", "u/3", "A", "11"]


def test_leer_tablero_pagina_y_no_repite():
    cliente = ClienteFalso([([item(1, "2026-12-01T00:00:00Z")], "c1"),
                            ([item(1, "2026-12-01T00:00:00Z"), item(2, "2026-12-01T00:00:00Z")], None)])
    assert [i["id"] for i in leer_tablero(cliente, TABLA)] == ["1", "2"]
    assert cliente.llamadas[1]["cursor"] == "c1"


def test_leer_tablero_falla_si_falta_una_columna_o_el_tablero():
    with pytest.raises(ErrorMonday):
        leer_tablero(ClienteFalso([([], None)], columnas=("estado",)), TABLA)
    with pytest.raises(ErrorMonday):
        leer_tablero(ClienteFalso([([], None)], sin_tablero=True), TABLA)


VALORES = [list(FIJOS) + ["Estado"], ["1", "N1", "2026-12-01 10:00", "G", "u/1", "A"]]


def test_escribir_crea_la_pestana_si_no_existe():
    libro = LibroFalso()
    assert escribir(libro, "DETALLE", VALORES)
    assert libro.pestanas["DETALLE"].escrito == VALORES


def test_escribir_no_toca_una_pestana_ajena():
    ajena = PestanaFalsa([["Mes", "Recibidos"], ["oct", "140"]])
    with pytest.raises(ErrorHoja):
        escribir(LibroFalso({"MKT": ajena}), "MKT", VALORES)
    assert ajena.escrito is None


def test_escribir_sin_cambios_simulado_o_con_pocas_filas():
    igual = PestanaFalsa([fila + [""] for fila in VALORES] + [[""] * 6])
    assert not escribir(LibroFalso({"DETALLE": igual}), "DETALLE", VALORES)
    distinta = PestanaFalsa([VALORES[0]])
    assert escribir(LibroFalso({"DETALLE": distinta}), "DETALLE", VALORES, simular=True)
    assert distinta.escrito is None
    with pytest.raises(ErrorHoja):
        escribir(LibroFalso(), "DETALLE", VALORES[:1])
