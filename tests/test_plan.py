"""El plan del inversor: aportaciones, objetivo y avisos.

Casi todo lo de aquí fija un SILENCIO o una forma de decir las cosas, no un
número. Es deliberado: un panel de avisos que habla de más deja de leerse, y a
partir de ese momento no avisa de nada aunque siga funcionando.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


from cartera.plan import AVISO, INFO, attention, contribution_stats, goal_progress, monthly_flows


def pos(tk, **kw):
    base = {"ticker": tk, "name": tk, "weight": 50.0, "market_value": 1000.0,
            "valued": True, "has_history": True, "ter": 0.2, "target": None,
            "oversold": 0.0, "why": None}
    base.update(kw)
    return base


def facts(**kw):
    base = {"positions": [pos("AAA"), pos("BBB")], "total": 2000.0,
            "n_undated": 0, "months_since_contribution": 0,
            "eff_n_corr": None, "eff_n_weights": None, "coverage_pct": 100.0}
    base.update(kw)
    return base


def claves(avisos):
    return [a["key"] for a in avisos]


# ── la forma de un aviso ──────────────────────────────────────────────────
def test_todo_aviso_dice_que_pasa_a_quien_afecta_y_por_que_importa():
    """Si falta cualquiera de las tres, el aviso no está terminado: obliga a
    quien lo lee a investigar por su cuenta qué le están contando."""
    a = attention(facts(n_undated=3, coverage_pct=70.0,
                        positions=[pos("AAA", valued=False, why="sin precio", ter=None)],
                        total=0.0))
    assert a, "algo tenía que saltar"
    for x in a:
        assert x["title"] and x["scope"] and x["why"], x
        assert x["level"] in (AVISO, INFO)


def test_ningun_aviso_es_una_orden_de_comprar_o_vender():
    """El panel tiene MEDIDO que no sabe hacer timing. Un aviso describe un
    hecho; en cuanto dice qué hacer, promete algo que no puede cumplir."""
    a = attention(facts(
        positions=[pos("AAA", weight=60.0, target=30.0, ter=None, has_history=False),
                   pos("BBB", weight=40.0, target=70.0)],
        eff_n_corr=1.2, eff_n_weights=1.9, coverage_pct=55.0,
        months_since_contribution=9, n_undated=2))
    texto = " ".join(f"{x['title']} {x['why']}" for x in a).lower()
    for verbo in VERBOS_DE_ORDEN:
        assert verbo not in texto, f"aparece «{verbo}»"


VERBOS_DE_ORDEN = ("deberías", "compra", "vende", "recomend", "conviene",
                   "aprovecha", "es momento")


def _textos(x):
    """Todas las cadenas de una salida anidada, claves incluidas."""
    if isinstance(x, dict):
        return [t for k, v in x.items() for t in (str(k), *_textos(v))]
    if isinstance(x, (list, tuple)):
        return [t for v in x for t in _textos(v)]
    return [x] if isinstance(x, str) else []


def test_ningun_texto_fiscal_es_una_orden():
    """Plan §3.3: lo fiscal describe «qué pasaría», nunca «qué hacer». Se
    recorren TODOS los textos que producen los módulos del IRPF, con un libro
    que pasa por cada rama que escribe algo: cambio que falta, títulos que no
    están, símbolo sin ISIN, saldo sin año, hecho sin fecha, año sin escala."""
    from cartera.irpf.ejercicio import ejercicio
    from cartera.irpf.lotes import hechos_fiscales, publicar

    class Mercado:
        def warm(self, t): pass
        def currency(self, t): return "USD" if t == "USX" else "EUR"
        def base_factor(self, c): return (c, 1.0)
        def fx_series(self, c): return None
        def fx_now(self, c): return None if c == "USD" else 1.0
        def last_price(self, t): return 1.0

    def m(i, side, q, px, date, tk):
        return {"id": i, "date": date, "ticker": tk, "side": side, "quantity": q,
                "price": px, "fee": 0.0, "name": "", "kind": ""}

    movs = [m(1, "buy", 10, 100, "2023-01-01", "IE00B4L5Y983.SG"),
            m(2, "sell", 10, 50, "2023-05-01", "IE00B4L5Y983.DE"),
            m(3, "buy", 1, 10, "2024-01-01", "USX"),
            m(4, "sell", 1, 12, "2025-01-01", "USX"),
            m(5, "div", 1, 5, "2025-02-01", "USX"),
            m(6, "sell", 3, 1, "2025-03-01", "0P0001CLDK.F"),
            m(7, "sell", 1, 1, "", "ZZZ"),
            # F3: dividendo con país sin convenio, otro sin desglosar y un gasto.
            {**m(8, "div", 1, 100, "2025-04-01", "BRX"), "fee": 30.0,
             "div_pais": "BR", "ret_origen": 30.0, "ret_es": 0.0},
            {**m(9, "div", 1, 100, "2025-04-02", "USY"), "fee": 30.0,
             "div_pais": "US", "ret_origen": 30.0, "ret_es": 0.0},
            {**m(10, "div", 1, 50, "2025-04-03", "BRX"), "fee": 5.0},
            m(11, "gasto", 0, 12, "2025-12-31", "BRX"),
            # F5: permuta sin valor del dólar, par con euro, recompensa y un par
            # contra otra cripto, que no tiene valor en euros.
            {**m(12, "buy", 1, 100, "2025-01-05", "BTC-EUR"), "kind": "Cripto"},
            {**m(13, "sell", 0.5, 3000, "2025-01-06", "BTC-USDC"), "kind": "Cripto"},
            {**m(14, "buy", 1, 0.1, "2025-01-07", "ETH-BTC"), "kind": "Cripto"},
            {**m(15, "recompensa", 1, 10, "2025-01-08", "SOL-USDT"), "kind": "Cripto"},
            {**m(16, "recompensa", 1, 10, "2025-01-09", "SOL-EUR"), "kind": "Cripto"}]
    from cartera.irpf.cripto import saldos_fin_de_ano
    hechos = hechos_fiscales(movs, Mercado())
    saldos = [{"id": 1, "ano_origen": None, "cajon": "ganancias", "importe": 10.0}]
    salidas = [publicar(h) for h in hechos]
    salidas += [ejercicio(hechos, a, saldos) for a in (2010, 2023, 2024, 2025, 2027)]
    salidas += [saldos_fin_de_ano(movs, 2025, Mercado(), hoy=h) for h in ("2026-01-02", "2025-06-01")]
    texto = " ".join(_textos(salidas)).lower()
    assert "sin año" in texto and "homogeneidad sin confirmar" in texto  # sí hay texto
    assert "sin tipo de convenio" in texto and "recuperable en origen" in texto
    assert "sin desglosar" in texto
    assert "clasificación sin confirmar" in texto and "criptomonedas" in texto
    assert "sin valor en euros de btc" in texto and "no ha terminado" in texto
    for verbo in VERBOS_DE_ORDEN:
        assert verbo not in texto, f"aparece «{verbo}»"


def test_ningun_texto_fiscal_de_f6_es_una_orden():
    """F6: donación, herencia, derechos, liberadas, DT 9ª y modelos 720/721.
    Un libro que pasa por cada rama que escribe algo, claves incluidas."""
    import pandas as pd

    from cartera.irpf.ejercicio import ejercicio
    from cartera.irpf.informativas import modelos_720_721
    from cartera.irpf.lotes import hechos_fiscales, publicar

    class Mercado:
        def warm(self, t): pass
        def currency(self, t): return "EUR"
        def base_factor(self, c): return (c, 1.0)
        def fx_series(self, c): return None
        def fx_now(self, c): return 1.0
        def last_price(self, t): return 1.0
        def price_series(self, t):
            return pd.Series([100.0], index=pd.to_datetime(["2025-12-31"])) if t == "AAA" else None

    def m(i, side, q, px, date, tk="AAA", kind=""):
        return {"id": i, "date": date, "ticker": tk, "side": side, "quantity": q,
                "price": px, "fee": 0.0, "name": "", "kind": kind, "source_id": None}

    movs = [m(1, "buy", 10, 1, "1990-01-01"), m(2, "buy", 10, 20, "2024-01-01"),
            m(3, "liberadas", 2, 0, "2024-06-01"), m(4, "venta_derechos", 10, 1, "2025-01-02"),
            m(5, "donacion", 12, 5, "2025-02-01"), m(6, "herencia_in", 1000, 60, "2023-01-01"),
            m(7, "sell", 1, 70, "2025-03-01"), m(8, "donacion_in", 1, 5, "2025-03-02", "BBB"),
            m(9, "liberadas", 1, 0, "2025-03-03", "CCC"),
            m(10, "buy", 1, 100, "2025-01-01", "BTC-EUR", "Cripto")]
    hechos = hechos_fiscales(movs, Mercado())
    salidas = [publicar(h) for h in hechos] + [ejercicio(hechos, 2025), ejercicio(hechos, 2023)]
    ent = {"AAA": {"entidad": "X", "pais": "DE"}, "BBB": {"entidad": "Y", "pais": "ES"}}
    dec = [{"ano": 2024, "modelo": "720", "bloque": "valores", "valor": 1.0}]
    for hoy in ("2026-02-01", "2025-06-01"):
        salidas.append(modelos_720_721(movs, 2025, Mercado(), ent, dec, hoy=hoy))
    salidas.append(modelos_720_721(movs, 2025, Mercado(), {}, (), hoy="2026-02-01"))
    texto = " ".join(_textos(salidas)).lower()
    assert "dt 9ª" in texto and "pacto sucesorio" in texto and "c-788/19" in texto
    assert "sts 616/2024" in texto and "101.6" in texto and "falta la entidad" in texto
    for verbo in VERBOS_DE_ORDEN:
        assert verbo not in texto, f"aparece «{verbo}»"


# ── cuándo se calla ───────────────────────────────────────────────────────
def test_una_cartera_sana_no_genera_ruido():
    assert attention(facts()) == []


def test_una_desviacion_pequena_no_se_avisa():
    """Un peso nunca cae exacto en su objetivo. Sin banda muerta, el panel
    avisaría todos los días y dejaría de leerse."""
    a = attention(facts(positions=[pos("AAA", weight=52.0, target=50.0),
                                   pos("BBB", weight=48.0, target=50.0)]))
    assert a == []


def test_una_desviacion_grande_si():
    a = attention(facts(positions=[pos("AAA", weight=58.0, target=50.0),
                                   pos("BBB", weight=42.0, target=50.0)]))
    assert [k for k in claves(a) if k.startswith("drift:")] == ["drift:AAA", "drift:BBB"]
    assert "8.0 puntos más" in a[0]["title"]


def test_sin_objetivo_declarado_no_hay_desviacion_que_avisar():
    """Que nadie haya decidido un peso no significa que el actual esté mal."""
    a = attention(facts(positions=[pos("AAA", weight=95.0, target=None),
                                   pos("BBB", weight=5.0, target=None)]))
    assert not [k for k in claves(a) if k.startswith("drift:")]


# ── lo que sí es grave ────────────────────────────────────────────────────
def test_una_posicion_sin_valorar_es_AVISO_y_dice_que_falta():
    a = attention(facts(positions=[pos("AAA", valued=False, why="sin tipo de cambio")]))
    x = [i for i in a if i["key"] == "sin_valorar"][0]
    assert x["level"] == AVISO
    assert "sin tipo de cambio" in x["missing"]
    assert "menor que el que tienes" in x["why"]


def test_las_ventas_de_mas_se_tratan_como_error_de_DATOS():
    a = attention(facts(positions=[pos("AAA", oversold=3.0)]))
    x = [i for i in a if i["key"] == "oversold"][0]
    assert x["level"] == AVISO
    assert "falta alguna compra" in x["why"]


def test_sin_historico_sube_a_aviso_solo_si_pesa():
    poco = attention(facts(positions=[pos("AAA", weight=5.0, market_value=100.0, has_history=False),
                                      pos("BBB", weight=95.0, market_value=1900.0)]))
    mucho = attention(facts(positions=[pos("AAA", weight=50.0, market_value=1000.0, has_history=False),
                                       pos("BBB", weight=50.0, market_value=1000.0)]))
    assert [i for i in poco if i["key"] == "sin_historico"][0]["level"] == INFO
    assert [i for i in mucho if i["key"] == "sin_historico"][0]["level"] == AVISO


def test_sin_ter_no_dice_que_no_cueste_nada():
    a = attention(facts(positions=[pos("AAA", ter=None), pos("BBB")]))
    x = [i for i in a if i["key"] == "sin_ter"][0]
    assert "no se sabe cuánto" in x["why"]
    assert "KID" in x["missing"]


def test_los_avisos_van_antes_que_los_informativos():
    a = attention(facts(positions=[pos("AAA", valued=False, why="sin precio"),
                                   pos("BBB", weight=60.0, target=40.0)]))
    niveles = [x["level"] for x in a]
    assert niveles == sorted(niveles, key=lambda l: 0 if l == AVISO else 1)


# ── calendario de aportaciones ────────────────────────────────────────────
def test_los_meses_vacios_aparecen_a_cero():
    """Comprimir el calendario saltándose los meses sin nada pega una barra a
    la siguiente y hace parecer constante un ritmo que tuvo parones."""
    filas = monthly_flows(["2024-01-15", "2024-04-10"], [100.0, 200.0])
    assert [r["month"] for r in filas] == ["2024-01", "2024-02", "2024-03", "2024-04"]
    assert [r["in"] for r in filas] == [100.0, 0.0, 0.0, 200.0]


def test_entradas_y_salidas_no_se_netean():
    """«Aporté 1.000 y retiré 1.000» y «no hice nada» son dos meses muy
    distintos, y el neto los confunde en uno solo."""
    filas = monthly_flows(["2024-01-05", "2024-01-20"], [1000.0, -1000.0])
    assert filas[0]["in"] == 1000.0 and filas[0]["out"] == 1000.0
    assert filas[0]["net"] == 0.0


def test_los_dividendos_van_a_su_propia_columna():
    filas = monthly_flows(["2024-01-05"], [0.0], [45.0])
    assert filas[0]["div"] == 45.0 and filas[0]["in"] == 0.0


def test_la_media_mensual_reparte_entre_los_meses_TRANSCURRIDOS():
    """Dividir sólo entre los meses en que se aportó contesta «cuánto aporto
    cuando aporto», que no es lo que nadie quiere saber — y sale más alto."""
    filas = monthly_flows(["2024-01-15", "2024-04-10"], [100.0, 200.0])
    s = contribution_stats(filas)
    assert s["months"] == 4 and s["n_months_with_in"] == 2
    assert s["avg_month"] == 75.0          # 300/4, no 300/2


def test_los_meses_desde_la_ultima_aportacion_se_cuentan_hasta_hoy():
    filas = monthly_flows(["2024-01-15", "2024-04-10"], [100.0, 200.0])
    assert contribution_stats(filas, today="2024-09")["months_since"] == 5


def test_un_calendario_vacio_no_inventa_medias():
    s = contribution_stats([])
    assert s["avg_month"] is None and s["months_since"] is None


# ── objetivo propio ───────────────────────────────────────────────────────
def test_el_progreso_es_un_hecho_y_no_una_fecha_de_llegada():
    """Decir «a este ritmo llegas en 2034» exige suponer una rentabilidad
    futura. Este panel tiene medido que no sabe pronosticar."""
    g = goal_progress({"capital": 100000.0, "monthly": 500.0}, value=37000.0,
                      contributed_12m=5520.0)
    assert g["pct"] == 37.0
    assert g["missing"] == 63000.0
    assert g["plan_12m"] == 6000.0 and g["plan_pct"] == 92.0
    assert not any("año" in str(k) or "eta" in str(k) for k in g)


def test_sin_objetivo_declarado_no_hay_nada_que_medir():
    assert goal_progress(None, value=1000.0) is None
    assert goal_progress({}, value=1000.0) is None


def test_sin_aportacion_prevista_se_mide_el_capital_igualmente():
    g = goal_progress({"capital": 50000.0}, value=10000.0)
    assert g["pct"] == 20.0 and "plan_pct" not in g


def test_un_reparto_50_50_no_es_concentracion():
    """En una cartera de dos posiciones, CUALQUIER reparto deja las dos por
    encima de un tercio. Avisar de que un 50/50 está concentrado es ruido: ese
    reparto es una decisión, no un descuido."""
    assert attention(facts(positions=[pos("AAA", weight=50.0), pos("BBB", weight=50.0)])) == []


def test_el_mismo_peso_SI_es_concentracion_con_muchas_posiciones():
    """50% entre dos es la mitad; 50% entre ocho es que siete no pintan nada."""
    otras = [pos(f"P{i}", weight=50.0 / 7, market_value=100.0) for i in range(7)]
    a = attention(facts(positions=[pos("AAA", weight=50.0, market_value=700.0), *otras],
                        total=1400.0))
    assert "concentracion:AAA" in claves(a)
    x = [i for i in a if i["key"] == "concentracion:AAA"][0]
    assert "reparto igual daría" in x["why"]


def test_un_split_sin_resolver_es_AVISO_y_explica_que_rompe():
    """Es el único de la lista que puede dividir el patrimonio por diez sin dar
    un solo error, así que no puede quedarse en informativo."""
    a = attention(facts(splits=[{"ticker": "AAA", "date": "2024-06-10", "ratio": 10.0,
                                 "kind": "split", "n_movements": 2, "qty_now": 10}]))
    x = [i for i in a if i["key"].startswith("split:")][0]
    assert x["level"] == AVISO
    assert "divididos por 10" in x["why"]
    assert "no se puede deducir del número" in x["missing"]


# ── diario de cartera ─────────────────────────────────────────────────────
def test_el_diario_mezcla_movimientos_e_hitos_y_va_del_mas_reciente():
    from cartera.plan import diary
    movs = [{"date": "2024-01-15", "side": "buy", "ticker": "AAA", "name": "AAA",
             "quantity": 10, "price": 100}]
    d = diary(movs, nav=[1.0, 1.2], dates=["2024-01-10", "2024-06-01"],
              drawdown={"max": -0.3, "peak": "2024-02-01", "trough": "2024-03-01",
                        "recovered": None, "days_down": 29})
    assert [x["date"] for x in d] == sorted([x["date"] for x in d], reverse=True)
    assert {x["kind"] for x in d} == {"mov", "high", "dd"}


def test_un_maximo_solo_merece_linea_si_es_un_ESCALON():
    """Una cartera en subida hace máximo casi todas las sesiones, y deduplicar
    por mes tampoco basta: sigue habiendo uno cada mes, y el diario acaba siendo
    once líneas de «máximo» y dos de todo lo demás. Un máximo cuenta cuando es
    un salto sobre el último contado, no cuando es un céntimo más que ayer."""
    from cartera.plan import diary
    nav = [1.0 + i * 0.01 for i in range(40)]        # sube un 1% cada sesión
    fechas = [f"2024-01-{d:02d}" for d in range(1, 32)] + [f"2024-02-{d:02d}" for d in range(1, 10)]
    d = [x for x in diary([], nav=nav, dates=fechas) if x["kind"] == "high"]
    assert 2 <= len(d) <= 4                  # los escalones, no las 39 sesiones
    # y cada uno está al menos un 10% por encima del anterior
    vals = [float(x["detail"].split("vale ")[1].split(" ")[0].replace(",", ".")) for x in d]
    from itertools import pairwise
    for a, b in pairwise(sorted(vals)):
        assert b >= a * 1.09


def test_una_cartera_sin_nada_que_contar_devuelve_un_diario_vacio():
    from cartera.plan import diary
    assert diary([], nav=None, dates=None) == []


def test_un_movimiento_sin_fecha_no_entra_en_la_cronologia():
    from cartera.plan import diary
    assert diary([{"date": "", "side": "buy", "ticker": "AAA"}]) == []


def test_una_caida_sin_recuperar_no_inventa_la_linea_de_recuperacion():
    from cartera.plan import diary
    d = diary([], drawdown={"max": -0.2, "peak": "2024-01-01",
                            "trough": "2024-03-01", "recovered": None})
    assert "rec" not in {x["kind"] for x in d}


def test_ningun_texto_fiscal_de_f7_es_una_orden():
    """F7: el bloque de la Cuenta Financia Europa, con errores, avisos,
    supuestos y lagunas, claves incluidas."""
    from cartera.irpf import cuenta_fe as C
    from cartera.irpf.lotes import hechos_fiscales

    class Mercado:
        def warm(self, t): pass
        def currency(self, t): return "EUR"
        def base_factor(self, c): return (c, 1.0)
        def fx_series(self, c): return None
        def fx_now(self, c): return 1.0
        def last_price(self, t): return None

    def m(i, side, q, px, date, cuenta=None):
        return {"id": i, "date": date, "ticker": "IE00B4L5Y983.DE", "side": side,
                "quantity": q, "price": px, "fee": 0.0, "name": "", "kind": "",
                "cuenta": cuenta}

    movs = [m(1, "buy", 10, 100, "2026-01-01"), m(2, "sell", 10, 80, "2026-03-01"),
            m(3, "buy", 10, 80, "2026-03-15", "CAIFE"), m(4, "sell", 5, 90, "2026-04-01", "CAIFE")]
    ev = [{"id": 1, "tipo": "aportacion", "fecha": "2026-01-01", "importe": 20_000},
          {"id": 2, "tipo": "aportacion", "fecha": "2026-02-01", "importe": 200_000},
          {"id": 3, "tipo": "disposicion", "fecha": "2027-01-01", "importe": 5, "valor_liquidativo": None},
          {"id": 4, "tipo": "disposicion", "fecha": "2032-01-02", "importe": 9, "valor_liquidativo": 8},
          {"id": 5, "tipo": "disposicion", "fecha": "2032-01-02", "importe": 30_000,
           "valor_liquidativo": 30_000}]
    h = hechos_fiscales(movs, Mercado())
    salidas = [C.del_ano(ev, movs, a, Mercado(), hoy="2032-06-01", hechos=h) for a in (2026, 2032)]
    texto = " ".join(_textos(salidas)).lower()
    assert "150.000" in texto and "valor liquidativo" in texto and "33.5" in texto
    assert "95 ter.10" in texto and "sin precio" in texto
    for verbo in VERBOS_DE_ORDEN:
        assert verbo not in texto, f"aparece «{verbo}»"


def test_ningun_texto_del_simulador_es_una_orden_ni_elige_escenario():
    """Plan §3.3 y F8: el simulador describe qué cambiaría en cada escenario.
    Además de las órdenes, no puede calificar uno frente a otro: «mejor» o
    «peor» ya es elegir. Se recorren textos y claves de todas las ramas que
    escriben algo: pérdida diferida, día D, permuta, saldo que caduca y cambio
    que falta."""
    from test_irpf_cripto import LIBRO, USD_090
    from test_irpf_cripto import Mercado as MercadoCripto
    from test_irpf_lotes import FakeMarket, mov

    from cartera.irpf.simulador import comparar, simular

    etf = "IE00B4L5Y983.DE"
    salidas = [
        simular([mov(1, "buy", 10, 100.0, "2025-01-10", etf),
                 mov(2, "buy", 5, 100.0, "2025-10-15", etf)], FakeMarket(),
                ticker=etf, qty=10, price=50.0, hoy="2025-11-29"),
        simular(LIBRO[:2], MercadoCripto(USD_090), ticker="BTC-USDC", qty=1, price=1.0,
                hoy="2025-02-01"),
        simular([mov(1, "buy", 10, 100.0, "2024-01-10", "USX")],
                FakeMarket(ccy={"USX": "USD"}, fx={}), ticker="USX", qty=10, price=150.0,
                hoy="2025-11-29"),
        comparar([mov(1, "buy", 10, 300.0, "2021-01-10", "AAA"),
                  mov(2, "sell", 10, 100.0, "2021-06-01", "AAA"),
                  mov(3, "buy", 10, 100.0, "2024-01-10", "0P0001CLDK.F")], FakeMarket(),
                 ticker="0P0001CLDK.F", qty=10, price=150.0, hoy="2025-11-29",
                 fechas=("2025-12-15",)),
    ]
    texto = " ".join(_textos(salidas)).lower()
    assert "caduca al cierre" in texto and "valores homogéneos" in texto
    for verbo in (*VERBOS_DE_ORDEN, "mejor", "peor"):
        assert verbo not in texto, f"aparece «{verbo}»"
