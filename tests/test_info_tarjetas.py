"""Cada tarjeta del panel tiene su «i» con un texto de qué mide."""
import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXTS = (ROOT / "static" / "info-textos.js").read_text(encoding="utf-8")
KEYS = sorted(re.findall(r'^\s*"([^"]+)":\s*"', TEXTS, re.M), key=len, reverse=True)
PAGES = ["index", "regime", "screener", "comite", "cartera", "cartera_movimientos"]


def norm(s):
    return re.sub(r"\s+", " ", s).strip().lower()


def lookup(title):
    t = norm(title)
    return next((k for k in KEYS if t.startswith(norm(k))), None)


def titles(page):
    src = (ROOT / "templates" / f"{page}.html").read_text(encoding="utf-8")
    out = re.findall(r'class="card-h">\s*<span[^>]*>([^<]+)', src)
    out += re.findall(r'data-info="([^"]+)"', src)
    return [html.unescape(t) for t in out]


def test_cada_tarjeta_de_cada_pagina_tiene_texto():
    missing = [(p, t) for p in PAGES for t in titles(p) if not lookup(t)]
    assert missing == []
    assert sum(len(titles(p)) for p in PAGES) >= 55


def test_textos_breves_y_sin_duplicados():
    vals = re.findall(r'^\s*"[^"]+":\s*"([^"]+)"', TEXTS, re.M)
    assert len(KEYS) == len(set(KEYS)) and all(len(v) <= 260 for v in vals)


def test_la_clave_mas_larga_gana():
    assert lookup("Cómo se arma el score · zonas") == "Cómo se arma el score · zonas"
    assert lookup("Cómo se arma el score") == "Cómo se arma el score"
    assert lookup("Rentabilidad por periodo") == "Rentabilidad por periodo"
    assert lookup("Liquidez del sistema · contexto, no puntúa") == "Liquidez"


def test_todas_las_paginas_cargan_el_componente():
    for p in PAGES:
        src = (ROOT / "templates" / f"{p}.html").read_text(encoding="utf-8")
        assert src.index("info-textos.js") < src.index("asset('info.js')") and "info.css" in src


def test_el_globo_no_usa_innerhtml():
    js = (ROOT / "static" / "info.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js and "textContent" in js
