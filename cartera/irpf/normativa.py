"""Escalas y parámetros del IRPF del ahorro, por ejercicio, con su fuente.

Cada cifra se ha leído en el BOE. Un ejercicio que no está aquí devuelve
`None`: aplicar la escala del año anterior daría un número con aspecto de dato
y sin respaldo.

Fuentes
-------
- 2023–2024: Ley 31/2022 (BOE-A-2022-22128), que reescribe los arts. 66
  y 76 LIRPF; el último tramo es el 14 % + 14 % por encima de 300.000 €.
- 2027: PROVISIONAL. La escala del texto vigente rige mientras no se reforme;
  se marca `provisional` porque una ley puede cambiarla antes del devengo.
- 2025 en adelante: Ley 7/2024 (BOE-A-2024-26694), DF 7ª, «con efectos desde el
  1 de enero de 2025»: el último tramo pasa al 15 % + 15 %. El texto consolidado
  de la LIRPF (BOE-A-2006-20764, actualizado el 25/11/2026) no tiene cambios
  posteriores en estos artículos.

La escala es la misma en la parte estatal (art. 66) y en la autonómica
(art. 76); las comunidades no tienen escala propia del ahorro. Los regímenes
forales (País Vasco, Navarra) quedan fuera.
"""
from __future__ import annotations

from dataclasses import dataclass

LIRPF = "BOE-A-2006-20764"


@dataclass(frozen=True)
class Escala:
    ano: int
    estatal: tuple            # ((techo | None, tipo), ...)
    autonomica: tuple
    fuente: str
    # Un ejercicio aún no iniciado o sin cerrar: la escala es la del texto
    # vigente hoy, que rige mientras no se reforme, pero puede cambiar antes
    # del devengo (31-12). Se marca para que nunca se lea como cifra cerrada.
    provisional: bool = False

    def total(self) -> list:
        """Tramos con el tipo total (estatal + autonómico)."""
        return [(te, round(e + a, 6))
                for (te, e), (_, a) in zip(self.estatal, self.autonomica, strict=True)]


def _mitad(*tipos):
    techos = (6000.0, 50000.0, 200000.0, 300000.0, None)
    return tuple(zip(techos, tipos, strict=True))


_2023 = _mitad(0.095, 0.105, 0.115, 0.135, 0.14)
_2025 = _mitad(0.095, 0.105, 0.115, 0.135, 0.15)

_ESCALAS = {
    2023: Escala(2023, _2023, _2023, "Ley 31/2022, BOE-A-2022-22128 (arts. 66 y 76 LIRPF)"),
    2024: Escala(2024, _2023, _2023, "Ley 31/2022, BOE-A-2022-22128 (arts. 66 y 76 LIRPF)"),
    2025: Escala(2025, _2025, _2025, f"Ley 7/2024 DF 7ª, BOE-A-2024-26694; {LIRPF} arts. 66 y 76"),
    2026: Escala(2026, _2025, _2025, f"{LIRPF} arts. 66 y 76, consolidado a 25/11/2026"),
    2027: Escala(2027, _2025, _2025,
                 f"PROVISIONAL: texto vigente de {LIRPF} arts. 66 y 76 (consolidado a "
                 "25/11/2026); puede cambiar si una ley lo reforma antes del 31-12-2027",
                 provisional=True),
}

PARAMETROS = {
    "limite_compensacion_cruzada": 0.25,   # art. 49.1 a) y b)
    "anos_arrastre": 4,                    # art. 49.2
    "recompra_meses_cotizado": 2,          # art. 33.5 f)
    "recompra_meses_no_cotizado": 12,      # art. 33.5 g)
    "umbral_720_721": 50000.0,             # DA 18ª LGT; RGAT 42 bis-quater
    "incremento_720_721": 20000.0,
    "retencion_ahorro": 0.19,              # art. 101 LIRPF
}


def escala_ahorro(ano: int) -> Escala | None:
    return _ESCALAS.get(int(ano))


def _cuota(base: float, tramos) -> float:
    resto, suelo, cuota = max(0.0, float(base)), 0.0, 0.0
    for techo, tipo in tramos:
        tramo = resto if techo is None else min(resto, techo - suelo)
        if tramo <= 0:
            break
        cuota += tramo * tipo
        resto -= tramo
        if techo is not None:
            suelo = techo
    return cuota


def cuota_ahorro(base: float, ano: int) -> dict | None:
    """Cuota íntegra del ahorro de `base`, partida en estatal y autonómica."""
    e = escala_ahorro(ano)
    if e is None:
        return None
    est, aut = _cuota(base, e.estatal), _cuota(base, e.autonomica)
    return {"ano": e.ano, "estatal": round(est, 2), "autonomica": round(aut, 2),
            "total": round(est + aut, 2), "fuente": e.fuente,
            "provisional": e.provisional}
