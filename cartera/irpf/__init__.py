"""Motor fiscal del IRPF (base del ahorro), puro: sin red, sin base de datos.

Es el ÚNICO FIFO fiscal del proyecto. `positions.compute()` conserva su
`realized_fifo` por ticker para la vista de cartera; aquí los lotes se agrupan
por valores homogéneos (ISIN), que es lo que pide el art. 37.2 LIRPF.

Plan y fuentes: docs/PLAN_FISCALIDAD.md.
"""
