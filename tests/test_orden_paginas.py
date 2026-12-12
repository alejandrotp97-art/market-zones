"""Todas las páginas permiten reordenar sus tarjetas arrastrándolas por el asa ⠿."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as D

PAGES = ["/", "/regime", "/screener", "/comite", "/cartera", "/cartera/movimientos"]
JS = open(os.path.join(os.path.dirname(D.__file__), "static", "orden.js"), encoding="utf-8").read()


def test_cada_pagina_carga_el_guion_y_la_hoja_del_orden():
    c = D.app.test_client()
    for p in PAGES:
        h = c.get(p).get_data(as_text=True)
        assert re.search(r'<script src="[^"]*orden\.js[^"]*"', h), p
        assert re.search(r'<link rel="stylesheet" href="[^"]*orden\.css[^"]*"', h), p


def test_el_orden_se_guarda_por_pagina_y_cartera_conserva_su_clave():
    assert '"cartera-orden"' in JS and '"orden:" + location.pathname' in JS


def test_tambien_se_ordenan_las_tarjetas_dentro_de_las_filas():
    assert ".two" in JS and ".three" in JS and ".wrap" in JS
