"""Pruebas de los indicadores con órdenes sintéticas (sin datos reales ni de contacto)."""
import datetime as dt

import pytest

from mtto_dash import config, metricas

HOY = dt.date(2026, 12, 21)
CFG = config.Config()
ENC = ["Id", "Tipo ticket", "Estatus", "Tipo Servicio", "No.Placa", "Grupo", "Taller", "Ciudad", "Fecha Alta",
       "Fecha Ingreso Taller", "Fecha T.Terminado", "Fecha Entrega Cliente", "Fecha Cierre", "Costo Total"]


def fila(id_, ticket="LP", estatus="CERRADO", tipo="Preventivo Local", placa="AAA111A", grupo="VERSA", taller="Taller Matriz",
         ciudad="MONTERREY", alta=None, ing="2026-12-10", term="", ent="", cierre="", costo=""):
    return [id_, ticket, estatus, tipo, placa, grupo, taller, ciudad, alta or ing, ing, term, ent, cierre, costo]


def ordenes(*filas, hoy=HOY):
    return metricas.normalizar(metricas.filas_a_dicts([ENC, *filas]), hoy)


# ---------------------------------------------------------------- normalización

def test_familia_agrupa_tipos_de_servicio():
    assert metricas.familia("Preventivo Foráneo") == "Preventivo"
    assert metricas.familia("Correctivo Local Externo") == "Correctivo"
    assert metricas.familia("Llantas Foráneas") == "Llantas"
    assert metricas.familia("HYP Local Externo") == "Hojalatería y pintura"
    assert metricas.familia("Hojalatería y Pintura Local") == "Hojalatería y pintura"
    assert metricas.familia("Gestoría") == "Gestoría"
    assert metricas.familia("Otros") == "Otros" and metricas.familia("") == "Otros"


def test_filas_a_dicts_se_detiene_si_falta_una_columna():
    with pytest.raises(ValueError, match="Costo Total"):
        metricas.filas_a_dicts([[c for c in ENC if c != "Costo Total"], [1] * 13])
    with pytest.raises(ValueError, match="vacía"):
        metricas.filas_a_dicts([])


def test_dias_se_calculan_con_fechas_aunque_dias_taller_no_venga():
    o = ordenes(fila(1, ing="2026-12-10", ent="2026-12-13"))[0]
    assert o["dias"] == 3 and not o["abierta"]


def test_fecha_de_entrega_imposible_se_ignora_y_se_usa_la_siguiente():
    o = ordenes(fila(1, ing="2026-12-10", ent="2060-10-10", term="2026-12-12"))[0]
    assert o["dias"] == 2


def test_orden_cerrada_sin_ninguna_fecha_valida_no_tiene_dias():
    assert ordenes(fila(1, ing="2026-12-10"))[0]["dias"] is None


def test_orden_abierta_cuenta_dias_hasta_hoy():
    o = ordenes(fila(1, estatus="EN TALLER", ing="2026-12-01"))[0]
    assert o["abierta"] and o["dias"] == 20


def test_orden_sin_ingreso_valido_o_futura_se_descarta():
    assert ordenes(fila(1, ing="", alta=""), fila(2, ing="2026-12-30")) == []


def test_canceladas_no_cuentan_como_abiertas_ni_como_ingresos():
    o = ordenes(fila(1, estatus="CANCELADO"), fila(2, ing="2026-12-10"))
    assert not o[0]["abierta"] and o[0]["cancelada"]
    assert metricas.resumen(o, HOY, CFG)["ingresos_mes"] == 1


def test_costo_vacio_o_cero_es_none_y_los_datos_de_contacto_no_se_normalizan():
    o = ordenes(fila(1, costo=""), fila(2, costo=0), fila(3, costo="1,250.50"))
    assert [x["costo"] for x in o] == [None, None, 1250.5]
    assert not {"Correo", "Tel. Contacto", "Nombre Contacto", "Nombre Cliente"} & set(o[0])


# ---------------------------------------------------------------- series e indicadores

def test_ingresos_por_mes_apila_por_familia():
    o = ordenes(fila(1, ing="2026-11-05"), fila(2, ing="2026-12-02", tipo="Correctivo Local"),
                fila(3, ing="2026-12-03", tipo="Correctivo Local"), fila(4, ing="2026-12-04", estatus="CANCELADO"),
                fila(5, ing="2025-12-04"))
    d = metricas.ingresos_por_mes(o, HOY)
    assert d["meses"][-1] == "Dic" and len(d["meses"]) == 12
    assert d["series"]["Correctivo"][-1] == 2 and d["series"]["Preventivo"][-2] == 1
    assert d["total"][-1] == 2 and d["total"][-2] == 1 and sum(d["total"]) == 3
    assert "Llantas" not in d["series"]


