# Fiscalidad avanzada de la Cartera (IRPF, base del ahorro)

Objetivo: implementar las fases F0–F8 de `docs/PLAN_FISCALIDAD.md`. Rama `feat/fiscalidad-avanzada`. Entrega: `ask-on-risk` (el troceo en PR se decide antes de abrir ninguno). Tests: `.venv/bin/python -m pytest -q` con `MZ_NO_NETWORK=1`, más `.venv/bin/ruff check .`.

## Specs

El detalle normativo (reglas R1–R17, invariantes §3, fases §4) está en `docs/PLAN_FISCALIDAD.md` y forma parte de esta especificación: hay que leerlo entero antes de escribir.

- **S0 — Invariantes** (plan §3). Lo exacto y lo estimado van separados. `null` nunca es cero. Ningún texto fiscal usa lenguaje de orden: el test `tests/test_plan.py:50` se extiende a estos textos. Todo lo fiscal sale de un solo FIFO. Las reglas van por ejercicio. Cada regla tiene un test con un caso numérico.
- **S1 — F0.** Escalas del ahorro por ejercicio (2024, 2025, 2026), cada una con su fuente del BOE y la parte estatal y autonómica por separado, más los parámetros (25 %, 4 años, ventanas de recompra, umbrales 720/721). Un año sin tabla devuelve `None`.
- **S2 — F1.** FIFO por valores homogéneos, por ISIN y no por ticker. Literal del plan: «dos compras del mismo ISIN en dos MIC, una venta en el segundo, y debe gastarse el lote más antiguo, aunque esté en el primero». Un ticker sin ISIN conserva su cola y se marca «homogeneidad sin confirmar».
  - Ejercicio fiscal: dos cajones (R2), compensación del 25 % (R3) y arrastre a 4 años por año de origen y cajón (R4), en una tabla que sustituye a `portfolio_goal.pending_losses`.
  - Migración: el valor antiguo pasa a «sin año» y se avisa, con copia de seguridad antes.
  - Pantalla y API «Ejercicio 20XX».
- **S3 — F2.** Recompra (R7) en las dos direcciones, ±2 meses para cotizados y ±1 año para no cotizados. La pérdida diferida queda asociada al lote recomprado y se integra cuando el FIFO llega a ese lote al vender; si se vende en parte, en la parte proporcional. Mientras la ventana siga abierta, la pérdida se muestra «en suspenso hasta el día D».
- **S4 — F3.** El dividendo guarda bruto, retención en origen, país y retención española. Las columnas nuevas quedan en `null` en lo ya apuntado. Deducción por doble imposición (R11), con una tabla de convenios marcada como pendiente de verificar. Gasto deducible de custodia y administración (R10).
- **S5 — F4.** `side = transfer`, que hereda los lotes. Literal del plan: «entran en la cola del destino en su posición por fecha original, sin reordenarse ni ponerse al final». Se rechaza si el origen o el destino es un ETF. Retención informativa del 19 % en los reembolsos.
- **S6 — F5.** OKX desdobla cada par en dos transmisiones valoradas en EUR. Literal del plan: «Una cola FIFO por criptomoneda, no por par». Staking y airdrop entran como ingreso con «clasificación sin confirmar». Saldo a 31-12 por custodio.
- **S7 — F6.** Vigilancia del 720 y el 721 (R16), sin calcular sanciones. Donación (ganancia sí, pérdida 0) y herencia (R14). Derechos de suscripción y acciones liberadas (R13). Abatimiento (R15) solo si hay lotes anteriores a 1995.
- **S8 — F7.** La Cuenta Financia Europa como subcartera no homogénea: límite de 150k €, 5 años y exención del 100 % hasta 10k € y del 20 % del resto.
- **S9 — F8.** Simulador sobre el ejercicio completo y comparación de escenarios, sin recomendar ninguno.

## Tasks

