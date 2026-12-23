import datetime as dt

import pytest

import experimento
from calidad import config, experimentos as ex
from calidad.base import Contexto

HOY = dt.date(2027, 1, 12)
CFG = config.Config()
RECUPERAR, SEGUNDA = ex.EXPERIMENTOS["recuperar_clientes"], ex.EXPERIMENTOS["segunda_renta"]


def cliente(n, tel, rentas=6, dias=90, **k):
    return {"No. Cliente": n, "Cliente": f"CLIENTE {n}", "ContactTelNo": tel, "TelNo": "", "MobileNo": "", "Email": "", "No.Rentas": rentas, "Dias sin rentar": dias, **k}


def entrega(n, dia):
    return {"# Cliente": n, "Fecha": str(dia), "Reserva": f"{n}{dia}", "No. Rentas": 6}


def contexto(clientes, entregas=(), hoy=HOY, **k):
    vacias = {f: [] for f in ("flota", "encuestas", "leads_cp", "clientes_nuevos")}
    return Contexto(hoy, {**vacias, "abandono": clientes, "entregas": list(entregas), **k})


def test_cada_exclusion_cuenta_una_vez_y_el_embudo_cuadra():
    clientes = [cliente(f"C{i}", 8110000100 + i) for i in range(9)] + [cliente("C9", 8110000108)]
    clientes[5]["ContactTelNo"] = "0000000000"
    ctx = contexto(clientes, flota=[{"# Cliente Actual": "C1", "Cliente Prox. Reserva": ""}, {"# Cliente Actual": "", "Cliente Prox. Reserva": "Cliénte  c2"}],
                   encuestas=[{"No. Cliente": "C3", "Categoría": "detractor"}],
                   leads_cp=[{"Fecha Registro": "2027-01-05 10:00:00", "Teléfono": 8110000104, "Email": ""}])
    entran, embudo = ex.elegibles(RECUPERAR, ctx, CFG, {"C0"})
    assert set(entran) == {"C6", "C7"}
    assert embudo["poblacion"] == 10 == embudo["elegibles"] + sum(embudo["excluidos"].values())
    assert embudo["excluidos"]["Comparte teléfono o correo con otro cliente"] == 2


def test_segunda_renta_solo_admite_nuevos_recientes_con_una_entrega():
    dia = lambda n: HOY - dt.timedelta(days=n)
    entregas = [entrega("A", dia(20)), entrega("B", dia(60)), entrega("B", dia(10)), entrega("C", dia(120)), entrega("D", dia(20))]
    ctx = contexto([cliente(n, 8110000200 + i, rentas=1) for i, n in enumerate("ABCD")], entregas, clientes_nuevos=[{"ClientNo": n} for n in "ABC"])
    assert set(ex.elegibles(SEGUNDA, ctx, CFG)[0]) == {"A"}


def test_sorteo_repetible_y_parejo_por_estrato():
    clientes = {f"C{i}": "x" if i % 3 else "y" for i in range(301)}
    a = ex.sortear(clientes, "s")
    assert a == ex.sortear(dict(reversed(clientes.items())), "s") != ex.sortear(clientes, "otra")
    for estrato in "xy":
        grupos = [x["grupo"] for x in a if x["estrato"] == estrato]
        assert abs(grupos.count(ex.CONTACTO) - grupos.count(ex.CONTROL)) <= 1


def test_estadistica_contra_valores_conocidos():
    # Newcombe (1998), método 10: 56/70 contra 48/80.
    c = ex.comparar(56, 70, 48, 80)
    assert (round(c["desde"], 4), round(c["hasta"], 4)) == (.0524, .3339)
    assert ex.muestra_por_grupo(.12, .05) == 778
    assert ex.efecto_detectable(.12, 778) == .05


@pytest.mark.parametrize("desde,hasta,esperado", [(.01, .09, "FUNCIONÓ"), (-.09, -.01, "PERJUDICÓ"), (-.02, .04, "NO ALCANZA LO QUE VALE LA PENA"), (.01, .04, "NO ALCANZA LO QUE VALE LA PENA"), (-.02, .08, "NO CONCLUYENTE")])
def test_veredicto(desde, hasta, esperado):
    assert ex.veredicto({"desde": desde, "hasta": hasta}, .05) == esperado


def test_medir_espera_a_que_cierre_la_ventana_de_cada_oleada():
    lista = [{"cliente": "A", "grupo": ex.CONTACTO, "estrato": "x", "inicio": "2027-01-12"}, {"cliente": "B", "grupo": ex.CONTROL, "estrato": "x", "inicio": "2027-02-01"}]
    entregas = [entrega("A", "2027-02-10"), entrega("B", "2027-01-20"), entrega("Z", "2027-03-05")]
    with pytest.raises(ValueError, match="2027-03-03"):
        ex.medir(RECUPERAR, contexto([], entregas, dt.date(2027, 3, 1)), lista)
    r = ex.medir(RECUPERAR, contexto([], entregas, dt.date(2027, 3, 6)), lista)
    assert (r["rentaron_contacto"], r["rentaron_control"]) == (1, 0)