def test_dias_por_mes_promedio_y_mediana_solo_de_cerradas():
    o = ordenes(fila(1, ing="2026-12-01", ent="2026-12-01"), fila(2, ing="2026-12-01", ent="2026-12-02"),
                fila(3, ing="2026-12-01", ent="2026-12-09"), fila(4, estatus="EN TALLER", ing="2026-12-01"))
    d = metricas.dias_por_mes(o, HOY)
    assert d["promedio"][-1] == 3.0 and d["mediana"][-1] == 1.0 and d["ordenes"][-1] == 3
    assert d["promedio"][0] is None


def test_abiertas_por_estatus_respeta_el_orden_del_taller_y_agrega_lo_desconocido():
    o = ordenes(fila(1, estatus="EN TALLER"), fila(2, estatus="DIAGNOSTICO"), fila(3, estatus="EN TALLER"),
                fila(4, estatus="ESTATUS NUEVO"), fila(5))
    d = metricas.abiertas_por_estatus(o)
    assert [e["estatus"] for e in d] == ["DIAGNOSTICO", "EN TALLER", "ESTATUS NUEVO"]
    assert d[1]["ordenes"] == 2


def test_antiguedad_cubetas_y_alerta_segun_umbral():
    o = ordenes(*[fila(i, estatus="EN TALLER", ing=(HOY - dt.timedelta(days=d)).isoformat())
                  for i, d in enumerate([0, 7, 8, 15, 16, 30, 31, 200])])
    d = metricas.antiguedad_abiertas(o, 30)
    assert [c["ordenes"] for c in d] == [2, 2, 2, 2]
    assert [c["alerta"] for c in d] == [False, False, False, True]
    assert d[2]["rango"] == "16 a 30 días"
    assert metricas.antiguedad_abiertas(o, 15)[3]["ordenes"] == 4          # umbral configurable


def test_abiertas_antiguas_ordena_por_dias_y_limita():
    o = ordenes(fila(1, estatus="EN TALLER", ing="2026-12-18", placa="NUEVA"), fila(2, estatus="DIAGNOSTICO", ing="2026-10-01", placa="VIEJA"),
                fila(3, estatus="EN TALLER", ing="2026-12-01", placa="MEDIA"))
    assert [x["placa"] for x in metricas.abiertas_antiguas(o, 2)] == ["VIEJA", "MEDIA"]


def test_carga_talleres_cuenta_ventana_reciente_y_abiertas_de_cualquier_fecha():
    o = ordenes(fila(1, taller="A", ing="2026-12-15", ent="2026-12-17"), fila(2, taller="A", ing="2026-12-18", estatus="EN TALLER"),
                fila(3, taller="A", ing="2026-09-01", estatus="EN TALLER"), fila(4, taller="B", ing="2026-12-18", ent="2026-12-18"),
                fila(5, taller="B", ing="2026-10-01"))
    t = {x["nombre"]: x for x in metricas.carga_talleres(o, HOY, CFG)}
    assert t["A"]["ordenes"] == 2 and t["A"]["abiertas"] == 2 and t["A"]["dias"] == 2.0
    assert t["B"]["ordenes"] == 1 and t["B"]["abiertas"] == 0


def test_costos_solo_desde_el_mes_configurado_y_sin_sumar_vacios():
    o = ordenes(fila(1, ing="2026-09-10", costo=500), fila(2, ing="2026-10-10", costo=1000), fila(3, ing="2026-10-11", costo=3000, tipo="Correctivo Local"),
                fila(4, ing="2026-10-12"), fila(5, ing="2026-12-01", costo=200))
    d = metricas.costo_por_mes(o, HOY, CFG)
    assert d["meses"] == ["Oct 26", "Nov 26", "Dic 26"]
    assert d["total"] == [4000, 0, 200] and d["ordenes_con_costo"] == [2, 0, 1]
    assert d["promedio_orden"] == [2000, None, 200] and d["series"]["Correctivo"] == [3000, 0, 0]


