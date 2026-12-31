import datetime as dt
import json

import pytest

import contrastar
from calidad import agentes, config, informe, reglas
from calidad.base import Contexto, Resultado, correo, fecha, filas, importe, telefono
from calidad.fuentes import CATALOGO, preparar

HOY = dt.date(2026, 12, 23)


def lead(**k):
    base = {"Fecha Registro": "2026-11-02 10:00:00", "Fecha Atendido": "2026-11-02 10:10:00", "Teléfono": 8112345678, "Email": "", "Base": "2chat",
            "Anuncio": "2chat", "Contactado": "SI", "Estatus": "SI CALIFICA", "Cierre": "", "Reserva": "", "No.Cliente": "",
            "Motivo No Califica": "", "Motivo No Cierre": "", "Comentarios": ""}
    return {**base, **k}


def cliente(n, tel, alta="2026-11-02", **k):
    return {"No. Cliente": n, "Fecha registro": alta, "ContactTelNo": tel, "TelNo": "", "MobileNo": "", "Email": "", "No.Rentas": 1, "Dias sin rentar": 10, **k}


def entrega(n, dia, reserva="R1"):
    return {"# Cliente": n, "Fecha": dia, "Reserva": reserva, "Sucursal": "A", "Asesor": "B"}


def atribuir(leads, clientes, entregas, cfg=config.Config()):
    ctx = Contexto(HOY, {"leads_cp": leads, "abandono": clientes, "entregas": entregas})
    return agentes.atribucion(ctx, cfg, agentes.Directorio(ctx))


def test_normaliza_valores():
    assert telefono("+52 1 81 1234 5678") == telefono(8112345678.0) == "8112345678"
    assert telefono("0000000000") == telefono("123") == telefono(None) == ""
    assert correo(" A@B.mx ") == "a@b.mx" and correo("sin arroba") == ""
    assert fecha("2026-11-02T10:00:00").hour == 10 and fecha("02/11/2026").month == 11 and fecha("nada") is None
    assert importe("$1,250.50") == 1250.5 and importe("") is None


def test_encabezado_repetido_gana_el_primero():
    assert filas([["MES", "MES"], ["enero", "formula"], ["", ""]]) == [{"MES": "enero"}]


def test_formulas_arrastradas_no_cuentan_como_renglones():
    assert len(preparar("clientes_nuevos", [["ClientNo", "año"], ["C1", 2026], ["", 2026]])) == 1


def test_columna_faltante_no_se_califica_como_cumplida():
    r = next(x for x in reglas.evaluar(Contexto(HOY, {"rentas_lp": [{"PLACA": "X"}]})) if x.id == "rentas_lp.tarifa")
    assert not r.cumple and "faltan columnas" in r.nota


def test_la_edad_deja_fuera_la_historia():
    g = next(x for x in reglas.REGLAS if x.id == "leads_lp.origen")
    datos = [{"Creado": "2025-08-10 00:00", "Origen del form": ""}, {"Creado": "2026-12-20 00:00", "Origen del form": "LANDING"}]
    r = g.evaluar(Contexto(HOY, {"leads_lp": datos}))
    assert (r.evaluadas, r.correctas) == (1, 1)


def test_roa_por_vencer_mira_solo_lo_que_vence_pronto():
    g = next(x for x in reglas.REGLAS if x.id == "rentas_lp.roa_por_vencer")
    datos = [{"Return Date": "2027-01-31", "ROA": ""}, {"Return Date": "2027-09-30", "ROA": ""}, {"Return Date": "2026-12-31", "ROA": .04}]
    r = g.evaluar(Contexto(HOY, {"rentas_lp": datos}))
    assert (r.evaluadas, r.correctas) == (2, 1)


def test_monto_como_texto_cuenta():
    g = next(x for x in reglas.REGLAS if x.id == "oportunidades_lp.monto")
    datos = [{"Grupo": "Cerrado: ganado", "Valor acuerdo": v} for v in ("180000", "0", "")]
    assert g.evaluar(Contexto(HOY, {"oportunidades_lp": datos})).correctas == 1


@pytest.mark.parametrize("texto,vale", [("busca en CDMX", True), ("la quiere en Mérida", True), ("no contesta", False), ("", False)])
def test_plaza_pedida(texto, vale):
    g = next(x for x in reglas.REGLAS if x.id == "leads_cp.plaza_pedida")
    r = g.evaluar(Contexto(HOY, {"leads_cp": [lead(Comentarios=texto, **{"Motivo No Califica": reglas.FUERA_DE_PLAZA})]}))
    assert bool(r.correctas) is vale


def test_atribucion_encuentra_la_renta_que_nadie_ligo():
    d, (cruce,), _ = atribuir([lead()], [cliente("C1", 8112345678)], [entrega("C1", "2026-11-05")])
    canal = d["canales"]["WhatsApp / chat"]
    assert (canal["cierres_crm"], canal["rentas_reales"], canal["clientes_nuevos"]) == (0, 1, 1)
    assert cruce.evaluadas == 1 and not cruce.cumple


def test_atribucion_ignora_rentas_previas_y_tardias():
    d, _, _ = atribuir([lead()], [cliente("C1", 8112345678)], [entrega("C1", "2026-10-20"), entrega("C1", "2026-12-20")])
    assert d["canales"]["WhatsApp / chat"]["rentas_reales"] == 0


