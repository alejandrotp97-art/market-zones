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


def test_la_pagina_de_regimen_tambien_lleva_la_tarjeta():
    h = D.app.test_client().get("/regime").get_data(as_text=True)
    assert 'id="liquidez-card"' in h
    for gancho in set(re.findall(r'\$\("([^"]+)"\)', _js())):
        assert f'id="{gancho}"' in h, gancho
    assert re.search(r'<script src="[^"]*liquidez\.js[^"]*"', h)
    assert re.search(r'<link rel="stylesheet" href="[^"]*liquidez\.css[^"]*"', h)
    # va después de los tres bloques de la señal y antes de la historia
    assert h.index('id="invalidation"') < h.index('id="liquidez-card"') < h.index('id="chart"')


def test_la_hoja_no_depende_de_los_colores_del_ciclo():
    with open(os.path.join(ROOT, "static", "liquidez.css"), encoding="utf-8") as f:
        css = f.read()
    # /regime no carga ciclo.css: la hoja define sus propios colores
    assert "--ph-" not in css and "--liq-in:" in css and "prefers-color-scheme:light" in css


def test_la_grafica_tiene_selector_de_1_3_5_10_20_anos():
    js = _js()
    assert '[["1A", 1], ["3A", 3], ["5A", 5], ["10A", 10], ["20A", 20]]' in js
    assert 'localStorage.setItem("liquidez-rango"' in js


def test_la_tarjeta_pinta_donde_esta_el_dinero_por_sector():
    js = _js()
    assert "function holders(d)" in js and "d.holders" in js and "d.money_funds" in js and "d.offshore" in js
    assert "actors(d.actors), holders(d)" in js