def test_resumen_compara_con_el_mismo_dia_del_mes_anterior():
    o = ordenes(*[fila(i, ing="2026-12-05") for i in range(3)],
                fila(10, ing="2026-11-05"), fila(11, ing="2026-11-20"), fila(12, ing="2026-11-21"),   # 21 es posterior al día 21? no: 21<=21
                fila(13, ing="2026-11-22"), fila(14, estatus="EN TALLER", ing="2026-10-01"))
    r = metricas.resumen(o, HOY, CFG)
    assert r["ingresos_mes"] == 3 and r["ingresos_mes_previo_mismo_dia"] == 3 and r["ingresos_delta_pct"] == 0.0
    assert r["abiertas"] == 1 and r["abiertas_antiguas"] == 1


def test_resumen_pct_correctivo_y_costo_del_mes():
    o = ordenes(fila(1, tipo="Correctivo Local", costo=100), fila(2, costo=50), fila(3, tipo="Correctivo Foráneo"), fila(4))
    r = metricas.resumen(o, HOY, CFG)
    assert r["pct_correctivo_mes"] == 50.0 and r["costo_mes"] == 150 and r["costo_disponible"]


def test_resumen_sin_ordenes_del_mes_no_divide_entre_cero():
    r = metricas.resumen(ordenes(fila(1, ing="2026-10-01")), HOY, CFG)
    assert r["pct_correctivo_mes"] is None and r["ingresos_delta_pct"] is None and r["dias_taller_mes"] is None


def test_mix_ticket_mes_actual_contra_anterior():
    o = ordenes(fila(1, ticket="LP", ing="2026-12-02"), fila(2, ticket="CP", ing="2026-12-03"), fila(3, ticket="LP", ing="2026-11-03"),
                fila(4, ticket="VOR LP", ing="2026-11-04"))
    d = metricas.mix_ticket(o, HOY)
    assert d["mes_actual"] == "diciembre" and d["mes_anterior"] == "noviembre"
    m = dict(zip(d["tickets"], zip(d["actual"], d["anterior"])))
    assert m == {"LP": (1, 1), "CP": (1, 0), "VOR LP": (0, 1)}


# ---------------------------------------------------------------- proyector

def fila_proy(placa, sig, pct, grupo="VERSA", estatus="", km=1000):
    return ["2020-01-01", grupo, placa, estatus, "VERSA", "CLIENTE", "MONTERREY", "0", "10000", "10000", str(km), str(pct), sig,
            "2026-01-01", "2026-06-01", 1]


def test_proyector_cuenta_semaforo_y_porcentaje():
    f = [fila_proy("A", "VENCIDO", 150), fila_proy("B", "VENCIDO", 120, grupo="HIACE"), fila_proy("C", "MAYOR A 1 MES", 20),
         fila_proy("D", "2026-12-30", 95), fila_proy("E", "KMS EN 0", 0)]
    p = metricas.proyector(f, CFG)
    assert (p["total"], p["vencidas"], p["menos_1_mes"], p["mayor_1_mes"], p["kms_en_cero"]) == (5, 2, 1, 1, 1)
    assert p["pct_vencidas"] == 40.0
    assert [x["placa"] for x in p["peores"]] == ["A", "B"] and p["peores"][0]["pct"] == 150.0
    assert {g["grupo"]: g["unidades"] for g in p["vencidas_por_grupo"]} == {"VERSA": 1, "HIACE": 1}


def test_proyector_lee_el_estatus_de_orden_aunque_venga_como_enlace_html():
    enlace = '<a class="text-primary" href="lp-mtto-DetailOrden.php?Id=1" target="_Blank">EN TALLER</a>'
    p = metricas.proyector([fila_proy("A", "VENCIDO", 110, estatus=enlace), fila_proy("B", "VENCIDO", 105, estatus="POR CITAR"),
                            fila_proy("C", "MAYOR A 1 MES", 5)], CFG)
    assert p["con_orden_abierta"] == {"EN TALLER": 1, "POR CITAR": 1}


def test_proyector_vacio_no_revienta():
    p = metricas.proyector([], CFG)
    assert p["total"] == 0 and p["pct_vencidas"] is None and p["peores"] == []


def test_serie_vencimiento_toma_los_ultimos_dias_y_marca_ultimo_y_previo():
    serie = {HOY - dt.timedelta(days=n): 5.0 + n / 10 for n in range(0, 300)}
    s = metricas.serie_vencimiento(serie, HOY, CFG)
    assert s["fechas"][-1] == HOY.isoformat() and len(s["fechas"]) == 181
    assert s["ultimo"]["valor"] == 5.0 and s["previo"]["valor"] == 5.1 and s["meta"] == CFG.meta_vencimiento_pct


# ---------------------------------------------------------------- conjunto

