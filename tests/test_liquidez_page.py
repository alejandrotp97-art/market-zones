"""La tarjeta de liquidez en `/cartera`: dónde vive, que la página cargue su
guion y su hoja, y que el guion nunca interprete HTML."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as D

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _js():
    with open(os.path.join(ROOT, "static", "liquidez.js"), encoding="utf-8") as f:
        return f.read()


def _html():
    return D.app.test_client().get("/cartera").get_data(as_text=True)


def test_la_tarjeta_va_justo_despues_del_ciclo_en_la_columna_principal():
    h = _html()
    main = h[h.index('class="col-main"'):h.index('<aside class="rail">')]
    assert main.index('id="ciclo-card"') < main.index('id="liquidez-card"')
    for gancho in set(re.findall(r'\$\("([^"]+)"\)', _js())):
        assert f'id="{gancho}"' in h, gancho


def test_la_pagina_carga_el_guion_y_la_hoja():
    h = _html()
    assert re.search(r'<script src="[^"]*liquidez\.js[^"]*"', h)
    assert re.search(r'<link rel="stylesheet" href="[^"]*liquidez\.css[^"]*"', h)


def test_el_guion_nunca_interpreta_html_y_dice_que_es_contexto():
    js = _js()
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "outerHTML" not in js
    assert "/api/cartera/liquidez" in js and "d.disclaimer" in js


def _app_js():
    with open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8") as f:
        return f.read()


def test_el_panel_de_activos_muestra_la_liquidez_como_contexto():
    h = D.app.test_client().get("/").get_data(as_text=True)
    assert 'id="liq-ctx"' in h and 'id="liq-ctx-label"' in h and "no puntúa" in h
    js = _app_js()
    assert "loadLiquidityContext()" in js and "label.textContent = d.regime.label" in js
    # en la exportación estática no hay servidor: no se pide
    assert "if (STATIC) apply(window.__ZONES__);" in js
