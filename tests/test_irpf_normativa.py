"""F0: escalas del ahorro por ejercicio y parámetros, contra el BOE."""
import pytest

from cartera import fiscal
from cartera.irpf import normativa as N


def test_escala_2025_y_2026_son_19_21_23_27_30():
    for ano in (2025, 2026):
        e = N.escala_ahorro(ano)
        assert [t for _, t in e.total()] == [0.19, 0.21, 0.23, 0.27, 0.30]
        assert [techo for techo, _ in e.total()] == [6000.0, 50000.0, 200000.0, 300000.0, None]


def test_escala_2024_acaba_en_28_por_encima_de_300k():
    e = N.escala_ahorro(2024)
    assert e.total()[-1] == (None, 0.28)
    assert e.total()[-2] == (300000.0, 0.27)


def test_estatal_y_autonomica_suman_el_total_y_son_la_mitad():
    e = N.escala_ahorro(2026)
    for (te, ee), (ta, aa), (tt, tot) in zip(e.estatal, e.autonomica, e.total(), strict=True):
        assert te == ta == tt
        assert ee == pytest.approx(aa)
        assert ee + aa == pytest.approx(tot)


def test_cada_escala_lleva_su_fuente_del_boe():
    for ano in (2024, 2025, 2026):
        assert "BOE-A-" in N.escala_ahorro(ano).fuente


def test_un_ano_sin_tabla_es_none_no_la_del_ano_anterior():
    assert N.escala_ahorro(2019) is None
    assert N.escala_ahorro(2031) is None


def test_cuota_2025_de_60000_coincide_con_la_escala_del_boe():
    # 6000·19 % + 44000·21 % + 10000·23 % = 1140 + 9240 + 2300
    c = N.cuota_ahorro(60000.0, 2025)
    assert c["total"] == pytest.approx(12680.0)
    assert c["estatal"] == pytest.approx(6340.0)
    assert c["autonomica"] == pytest.approx(6340.0)


def test_cuota_con_mas_de_300k_usa_el_30_en_2025_y_el_28_en_2024():
    # Por encima de 300k: 2025 al 30 %, 2024 al 28 %. 100k de exceso = 2000 de diferencia.
    d = N.cuota_ahorro(400000.0, 2025)["total"] - N.cuota_ahorro(400000.0, 2024)["total"]
    assert d == pytest.approx(2000.0)


def test_cuota_de_un_ano_sin_tabla_es_none():
    assert N.cuota_ahorro(1000.0, 2019) is None


def test_parametros_de_la_ley():
    p = N.PARAMETROS
    assert p["limite_compensacion_cruzada"] == 0.25        # art. 49.1
    assert p["anos_arrastre"] == 4                         # art. 49.2
    assert p["recompra_meses_cotizado"] == 2               # art. 33.5 f
    assert p["recompra_meses_no_cotizado"] == 12           # art. 33.5 g
    assert p["umbral_720_721"] == 50000.0                  # DA 18ª LGT
    assert p["incremento_720_721"] == 20000.0
    assert p["retencion_ahorro"] == 0.19                   # art. 101


def test_el_simulador_usa_la_escala_de_normativa():
    assert fiscal.TRAMOS_AHORRO_2025 == N.escala_ahorro(2025).total()


def test_2027_existe_como_provisional_con_la_escala_vigente():
    e = N.escala_ahorro(2027)
    assert e is not None and e.provisional is True
    assert e.total() == N.escala_ahorro(2026).total()
    assert "provisional" in e.fuente.lower()
    c = N.cuota_ahorro(60000.0, 2027)
    assert c["provisional"] is True and c["total"] == N.cuota_ahorro(60000.0, 2026)["total"]


def test_los_anos_publicados_no_son_provisionales():
    for ano in (2023, 2024, 2025, 2026):
        assert N.escala_ahorro(ano).provisional is False
        assert N.cuota_ahorro(1000.0, ano)["provisional"] is False