| ID | Specs | Ruta | Estado | Commit |
|---|---|---|---|---|
| T0 | plan + este documento | inline | hecho | — |
| T1 | S0, S1 | inline | hecho (RED→GREEN, 11 tests) | ver git log |
| T2 | S0, S2 | delegado (contexto) | hecho (34 tests nuevos, RED→GREEN) | ver git log |
| T3 | S0, S3 | delegado (contexto) | hecho (21 tests de recompra + 5 de los avisos de L7) | ver git log |
| T4 | S0, S4 | delegado (contexto) | hecho (29 tests + 2 de etiquetas) | ver git log |
| T5 | S0, S5 | delegado (contexto) | hecho (26 tests) | ver git log |
| T6 | S0, S6 | delegado (contexto) | hecho | ver git log |
| T7 | S0, S7 | delegado (contexto) | hecho | ver git log |
| T8 | S0, S8 | delegado (contexto) | hecho (27 tests) | ver git log |
| T9 | S0, S9 | delegado (contexto) | hecho (16 + 3 tests) | ver git log |

Ruta: el padre escribe T1. De T2 en adelante va un escritor acotado por tarea, en serie (todas tocan el motor FIFO y el esquema, así que no pueden ir en paralelo). Motivo: el respaldo de contexto del padre; nueve fases con interfaz no caben en un solo hilo. El padre se queda git, el diff contra la superficie permitida y una comprobación propia por tarea.

## Log

