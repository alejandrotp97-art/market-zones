"""F5: cripto como permuta (R12), recompensas y saldos a 31-12 por custodio.

Sin red y sin base real: el mercado entra por parámetro y la base es temporal.
Plan: docs/PLAN_FISCALIDAD.md, F5; spec S6 de odd/tasks/fiscalidad-avanzada.md.
"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
import pytest

from cartera.irpf import cripto
from cartera.irpf.ejercicio import ejercicio
from cartera.irpf.lotes import hechos_fiscales
from cartera.positions import compute


class Mercado:
    """EUR por USD fijado por tramos de fecha; los pares cotizan en su quote."""

    def __init__(self, usd=None, precios=None):
        # `usd`: {fecha_desde: EUR por USD}. None = sin cambio del dólar.
        self._usd = usd
        self._precios = precios or {}

    def warm(self, t):
        pass

    def currency(self, t):
        return "EUR"

    def base_factor(self, c):
        return (c, 1.0)

    def fx_series(self, c):
        if c != "USD" or not self._usd:
            return None
        return pd.Series(list(self._usd.values()), index=pd.to_datetime(list(self._usd)))

    def fx_now(self, c):
        return 1.0 if c == "EUR" else None

    def last_price(self, t):
        return None

    def price_series(self, t):
        p = self._precios.get(t)
        return None if p is None else pd.Series(list(p.values()), index=pd.to_datetime(list(p)))


def mov(i, side, qty, price, date, ticker, fee=0.0, source_id=None):
    return {"id": i, "date": date, "ticker": ticker, "side": side, "quantity": qty,
            "price": price, "fee": fee, "name": "", "kind": "Cripto",
            "source_id": source_id}


def trans(hechos, clave=None):
    return [h for h in hechos if h["tipo"] == "transmision"
            and (clave is None or h["clave"] == clave)]


USD_090 = {"2020-01-01": 0.90}
LIBRO = [mov(1, "buy", 30000, 0.90, "2024-01-10", "USDC-EUR"),
         mov(2, "buy", 1, 30000, "2024-03-01", "BTC-USDC"),
         mov(3, "sell", 1, 35000, "2025-02-01", "BTC-EUR")]


# ── R12: el par es una permuta, dos transmisiones ─────────────────────────
def test_adquirir_btc_con_usdc_transmite_los_usdc_al_valor_en_euros():
    """30000 USDC adquiridos a 0,90 €; a 0,90 € por dólar la permuta vale
    27000 €: se transmiten los USDC con resultado 0 y el BTC nace a 27000 €."""
    h = hechos_fiscales(LIBRO[:2], Mercado(USD_090))
    (t,) = trans(h)
    assert t["clave"] == "USDC" and t["homogeneidad"] == "criptomoneda"
    assert t["qty"] == pytest.approx(30000)
    assert t["importe"] == pytest.approx(27000.0)
    assert t["coste"] == pytest.approx(27000.0)
    assert t["resultado"] == pytest.approx(0.0)
    assert t["permuta"]["entregado"] == "USDC" and t["permuta"]["recibido"] == "BTC"
    assert t["permuta"]["qty_recibida"] == pytest.approx(1)


def test_el_dolar_movido_da_resultado_en_la_transmision_de_usdc():
    """Con 0,95 € por dólar el día de la permuta: 30000 × 0,95 = 28500 €,
    coste 27000 € → ganancia 1500 €; el BTC nace a 28500 €."""
    m = Mercado({"2020-01-01": 0.90, "2024-02-01": 0.95})
    h = hechos_fiscales(LIBRO, m)
    (u,) = trans(h, "USDC")
    assert u["resultado"] == pytest.approx(1500.0)
    (b,) = trans(h, "BTC")
    assert b["coste"] == pytest.approx(28500.0)
    assert b["resultado"] == pytest.approx(35000.0 - 28500.0)


def test_una_cola_por_criptomoneda_btc_usdc_y_btc_eur_comparten_la_de_btc():
    """Literal del plan: «Una cola FIFO por criptomoneda, no por par»."""
    h = hechos_fiscales(LIBRO, Mercado(USD_090))
    (b,) = trans(h, "BTC")
    assert b["ticker"] == "BTC-EUR"
    assert [(l["ticker"], l["fecha"]) for l in b["lotes"]] == [("BTC-USDC", "2024-03-01")]
    assert b["coste"] == pytest.approx(27000.0)
    assert b["resultado"] == pytest.approx(8000.0)


def test_fifo_entre_pares_gasta_primero_el_lote_mas_antiguo():
    movs = [mov(1, "buy", 1, 20000, "2024-01-01", "BTC-EUR"),
            mov(2, "buy", 1, 40000, "2024-02-01", "BTC-USDC"),
            mov(3, "buy", 50000, 1.0, "2023-12-01", "USDC-EUR"),
            mov(4, "sell", 1, 30000, "2024-06-01", "BTC-USDC")]
    h = hechos_fiscales(movs, Mercado({"2020-01-01": 1.0}))
    (b,) = trans(h, "BTC")
    assert b["lotes"][0]["ticker"] == "BTC-EUR"
    assert b["resultado"] == pytest.approx(10000.0)


def test_vender_btc_por_usdc_abre_un_lote_de_usdc_al_valor_del_dia():
    movs = [mov(1, "buy", 1, 20000, "2024-01-01", "BTC-EUR"),
            mov(2, "sell", 1, 30000, "2024-06-01", "BTC-USDC"),
            mov(3, "sell", 30000, 0.95, "2024-07-01", "USDC-EUR")]
    h = hechos_fiscales(movs, Mercado({"2020-01-01": 0.90}))
    (b,) = trans(h, "BTC")
    assert b["importe"] == pytest.approx(27000.0)
    assert b["resultado"] == pytest.approx(7000.0)
    (u,) = trans(h, "USDC")
    assert u["coste"] == pytest.approx(27000.0)
    assert u["resultado"] == pytest.approx(30000 * 0.95 - 27000.0)


def test_par_con_euro_no_transmite_la_moneda_de_pago():
    movs = [mov(1, "buy", 2, 10000, "2024-01-01", "ETH-EUR")]
    h = hechos_fiscales(movs, Mercado())
    assert trans(h) == []


def test_la_comision_resta_del_importe_de_la_transmision():
    """Comisión de 30 USDC: importe (30000 − 30) × 0,90 = 26973 €."""
    movs = [LIBRO[0], {**LIBRO[1], "fee": 30.0}]
    (t,) = trans(hechos_fiscales(movs, Mercado(USD_090)))
    assert t["importe"] == pytest.approx(26973.0)
    assert t["resultado"] == pytest.approx(-27.0)


def test_sin_cambio_del_dolar_el_resultado_es_none_con_su_motivo():
    h = hechos_fiscales(LIBRO, Mercado(None))
    (u,) = trans(h, "USDC")
    assert u["importe"] is None and u["resultado"] is None
    assert "sin valor en euros" in u["why"]
    (b,) = trans(h, "BTC")
    assert b["resultado"] is None and b["why"]
    e = ejercicio(h, 2024)
    assert e["completo"] is False


def test_moneda_de_pago_sin_valor_en_euros_es_none():
    movs = [mov(1, "buy", 1, 30000, "2023-12-01", "BTC-EUR"),
            mov(2, "buy", 1, 0.05, "2024-01-01", "ETH-BTC")]
    (t,) = trans(hechos_fiscales(movs, Mercado(USD_090)))
    assert t["clave"] == "BTC" and t["importe"] is None
    assert "BTC" in t["why"]


# ── R7 no se aplica a cripto ──────────────────────────────────────────────
def test_la_regla_de_valores_homogeneos_no_se_aplica_a_criptomonedas():
    movs = [mov(1, "buy", 1, 30000, "2024-01-01", "BTC-EUR"),
            mov(2, "sell", 1, 20000, "2024-03-01", "BTC-EUR"),
            mov(3, "buy", 1, 21000, "2024-03-15", "BTC-EUR")]
    h = hechos_fiscales(movs, Mercado())
    (t,) = trans(h)
    assert t["resultado"] == pytest.approx(-10000.0)
    assert t["perdida_diferida"] is None and t["computable"] == pytest.approx(-10000.0)
    e = ejercicio(h, 2024)
    assert e["exacto"]["ganancias"]["saldo"] == pytest.approx(-10000.0)
    assert any("criptomonedas" in s and "sin doctrina verificada" in s for s in e["supuestos"])


# ── recompensas: staking y airdrop ────────────────────────────────────────
def test_recompensa_entra_al_valor_de_mercado_y_es_el_coste_al_transmitir():
    movs = [mov(1, "recompensa", 0.5, 2000, "2024-05-01", "ETH-EUR"),
            mov(2, "sell", 0.5, 3000, "2025-01-10", "ETH-EUR")]
    h = hechos_fiscales(movs, Mercado())
    (r,) = [x for x in h if x["tipo"] == "recompensa"]
    assert r["importe"] == pytest.approx(1000.0) and r["clave"] == "ETH"
    (t,) = trans(h)
    assert t["coste"] == pytest.approx(1000.0) and t["resultado"] == pytest.approx(500.0)


def test_recompensa_no_suma_a_la_base_y_enseña_las_dos_clasificaciones():
    movs = [mov(1, "recompensa", 1, 400, "2024-05-01", "ETH-EUR")]
    e = ejercicio(hechos_fiscales(movs, Mercado()), 2024)
    assert e["exacto"]["rendimientos"]["saldo"] == pytest.approx(0.0)
    assert e["estimacion"]["base_liquidable"]["total"] == pytest.approx(0.0)
    c = e["cripto"]["recompensas"]
    assert c["total"] == pytest.approx(400.0)
    assert "clasificación sin confirmar" in c["clasificacion"]
    assert c["si_art_25_2"]["base_ahorro"] == pytest.approx(400.0)
    assert c["si_art_25_4"]["base_ahorro"] == pytest.approx(0.0)
    assert c["si_art_25_4"]["base_general"] == pytest.approx(400.0)


def test_recompensa_suma_titulos():
    from cartera.parsing import norm_side, signo_titulos
    assert signo_titulos("recompensa") == 1
    assert norm_side("recompensa") == "recompensa"


# ── el bloque del ejercicio ───────────────────────────────────────────────
def test_permutas_del_ano_en_el_ejercicio():
    e = ejercicio(hechos_fiscales(LIBRO, Mercado(USD_090)), 2024)
    (p,) = e["cripto"]["permutas"]
    assert (p["entregado"], p["recibido"]) == ("USDC", "BTC")
    assert p["valor"] == pytest.approx(27000.0) and p["resultado"] == pytest.approx(0.0)


# ── saldos a 31-12 por custodio ───────────────────────────────────────────
def test_saldo_a_31_12_por_custodio_con_valor_y_media_del_cuarto_trimestre():
    movs = [mov(1, "buy", 2, 100, "2024-01-01", "SOL-EUR", source_id="okx:SOL-EUR:1"),
            mov(2, "sell", 1, 120, "2024-11-15", "SOL-EUR", source_id="okx:SOL-EUR:2"),
            mov(3, "buy", 3, 100, "2024-02-01", "SOL-EUR")]
    m = Mercado(precios={"SOL-EUR": {"2024-10-01": 100.0, "2024-12-31": 150.0}})
    s = cripto.saldos_fin_de_ano(movs, 2024, m, hoy="2025-01-15")
    okx_ = next(x for x in s if x["custodio"] == "OKX")
    sin = next(x for x in s if x["custodio"] == "sin custodio")
    assert (okx_["moneda"], okx_["qty"]) == ("SOL", pytest.approx(1))
    assert okx_["valor_31_12"] == pytest.approx(150.0)
    assert sin["qty"] == pytest.approx(3) and sin["valor_31_12"] == pytest.approx(450.0)
    assert okx_["media_t4"] is not None


def test_saldo_sin_precio_es_none_con_motivo_y_ejercicio_abierto_tambien():
    movs = [mov(1, "buy", 2, 100, "2024-01-01", "SOL-EUR")]
    (s,) = cripto.saldos_fin_de_ano(movs, 2024, Mercado(), hoy="2025-01-15")
    assert s["valor_31_12"] is None and s["why"]
    m = Mercado(precios={"SOL-EUR": {"2024-10-01": 100.0}})
    (s,) = cripto.saldos_fin_de_ano(movs, 2024, m, hoy="2024-11-01")
    assert s["valor_31_12"] is None and "no ha terminado" in s["why"]


# ── lo que no cambia ──────────────────────────────────────────────────────
def test_compute_sigue_tratando_el_par_como_antes():
    """La vista de cartera no se toca: el par es una posición propia."""
    class M(Mercado):
        def currency(self, t):
            return "USD" if t.endswith("-USDC") else "EUR"

        def fx_now(self, c):
            return {"EUR": 1.0, "USD": 0.9}.get(c)

        def last_price(self, t):
            return 1.0
    pos = {p["ticker"]: p for p in compute(LIBRO, M(USD_090))}
    assert set(pos) == {"USDC-EUR", "BTC-USDC", "BTC-EUR"}
    assert pos["USDC-EUR"]["qty"] == pytest.approx(30000)
    assert pos["BTC-USDC"]["qty"] == pytest.approx(1)
    assert pos["BTC-EUR"]["oversold"] == pytest.approx(1)


def test_okx_sigue_escribiendo_las_mismas_filas(tmp_path, monkeypatch):
    import dashboard as D
    from cartera import okx
    db = str(tmp_path / "c.db")
    monkeypatch.setattr(D, "CARTERA_DB", db)
    legs = [{"billId": "B1", "tradeId": "T1", "type": "30", "instId": "BTC-USDC",
             "instType": "SPOT", "ccy": "BTC", "balChg": "0.01", "px": "30000",
             "fee": "0", "ts": "1791415800000"},
            {"billId": "Q1", "tradeId": "T1", "type": "30", "instId": "BTC-USDC",
             "instType": "SPOT", "ccy": "USDC", "balChg": "-300.3", "px": "30000",
             "fee": "-0.3", "ts": "1791415800000"}]
    with D._cartera_conn() as c:
        okx.sincronizar(c, {"key": "k", "secret": "s", "passphrase": "p"},
                        get=lambda p, h: {"code": "0", "data": legs if "archive" in p else []})
    fila = sqlite3.connect(db).execute(
        "SELECT date,ticker,kind,side,quantity,price,fee,source_id FROM movements").fetchone()
    assert fila == ("2026-10-08", "BTC-USDC", "Cripto", "buy", 0.01, 30000.0,
                    pytest.approx(0.3), "okx:BTC-USDC:B1")


def test_la_recompensa_tiene_su_etiqueta_en_el_diario():
    from cartera.plan import SIDE_TXT, diary
    assert SIDE_TXT["recompensa"] == "Recompensa (staking / airdrop)"
    (e,) = diary([mov(1, "recompensa", 0.5, 2000, "2024-05-01", "ETH-EUR")])
    assert e["title"].startswith("Recompensa")
