"""F6: vigilancia de los modelos 720 y 721 (R16), sin sanciones.

Sin red y sin base real. Reglas leídas en el RGAT (RD 1065/2007): art. 42 bis
(cuentas), 42 ter (valores, IIC y seguros), 42 quater (monedas virtuales) y
54 bis (inmuebles). Plan: docs/PLAN_FISCALIDAD.md, F6; spec S7.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
import pytest

from cartera.irpf.informativas import PLAZO, modelos_720_721

ETF = "IE00B4L5Y983.DE"
ACC = "US0378331005.DE"


class Mercado:
    """Precios por ticker {fecha: cierre}; todo en euros."""

    def __init__(self, precios=None):
        self._p = precios or {}

    def warm(self, t): pass
    def currency(self, t): return "EUR"
    def base_factor(self, c): return (c, 1.0)
    def fx_series(self, c): return None
    def fx_now(self, c): return 1.0
    def last_price(self, t): return None

    def price_series(self, t):
        p = self._p.get(t)
        return None if p is None else pd.Series(list(p.values()), index=pd.to_datetime(list(p)))


def mov(i, side, qty, price, date, ticker, kind="", source_id=None):
    return {"id": i, "date": date, "ticker": ticker, "side": side, "quantity": qty,
            "price": price, "fee": 0.0, "name": "", "kind": kind, "source_id": source_id}


def bloque(out, modelo, nombre):
    return next(b for b in out["bloques"] if b["modelo"] == modelo and b["bloque"] == nombre)


PRECIOS = {ETF: {"2024-12-30": 100.0, "2025-12-31": 120.0},
           ACC: {"2025-10-01": 200.0, "2025-11-03": 220.0, "2025-12-31": 240.0}}


def test_valores_por_encima_de_50000_en_entidad_extranjera_obligan():
    movs = [mov(1, "buy", 600, 80.0, "2024-03-01", ETF, kind="ETF")]
    out = modelos_720_721(movs, 2024, Mercado(PRECIOS),
                          entidades={ETF: {"entidad": "Broker DE", "pais": "DE"}})
    b = bloque(out, "720", "valores")
    assert b["valor"] == pytest.approx(60000.0)
    assert b["supera_umbral"] is True and b["obligacion"] == "sí"
    assert b["plazo"] == "del 1 de enero al 31 de marzo de 2025" == PLAZO.format(ano=2025)
    (linea,) = b["lineas"]
    # Una IIC (ETF) va a su valor liquidativo a 31-12 (RGAT 42 ter.2).
    assert linea["regla"] == "valor a 31-12" and linea["valor"] == pytest.approx(60000.0)


def test_solo_entidades_espanolas_no_obligan():
    movs = [mov(1, "buy", 600, 80.0, "2024-03-01", ETF, kind="ETF")]
    out = modelos_720_721(movs, 2024, Mercado(PRECIOS),
                          entidades={ETF: {"entidad": "Banco ES", "pais": "ES"}})
    b = bloque(out, "720", "valores")
    assert b["valor"] == 0.0 and b["obligacion"] == "no"
    assert b["excluidas_es"] == [ETF]


def test_sin_precio_es_indeterminado_y_valor_none():
    movs = [mov(1, "buy", 600, 80.0, "2024-03-01", ETF, kind="ETF")]
    out = modelos_720_721(movs, 2024, Mercado({}),
                          entidades={ETF: {"entidad": "Broker DE", "pais": "DE"}})
    b = bloque(out, "720", "valores")
    assert b["valor"] is None and b["obligacion"] == "indeterminado" and b["why"]
    assert b["lineas"][0]["valor"] is None and b["lineas"][0]["why"]


def test_sin_entidad_apuntada_es_indeterminado():
    movs = [mov(1, "buy", 600, 80.0, "2024-03-01", ETF, kind="ETF")]
    b = bloque(modelos_720_721(movs, 2024, Mercado(PRECIOS)), "720", "valores")
    assert b["obligacion"] == "indeterminado" and b["sin_entidad"] == [ETF]


def test_accion_cotizada_va_por_la_media_del_cuarto_trimestre():
    """RGAT 42 ter.6 remite a la Ley 19/1991, cuyo art. 15 valora las acciones
    negociadas por su «valor de negociación media del cuarto trimestre»."""
    movs = [mov(1, "buy", 250, 150.0, "2025-01-10", ACC, kind="Acción")]
    out = modelos_720_721(movs, 2025, Mercado(PRECIOS), hoy="2026-01-15",
                          entidades={ACC: {"entidad": "Broker DE", "pais": "DE"}})
    (linea,) = bloque(out, "720", "valores")["lineas"]
    assert linea["regla"] == "media del 4.º trimestre"
    assert linea["valor"] == pytest.approx(250 * (200 + 220 + 240) / 3)
    assert linea["valor_31_12"] == pytest.approx(250 * 240.0)


def test_segundo_ano_sube_15000_no_obliga_y_25000_si():
    movs = [mov(1, "buy", 600, 80.0, "2024-03-01", ETF, kind="ETF")]
    ent = {ETF: {"entidad": "Broker DE", "pais": "DE"}}
    # 2025: 600 × 120 = 72.000. Declarado en 2024: 57.000 (+15.000) o 47.000 (+25.000).
    for declarado, esperado in ((57000.0, "no"), (47000.0, "sí")):
        dec = [{"ano": 2024, "modelo": "720", "bloque": "valores", "valor": declarado}]
        b = bloque(modelos_720_721(movs, 2025, Mercado(PRECIOS), entidades=ent,
                                   declarados=dec, hoy="2026-02-01"), "720", "valores")
        assert b["ultimo_declarado"] == {"ano": 2024, "valor": declarado}
        assert b["incremento"] == pytest.approx(72000.0 - declarado)
        assert b["obligacion"] == esperado, declarado


def test_extincion_de_la_titularidad_obliga_tras_una_declaracion():
    movs = [mov(1, "buy", 600, 80.0, "2024-03-01", ETF, kind="ETF"),
            mov(2, "sell", 600, 110.0, "2025-06-01", ETF, kind="ETF")]
    ent = {ETF: {"entidad": "Broker DE", "pais": "DE"}}
    dec = [{"ano": 2024, "modelo": "720", "bloque": "valores", "valor": 60000.0}]
    b = bloque(modelos_720_721(movs, 2025, Mercado(PRECIOS), entidades=ent, declarados=dec,
                               hoy="2026-02-01"), "720", "valores")
    assert b["extinguidas"] == [ETF] and b["obligacion"] == "sí"
    # Sin declaración anterior, la venta no obliga a nada.
    b = bloque(modelos_720_721(movs, 2025, Mercado(PRECIOS), entidades=ent,
                               hoy="2026-02-01"), "720", "valores")
    assert b["obligacion"] == "no"


def test_ejercicio_sin_terminar_es_indeterminado():
    movs = [mov(1, "buy", 600, 80.0, "2024-03-01", ETF, kind="ETF")]
    b = bloque(modelos_720_721(movs, 2025, Mercado(PRECIOS), hoy="2025-06-01",
                               entidades={ETF: {"entidad": "B", "pais": "DE"}}), "720", "valores")
    assert b["obligacion"] == "indeterminado" and "no ha terminado" in b["why"]


def test_721_con_el_saldo_de_okx_a_31_12():
    movs = [mov(1, "buy", 1.0, 60000.0, "2024-02-01", "BTC-EUR", kind="Cripto",
                source_id="okx:1")]
    m = Mercado({"BTC-EUR": {"2024-12-31": 90000.0}})
    ent = {"custodio:OKX": {"entidad": "OKX", "pais": "MT"}}
    b = bloque(modelos_720_721(movs, 2024, m, entidades=ent, hoy="2025-01-10"),
               "721", "monedas_virtuales")
    assert b["valor"] == pytest.approx(90000.0) and b["obligacion"] == "sí"
    assert b["lineas"][0]["clave"] == "custodio:OKX"
    # Las monedas virtuales no entran en el bloque de valores del 720.
    vb = bloque(modelos_720_721(movs, 2024, m, entidades=ent, hoy="2025-01-10"), "720", "valores")
    assert vb["lineas"] == []
    # Sin decir dónde está OKX, no se sabe.
    b = bloque(modelos_720_721(movs, 2024, m, hoy="2025-01-10"), "721", "monedas_virtuales")
    assert b["obligacion"] == "indeterminado"


def test_cuentas_e_inmuebles_no_salen_del_libro_y_no_hay_sanciones():
    out = modelos_720_721([], 2024, Mercado())
    for nombre in ("cuentas", "inmuebles"):
        b = bloque(out, "720", nombre)
        assert b["valor"] is None and b["obligacion"] == "indeterminado" and b["why"]
    assert "C-788/19" in out["nota_sanciones"]
    assert "no es asesoramiento" in out["etiqueta"]