def test_construir_datos_trae_todas_las_secciones_y_es_json_serializable():
    import json
    v = [ENC, fila(1, ing="2026-12-10", ent="2026-12-11", costo=100), fila(2, estatus="EN TALLER", ing="2026-11-01")]
    d = metricas.construir_datos(v, [fila_proy("A", "VENCIDO", 130)], {HOY: 6.0, HOY - dt.timedelta(days=1): 5.9}, HOY, CFG,
                                 dt.datetime(2026, 12, 21, 8, 0))
    assert set(d) == {"meta", "config", "resumen", "ingresos", "diasTaller", "abiertasEstatus", "antiguedad", "abiertasAntiguas", "talleres",
                      "ciudades", "grupos", "costos", "tickets", "proyector", "vencimiento", "ticketsDelta", "pctCorrectivo", "mismoDia",
                      "histograma", "calendario", "costoFamilia", "demanda", "sparks", "insights"}
    assert d["meta"]["fechaLabel"] == "21 dic 2026" and d["meta"]["ordenes"] == 2
    json.dumps(d)


def test_construir_datos_sin_ordenes_validas_no_genera_nada():
    with pytest.raises(ValueError, match="ninguna orden"):
        metricas.construir_datos([ENC, fila(1, ing="", alta="")], [], {}, HOY, CFG, dt.datetime(2026, 12, 21))


# ---------------------------------------------------------------- indicadores del diseño v2
def test_histograma_reparte_las_cerradas_en_cubetas_y_suma_cien():
    o = ordenes(fila(1, ing="2026-12-10", ent="2026-12-10"), fila(2, ing="2026-12-10", ent="2026-12-10"),
                fila(3, ing="2026-12-10", ent="2026-12-11"), fila(4, ing="2026-12-01", ent="2026-12-04"),
                fila(5, ing="2026-11-20", ent="2026-12-18"), fila(6, estatus="EN TALLER", ing="2026-12-05"))
    h = metricas.histograma_dias(o, HOY, CFG)
    por = {c["rango"]: c["ordenes"] for c in h["cubetas"]}
    assert h["total"] == 5 and por["Mismo día"] == 2 and por["1 día"] == 1 and por["2 a 3 días"] == 1 and por["Más de 15 días"] == 1
    assert round(sum(c["pct"] for c in h["cubetas"])) == 100          # la abierta no entra


def test_histograma_sin_ordenes_no_divide_entre_cero():
    h = metricas.histograma_dias(ordenes(), HOY, CFG)
    assert h["total"] == 0 and all(c["pct"] is None for c in h["cubetas"])


def test_calendario_marca_los_dias_futuros_como_vacios_y_cuenta_los_ingresos():
    o = ordenes(fila(1, ing="2026-12-21"), fila(2, ing="2026-12-21"), fila(3, ing="2026-12-18"))   # hoy es lunes 21
    c = metricas.calendario_ingresos(o, HOY, semanas=4)
    assert len(c["semanas"]) == 4 and len(c["celdas"]) == 7 and c["dias"][0] == "Lun"
    assert c["celdas"][0][-1] == 2                                   # lunes de la semana actual
    assert c["celdas"][1][-1] is None                                # martes aún no ocurre
    assert c["celdas"][4][-2] == 1                                   # viernes 18
    assert c["maximo"] == 2


def test_demanda_cuenta_por_semana_y_ignora_lo_que_no_trae_fecha_de_kilometraje():
    def f(sig):
        r = fila_proy("A", sig, 90)
        return r
    filas = [f("2026-12-22"), f("2026-12-23"), f("2026-12-30"), f("2027-01-20"), f("2027-02-10"), f("MAYOR A 1 MES"), f("VENCIDO"), f("KMS EN 0")]
    d = metricas.demanda_proyectada(filas, HOY, CFG)
    assert [s["unidades"] for s in d["semanas"]] == [2, 1, 0, 0, 1] and d["total"] == 4      # el 10-feb queda fuera del horizonte
    assert len(d["semanas"]) == 5                                    # 35 días = 5 semanas


def test_demanda_respeta_el_horizonte_configurado():
    d = metricas.demanda_proyectada([fila_proy("A", "2026-12-22", 90)], HOY, config.Config(horizonte_demanda_dias=14))
    assert len(d["semanas"]) == 2


def test_porcentaje_correctivo_y_mismo_dia_por_mes():
    o = ordenes(fila(1, tipo="Correctivo Local", ing="2026-12-02", ent="2026-12-02"), fila(2, ing="2026-12-03", ent="2026-12-05"),
                fila(3, ing="2026-12-04", ent="2026-12-04"), fila(4, tipo="Correctivo Local", ing="2026-12-05", ent="2026-12-06"))
    assert metricas.pct_correctivo_por_mes(o, HOY)["valores"][-1] == 50.0
    assert metricas.mismo_dia_por_mes(o, HOY)["actual"] == 50.0