def test_la_referencia_no_usa_lo_que_paso_despues():
    corte = HOY - dt.timedelta(days=31)
    entregas = [entrega("A", corte - dt.timedelta(days=80)), entrega("A", corte + dt.timedelta(days=5)), entrega("B", corte - dt.timedelta(days=80))]
    h = ex.tasa_historica(RECUPERAR, contexto([cliente("A", 8110000301, rentas=6, dias=26), cliente("B", 8110000302, rentas=5, dias=111)], entregas), CFG)
    assert (h["clientes"], h["rentaron"]) == (2, 1)


@pytest.fixture
def carpeta(tmp_path):
    return tmp_path / "recuperar_clientes"


@pytest.fixture
def listo(monkeypatch):
    monkeypatch.setattr(experimento, "correr", lambda *a: {"jugadas": [{"id": "recuperar_clientes", "estado": "CON RESERVAS", "bloquean": []}]})
    return contexto([cliente(f"C{i}", 8110001000 + i) for i in range(40)])


def test_borrador_se_rehace_y_lista_fija_no(listo, carpeta):
    borrador = experimento.preparar(RECUPERAR, listo, CFG, HOY + dt.timedelta(days=9), set(), carpeta)
    assert borrador["estado"] == "BORRADOR"
    with pytest.raises(ValueError, match="lista ya fija"):
        experimento.preparar(RECUPERAR, listo, CFG, HOY, set(), carpeta, oleada=True)
    assert experimento.preparar(RECUPERAR, listo, CFG, HOY, {"C1"}, carpeta)["estado"] == "FIJA"
    with pytest.raises(ValueError, match="lista fija"):
        experimento.preparar(RECUPERAR, listo, CFG, HOY, set(), carpeta)


def test_oleada_respeta_a_los_ya_sorteados(listo, carpeta):
    experimento.preparar(RECUPERAR, listo, CFG, HOY, set(), carpeta)
    antes, _ = experimento.leer_lista(carpeta)
    listo["abandono"].extend(cliente(f"N{i}", 8110002000 + i) for i in range(10))
    despues = Contexto(HOY + dt.timedelta(days=20), listo.datos)
    ficha = experimento.preparar(RECUPERAR, despues, CFG, despues.hoy, set(), carpeta, oleada=True)
    lista, _ = experimento.leer_lista(carpeta)
    assert lista[:40] == antes and len(lista) == 50 and [o["entraron"] for o in ficha["oleadas"]] == [40, 10]


def test_lista_alterada_o_jugada_bloqueada_detienen(listo, carpeta, monkeypatch):
    experimento.preparar(RECUPERAR, listo, CFG, HOY, set(), carpeta)
    ruta = carpeta / "lista.csv"
    ruta.write_text(ruta.read_text().replace(ex.CONTROL, ex.CONTACTO, 1))
    with pytest.raises(ValueError, match="cambió después del sorteo"):
        experimento.leer_lista(carpeta)
    monkeypatch.setattr(experimento, "correr", lambda *a: {"jugadas": [{"id": "recuperar_clientes", "estado": "BLOQUEADA", "bloquean": ["x.y"]}]})
    with pytest.raises(ValueError, match="x.y"):
        experimento.preparar(RECUPERAR, listo, CFG, HOY, set(), carpeta.with_name("otra"))


def test_nadie_participa_en_dos_pruebas(listo, tmp_path):
    ajena = [{"cliente": "C1", "grupo": ex.CONTROL, "estrato": "x", "inicio": HOY.isoformat()}]
    experimento.guardar(tmp_path / "segunda_renta", ajena, {"estado": "FIJA"})
    ficha = experimento.preparar(RECUPERAR, listo, CFG, HOY, set(), tmp_path / "recuperar_clientes")
    lista, _ = experimento.leer_lista(tmp_path / "recuperar_clientes")
    assert "C1" not in {x["cliente"] for x in lista} and ficha["oleadas"][0]["entraron"] == 39


def test_envios_repartidos_en_dias_habiles_y_parejos():
    lista = ex.repartir(ex.sortear({f"C{i}": "x" for i in range(100)}, "s"), dt.date(2027, 1, 14), 3)
    por_dia = {}
    for x in lista:
        por_dia.setdefault(x["inicio"], []).append(x["grupo"])
    assert sorted(por_dia) == ["2027-01-14", "2027-01-15", "2027-01-18"]
    assert all(abs(g.count(ex.CONTACTO) - g.count(ex.CONTROL)) <= 1 for g in por_dia.values())


def test_vetados_ignora_el_encabezado(tmp_path):
    ruta = tmp_path / "v.csv"
    ruta.write_text("No. Cliente,Motivo\nC10,adeudo\n\n C11 ,baja\n", encoding="utf-8")
    assert experimento.leer_vetados(ruta) == {"C10", "C11"}
