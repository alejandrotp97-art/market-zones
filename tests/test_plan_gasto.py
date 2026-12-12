"""Un gasto de custodia no se presenta como compra ni como «0 a 12»."""
from cartera import plan


def test_gasto_se_titula_y_detalla_como_gasto():
    m = {"side": "gasto", "quantity": 0.0, "price": 12.0, "ticker": "X"}
    assert plan.SIDE_TXT["gasto"] == "Gasto de custodia"
    assert plan._mov_detail(m) == "12.00 €"


def test_la_tabla_de_movimientos_no_llama_compra_a_un_gasto():
    js = open("static/cartera-movs.js", encoding="utf-8").read()
    assert 'gasto: "Gasto"' in js
    assert '|| "Compra"' not in js
