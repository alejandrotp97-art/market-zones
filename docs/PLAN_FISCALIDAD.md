# Plan — Fiscalidad avanzada de la Cartera (IRPF, base del ahorro)

Fecha: 2026-11-29 · Estado: **propuesta, sin implementar** · Ámbito: contribuyente residente en territorio común.

## 0. Fuentes y su fiabilidad

Normativa leída en el **texto consolidado del BOE**, con la «última actualización» que figuraba en cada uno:

| Norma | Identificador | Actualizado |
|---|---|---|
| Ley 35/2006 del IRPF (LIRPF) | [BOE-A-2006-20764](https://www.boe.es/buscar/act.php?id=BOE-A-2006-20764) | 25/11/2026 |
| RD 439/2007, Reglamento del IRPF (RIRPF) | [BOE-A-2007-6820](https://www.boe.es/buscar/act.php?id=BOE-A-2007-6820) | 25/11/2026 |
| Ley 58/2003 General Tributaria (DA 18ª: modelos 720 y 721) | [BOE-A-2003-23186](https://www.boe.es/buscar/act.php?id=BOE-A-2003-23186) | 25/11/2026 |
| RD 1065/2007 (RGAT, arts. 42 bis–quater) | [BOE-A-2007-15984](https://www.boe.es/buscar/act.php?id=BOE-A-2007-15984) | 07/10/2026 |
| Orden HFP/886/2023 (modelo 721) | [BOE-A-2023-17429](https://www.boe.es/buscar/doc.php?id=BOE-A-2023-17429) | — |
| RDL 29/2026 (Cuenta Financia Europa, art. 95 ter) | [BOE-A-2026-20823](https://www.boe.es/buscar/doc.php?id=BOE-A-2026-20823) | — |

**Jurisprudencia.** No se pudo leer CENDOJ, que bloquea el acceso automático, ni CURIA. Por eso las sentencias se identifican **por fuentes secundarias** y ningún ECLI del Tribunal Supremo está comprobado en origen. No se ha encontrado ninguna sentencia fiable del TS sobre la regla de los dos meses, los traspasos, las criptomonedas o los gastos deducibles. Las que sí condicionan el diseño:

| Resolución | Qué fija | Uso en el plan |
|---|---|---|
| STJUE 27-01-2022, C-788/19 (ECLI:EU:C:2022:55) | Modelo 720: la imputación sin prescripción y las multas fijas y del 150 % son desproporcionadas → Ley 5/2022 | §F6: el 720 es solo una obligación de información, sin cálculo de sanciones |
| STS 781/2022, 20-06-2022, rec. 1124/2020 | No se regularizan ganancias no justificadas por un 720 tardío sin prescripción | §F6: no hace falta modelar el art. 39 antiguo |
| STS 616/2024, 12-04-2024, rec. 8830/2022 | Las pérdidas por donación no se computan aunque el mismo acto tenga ganancias | §F6: en la donación, la pérdida va a 0 lote a lote |

**Antes de dar por cerrada cada fase**, sus casos de prueba se contrastan con los ejemplos del [Manual práctico de Renta de la AEAT](https://sede.agenciatributaria.gob.es/Sede/ayuda/manuales-videos-folletos/manuales-practicos.html): es la verificación externa que exige `docs/CARTERA.md`.

## 1. Punto de partida (qué hay hoy)

- `cartera/fiscal.py`: simulador «si vendo X». La escala `TRAMOS_AHORRO_2025` (19/21/23/27/30, tipos totales) **es correcta para 2025 y 2026**. La cuota se calcula como diferencia, que está bien.
- `cartera/positions.py:65 compute()`: es el FIFO real (art. 37.2). Cada lote es `[qty, coste_unit_EUR_con_comisión, fecha]`.
- `movements.side` solo admite `buy | sell | div`. No hay columnas de país ni de retención en origen, y en un `div`, `fee` es la retención.
- Las minusvalías pendientes son **un único número** (`portfolio_goal.pending_losses`), sin año de origen, sin caducidad y sin distinguir el cajón.
- La recompra (art. 33.5 f/g) **solo avisa**: no difiere la pérdida y solo mira las compras ya apuntadas.
- OKX apunta el par (`BTC-USDC`) como una compra o venta. **La permuta no se trata como dos transmisiones.**
- No existen: la compensación del 25 %, los traspasos, la deducción por doble imposición, el staking, ni los modelos 720 y 721.

## 2. Reglas que hay que modelar

| # | Regla | Artículo | Cifras vigentes |
|---|---|---|---|
| R1 | Escala del ahorro, la mitad estatal y la otra mitad autonómica | LIRPF 66.1 y 76 | 0–6k 19 % · 6–50k 21 % · 50–200k 23 % · 200–300k 27 % · >300k 30 % (desde 2025, Ley 7/2024). En 2023–2024 el último tramo era 28 % por encima de 300k (Ley 31/2022) (**comprobar en la versión consolidada histórica antes de cargar 2024**) |
| R2 | Dos cajones: rendimientos (art. 25.1–3) y ganancias y pérdidas por transmisión | 46, 49.1 | — |
| R3 | Compensación cruzada | 49.1 | Hasta el **25 %** del saldo positivo del otro cajón |
| R4 | Arrastre de saldos negativos | 49.2 | **4 años**, en el mismo orden y por la cuantía máxima posible cada año |
| R5 | FIFO por valores homogéneos | 37.2 y 94.1.a | Cola por **ISIN** (no por ticker ni por bolsa); en cripto, por moneda. Hoy el código agrupa por ticker: se corrige en F1 |
| R6 | Valor de adquisición y de transmisión con gastos | 35 | Comisiones de compra al coste y de venta restadas del importe |
| R7 | Pérdida diferida por recompra | 33.5 f, g, e | Cotizados **±2 meses** · no cotizados **±1 año** · otros elementos: recompra en el año siguiente |
| R8 | Traspasos entre IIC sin tributar | 94 | Fondos sin mínimo de partícipes · SICAV con >500 socios y ≤5 % · **los ETF quedan excluidos**, en el origen y en el destino |
| R9 | Retenciones | 101; RIRPF 75.3.j y 96–97 | 19 % · venta de ETF sin retención · reembolso de fondo con retención sobre la ganancia |
| R10 | Dividendos y gastos deducibles | 25.1 y 26.1.a | Solo se deducen administración y depósito; **la gestión discrecional no** |
| R11 | Deducción por doble imposición internacional | 80 | La menor de: lo pagado fuera / tipo medio efectivo del ahorro × renta |
| R12 | Permutas, incluidas las de cripto a cripto | 37.1.h + Manual AEAT 2025 | Coste de lo entregado frente al mayor de los dos valores de mercado; FIFO por cada criptomoneda |
| R13 | Derechos de suscripción y acciones liberadas | 37.1.a y 101.6 | Vender derechos es ganancia, con retención del 19 % · las liberadas reparten el coste y conservan la antigüedad |
| R14 | Donaciones y herencias | 33.3.b, 33.5.c y 36 | La donación computa la ganancia pero no la pérdida (STS 616/2024) · el heredero toma el valor del Impuesto sobre Sucesiones |
| R15 | Coeficientes de abatimiento | DT 9ª | Solo para lo comprado antes del 31-12-1994, con el límite acumulado de 400.000 € desde 2015 |
| R16 | Modelos 720 y 721 | DA 18ª LGT; RGAT 42 bis–quater | >50.000 € por bloque, sumando todas las entidades extranjeras (RGAT 42 bis–quater y 54 bis; corregido en T7) · la siguiente declaración, si sube >20.000 € · del 1-1 al 31-3 |
| R17 | Cuenta de Ahorro e Inversión Financia Europa | 95 ter y DA 66ª (RDL 29/2026) | Hasta 150k € de aportaciones **pendientes de recuperación** · ganancia diferida hasta la disposición, medida por el **valor liquidativo** de la cuenta (total: VL − pendientes; parcial: importe × (VL − pendientes)/VL), no por la suma de transmisiones · la pérdida de una parcial espera (3.c) · exención de la parte atribuible a aportaciones con **más** de 5 años (las más antiguas primero): 100 % hasta 10k € de por vida y 20 % del resto · sin traspasos dentro (94.1 a) · no homogéneos solo a efectos del 37.2 · dividendos fuera del régimen (95 ter.7) · DA 66ª es la cuenta «Reinversión», fuera de alcance (verificado en T8) |

## 3. Invariantes que no se negocian

1. **Lo exacto y lo estimado, separados.** Los lotes, costes y resultados salen del libro. La cuota es siempre una estimación y se etiqueta así.
2. **`null` no es cero.** Si falta una retención en origen, un país o un valor en euros, el campo es `null` con su `why` y el total del ejercicio dice que está incompleto.
3. **Sin lenguaje de orden.** El test `test_plan.py:50` se extiende a todos los textos fiscales. Se describe «qué pasaría», nunca «qué hacer».
4. **El FIFO vive en un solo sitio.** Todas las reglas leen de `compute()`, que se amplía. No se escribe un segundo FIFO «fiscal».
5. **Las reglas van versionadas por ejercicio.** Cada tabla lleva su año y su fuente del BOE. Un año sin tabla da `null`, nunca la escala del año anterior. Excepción: el ejercicio siguiente al último publicado (hoy 2027) usa el texto vigente marcado como **provisional**.
6. **No se cierra ninguna fase sin un caso del Manual de la AEAT** reproducido en un test.

## 4. Fases

Prioridad según lo que de verdad aparece en esta cartera: fondos, ETF, acciones con dividendo y cripto por OKX.

### F0 · Base normativa versionada (P0)
- `cartera/irpf/escalas.py`: escalas por ejercicio (2024, 2025 y 2026), cada una con su fuente y su parte estatal y autonómica.
- Tabla de parámetros: el 25 %, los 4 años, las ventanas de recompra y los umbrales del 720/721.
- Tests de cuota contra los ejemplos del Manual.

### F1 · Ejercicio fiscal y compensación (P0)
- **Primer paso: FIFO por valores homogéneos, no por ticker.** Hoy `compute()` agrupa los lotes por ticker, pero el art. 37.2 los agrupa por valores homogéneos. Se agrupan por **ISIN** (y, en cripto, por la moneda que se tiene; ver F5). Así se corrigen dos casos:
  - el mismo ISIN comprado en dos bolsas (`ISIN.MIC` distintos), que hoy abre dos colas FIFO;
  - el mismo fondo apuntado con símbolos distintos desde dos brókeres.

  Un ticker sin ISIN conocido conserva su propia cola y se marca «homogeneidad sin confirmar». Test que lo fija: dos compras del mismo ISIN en dos MIC, una venta en el segundo, y debe gastarse el lote más antiguo, aunque esté en el primero.
- `compute()` emite un **registro de hechos fiscales**: cada transmisión con su lote, fecha, coste, importe y resultado, y cada rendimiento con su bruto y su retención.
- `cartera/irpf/ejercicio.py`, puro: integra los dos cajones (R2), compensa el 25 % (R3) y arrastra los saldos (R4).
- Sustituir `portfolio_goal.pending_losses` por una tabla de **saldos pendientes por año de origen y por cajón**, con caducidad.
  - **Migración de datos guardados**: el número actual se reparte entre años solo si la persona indica de qué año viene. Si no lo indica, queda como «sin año» y se avisa.
- Pantalla «Ejercicio 20XX»:
  - las dos partes de la base;
  - qué se compensó y qué caduca este año;
  - la cuota estimada, estatal y autonómica.

### F2 · Recompra con diferimiento real (P0)
- R7 aplicada en las dos direcciones: compras anteriores y posteriores dentro de la ventana.
- La pérdida queda **asociada al lote recomprado** y se integra cuando el FIFO llega a ese lote al vender. Si el lote se vende en parte, se integra la parte proporcional.
- La homogeneidad se determina por ISIN. Esto es una **suposición** que hay que documentar: el mismo emisor con distinto ISIN no se trata como homogéneo.
- Si la ventana sigue abierta, la pérdida se muestra «en suspenso hasta el día D».

### F3 · Dividendos y doble imposición (P1)
- Nuevos campos del movimiento `div`: bruto, retención en origen, país y retención española. La migración solo añade columnas y deja `null` en el pasado.
- Tabla de tipos de convenio por país, empezando por EE. UU. al 15 %. **Pendiente de verificar en el BOE del convenio** antes de usarla.
- R11 calculada por ejercicio. Lo retenido en origen por encima del convenio se muestra como «recuperable en origen, no deducible aquí».
- Nuevo tipo de gasto «custodia/administración», deducible según R10.

### F4 · Fondos: traspasos y retención (P1)
- Nuevo `side = transfer`, que enlaza el reembolso con la suscripción y **hereda los lotes** con su coste y su fecha (R8). Los lotes se reembolsan del origen en orden FIFO y entran en la cola del destino **en su posición por fecha original**, sin reordenarse ni ponerse al final. Así, la siguiente venta del destino gasta primero el lote más antiguo, venga de donde venga.
- Validación: se rechaza si el origen o el destino es un ETF, y se avisa si es un fondo extranjero no comercializado en la CNMV.
- Retención estimada del 19 % en los reembolsos (informativa) y ninguna en la venta de ETF (R9).

### F5 · Cripto como permuta (P1)
- El import de OKX desdobla cada operación de un par en **dos transmisiones**: la venta de lo entregado y la compra de lo recibido, valoradas en EUR en ese momento (R12). Un USDC, por ejemplo, pasa a tener sus propios lotes. **Una cola FIFO por criptomoneda, no por par**: `BTC-USDC` y `BTC-EUR` comparten la cola de BTC.
- Las comisiones en cripto, como gasto de la operación.
- Staking y airdrops: se registran como ingreso con coste de entrada igual al valor de mercado. **Clasificación pendiente** (ver §6).
- Saldo a 31-12 y media del 4.º trimestre por custodio, que alimentan F6.

### F6 · Obligaciones informativas y casos raros (P2)
- Vigilancia del 720 y el 721 (R16): saldos por bloque y entidad, comparación con el último año declarado y aviso de que hay obligación de presentar. **No se calcula ninguna sanción** (C-788/19).
- Donación y herencia como eventos (R14), y derechos de suscripción y liberadas (R13).
- Coeficientes de abatimiento (R15): solo se activa si existe algún lote anterior a 1995. Si no, no se implementa.

### F7 · Cuenta Financia Europa (P2)
- La cuenta como «subcartera» con su propio FIFO, no homogénea con la de fuera.
- Contador de aportaciones pendientes de recuperar frente al límite de 150k €.
- Antigüedad de 5 años y exención (R17).
- Depende de que salga el desarrollo reglamentario del art. 95 ter.10.

### F8 · Simulador avanzado (P2) · hecho (T9, `cartera/irpf/simulador.py`)
- «Si vendo X» sobre el ejercicio completo de F1–F5: muestra el efecto en el 25 %, en el arrastre, en la recompra en suspenso y en la retención.
- Comparación de escenarios («vender en diciembre / en enero»), sin recomendar ninguno.

## 5. Riesgo y verificación

- **Riesgo alto en F1, F3, F4 y F5.** Cambian el formato de datos guardados (`pending_losses` y las columnas de `movements`) y la importación de OKX reescribe cómo se apunta el histórico.
  - Copia de seguridad automática antes de cada migración, con el mismo mecanismo que usan los splits.
  - Prueba de que las migraciones se pueden repetir sin efecto (idempotencia).
  - Revisión independiente por fase.
- Cada fase termina con:
  - tests RED→GREEN por regla;
  - un caso del Manual reproducido;
  - las identidades cruzadas que ya existen, más una nueva: suma de los resultados de cada lote = resultado del ejercicio.
- Unos 400 líneas por fase como referencia. F1 y F5 seguramente pasen; se trocean en commits por unidad de trabajo.

## 6. Decisiones y lagunas abiertas

1. **Staking**: si va al art. 25.2 (ahorro) o al 25.4 (base general). Las fuentes secundarias se contradicen y la consulta V1766-22 no se pudo leer en PETETE. Hasta resolverlo: se registra y se marca «clasificación sin confirmar».
2. **OKX como entidad extranjera para el 721**: depende de la DA 13ª.6 LIRPF. Sin verificar.
3. **Recompra (33.5.e) aplicada a cripto**: no hay doctrina localizada.
4. **Tipo de convenio con EE. UU. y doctrina de la DGT sobre el exceso de retención**: sin verificar en el BOE.
5. **Régimen foral** (País Vasco, Navarra): queda fuera de alcance salvo que se pida.
6. **Convalidación del RDL 29/2026**: verificada en el BOE (T8): Resolución de 12-11-2026 del Congreso, BOE-A-2026-23755 (BOE de 13-11-2026).
7. **DAC8**: sin transponer a 25/11/2026. Revisarlo cuando se publique, porque cambia lo que OKX informa a Hacienda.
