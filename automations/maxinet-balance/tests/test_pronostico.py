"""PRONÓSTICO ENTREGAS es de Nuvia: la automatización del BALANCE ya no lo escribe."""
import inspect

import maxinet_balance as mb


def test_main_no_toca_el_pronostico():
    fuente = inspect.getsource(mb.main).lower()
    assert "pronostico" not in fuente and "pronóstico" not in fuente


def test_ya_no_hay_formulas_ni_funcion_para_reponerlo():
    for nombre in ("asegurar_pronostico", "PRONOSTICO_CELDAS", "PRONOSTICO_ENCABEZADO", "_formato_pronostico"):
        assert not hasattr(mb, nombre)


def test_el_unico_uso_que_queda_es_de_lectura():
    """verificar_errores sólo lee el rango para avisar de errores; ninguna llamada de escritura lo menciona."""
    fuente = inspect.getsource(mb)
    usos = [l for l in fuente.splitlines() if "HOJA_PRONOSTICO" in l]
    assert all("values_get" in l or "HOJA_PRONOSTICO =" in l or "for rango in" in l for l in usos)
