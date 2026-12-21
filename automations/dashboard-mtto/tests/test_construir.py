"""Pruebas de la construcción del HTML: los datos entran sólo en su bloque y el diseño no cambia."""
import datetime as dt
import json

import pytest

import construir
from mtto_dash import config, metricas
from test_metricas import ENC, HOY, fila, fila_proy

CFG = config.Config()
PLANTILLA = construir.PLANTILLA.read_text(encoding="utf-8")
RECURSOS = construir.cargar_recursos()


def datos(n_ordenes=2, vencidas=1, **extra):
    v = [ENC] + [fila(i, ing="2026-12-10", ent="2026-12-11") for i in range(n_ordenes)]
    proy = [fila_proy(f"P{i}", "VENCIDO", 120 + i) for i in range(vencidas)] + [fila_proy("Z", "MAYOR A 1 MES", 10)]
    d = metricas.construir_datos(v, proy, {HOY: 6.0, HOY - dt.timedelta(days=1): 5.9}, HOY, CFG, dt.datetime(2026, 12, 21, 8, 0))
    d.update(extra)
    return d


def test_la_plantilla_tiene_las_marcas_y_los_marcadores_una_sola_vez():
    for marca in (construir.MARCA_DATOS, construir.MARCA_AUXILIARES, "__DATA__", "/*__CHARTJS__*/", "__FONT_B64__", "__BUILD__"):
        assert PLANTILLA.count(marca) >= 1
    assert PLANTILLA.count("__DATA__") == 1 and PLANTILLA.count("/*__CHARTJS__*/") == 1 and PLANTILLA.count("__FONT_B64__") == 1


def test_el_html_no_deja_marcadores_sin_llenar_y_trae_chartjs_inline():
    html = construir.renderizar(PLANTILLA, RECURSOS, datos())
    assert "__DATA__" not in html and "/*__CHARTJS__*/" not in html and "__FONT_B64__" not in html and "__BUILD__" not in html
    assert "Chart.js v4.5.1" in html and "data:font/woff2;base64," in html
    # autocontenido: ni CDN, ni fuentes externas, ni hojas de estilo enlazadas
    assert 'src="http' not in html and "fonts.googleapis" not in html and "<link" not in html


def test_dos_dias_distintos_difieren_solo_en_el_bloque_de_datos_y_el_sello():
    a = construir.renderizar(PLANTILLA, RECURSOS, datos(2, 1))
    b = construir.renderizar(PLANTILLA, RECURSOS, datos(5, 3))
    assert a != b
    construir.verificar_solo_datos(PLANTILLA, RECURSOS, a)
    construir.verificar_solo_datos(PLANTILLA, RECURSOS, b)
    sin_sello = lambda h: construir.re.sub(r'(<meta name="build" content=")[^"]*(")', r"\1X\2", h, count=1)
    assert construir._fuera_de_datos(sin_sello(a)) == construir._fuera_de_datos(sin_sello(b))


def test_verificar_solo_datos_detecta_un_cambio_de_diseno():
    html = construir.renderizar(PLANTILLA, RECURSOS, datos())
    with pytest.raises(RuntimeError, match="fuera del bloque de datos"):
        construir.verificar_solo_datos(PLANTILLA, RECURSOS, html.replace("--brand: #CC6227", "--brand: #00FF00"))


def test_el_sello_de_version_cambia_solo_si_cambian_los_datos():
    s = lambda h: construir.re.search(r'<meta name="build" content="([^"]*)"', h).group(1)
    assert s(construir.renderizar(PLANTILLA, RECURSOS, datos())) == s(construir.renderizar(PLANTILLA, RECURSOS, datos()))
    assert s(construir.renderizar(PLANTILLA, RECURSOS, datos())) != s(construir.renderizar(PLANTILLA, RECURSOS, datos(5)))


def test_un_texto_de_la_hoja_con_cierre_de_script_no_rompe_la_pagina():
    d = datos()
    d["talleres"] = [{"nombre": "</script><script>alert(1)</script>", "ordenes": 1, "abiertas": 0, "dias": 1.0}]
    html = construir.renderizar(PLANTILLA, RECURSOS, d)
    bloque = html[html.index(construir.MARCA_DATOS):html.index(construir.MARCA_AUXILIARES)]
    assert "</script" not in bloque
    cuerpo = bloque.split("const DATA = ", 1)[1].rsplit(";", 1)[0]
    assert json.loads(cuerpo)["talleres"][0]["nombre"] == "</script><script>alert(1)</script>"


def test_verificar_datos_rechaza_nan_y_proyector_vacio():
    construir.verificar_datos(datos())
    malo = datos()
    malo["resumen"]["dias_taller_mes"] = float("nan")
    with pytest.raises(ValueError, match="NaN"):
        construir.verificar_datos(malo)
    sin_proy = metricas.construir_datos([ENC, fila(1)], [], {HOY: 6.0}, HOY, CFG, dt.datetime(2026, 12, 21))
    with pytest.raises(ValueError, match="proyector"):
        construir.verificar_datos(sin_proy)


def test_config_acepta_json_y_rechaza_claves_desconocidas():
    assert config.cargar({"DASH_MTTO_CONFIG_JSON": '{"umbral_antiguedad_dias": 15}'}).umbral_antiguedad_dias == 15
    assert config.cargar({}).umbral_antiguedad_dias == 30
    with pytest.raises(ValueError, match="no existen"):
        config.cargar({"DASH_MTTO_CONFIG_JSON": '{"inventada": 1}'})
    with pytest.raises(ValueError, match="JSON"):
        config.cargar({"DASH_MTTO_CONFIG_JSON": "no es json"})


def test_construccion_completa_desde_archivos_locales(tmp_path):
    v = [ENC, fila(1, ing="2026-12-10", ent="2026-12-11"), fila(2, estatus="EN TALLER", ing="2026-12-01")]
    for nombre, contenido in (("o.json", v), ("p.json", [fila_proy("A", "VENCIDO", 130)]), ("s.json", {"2026-12-20": 6.05, "2026-12-19": 5.9})):
        (tmp_path / nombre).write_text(json.dumps(contenido), encoding="utf-8")
    rc = construir.main(["--ordenes", str(tmp_path / "o.json"), "--proyector", str(tmp_path / "p.json"), "--serie", str(tmp_path / "s.json"),
                         "--hoy", "2026-12-21", "--salida", str(tmp_path / "dist")])
    assert rc == 0
    html = (tmp_path / "dist" / "index.html").read_text(encoding="utf-8")
    assert "21 dic 2026" in html and "Mantenimiento y talleres" in html


def test_config_del_modo_de_rotacion():
    assert config.Config().modo_inicial == "panel" and config.Config().diapositiva_ms == 50_000
    assert config.cargar({"DASH_MTTO_CONFIG_JSON": '{"modo_inicial": "pantalla", "diapositiva_ms": 30000}'}).modo_inicial == "pantalla"
    with pytest.raises(ValueError, match="panel"):
        config.cargar({"DASH_MTTO_CONFIG_JSON": '{"modo_inicial": "tv"}'})
    with pytest.raises(ValueError, match="5000"):
        config.cargar({"DASH_MTTO_CONFIG_JSON": '{"diapositiva_ms": 500}'})
    assert datos()["config"]["modoInicial"] == "panel"


def test_la_plantilla_trae_la_rotacion_configurable_y_pausable():
    for pieza in ("?seg=", "new URLSearchParams(location.search).get('seg')", "K.modoInicial", 'id="b-pausa"', "function pausar"):
        assert pieza in PLANTILLA