- **L1** (2026-11-29, usuario): «En la cartera vamos a meter un apartado más avanzado de fiscalidad, coge la normativa actual del mismo BOE y analizala junto con las sentencias que estimes oportunas. y crea un plan para el desarrollo»
- **L2** (usuario): «Tienes en cuenta el metodo FIFO?» → «Sí, mételo en el plan» (FIFO por ISIN, traspasos, recompra y cripto, añadidos al plan).
- **L3** (usuario): «Comienza con todos»
- **L4** Decisión: el motor fiscal vive en un paquete puro, `cartera/irpf/`, que es el ÚNICO FIFO fiscal. `compute()` mantiene `realized_fifo` por ticker para la vista de cartera, y un test de identidad fija que los dos coinciden cuando cada ISIN tiene un solo ticker. Así se evita reescribir el motor de valoración, que alimenta todo el panel.
- **L5** Riesgo: alto en T2, T4, T5 y T6 (formato de datos guardados e importación). Copia de seguridad antes de cada migración y verificador independiente al final de la feature.
- **L6** T2 hecho. Supuestos expuestos en la API (`supuestos`): arrastre del más antiguo al más reciente; el límite del 25 % se comparte entre la compensación del año y la de años anteriores; un saldo que la persona introduce sustituye al que calcula el libro para su año y cajón; los «sin año» solo se aplican al ejercicio que se consulta. Tablas nuevas: `irpf_saldos_pendientes` y `data_migrations`.
- **L7** Revisión nativa de T1+T2 (`8b96005..bc15767`): concedida, aprobada y acuse quemado. Lentes: riesgo, resiliencia y fiabilidad. Siete avisos no bloqueantes que pasan a T3 como trabajo aparte: la copia de seguridad se reintenta en cada conexión si falla (dashboard.py:1167-1173); carrera en la migración (1161-1178); borrar un id que no existe devuelve ok (3458-3463); el plan y el saldo pueden divergir (1187-1192); el simulador no consume los saldos (1210-1214, queda para F8); `cartera.js:974-979` ignora el fallo al borrar.
- **L8** T3 hecho. La ventana se cuenta en meses naturales con los extremos incluidos. El diferimiento es proporcional a la cantidad recomprada (criterio AEAT, en `supuestos`). `repurchase_risk` usa ahora la misma ventana: cambio de comportamiento intencionado, porque antes eran 60/365 días. Corregidos los avisos 1-4 de L7. Laguna: el art. 33.5 e) (resto de elementos) no está modelado.
- **L9** (2026-11-29) Revisión nativa de T3 (`bc15767..6e02ab3`, linaje review-66bce3edadb42216): concedida. La lente de resiliencia queda admitida; la de fiabilidad y el refutador fallan con «Fable 5.2 requires usage credits», reintento único fallido. Queda pendiente. Usuario: «Sigue con F3 y deja la revisión pendiente».
- **L10** T4 hecho. Columnas nuevas `div_pais`, `ret_origen` y `ret_es`, y `side = gasto` (cantidad 0, importe en `price`). Convenios verificados en el BOE: US 15 %, DE 15 %, FR 15 %, GB 10 %, NL 15 % y CH 15 %. Irlanda queda sin tipo. Supuesto: el tipo medio usa la cuota íntegra del ahorro, cuando el art. 80.2 dice cuota líquida. La exportación CSV gana 3 columnas, y la cabecera antigua se sigue reconociendo.
- **L11** Evaluación nativa de `bc15767..870cd4c`: alto y review_due. Se deja pendiente junto con la de T3, por el mismo motivo (el revisor no tiene créditos). Cuando vuelvan, una sola revisión cubrirá el tramo desde `bc15767`.
- **L12** T5 hecho. Un traspaso son dos movimientos, `traspaso_out` y `traspaso_in`, unidos por `traspaso_id`. Las reglas `parsing.signo_titulos` y `parsing.ordenar_libro` las comparten compute(), el FIFO fiscal, las alertas y dashboard; cambia código que ya usan las vistas existentes (riesgo 3). Los lotes de compute() llevan ahora un 4.º elemento, el id. Lagunas: los fondos `0P` no tienen ISIN, así que el aviso de fondo extranjero solo sale si hay ISIN; el simulador sigue mirando solo las compras.
- **L13** T6 hecho, sin reescribir datos guardados: el motor fiscal lee cada par de OKX como permuta. USDC y USDT tienen cola propia y se valoran a la par con el cambio EUR/USD. La comisión no reduce cantidades, porque okx.py no guarda en qué moneda se cobró. `recompensa` no se suma a ningún cajón hasta confirmar si va al art. 25.2 o al 25.4. Laguna: en la vista de cartera, una recompensa cuenta como dinero aportado (`_vista_cartera`), y eso distorsiona la rentabilidad TWR. Las cifras reales de los ejercicios con OKX cambiarán.
- **L14** T7 hecho. Corrección al plan: el umbral de 50.000 € del 720/721 es conjunto por bloque, sumando todas las entidades extranjeras (RGAT). Los valores cotizados se valoran por la media del 4.º trimestre (Ley 19/1991, arts. 13 y 15) y las IIC por el valor liquidativo a 31-12. Tablas nuevas: `irpf_entidades` e `irpf_720_declarado`. compute() conoce ya los sides nuevos, y la identidad con el FIFO fiscal se mantiene.
- **L15** T8 hecho, siguiendo el texto del BOE. El resumen de la investigación se equivocaba: la renta de una disposición se mide por el valor liquidativo de la cuenta frente a las aportaciones pendientes, no sumando las ventas de dentro. La pérdida en una disposición parcial se traslada a las siguientes. La exención exige más de 5 años. La convalidación está verificada (BOE-A-2026-23755). La DA 66ª es otra cuenta, la «Reinversión», y queda fuera. La identidad con compute() solo vale si ningún ticker está a la vez dentro y fuera de la cuenta. El CSV no lleva la marca de la cuenta.
- **L16** T9 hecho. El simulador reutiliza el mismo flujo (hechos → ejercicio) con la operación añadida. `/api/cartera/simular-venta` conserva sus claves, pero cambia el significado de tres: `other_gains` (ahora solo ganancias de fuera del libro), `pending_losses` (si llega, sustituye a los saldos guardados) y `tax` (diferencia de la cuota completa). Se elimina `_realized_this_year`. Cierra el aviso de L7 sobre los saldos.
- **L17** Verificación independiente de toda la funcionalidad: S0–S9 PASS, sin bloqueantes. Prueba sobre una copia de la base real (313 movimientos): migraciones idempotentes con copia de seguridad previa y hash de `movements` intacto. De las 13 rutas de lectura, 11 dan una salida idéntica byte a byte a `fdf82a4`; `GET /api/cartera` solo añade campos y el CSV añade 4 columnas. Avisos: la permuta cripto usa solo el valor de lo entregado (R12 pide el mayor de los dos); las migraciones que solo añaden columnas no hacen copia; donar un lote con pérdida diferida la reintegra.
- **L18** Hallazgo: el timer `market-zones-okx-sync` (15:05 UTC) importa dashboard desde este mismo checkout, así que ya aplicó a la `cartera.db` real las migraciones aditivas de la rama. `data_migrations` está vacía y siguen los 313 movimientos.
- **L19** (usuario): «Añade la escala de 2027 como provisional». Hecho: `Escala.provisional`, 2027 con la escala vigente y la fuente marcada «PROVISIONAL»; `cuota_ahorro` devuelve `provisional`.