def test_delta_tickets_calcula_el_cambio_contra_el_mismo_tramo():
    d = metricas.delta_tickets({"tickets": ["LP", "CP"], "actual": [110, 5], "anterior": [100, 0]})
    assert d[0]["delta_pct"] == 10.0 and d[1]["delta_pct"] is None   # sin base no hay porcentaje


def test_lecturas_ordenan_por_urgencia_y_citan_el_umbral_usado():
    from mtto_dash import insights
    v = [ENC, fila(1, estatus="TRABAJO TERMINADO", ing="2026-10-01"), fila(2, estatus="EN TALLER", ing="2026-12-18")]
    d = metricas.construir_datos(v, [fila_proy("A", "VENCIDO", 130), fila_proy("B", "MAYOR A 1 MES", 10)], {HOY: 6.0, HOY - dt.timedelta(days=1): 5.9},
                                 HOY, CFG, dt.datetime(2026, 12, 21, 8, 0))
    lecturas = d["insights"]
    assert [x["nivel"] for x in lecturas] == sorted((x["nivel"] for x in lecturas), key=insights.NIVELES.get)
    primera = lecturas[0]
    assert primera["nivel"] == "alerta" and "30 días" in primera["titulo"] and "listas para cerrar" in primera["detalle"]
    assert any("6.00%" in x["titulo"] for x in lecturas)
    assert all(x["seccion"] in {"hoy", "flujo", "tiempo", "abiertas", "talleres", "proyector", "costos"} for x in lecturas)


def test_lecturas_cambian_con_el_umbral_configurado():
    v = [ENC, fila(1, estatus="EN TALLER", ing="2026-12-05")]
    d = metricas.construir_datos(v, [fila_proy("A", "MAYOR A 1 MES", 10)], {HOY: 3.0}, HOY, config.Config(umbral_antiguedad_dias=10),
                                 dt.datetime(2026, 12, 21))
    assert any("10 días" in x["titulo"] for x in d["insights"])


# ---------------------------------------------------------------- Dias Taller de Maxinet
ENC_DIAS = ENC + ["Dias Taller"]


def con_dias(valor, **kw):
    return fila(**kw) + [valor]


def ordenes_dias(*filas):
    return metricas.normalizar(metricas.filas_a_dicts([ENC_DIAS, *filas]), HOY)


def test_usa_dias_taller_de_maxinet_aunque_las_fechas_digan_otra_cosa():
    # fechas: 2 días de calendario; Maxinet (con horas) dice 1
    o = ordenes_dias(con_dias(1, id_=1, ing="2026-12-09", ent="2026-12-11"))
    assert o[0]["dias"] == 1.0


def test_medio_dia_de_maxinet_cuenta_como_mismo_dia_y_cae_en_su_cubeta():
    o = ordenes_dias(con_dias("0.5", id_=1, ing="2026-12-10", ent="2026-12-10"), con_dias("0.5", id_=2, ing="2026-12-11", ent="2026-12-11"),
                     con_dias(3, id_=3, ing="2026-12-08", ent="2026-12-11"))
    assert metricas.mismo_dia_por_mes(o, HOY)["actual"] == 66.7
    h = {c["rango"]: c["ordenes"] for c in metricas.histograma_dias(o, HOY, CFG)["cubetas"]}
    assert h["Mismo día"] == 2 and h["2 a 3 días"] == 1 and sum(h.values()) == 3          # ninguna orden se pierde entre cubetas


def test_si_dias_taller_viene_vacio_o_invalido_se_calcula_con_las_fechas():
    o = ordenes_dias(con_dias("", id_=1, ing="2026-12-09", ent="2026-12-11"), con_dias("n/d", id_=2, ing="2026-12-09", ent="2026-12-12"),
                     con_dias(-4, id_=3, ing="2026-12-09", ent="2026-12-10"))
    assert [x["dias"] for x in o] == [2, 3, 1]


def test_las_abiertas_siguen_contando_desde_el_ingreso_sin_importar_dias_taller():
    o = ordenes_dias(con_dias("0.5", id_=1, estatus="EN TALLER", ing="2026-12-01"))
    assert o[0]["dias"] == 20


def test_la_hoja_sin_la_columna_dias_taller_sigue_funcionando():
    assert ordenes(fila(1, ing="2026-12-10", ent="2026-12-12"))[0]["dias"] == 2