def test_cliente_antiguo_no_cuenta_como_nuevo():
    d, _, _ = atribuir([lead()], [cliente("C1", 8112345678, alta="2024-01-01")], [entrega("C1", "2026-11-05")])
    assert (d["canales"]["WhatsApp / chat"]["rentas_reales"], d["canales"]["WhatsApp / chat"]["clientes_nuevos"]) == (1, 0)


def test_lead_sin_ventana_completa_no_entra():
    d, _, _ = atribuir([lead(**{"Fecha Registro": "2026-12-20 10:00:00"})], [], [])
    assert d["leads_maduros"] == 0


def test_telefono_de_dos_clientes_no_se_adivina():
    d, _, _ = atribuir([lead()], [cliente("C1", 8112345678), cliente("C2", 8112345678)], [entrega("C1", "2026-11-05")])
    assert d["canales"]["WhatsApp / chat"]["rentas_reales"] == 0


def test_esceptico_detecta_la_mezcla_de_canales():
    def caso(canal, minutos, rento):
        return {"canal": canal, "minutos": minutos, "rento": rento, "cierre": False}
    # Dentro de cada canal la rapidez no cambia nada; el canal que cierra más es, además, el que se atiende más rápido.
    casos = [caso("A", 5, i < 45) for i in range(90)] + [caso("A", 90, i < 20) for i in range(40)]
    casos += [caso("B", 5, i < 4) for i in range(40)] + [caso("B", 90, i < 9) for i in range(90)]
    a = agentes.esceptico(Contexto(HOY, {}), config.Config(), casos)[0]
    assert a["global"]["tasa_rapidos"] > a["global"]["tasa_lentos"] and a["veredicto"] == "no demostrada"


def test_compuerta_no_se_deja_compensar_por_el_promedio():
    def r(i, tasa):
        return Resultado(i, "f", "validez", i, 3, .9, 100, int(tasa * 100))
    cfg = config.Config(jugadas=({"id": "x", "nombre": "X", "exige": ("a", "b"), "conviene": ("c",)},))
    assert agentes.compuerta([r("a", 1), r("b", .5), r("c", 1)], cfg)[0]["estado"] == "BLOQUEADA"
    assert agentes.compuerta([r("a", 1), r("b", 1), r("c", .5)], cfg)[0]["estado"] == "CON RESERVAS"
    assert agentes.compuerta([r("a", 1), r("b", 1), r("c", 1)], cfg)[0]["estado"] == "LISTA"
    with pytest.raises(ValueError):
        agentes.compuerta([r("a", 1)], cfg)


def test_las_jugadas_piden_reglas_que_existen():
    ctx = Contexto(HOY, {})
    d = agentes.Directorio(ctx)
    todas = reglas.evaluar(ctx) + agentes.identidad(ctx, d)[1] + agentes.atribucion(ctx, config.Config(), d)[1]
    assert {j["estado"] for j in agentes.compuerta(todas, config.Config())} == {"BLOQUEADA"}
    assert {r.fuente for r in reglas.REGLAS} <= set(CATALOGO)


@pytest.mark.parametrize("texto", ["escribe a ana@correo.mx", "tel 8112345678", "RFC ABC010203XY9"])
def test_el_informe_rechaza_datos_personales(texto):
    with pytest.raises(RuntimeError):
        informe.sin_datos_personales(texto)


def test_configuracion_rechaza_claves_desconocidas():
    assert config.cargar('{"ventana_atribucion_dias": 45}').ventana_atribucion_dias == 45
    with pytest.raises(ValueError):
        config.cargar('{"ventana": 45}')


def test_el_encargo_a_codex_no_lleva_personales_ni_permiso_de_escritura(tmp_path):
    i = {"jugadas": [], "alertas": [], "atribucion": {}, "comercial": {}, "reglas": [], "fuentes": {"secreto": 1}}
    assert "secreto" not in json.dumps(contrastar.resumen(i))
    o = contrastar.orden("m", "/tmp/x", tmp_path / "s.md")
    assert o[o.index("-s") + 1] == "read-only" and "--ignore-user-config" in o


def test_el_ritmo_es_el_de_cada_cliente():
    d = dt.date
    semanal = [d(2026, 9, 1) + dt.timedelta(days=7 * i) for i in range(6)]
    trimestral = [d(2025, 7, 1) + dt.timedelta(days=90 * i) for i in range(6)]
    assert agentes.fuera_de_ritmo({"S": semanal, "T": trimestral, "N": semanal[:2]}, HOY, 5, 2) == {"S"}


def test_regreso_espontaneo_cuenta_solo_a_los_inactivos():
    def e(n, dia, rentas):
        return {"# Cliente": n, "Fecha": dia, "No. Rentas": rentas}
    datos = [e("A", "2026-08-01", 9), e("A", "2026-12-01", 10), e("B", "2026-08-01", 9), e("C", "2026-11-15", 9), e("C", "2026-12-01", 10), e("D", "2026-08-01", 1)]
    assert agentes.regreso_espontaneo(Contexto(HOY, {"entregas": datos}), config.Config()) == {"inactivos": 2, "volvieron": 1, "tasa": .5}
