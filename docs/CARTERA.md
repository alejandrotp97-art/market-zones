# El apartado «Cartera» de market-zones

> **Documento de traspaso.** Describe qué hay construido, con qué reglas y por
> qué, para que alguien pueda proponer mejoras sin volver a descubrir lo que ya
> se descubrió. **No contiene ni un dato de la cartera real**: ni un símbolo, ni
> un importe. Todos los ejemplos son inventados.

Estado a **2026-08-19**. Python 3.14.7, numpy 2.5.2, pandas 3.0.5.
471 tests, herméticos.

---

## 1. Qué es esto, y qué NO es

Es el libro de movimientos de una persona, valorado en euros en tiempo real,
más las lecturas que se pueden derivar de él. Vive dentro de un panel cuyo
núcleo es un **índice de «caro/barato»** (el Panel de Zonas) y un **motor de
régimen de mercado**, y desde 2026-08-18 las dos mitades se cruzan.

**No es una herramienta de timing, y eso está medido, no supuesto.** Un backtest
sobre S&P 500 y BTC concluyó que el *buy & hold* gana a cualquier regla de
entrada y salida probada aquí, y que la pata corta añade riesgo sin retorno.
Cualquier propuesta que consista en «avisar de cuándo comprar o vender» choca
contra evidencia ya recogida. La aplicación describe **estado**, no pronóstico.

**Restricción dura del proyecto: la cartera no se publica.** El `.gitignore`
excluye `cartera.db`, las copias y el estado de las alertas; hay un guard que
devuelve 403 en todas las rutas de cartera si el panel se sirve bajo un nombre
público sin declarar que hay autenticación delante.

---

## 2. Modelo de datos

SQLite local (`cartera.db`, permisos 0600, re-aplicados en cada conexión).

### `movements` — el libro

| Columna | Tipo | Notas |
|---|---|---|
| `id` | INTEGER PK | |
| `date` | TEXT | `YYYY-MM-DD`. Puede estar vacío. |
| `ticker` | TEXT | símbolo de Yahoo, en mayúsculas |
| `name` | TEXT | nombre comercial, para fondos con símbolo opaco |
| `kind` | TEXT | ETF / Fondo / Acción / ETC / … |
| `side` | TEXT | **`buy` · `sell` · `div` · `gasto` · `traspaso_out` · `traspaso_in`** |
| `quantity` | REAL | siempre positiva; el signo vive en `side` |
| `price` | REAL | **en la divisa NATIVA del instrumento** |
| `fee` | REAL | comisión; en un `div`, es la **retención total**; en un `gasto`, 0 |
| `note` | TEXT | |
| `div_pais` | TEXT | solo `div`: país de origen, ISO 3166-1 alfa-2 (`US`, `DE`…). NULL = no se sabe |
| `ret_origen` | REAL | solo `div`: retención en el país de origen, divisa nativa. NULL = no se sabe |
| `ret_es` | REAL | solo `div`: retención española, divisa nativa. NULL = no se sabe |
| `traspaso_id` | TEXT | solo `traspaso_*`: enlaza la salida con la entrada del mismo traspaso. NULL en todo lo demás |
| `created` | TEXT | |

### `instrument_meta` — decisiones sobre el INSTRUMENTO

| Columna | Notas |
|---|---|
| `ticker` | PK |
| `ter` | gastos corrientes anuales, en % (0–10). Lo teclea la persona: la fuente de precios no lo publica. |
| `target` | peso objetivo en % (0–100) |

Tabla aparte y no columnas en `movements` **a propósito**: son propiedades del
instrumento, no de la operación. Si vivieran en el movimiento, dos compras del
mismo fondo podrían declarar comisiones distintas y la cartera no sabría cuál
creer. Sobreviven a vender la posición entera.

### `irpf_saldos_pendientes` — saldos negativos de ejercicios anteriores

| Columna | Notas |
|---|---|
| `id` | PK |
| `ano_origen` | ejercicio en que se generó el saldo. **NULL = «sin año»**: no se sabe, y el ejercicio lo avisa |
| `cajon` | `ganancias` (ganancias y pérdidas por transmisión) · `rendimientos` (capital mobiliario) |
| `importe` | cuantía del saldo negativo, **en positivo** |
| `origen` | `manual` · `migracion` (el reflejo del campo «minusvalías pendientes» del plan) |
| `nota`, `created` | |

Sustituye a `portfolio_goal.pending_losses`, un número único sin año, sin
cajón y sin caducidad. **Migración** (en `_cartera_conn`, una sola vez, marcada
en `data_migrations`): si ese número es distinto de cero, se saca copia de
seguridad y pasa a una fila «sin año» del cajón de ganancias. Si la copia
falla, no se escribe, se avisa por stderr y no se reintenta hasta reiniciar el
panel. Todo va en una transacción `BEGIN IMMEDIATE` con la marca comprobada
dentro, para que dos conexiones a la vez no migren dos veces. La columna vieja
no se borra. El campo del plan sigue funcionando: un cambio real de su valor
reescribe la fila `migracion`; editar esa fila desde el ejercicio la pasa a
`manual` y la desliga del plan.

### Los tres movimientos, y qué toca cada uno

| | Cantidad | Coste | Dónde cae |
|---|---|---|---|
| `buy` | sube | sube | `invested` |
| `sell` | baja | baja | `realized` **y** `realized_fifo` |
| `div` | — | — | `income`, columna propia |
| `gasto` | — | — | solo el ejercicio fiscal: resta del cajón de rendimientos |
| `traspaso_out` | baja | baja (coste FIFO de los lotes que salen) | nada: no realiza |
| `traspaso_in` | sube | sube (el coste **trasladado**, no el valor de mercado) | hereda los lotes |
| `herencia_in`, `donacion_in` | sube | sube (valor del ISD apuntado, más gastos) | como `buy` |
| `donacion` | baja | baja | como `sell`, a su valor declarado; lo no computable es solo fiscal |
| `liberadas` | sube | **no** sube: los lotes se reparten y conservan su fecha | — |
| `venta_derechos` | — | — | `realized` y `realized_fifo` por el importe entero |

**Desglose del dividendo (F3).** Las tres columnas llegaron con una migración
solo aditiva: lo apuntado antes queda en NULL, y ahí `fee` sigue siendo la
retención total sin desglosar; el ejercicio no la reparte (`why_desglose`).
Con desglose, `fee` es la suma de las dos: el alta y la edición la calculan si
no llega, y rechazan las tres si no cuadran. Un dividendo con país `ES` y sin
desglose es todo retención española.

**El gasto deducible** (art. 26.1 a): administración y depósito de valores. Se
guarda con `quantity = 0` y el importe en `price`, en la divisa del valor; así
ningún cálculo de títulos (las alertas, los pesos por país) lo lee como una
venta. La comisión de gestión discrecional de carteras **no** es deducible y no
se apunta como gasto.

**Traspaso entre IIC (F4, LIRPF art. 94).** Dos movimientos enlazados por
`traspaso_id`: `traspaso_out` en el fondo de origen (las participaciones que
salen del reembolso) y `traspaso_in` en el de destino (participaciones y valor
liquidativo que teclea la persona). Dos filas y no una porque cada fila del
libro es de un solo ticker: la vista de cartera, las alertas, la serie de
rendimiento y el CSV leen por ticker y ven bajar el origen y subir el destino
sin saber nada del enlace (`parsing.signo_titulos`: la entrada suma). Solo el
coste necesita el enlace: la entrada hereda los LOTES de la salida, con su
fecha y su coste, repartidos en proporción a las participaciones del destino,
y los inserta **en su posición por fecha original** (`compute()` y el FIFO
fiscal, con el mismo orden de `parsing.ordenar_libro`, que pone la entrada
detrás de su salida aunque un CSV la traiga antes). Lo diferido por R7 viaja
con el lote. Se rechaza (400) si el origen o el destino es un ETF o cualquier
`ISIN.MIC`, si no es un fondo, si es el mismo fondo, o si se traspasan más
participaciones de las que había esa fecha. Un fondo con ISIN no español da un
aviso (CNMV, art. 94.1 a, párrafo segundo), sin rechazar; un `0P…` sin ISIN no
dice su país y no avisa. Un traspaso no se edita (400): se borra, y borrar una
pata borra las dos. Una entrada sin salida enlazada no inventa coste: la
posición sale sin valorar con `why`, y la transmisión que la gaste, sin
resultado. El precio de la salida, si no llega, es el valor trasladado entre
sus participaciones (misma divisa), para que los flujos de las dos patas se
anulen en la serie de rendimiento.

Un dividendo metido en el coste bajaría el precio medio (convención fiscal de
otro país); metido en el realizado se mezclaría con plusvalías, que tributan por
su propia regla.

---

## 3. Arquitectura

Dos núcleos **puros** (sin red, sin disco, sin reloj) y una capa web que tiene
todos los sockets del proyecto.

```
cartera/parsing.py    261 líneas · texto -> dato
cartera/positions.py  247 líneas · movimientos -> posiciones valoradas
cartera/returns.py               · rentabilidad, riesgo, diversificación, rebalanceo
cartera/plan.py                  · aportaciones, objetivo propio y reglas de atención
cartera/fiscal.py                · piezas puras de la venta por lotes (el panel ya no la usa)
cartera/irpf/simulador.py        · «si vendo X» sobre el ejercicio completo y escenarios por fecha (F8)
cartera/irpf/normativa.py        · escalas del ahorro por ejercicio y parámetros, con su fuente del BOE
cartera/irpf/lotes.py            · el FIFO FISCAL: colas por ISIN -> hechos fiscales
cartera/irpf/ejercicio.py        · ejercicio: dos cajones, compensación del 25 %, arrastre a 4 años
cartera/irpf/dividendos.py       · retención española aparte y deducción por doble imposición (art. 80), con la tabla de convenios
cartera/exposure.py              · divisa por cotización y por transparencia
cartera/splits.py                · detección y ajuste de splits
dashboard.py                     · Flask: rutas, cachés, límite de tasa, CSRF, SQLite, adaptadores Yahoo
geo.py                           · transparencia por país de fondos y ETFs
backup_cartera.py     274 líneas · copia en línea de SQLite + rotación
alertas_cartera.py    217 líneas · aviso diario de cambio de zona
static/cartera.js    1031 líneas · toda la pantalla
static/cartera-map.js 335 líneas · mapa de exposición (módulo aparte, se entera por eventos)
templates/cartera.html 264 líneas
```

**`positions.compute(movs, market)` recibe el mercado por parámetro**: un objeto
con seis métodos (`warm`, `currency`, `base_factor`, `fx_series`, `fx_now`,
`last_price`). Por eso la regla de que un coste medio usa el cambio del día de
la compra se puede comprobar sin tocar Yahoo.

**Dos FIFO, uno fiscal.** `compute()` agrupa los lotes por TICKER, que es como
se lee una cartera. `cartera/irpf/lotes.py` los agrupa por **ISIN** (art. 37.2
LIRPF: valores homogéneos), y es el único FIFO del que sale lo fiscal. Los dos
usan el mismo cambio por fecha (`positions.fx_lookup`), y un test de identidad
fija que, con un ticker por ISIN, el resultado de cada año coincide con la
diferencia de `realized_fifo`.

---

## 4. Rutas

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/cartera` | la página |
| GET | `/api/cartera` | libro + posiciones + resumen |
| POST | `/api/cartera` | alta de un movimiento |
| PATCH | `/api/cartera/<id>` | corregir un movimiento |
| DELETE | `/api/cartera/<id>` | borrar uno |
| POST | `/api/cartera/clear` | vaciar (con confirmación en el cliente) |
| POST | `/api/cartera/upload` | importar CSV/Excel |
| GET | `/api/cartera/export` | CSV **reimportable** |
| GET | `/api/cartera/history` | serie de valor + índice de referencia; `?range=`, `?from=`, `?to=` |
| GET | `/api/cartera/rendimiento` | TWR, TIR, caída, volatilidad, Sharpe; mismos parámetros de ventana |
| GET | `/api/cartera/correlacion` | matriz y diversificación real |
| GET | `/api/cartera/zonas` | zona del índice por posición abierta |
| GET | `/api/cartera/geo` | exposición por país, con transparencia |
| GET | `/api/cartera/rebalanceo` | desvío vs objetivo y reparto de una aportación |
| POST | `/api/cartera/ter` | declarar gastos corrientes |
| POST | `/api/cartera/objetivo` | declarar peso objetivo |
| GET | `/api/instrumento` | divisa y último precio de un símbolo |
| GET | `/api/search` | buscador por nombre, ticker o ISIN |
| GET | `/api/cartera/estado` | bloque ejecutivo, cobertura y avisos |
| GET | `/api/cartera/aportaciones` | calendario mensual de flujos |
| POST | `/api/cartera/plan` | objetivo propio: capital, mensual, horizonte |
| GET | `/api/cartera/simular-venta` | «si vendo X» sobre el ejercicio completo; `date`/`date2` comparan dos fechas |
| GET | `/api/cartera/irpf/ejercicio` | ejercicio fiscal `?ano=AAAA` (por defecto el actual; 400 si ilegible): cajones exactos (con `gastos_deducibles`), compensación, arrastre, base y cuota estimadas; `dividendos` (retenciones españolas, deducción por doble imposición por país) y, en `estimacion`, `cuota_tras_deduccion`, `retenciones_a_cuenta` y `resultado_ahorro`; `traspasos` (origen → destino, coste trasladado, antigüedad conservada) y, en cada transmisión, `retencion_estimada` |
| POST | `/api/cartera/traspaso` | traspaso entre IIC: `{origen, qty, destino, qty_destino, precio_destino, date, precio_origen?, note?, symbol?, symbol_destino?}`; 400 con el motivo si no es traspasable; `avisos` (fondo extranjero) en la respuesta |
| POST | `/api/cartera/irpf/saldos` | alta (`{ano_origen, cajon, importe, nota}`), cambio (`+id`) o baja (`{id, delete: true}`; 404 si el id no existe) de un saldo pendiente |
| GET | `/api/cartera/divisa` | exposición por divisa, dos lecturas |
| GET/POST | `/api/cartera/splits` | splits pendientes; aplicar o marcar resuelto |
| GET | `/api/cartera/periodos` | ganancia y % de cada posición en 1D / 1S / 1M / YTD / 1A / Todo |
| GET | `/api/cartera/mensual` | TWR de cada mes (años × meses) y el índice al lado; `?benchmark=` |
| GET | `/api/cartera/resumen` | resumen de un mes o un año: `?periodo=AAAA-MM` o `AAAA` (400 si mal formado, 404 sin datos) |
| GET | `/api/cartera/sectores` | reparto sectorial por transparencia (justETF) |
| GET | `/api/cartera/xray` | top 10 de cada fondo sumado por ISIN, repeticiones y solape entre fondos |
| GET | `/api/cartera/dividendos` | cobrado por mes y previsión a 12 meses (estimación bruta) |

### Lecturas inspiradas en getquin (2026-10-16)

Seis lecturas que ofrece getquin y faltaban aquí. Todas salen de piezas que ya
existían, para que ninguna pueda contar otra versión de los mismos números:

* **Rentabilidad por periodo** (`cartera/periods.py`). La reconstrucción diaria
  guarda ahora valor, flujos y dividendos **por posición** (su suma es la línea
  de la cartera). Ganancia de un tramo = valor final − valor inicial − flujos del
  tramo + dividendos; el % es sobre el capital expuesto (valor al abrir + lo
  comprado dentro). Es rendimiento simple, no TWR: por eso el YTD de esta tabla
  y el «Año» del mapa de calor pueden no coincidir. Los fondos no cotizados
  publican su valor liquidativo con un día de retraso y su 1D sale a cero hasta
  que llega.
* **Mes a mes** (`returns.monthly_twr`). Encadena por mes natural los mismos
  factores diarios del TWR; el total de cada año coincide con su `by_year`. El
  índice va por su precio en euros, sin flujos.
* **Resumen del periodo**. TWR del mes o el año, índice, mejor y peor posición
  (las vendidas dentro del periodo también cuentan), dividendos y aportación neta.
* **Sectores y X-ray** (`cartera/lookthrough.py`). El sembrador lee de la misma
  ficha de justETF los sectores (ampliados con su «Show more», seguido una vez)
  y el top 10 de posiciones con ISIN, y los guarda junto a los países. Un fondo
  sembrado antes de este cambio sale «sin sectores todavía» hasta la siguiente
  siembra. El X-ray sólo ve el top 10 de cada fondo, así que el solape entre
  fondos es una **cota inferior**; la tarjeta dice qué parte de la cartera ve.
* **Dividendos** (`cartera/dividends.py`). Lo cobrado sale de la reconstrucción
  (neto, al cambio de su día). La previsión repite cada pago de los últimos 12
  meses naturales por las participaciones y el cambio de hoy; no extrapola
  crecimiento ni adivina retenciones. Los repartos llegan en la misma petición
  del histórico de Yahoo (`events=div|split`).

Todo lo que muta pasa por un guard CSRF **global** (`before_request`), no por un
decorador por ruta: una ruta nueva nace protegida. Lo mismo el guard de
publicación: cubre `/cartera` y `/api/cartera*` por prefijo.

### Ciclo económico (2026-10-18)

`GET /api/cartera/ciclo` — en qué fase está la economía de EE. UU.: **Auge,
Recesión, Crisis o Recuperación**. No lee la cartera: es el contexto en el que
se mueve, igual para todas las instancias. Código en `macro/` (Blueprint
`macro/web.py`; `dashboard.py` sólo lo cuelga).

* **El reloj** (`macro/cycle.py`). CLI de la OCDE (100 = tendencia) × su
  impulso de 3 meses: encima y subiendo = Auge; encima y bajando = Recesión;
  debajo y subiendo = Recuperación. Debajo y bajando es Recesión **salvo que
  haya estrés**, y sólo entonces Crisis, en proporción a su severidad. Cada
  respuesta es una probabilidad (logística), no un sí/no.
* **Ocho pilares, 26 indicadores** (`macro/pillars.py`), cada uno en [−1, 1]:
  adelantados, actividad coincidente, empleo, crédito y condiciones
  financieras, política monetaria y curva, riesgo de mercado, noticias e
  incertidumbre, inflación. Un pilar sin datos queda fuera; no cuenta como 0.
* **Alarmas.** Graves (Sahm ≥ 0,5, high yield ≥ 6 % o +1,5 pp en 3 meses,
  NFCI > 0, St. Louis > 1, VIX ≥ 30, S&P −20 %): cada una mueve un 20 % de la
  probabilidad un paso hacia la crisis. Leves (curva invertida, subsidios
  +20 %, EPU ≥ 250): se enseñan y no mueven la fase.
* **Fuentes, sin clave de API**: FRED (`fredgraph.csv`, una serie por
  petición: con varias devuelve un ZIP), OCDE SDMX, Google News RSS. Caché
  en `data/macro/` (ignorado por git); si la red falla se usa la copia de disco
  y la tarjeta lo dice.
* **Sustitutos, etiquetados en la tarjeta**: LEI de The Conference Board → CLI
  de la OCDE; CEI → sus cuatro componentes en FRED; CME FedWatch → bono a 2
  años − tipo efectivo de la Fed. Los tres originales son de pago o no tienen
  acceso público. GDELT se descartó: rechaza a este servidor desde la primera
  petición.
* **Cuándo se recalcula**: el timer, los domingos. El panel sólo lo hace él
  mismo si la foto tiene más de 8 días, o más de 6 h si se hizo con alguna copia
  de disco por fallo de red. Tras un fallo espera 10 min antes de reintentar
  (sin esa espera, cada carga repetía la descarga entera) y el 502 no enseña el
  error interno: el detalle va al journal.
* **Validación** contra las recesiones del NBER (`USREC`, 2000-2026): los 28
  meses de recesión salen Crisis (22) o Recesión (6). Sin la regla del estrés,
  78 meses de **expansión** salían Crisis; con ella, 24, todos de estrés real
  (2002, 2011, COVID).
* **Sin mirar el futuro**: cada serie se usa desde su fecha habitual de
  publicación (`PUB_LAG`: CLI 40 d, empleo 35, IPC 45, renta y PCE 58…). Los
  datos son **revisados**, no las cifras que se conocían en su día.
* **Límites conocidos**: el tono de titulares es un léxico simple (pasó de
  +0,06 a −0,40 sobre los mismos 100 titulares al añadir cinco palabras): es un
  tercio de un pilar del 10 %. Los diferenciales ICE BofA sólo tienen 3 años en
  FRED y el S&P 500 diez, así que el estrés del historial antiguo se apoya en
  NFCI, St. Louis y VIX.

---

### Liquidez (2026-12-06)

`GET /api/cartera/liquidez` — cuánta liquidez hay en el sistema y **quién la
mete y quién la drena**. Es **contexto**: no entra en la puntuación de las
zonas. Tres pruebas fijadas de antemano (`research/liquidity/gate.md`,
`gate_m2.md`, `gate_china.md`) no le encontraron poder predictivo suficiente
(1/12, 1/12 y 0/9 celdas). Código en `macro/liquidity.py`; la ruta vive en el
mismo Blueprint que el ciclo (`macro/web.py`).

* **Liquidez neta** = balance de la Fed (`WALCL`) − cuenta del Tesoro
  (`WDTGAL`, nivel del miércoles como `WALCL`; antes `WTREGEN`, media semanal) −
  repo inverso (`RRPONTSYD`), en miles de millones de USD.
* **Actores**, cambio a 4 y 13 semanas; positivo = inyecta, negativo = drena:
  Fed, Tesoro, repo inverso, bancos (`TOTBKCR`), BCE y BoJ (a tipo de cambio
  de HOY, para medir al banco y no a la divisa), China (M2), stablecoins y el
  dólar (índice amplio de la Fed, en %). BoJ y China son mensuales y sin
  desestacionalizar: se da el ritmo medio del último año.
* **China**: M2 de Eastmoney (la NBS da 403 a este servidor y FRED la dejó en
  2019; cuadra con la NBS al 0,001 %) e impulso de crédito del BIS
  (`CRDQCNAPABIS`), marcado **no validado**.
* **Régimen**: **Tensión** si el SOFR cotiza por encima del tipo de las
  reservas (mediana de 5 sesiones > 0,5 pb); si no, Expansión / Neutral /
  Contracción según el percentil del cambio a 13 semanas de la liquidez neta
  en su historia (≥ 70 / ≤ 30).
* **Dónde está el dinero líquido** (stocks, no flujos): por sector en EE. UU.
  según las Cuentas Financieras de la Fed (Z.1, trimestral): familias y
  organizaciones sin ánimo de lucro, empresas, gobiernos estatales y locales,
  Gobierno federal y resto del mundo; depósitos y efectivo + participaciones
  en fondos monetarios. Aparte, el total de los fondos monetarios (OFR,
  mensual; no se suma, una parte ya está en los sectores) y el crédito en
  dólares a no bancos fuera de EE. UU. (BIS, trimestral), que además es un
  actor más en las barras.
* **Liquidez global** (bloque `global` de la misma foto, `macro/liquidity_global.py`;
  añadido, no cambia `actors`, `net` ni el régimen): el total de activos de los
  bancos centrales en miles de millones de USD y **qué países suman y cuáles
  restan**. Bancos: Fed (`WALCL`, activos totales; la liquidez neta de EE. UU.
  nunca se suma), BCE (`ECBASSETSW`, semanal, divisa `DEXUSEU`), BoJ
  (`JPNASSETS`, mensual, `DEXJPUS` invertido), SNB (portal de datos del SNB,
  cubo `snbbipo`, partida `T0`, mensual, `DEXSZUS` invertido) y PBoC (tabla
  oficial «Balance Sheet of Monetary Authority» de pbc.gov.cn, mensual y con
  unas semanas de retraso, `DEXCHUS` invertido; confianza «baja»). El **BoE
  queda fuera**: su total de activos semanal (IADB `RPWB75A`) se discontinuó
  en 2014 y el trimestral (`RPQB75A`) acaba en 2025T2; sin una serie al día no
  se inventa. Rejilla ÚNICA de miércoles para el total y las aportaciones: `t1` es el
  último miércoles cubierto y `t0 = t1 − N` semanas (13, 26, 52); cada banco
  aporta su nivel local arrastrado a ese miércoles y el tipo de cambio de ese
  miércoles (arrastrado si falta). Con `A` el activo en moneda local y `S` los
  USD por unidad local, la aportación de la rejilla es `usd = A1·S1 − A0·S0`,
  `qty = (A1 − A0)·S0` (lo que hizo el banco) y `fx = A1·(S1 − S0)` (lo que
  hizo la divisa); `qty + fx = usd` exacto. El total es la suma de los bancos
  y coincide con el cambio de su propio historial entre `t0` y `t1`: cabecera
  (`total.value_bn`, `total.as_of`), sparkline y barras cuadran por construcción
  (`total.chg[w].pct = usd / historial[t0]`). Aparte, `qty_pct` y `state` son
  la señal de POLÍTICA de cada banco, en su moneda y con su propia ventana
  (`policy_from`, `policy_to`): los semanales usan la misma rejilla; los
  mensuales, los fines de mes realmente observados 3, 6 y 12 meses atrás. Banda
  muerta de ±0,25 %: «suma», «resta» o «plano». Por tanto la barra (rejilla)
  y el estado (política) pueden no medir exactamente el mismo intervalo en un
  banco mensual. Cada banco lleva `status`: `ok`; `stale` (último dato de más
  de 14 días si es semanal, 75 si es mensual: sale en la lista con su nivel
  arrastrado, sin cambios y fuera del total, en `excluded_stale`); o
  `unavailable` (sin dato o sin tipo de cambio para valorarlo). `as_of` es el
  miércoles de valoración y `data_date` la fecha de la última observación
  usada. `total.partial` es `true` y `total.banks_missing` lista las claves
  siempre que algún banco no está en el total (caducado o no disponible);
  si no, `false` y `[]`. Payload: `total.history` son las últimas 156
  semanas `[fecha, valor]` con un decimal (se calcula con diez años) y los
  bancos no llevan historial; unos 10 KB de JSON. **PBoC**: sólo lo descarga
  el timer diario (`python -m macro.liquidity`: 10 s por petición y unos 120 s
  para toda la cadena; el primer arranque trae todos los años). La petición
  web que recalcula la foto lee el PBoC sólo de la caché de disco y sin red;
  si no hay copia, ese banco queda `unavailable` y el total `partial`. Los
  enlaces del PBoC se resuelven con `urljoin` y sólo se aceptan
  `https://www.pbc.gov.cn/…`; el cuerpo se lee con tope de 8 MB y sólo sus
  fetchers aceptan GB2312. Límites: el total mezcla balances que no son
  comparables al céntimo (un banco con reservas en divisas mueve su activo con
  la valoración); BoJ, SNB y PBoC van sin desestacionalizar. Lo que no se
  puede calcular es `null`, y una fuente caída deja a su banco `unavailable`
  o caducado y en `sources.failed` sin tumbar la foto.
* **Foto diaria** en `data/macro/liquidez.json`; el panel la recalcula si
  tiene más de 26 h (6 h si alguna fuente vino de disco). En el panel de
  activos (`/`) aparece una línea «Liquidez del sistema: …  (contexto, no
  puntúa)».

## 5. La pantalla, en orden

Dos columnas. A la izquierda lo que necesita **ancho de verdad** —el gráfico,
la tabla de doce columnas, la matriz de correlación—; a la derecha lo que se
pinta con barras, tres cifras o una tabla estrecha. Por debajo de 1200px el
raíl se apila debajo del relato.

**Una sola rejilla interior.** Todas las tarjetas de la columna principal parten
su interior igual: **cuatro columnas, hueco de 14px, medido sobre el interior de
la tarjeta**. Lo que no viene de cuatro en cuatro ocupa dos columnas
(`.perf-grid>*:last-child`) en vez de estrenar un ancho propio. Los cuatro
números del resumen viven fuera de una tarjeta, así que llevan `padding:0 15px`
—borde más relleno— para caer sobre esas mismas líneas. Tres columnas iguales
cortarían en el 33% y el 66%, que no son líneas de esta página.

**El orden lo elige quien mira (2026-10-18).** El orden de abajo es el de
fábrica. Cada tarjeta lleva un asa (⠿) junto al título: se arrastra dentro de
su columna, o se mueve con ↑ ↓ con el asa enfocada. El orden se guarda en el
navegador (`localStorage`, clave `cartera-orden`) como lista de claves —el `id`
de la tarjeta o su `data-card`—, así que cada tarjeta nueva necesita una clave
única (lo comprueba `tests/test_cartera_orden.py`). Una tarjeta que no estaba
cuando se guardó el orden entra detrás de la que la precede por defecto.
«Restablecer el orden de las tarjetas», al pie, vuelve al de fábrica. No se
cruza de columna: el raíl mide 400px y las gráficas anchas no se redibujan ahí.
Código: `static/orden.js` y `static/orden.css`.

### Columna principal

1. **Resumen** — invertido, valor de mercado, P&L no realizado, P&L realizado
   (con interruptor Medio/FIFO), dividendos cobrados, rentabilidad total.
2. **Alta manual** — el formulario de añadir movimiento. Va aquí, y no al final,
   porque es lo único de esta pantalla que se USA: el resto se lee. Corregir un
   movimiento (`?editar=`) reutiliza este mismo formulario.
3. **Evolución** — cartera vs capital aportado vs un índice a elegir, con
   **selector de temporalidad** (1M · 3M · 6M · YTD · 1A · 5A · Todo · fechas).
4. **Ciclo económico** — la **onda** del ciclo: CLI − 100 mes a mes (5A · 10A ·
   Todo), coloreada por fase y con la franja de fases debajo en el mismo eje;
   la escala va por el percentil 95 y lo que se sale (el COVID) se recorta y se
   rotula con su valor real. Debajo, fase y probabilidades, alarmas, pilares
   desplegables, la tabla de tramos y los titulares.
   Debajo, la tarjeta **Liquidez**: régimen, liquidez neta (1A · 3A · 5A · 10A · 20A) y las
   barras de quién mete y quién drena a 13 semanas (contexto, no puntúa).
5. **Rentabilidad** — TWR, TIR, acumulado; la frase que sale de restarlos;
   caída máxima, caída actual, volatilidad y Sharpe; desglose por año; y la
   comparación con el índice.
6. **Posiciones** — 12 columnas: activo, **zona**, **peso**, cantidad, coste
   medio, invertido, último, valor, P&L no realizado, %, **dividendos**, P&L
   realizado.
7. **Si vendo… · Ejercicio fiscal · Qué te cuesta** — simulación de venta; el
   ejercicio del año elegido (cajones, compensación, saldos pendientes con su
   caducidad, pérdidas en suspenso por lote y cuota estimada, estatal y
   autonómica); comisiones pagadas,
   retenciones, gastos corrientes y su arrastre a 10 y 20 años.
8. **El activo y la divisa** — reparto exacto (se oculta si todo está en euros).
9. **Diversificación real** — «contando líneas» → «apuestas reales», matriz.
10. **Importar/exportar · Qué merece tu atención · Movimientos**.

Las dos tarjetas de análisis que quedan aquí son TABLAS —cuatro columnas la del
cambio, una matriz que crece con cada posición la de correlación—, y por eso no
bajan al raíl.

### Raíl derecho

**De qué está hecha** — una sola tarjeta con tres pestañas, porque son tres
cortes de la misma pregunta y nunca se comparan entre sí:

- **Países** — el mapa por transparencia: abre cada fondo y mira qué país hay
  dentro, no dónde está domiciliado. En el raíl es una MINIATURA con el top-5 y
  el ratón apagado sobre los países: a 360px de ancho un país europeo mide dos
  píxeles, y ofrecer un hover que no se puede acertar es prometer lo que la
  miniatura no cumple. **Al ampliar** (`⤢`, o pulsando el mapa) el bloque entero
  se muda a un diálogo a pantalla casi completa y recupera el hover con país,
  peso, valor y quién lo aporta, el ranking completo, la leyenda y las fuentes.
  El selector Todo / Renta variable / Renta fija vive **en el diálogo**; arriba
  sólo se dice qué filtro está puesto.
- **Tipo** — en qué clase de activo estás.
- **Divisas** — de qué divisas dependes, en las dos lecturas.

**El mapa es UNO.** Al ampliar se muda y al cerrar vuelve a su hueco: dos mapas
serían dos geometrías, dos descargas y dos estados que se separan en cuanto se
toca el filtro — y el día que se separan, ninguno de los dos dice la verdad.

Debajo del mapa, y en este orden:

- **Quién ha puesto el dinero** — contribución al resultado en euros, ordenada.
- **Rebalanceo** — desvío vs objetivo y reparto de una aportación.
- **Tus aportaciones** — total, media al mes, última, y el histograma mensual.
- **Tu objetivo** — progreso contra el capital declarado. No proyecta fechas.

Ninguno necesitaba la columna ancha: son barras, tres cifras, dos tablas de
tres y cinco columnas cortas, y un formulario de cuatro campos. Ocupaban dos
bandas enteras del relato para eso. Sus rejillas internas de dos y tres
columnas se apilan a una sola dentro del raíl (`.rail .ap-kpis`,
`.rail .plan-form`, `.rail .ccy-list`), y las tablas pierden ahí el
`min-width:640px` y el `nowrap`: en 400px lo único que hacían era empujar la
tabla fuera de su tarjeta.

---

## 6. INVARIANTES — lo que no se puede romper

Cada uno de estos nació de un defecto que producía **un número equivocado**, no
un error visible. Es la parte más importante de este documento.

### 6.1 Valoración

- **El coste usa el cambio del DÍA DE LA COMPRA**, nunca el de hoy. Valorar el
  coste al cambio actual convierte una posición sana en una pérdida imaginaria.
- **`fx_now` y `fx_series` devuelven euros por unidad COTIZADA**, con el factor
  de divisa ya aplicado (GBp llega como GBPEUR × 0,01). `base_factor` no se
  reaplica: hacerlo dividiría la posición entre cien y seguiría pareciendo un
  número razonable.
- **Una posición sólo se reporta en euros si se conocen su divisa Y su tipo.**
  Si falta cualquiera, los campos en euros salen a `null` con un `why`. Nunca
  un número fabricado suponiendo cambio 1,0.
- **La columna en euros es todo o nada**: `invested`, `market_value` y `unreal`
  están los tres o no está ninguno. Una fila mezclada se lee como una pérdida.
- **Una venta no puede dejar la posición en negativo**: eso es un error de
  datos, y se reporta como `oversold` en vez de inventar títulos negativos.
- **Los movimientos sin fecha ordenan los ÚLTIMOS.** La cadena vacía va antes
  que cualquier fecha real, y eso convertía un movimiento sin fecha en el más
  antiguo, reseteando el precio medio en silencio.
- **Un peso `null` no es un peso 0.** Cero dice «no tienes casi nada de esto»;
  la verdad es «no he podido calcular cuánto tienes».

### 6.2 Rentabilidad

- **El dividendo entra en el TWR como RETIRADA.** Un reparto tira el precio sin
  que se pierda nada: `(95 − (−5)) / 100 = 0 %`. Sin eso, cada cobro restaba.
- **La serie de precios es cierre CRUDO, no ajustado** (el endpoint se pide sin
  `events=` y se lee `close`, no `adjclose`). Por eso tratar los dividendos
  aparte es correcto. **Si alguien cambia a `adjclose`, los dividendos pasarían
  a contarse DOS VECES.**
- **La comparación con el índice usa el TWR SIN dividendos** de la cartera,
  porque la serie del índice tampoco lleva los suyos. Enfrentar *total return*
  contra *price return* regala ~1,5 % anual.
- **Todo cálculo va a resolución DIARIA.** El gráfico submuestrea a ~800 puntos
  para pintar; encadenar tramos de uno de cada cuatro días coloca los flujos en
  el día que no es.
- **Por debajo de un año no se anualiza NADA**, TIR incluida (la TIR ya *es* una
  tasa anual). Una sola bandera gobierna las dos cifras.
- **XIRR por bisección, no Newton-Raphson.** Newton diverge o cae en una raíz
  absurda con aportaciones pequeñas y frecuentes, que es la cartera típica. El
  techo se escala 10 → 100 → 1e4 → 1e6.
- **Sin cambio de signo, la TIR es `null`**, no un cero.

### 6.3 Ventanas temporales

- **Recortar no es una ventana: hay que RESEMBRAR.** El índice se compra de
  nuevo el primer día del tramo con el valor que la cartera tenía ese día, y
  recibe sólo los flujos de dentro. «Invertido» pasa a ser el capital que ya
  estaba más lo aportado dentro. Las tres líneas parten del mismo punto.
- **El primer punto es el cierre ESTRICTAMENTE ANTERIOR** al inicio del tramo
  (`searchsorted(ini, side="left") − 1`). Para medir enero hace falta el cierre
  del 31 de diciembre. Con `side="right"` y una fecha que cae en día hábil, el
  corte se planta encima y el primer día se queda sin referencia.
- **En la TIR de una ventana, el capital del primer día entra como compra de ese
  día.** Sin eso hay cobros sin salida que los pague y la tasa se dispara.
- **`ytd` no son 365 días**: es «desde el 1 de enero». Las fechas se resuelven
  contra el último día de la SERIE, no contra el reloj.

### 6.4 Riesgo

- **La caída máxima NO se mide sobre los euros.** Un ingreso sube el saldo, y
  aportar no es recuperarse: una transferencia puede devolver la cifra a su
  máximo anterior y dar por superada una caída de la que el mercado no ha
  vuelto. Con aportación mensual, una bajada larga puede no verse nunca. Se
  encadenan los mismos factores del TWR en un índice de rendimiento
  (`nav_series`) y la caída se mide sobre eso. **Mismo argumento para la
  volatilidad.**
- **Un tramo no medible deja la serie PLANA**, no en 0 %: no se sabe qué pasó, y
  eso no es lo mismo que decir que no pasó nada. Los tramos excluidos se
  **cuentan** y se pueden enseñar.
- **El Sharpe lleva el tipo sin riesgo explícito** (hoy 0 %) escrito en
  pantalla: un Sharpe sin decir contra qué se calcula no se compara con nada.

### 6.5 Diversificación

```
por pesos          1 / SUM(w_i²)
por correlación    1 / SUM_ij(w_i · w_j · rho_ij)
```

La segunda generaliza a la primera (con la identidad devuelve la primera; con
todo a 1 devuelve 1,0). Contar líneas dice «5» tanto para cinco apuestas
distintas como para cinco fondos del mismo índice.

- **Correlación sobre rendimientos EN EUROS**, no en divisa nativa: dos activos
  que no se parecen se mueven juntos para quien mide en euros por el mero hecho
  de cotizar los dos en dólares.
- **Calendario COMÚN por intersección, nunca rellenado.** Inventar sesiones que
  un fondo no tuvo fabrica correlación.
- **Ventana de un año.** Con diez, dos activos que hace tiempo no se parecen
  salen juntos por lo que hicieron en 2020.
- **Con menos de 60 sesiones en común no se publica correlación**: es ruido con
  dos decimales.
- **Los pesos se renormalizan** sobre lo que entra en la matriz.
- **La tarjeta se rotula por NOMBRE, no por el símbolo.** Un fondo cotiza aquí
  como `0P0001CLDK.F`; la cabecera lo recortaba a seis caracteres y dos
  posiciones distintas salían las dos como `0P0001`. Recortar un identificador
  opaco no lo hace legible, lo hace ambiguo.
- **Las columnas van numeradas como las filas.** Un nombre entero por cabecera
  multiplica el ancho de la tabla por el número de posiciones, y recortarlo es
  volver al problema de partida.
- **Cada `title` lleva lo que su rótulo NO enseña.** La cabecera enseña el
  número y su `title` da el nombre; la fila enseña el nombre —que puede venir
  cortado— y su `title` da el nombre entero y el símbolo; el ranking contra el
  índice enseña el nombre y su `title` da el símbolo, que es con lo que se casa
  el extracto del bróker.
- **Los nombres viajan en una lista PARALELA a los símbolos** (`names` /
  `tickers`) y se casan por posición. Construirla sobre las posiciones abiertas
  en vez de sobre las columnas la deja corrida en cuanto una posición se
  excluye — y una matriz mal rotulada no se ve rota: se ve tranquila y miente.
- **La clase del rótulo es PROPIA, no reutilizada.** Se llamó `nm` y `.nm` ya
  existía suelta en la hoja con `white-space:normal`: acotarla a `.corr-tbl`
  gana en especificidad sólo en lo que declara, así que el `text-overflow` no
  se pintaba nunca y el rótulo heredaba color y tamaño de otra cosa. El estilo
  efectivo es la CASCADA de todas las reglas que casan, no la regla propia.
- **Lo excluido también dice su nombre**: esa nota es su única mención en toda
  la tarjeta, porque no tiene ni fila ni columna ni puesto en el ranking.

### 6.6 Importación / exportación

- **Lo exportado tiene que reimportarse sin cambiar nada.** La cabecera es
  exactamente el juego de nombres que detecta el importador.
- **`kind` NO se exporta**: se deriva del símbolo en cada lectura para que una
  etiqueta vieja no re-etiquete una posición.
- **Cantidades con `repr(float)`**: viaje de ida y vuelta exacto. Redondear no
  se ve en pantalla y falsea el precio medio al reimportar.
- **Palabras completas** (`compra`/`venta`/`dividendo`), nunca códigos de una
  letra: una `c`/`v`/`d` está a un dedazo en Excel de invertir una operación.
- **`utf-8-sig`**: sin BOM, Excel lee UTF-8 como latin-1 y destroza los acentos.
- **Todo valor que el sistema emite tiene que releerse como sí mismo.** `div`
  era el código canónico que guardaba la base y no estaba en el vocabulario del
  parser: el dividendo volvía a entrar **como compra**.
- **La renta gana al desempatar el lado.** Un extracto español escribe «Abono
  dividendo», y `abono` a solas sí es una venta.
- **El tipo sale del SÍMBOLO, no de lo que diga la fuente**: `0P…` es un fondo
  no cotizado; `<ISIN>.<MIC>` es una línea de bolsa, así que no puede ser un
  fondo no cotizado.
- **Reimportar el mismo fichero no duplica**: se detectan repetidos y se dicen.
- **El desglose del dividendo va en tres columnas AL FINAL** (`pais_div`,
  `ret_origen`, `ret_es`): un export de antes, de ocho columnas, se sigue
  reconociendo como propio. Al importar solo cuentan en las filas de
  dividendo; un CSV sin ellas entra exactamente igual que antes. Sinónimos
  estrechos a propósito: una columna «Retención» suelta es la total y va a
  `comision`.
- **El enlace del traspaso va en una columna más, también AL FINAL**
  (`traspaso_id`): las cabeceras de once y de ocho columnas siguen contando
  como propias. Las patas se escriben `traspaso_salida` / `traspaso_entrada` y
  solo se leen así, por código exacto y con su enlace: un extracto que dice
  «Traspaso salida» o «Traspaso entrada» entra como venta o compra, igual que
  antes. Una pata sin `traspaso_id` o en un ETF es un error de fila.

### 6.7 Splits

- **La serie de precios viene ajustada por splits**, así que sólo cuadra con la
  cantidad de títulos POSTERIOR al split. Si el libro está en la escala vieja,
  el valor de hoy y todo el histórico salen divididos por el factor, sin error.
- **El programa NO puede saber si ya se tuvo en cuenta**: «10 títulos» es el
  mismo número a los dos lados del split. Por eso detecta y espera, en vez de
  decidir. Cerrar el aviso es una decisión de quien tiene el libro.
- **El ajuste es seguro porque NO mueve el coste**: multiplica cantidad y divide
  precio por el mismo factor. Esa igualdad se comprueba antes de escribir, y si
  falla no se toca una sola fila.
- **Se saca copia de seguridad antes de reescribir.** Es la única operación del
  panel que modifica movimientos ya apuntados.

### 6.7 bis Ejercicio fiscal (IRPF, base del ahorro)

Reglas y fuentes en `docs/PLAN_FISCALIDAD.md` (R2–R5 y R7).

- **Lotes por ISIN, no por ticker.** El mismo ISIN en dos bolsas es una sola
  cola: una transmisión en la segunda gasta primero el lote más antiguo, aunque
  esté en la primera. Un símbolo sin ISIN conserva su cola y sale marcado
  «homogeneidad sin confirmar».
- **Dos cajones** (rendimientos; ganancias y pérdidas) y **compensación
  cruzada** hasta el 25 % del saldo positivo del otro cajón. El cupo es
  conjunto para el año y para el arrastre.
- **Arrastre a cuatro años** por año de origen y cajón, del más antiguo al más
  nuevo; el quinto año caduca y el ejercicio dice qué caduca este año. Un saldo
  apuntado a mano para un año y cajón sustituye al calculado del libro.
- **Pérdida diferida por valores homogéneos (R7, art. 33.5 f y g).** Una
  pérdida no se computa si se adquieren valores del mismo ISIN dentro de los
  dos meses anteriores o posteriores (un año en fondos no cotizados `0P…`).
  Cuenta lo adquirido antes que sigue en la cartera tras la transmisión y lo
  adquirido después. Meses de fecha a fecha, con los extremos dentro (el 31-03
  menos dos meses es el 31-01). Se difiere solo la parte de los títulos
  adquiridos de nuevo (40 de 100 → 40/100 de la pérdida, criterio de la AEAT,
  marcado en `supuestos`); una adquisición difiere una sola pérdida. Lo
  diferido se ata al lote y se integra cuando el FIFO lo gasta, en proporción a
  lo que sale. Cada transmisión trae `resultado` (sin tocar), `computable` (lo
  que integra su año), `perdida_diferida` y `perdida_integrada`; el ejercicio
  trae `diferidas` con `generadas`, `integradas`, `en_suspenso` (por lote, «en
  suspenso hasta el D» mientras la ventana sigue abierta) y `provisionales`
  («computable salvo adquisición de valores homogéneos hasta el D»). Las
  ganancias nunca se difieren. El aviso de «si vendo X» usa la misma ventana
  (`irpf.lotes.ventana`).
- **El dividendo integra la base por su BRUTO.** La retención es un pago a
  cuenta, no un gasto. El cajón de rendimientos es el bruto **menos los gastos
  de administración y depósito** (`side = gasto`) de ese mismo año.
- **Dos retenciones que no se suman (R11, art. 80).** La española es pago a
  cuenta (`retenciones_a_cuenta`). La de origen da derecho a la deducción por
  doble imposición, por país: la menor entre lo pagado fuera (limitado al tipo
  del convenio × bruto) y el tipo medio efectivo del ahorro × bruto. El tipo
  medio es cuota ÷ base × 100 **con dos decimales** (art. 80.2), y la deducción
  total nunca deja la cuota en negativo. Lo retenido por encima del convenio
  sale como «recuperable en origen, no deducible aquí». La tabla de convenios
  (`irpf/dividendos.py`, `CONVENIOS`) lleva el artículo y el BOE de cada tipo;
  una entrada sin leer en el BOE va `verificado: False` y la pantalla la marca
  «pendiente de verificar». Un país sin entrada se limita solo por el tipo
  medio y sale «sin tipo de convenio». Un dividendo sin desglose no entra ni
  en la deducción ni en las retenciones españolas, y deja `resultado_ahorro`
  en null con su motivo. Desde 2015 no hay exención de 1.500 € en dividendos.
- **Un traspaso entre IIC no es renta (R8, art. 94).** No entra en ningún
  cajón: el ejercicio lo lista aparte en `traspasos`, con el coste trasladado y
  la antigüedad que conserva (la fecha del lote más antiguo).
- **Retención informativa (R9)**: cada transmisión trae `retencion_estimada`
  (etiquetada «estimación»). Reembolso de un fondo: el 19 % de la ganancia,
  nunca de una pérdida (RIRPF art. 96-97; LIRPF art. 101.6). Venta de un ETF:
  sin retención (RIRPF art. 75.3 j). Otros valores: null, no modelado. Un
  traspaso: sin retención.
- **Cripto como permuta (R12, art. 37.1 h; F5, `cartera/irpf/cripto.py`).**
  El libro guardado NO cambia: OKX sigue apuntando el par (`BTC-USDC`) como un
  movimiento, y es el motor fiscal el que lo lee al vuelo. Adquirir `BASE-QUOTE`
  con QUOTE cripto es transmitir `cantidad × precio` de QUOTE y adquirir la
  BASE; transmitirla es lo contrario. Una cola FIFO por criptomoneda, no por
  par: `BTC-USDC` y `BTC-EUR` comparten la de BTC (`homogeneidad:
  criptomoneda`). EUR y USD son fiat: sin cola, el par es una adquisición o
  transmisión corriente. Las estables (USDC, USDT…) son criptomonedas con su
  cola, valoradas al EUR/USD del día (supuesto: paridad 1:1). Otra cripto como
  moneda de pago (`ETH-BTC`) no tiene valor en euros: null con su motivo.
  - **Comisión**: gasto de la transmisión (art. 35). `okx.py` guarda solo su
    equivalente en la moneda de pago, sin decir de qué moneda salió, así que
    la cantidad de la cola no se reduce (laguna conocida, la misma que la vista
    de cartera).
  - **R7 no se aplica a cripto**: no hay doctrina verificada sobre el art. 33.5
    en criptomonedas (plan §6.3); va en `supuestos`.
  - **Recompensa** (`side = recompensa`, staking o airdrop; manual o CSV con
    el código exacto `recompensa`): suma unidades y su coste es el valor de
    mercado del día. Solo en cripto (otro tipo → 400). En el ejercicio NO suma
    a ningún cajón: `cripto.recompensas` la enseña con «clasificación sin
    confirmar (art. 25.2 o 25.4; consulta DGT V1766-22 no verificada)» y la base
    del ahorro con cada lectura (`si_art_25_2`, `si_art_25_4`). En la vista de
    cartera entra como una adquisición sin comisión (`_vista_cartera`).
  - **Saldos a 31-12 por custodio** (`cripto.saldos`): «OKX» si el
    `source_id` empieza por `okx:`, si no «sin custodio»; cantidad, valor al
    último cierre de `MONEDA-EUR` en o antes del 31-12 y media del 4.º
    trimestre. Sin precio o con el año sin terminar: null con su motivo. Es la
    entrada de F6 (720/721).
- **Donación, herencia, derechos y liberadas (R13–R15; F6,
  `cartera/irpf/lucrativas.py`).** Códigos exactos, en la API y en el CSV
  (texto del CSV entre paréntesis): `donacion` (`donacion_entregada`),
  `donacion_in` (`donacion_recibida`), `herencia_in` (`herencia`), `liberadas`
  (`acciones_liberadas`) y `venta_derechos`. «Derechos» o «Acciones liberadas»
  sueltas en un extracto siguen leyéndose por el signo; una celda que diga
  exactamente «Donación» sí pasa a ser una donación entregada.
  - **Donación entregada**: transmisión a su valor declarado (art. 34 y 36).
    `resultado` es el de la operación (cuadra con `compute()`); `computable`
    suma solo la parte positiva de cada lote, porque la pérdida de un lote no
    se computa (art. 33.5 c; STS 616/2024, lote a lote). Sin retención.
  - **Herencia / donación recibida**: adquisición al valor del ISD (precio
    apuntado, que la ley limita al de mercado) con la fecha del acto; la
    comisión se suma como gasto o tributo inherente. Hecho
    `adquisicion_lucrativa`, sin cajón. Pacto sucesorio a menos de cinco años
    (art. 36, párrafo 2.º): solo aviso, no se aplica.
  - **Derechos de suscripción**: ganancia por el importe entero menos su
    comisión (art. 37.1 a, tras la Ley 26/2014), sin tocar el coste de las
    acciones; retención estimada del 19 % (art. 101.6).
  - **Liberadas totalmente**: precio y comisión forzados a 0; el coste total
    se reparte entre antiguas y nuevas, y cada lote crece en proporción con
    su fecha, en el FIFO fiscal y en `compute()`. Sin acciones antiguas, el
    lote queda sin coste (null). Las parcialmente liberadas quedan fuera.
  - **DT 9ª**: solo detección. Un lote de antes del 31-12-1994 que se
    transmite en el año da `abatimiento` y el aviso «lote anterior a 1995:
    puede aplicarse la DT 9ª (coeficientes de abatimiento), no calculada».
- **Modelos 720 y 721 (R16; F6, `cartera/irpf/informativas.py`,
  `informativas` en el ejercicio).** Cuatro bloques: cuentas (42 bis) e
  inmuebles (54 bis), que el libro no guarda y salen «indeterminado»; valores,
  IIC y seguros (42 ter); monedas virtuales (42 quater, modelo 721).
  - El umbral de 50.000 € es **conjunto por bloque**, sumando todas las
    entidades extranjeras, no uno por entidad (es lo que dice el RGAT).
  - Valoración: IIC (fondos y ETF) al valor a 31-12 (42 ter.2); acciones y
    deuda negociadas a la media de los cierres del 4.º trimestre por el saldo
    a 31-12 (42 ter.6 → Ley 19/1991, arts. 13 y 15); cripto a 31-12, con
    `cripto.saldos_fin_de_ano`.
  - Dónde está cada valor: tabla `irpf_entidades(clave, entidad, pais)`, con
    clave = ticker o `custodio:OKX`; solo cuenta un país distinto de ES. Sin
    entidad o sin precio: «indeterminado» con su `why`.
  - Años siguientes: tabla `irpf_720_declarado(ano, modelo, bloque, valor)`.
    Con declaración anterior, obliga si el valor sube más de 20.000 € o si se
    extingue la titularidad de algún valor del bloque a 31-12.
  - Salida: «obligación de presentar: sí / no / indeterminado», su motivo y el
    plazo «del 1 de enero al 31 de marzo de <año+1>». **Sin sanciones**
    (C-788/19, Ley 5/2022). Rutas: `POST /api/cartera/irpf/entidades` y
    `POST /api/cartera/irpf/declarado` (alta, cambio y `delete`).
- **Cuenta Financia Europa (R17; F7, `cartera/irpf/cuenta_fe.py`,
  `cuenta_fe` en el ejercicio).** Art. 95 ter LIRPF (RDL 29/2026,
  BOE-A-2026-20823), convalidado (BOE-A-2026-23755, 13-11-2026).
  - Dónde vive: los valores de dentro son movimientos corrientes con
    `cuenta = 'CAIFE'` (solo compra, venta y dividendo; un traspaso no,
    95 ter.6). Las aportaciones y disposiciones son dinero y van en su tabla,
    `irpf_cuenta_fe(fecha, tipo, importe, valor_liquidativo, nota)`: así
    `compute()`, las alertas y la rentabilidad no aprenden lados sin títulos.
  - FIFO: lo de dentro lleva cola propia, `CAIFE:<ISIN>` (95 ter.5). Sus
    transmisiones son hechos `transmision_cuenta`: se ve el resultado, pero
    **no integran** ningún cajón (95 ter.3). El dividendo de dentro va a
    rendimientos de su año como cualquier otro (95 ter.7).
  - Disposición: total, `valor liquidativo − aportaciones pendientes`;
    parcial, `importe × (VL − pendientes) / VL`, y se recupera
    `importe × pendientes / VL`. El VL lo apunta la persona (lo certifica la
    entidad). La pérdida de una parcial espera y minora las ganancias
    siguientes; la total la integra (95 ter.3 c).
  - Exención (95 ter.4): de la ganancia, la parte proporcional a lo recuperado
    de aportaciones con **más** de cinco años (las más antiguas primero): 100 %
    hasta 10.000 € de por vida y 20 % del resto. Lo que queda es un hecho
    `disposicion_cuenta` del cajón de ganancias del año.
  - Límite: una aportación que deje más de 150.000 € pendientes es un 400 y no
    se guarda; el borrado también se comprueba. Ruta:
    `POST /api/cartera/irpf/cuenta-fe` (`delete` con `id`).
  - Identidad con `compute()` (L4): se mantiene sumando las transmisiones de
    dentro y de fuera **mientras ningún ticker esté a la vez dentro y fuera**;
    si lo está, la vista de cartera mezcla las dos colas y la fiscal no.
  - Lagunas: desarrollo reglamentario del 95 ter.10 (la DF 11ª.3 a impide
    contratar la cuenta hasta la orden ministerial), movilización, 95 ter.8 y
    9, reducciones de capital dentro, la cuenta «Reinversión» (DA 66ª) y la
    exportación CSV, que no lleva `cuenta`. Una adquisición dentro en la
    ventana de una pérdida de fuera solo avisa (¿alcanza el art. 33.5?).
- **Simulador «si vendo X» (F8, `cartera/irpf/simulador.py`).** No tiene
  aritmética propia: añade la venta hipotética al libro (id mayor que todos,
  así va la última de su día) y corre `hechos_fiscales` → `ejercicio` sin ella
  y con ella. Enseña la diferencia: lotes gastados por ISIN (`parcial` si del
  lote quedan títulos), resultado y computable, los dos cajones, la
  compensación del 25 %, qué saldos pendientes se aplican y cuáles siguen
  caducando al cierre, la ventana de valores homogéneos (lo que ya se difiere
  con lo apuntado y el día D hasta el que una adquisición diferiría el resto),
  la retención estimada (19 % de la ganancia en el reembolso de un fondo,
  ninguna en un ETF ni en cripto; otro valor, `null` con su `why`) y, bajo
  `estimacion`, base liquidable, cuota estatal y autonómica, deducción por
  doble imposición y cuota tras ella. Cada importe es `{antes, despues,
  diferencia}`; sin uno de los dos, la diferencia es `null`.
  - Escenarios: `comparar` corre la misma operación en dos fechas (por
    defecto, la elegida y el 1 de enero siguiente) y `diferencias` dice en
    frases en qué difieren —la cuota, un saldo que caduca al cierre, los saldos
    aplicados, el día D— sin elegir ninguno: el test de `tests/test_plan.py`
    prohíbe también «mejor» y «peor». Un ejercicio sin escala (2027 hoy) deja
    su cuota en `null`, nunca la del año anterior.
  - La ruta conserva sus claves (`qty`, `short`, `result`, `lots`, `tax`,
    `taxable_base`, `losses_used`…) derivadas de esa diferencia, y añade
    `simulacion`, `escenarios` y `diferencias`. Dos cambios de significado,
    medidos: `other_gains` son ahora las ganancias del año **fuera** del libro
    (las del libro ya están en el ejercicio), y `pending_losses`, si se pasa,
    sustituye a los saldos apuntados por uno «sin año». Sin él, el simulador
    consume los saldos fechados de `irpf_saldos_pendientes` (aviso de L7).
- **Lo exacto y lo estimado, separados**: los cajones salen del libro; la base
  liquidable y la cuota van bajo `estimacion`, etiquetadas.
- **`null` no es cero.** Un hecho sin cambio en euros, o sin fecha, deja el
  ejercicio `completo: false` y sin cuota.
- **Sin lenguaje de orden**: `tests/test_plan.py` y `tests/test_irpf_api.py`
  recorren todos los textos fiscales.

### 6.8 Coherencia del gráfico

- **`portfolio` e `invested` describen SIEMPRE el mismo conjunto de
  posiciones.** Un instrumento sin serie se cae de las dos, y se nombra en
  `excluded`. Dejarlo en una sola es lo que hacía que el gráfico discrepara de
  la tabla por el coste entero de lo excluido.
- **Un histórico prestado (`proxy`) se revalida en cada ejecución** —misma
  divisa, desvío de precio bajo un umbral— y se dice cuál se usó y por qué se
  rechazó otro. Un instrumento equivocado dibujado en silencio es peor que no
  dibujar nada.

---

## 7. Lo que ya está descartado con medición

No volver a proponer esto sin evidencia nueva:

| Idea | Por qué no |
|---|---|
| **Fibonacci** en las zonas de precio | El nivel varía 36–56 % del precio según el swing elegido; 25 niveles cubren el 40 % del espacio de precios (no es falsable); p ≈ 0,28 frente al azar. |
| **Más indicadores** (MACD, %B, estocástico, ROC) | Correlación 0,61–0,92 con componentes que ya están: no añaden dimensión. |
| **Lógica de timing** (comprar en Capitulación, vender en Euforia) | Backtest en S&P 500 y BTC: *buy & hold* gana; el corto añade riesgo sin retorno. |
| **Rebalancear vendiendo** | Cada venta con plusvalía es hecho imponible en España. Se rebalancea comprando. |

---

## 8. Huecos conocidos y candidatos

Ordenados por lo que aportarían a quien tiene dinero dentro.

1. **Aportación periódica / calendario de flujos.** No hay vista de «cuánto metí
   y cuándo». La serie de flujos ya está calculada.
2. ~~**Simulador fiscal «si vendo X»**.~~ **RESUELTO (F8):** sobre el ejercicio
   completo, con compensación, arrastre y escenarios por fecha (§6.7 bis).
3. **Beta y correlación contra el índice**, no sólo entre posiciones.
4. **Divisa agregada**: el reparto activo/divisa es por posición; falta la
   exposición neta por divisa de toda la cartera.
5. ~~**Splits.**~~ **RESUELTO 2026-08-19.** Y con una corrección a lo que este
   documento decía: afirmaba que un split sin aplicar descuadra «el histórico,
   no el valor de hoy». **Es falso.** El precio actual sale de la cotización en
   vivo, ya post-split, así que la cantidad vieja del libro rompe también el
   valor de HOY. Medido con datos reales: 10 NVDA compradas antes del 10:1 de
   junio de 2024 se valoraban en 1.891 € contra 3.633 € invertidos —una pérdida
   del 48%— cuando en realidad eran 100 títulos y 18.919 €. Ahora se detecta,
   se avisa y se puede ajustar. Ver `cartera/splits.py`.
6. **Instrumentos sin histórico.** Los `<ISIN>.<MIC>` que la fuente puntúa pero
   no grafica quedan fuera de zona, correlación y gráfico. Se dice en pantalla,
   pero no hay alternativa.
7. **Sin autenticación.** El guard de publicación cierra un fallo de
   CONFIGURACIÓN, no a un atacante que ya cruzó el proxy.
8. **Sin linter** en el CI.
9. **TER a mano.** No se lee de ninguna fuente; si se olvida, la cobertura lo
   dice pero el coste real queda infravalorado.

---

## 9. Cómo se comprueba

599 tests herméticos: toda llamada saliente está simulada. El CI corre en
3.11 / 3.12 / 3.14 y repite la suite con un **guardia de red** activo
(`MZ_NO_NETWORK=1`, en `conftest.py`) que intercepta `connect`, `connect_ex`,
`create_connection` y `getaddrinfo`.

| Fichero | Tests | Cubre |
|---|---:|---|
| `tests/test_cartera_rendimiento.py` | 52 | ventanas, resembrado, costes, correlación, contribución |
| `tests/test_returns.py` | 48 | TWR, TIR, caída, volatilidad, Sharpe, N efectivo, rebalanceo |
| `tests/test_cartera_guard.py` | 32 | el libro no se sirve sin declarar login |
| `tests/test_positions_domain.py` | 27 | la aritmética del dinero, sin Flask ni red |
| `tests/test_cartera.py` | 26 | contabilidad y vocabulario |
| `tests/test_cartera_dividendos_edicion.py` | 22 | dividendos, corrección, zonas, divisa |
| `tests/test_irpf_dividendos.py` | 17 | desglose del dividendo, gasto deducible, tipo medio, art. 80 |
| `tests/test_irpf_dividendos_api.py` | 12 | migración aditiva, alta, edición, CSV y bloque del ejercicio |
| `tests/test_irpf_traspasos.py` | 12 | traspaso entre IIC: lotes por fecha original, coste trasladado, R7 que viaja, retención |
| `tests/test_irpf_traspasos_api.py` | 14 | alta, validación (ETF, no fondo, extranjero, de más), CSV, alertas, ejercicio |
| `tests/test_irpf_cripto.py` | 20 | permuta en dos transmisiones, cola por moneda, comisión, R7 fuera, recompensa, saldos, compute() y okx.py sin cambios |
| `tests/test_irpf_cripto_api.py` | 4 | alta y CSV de una recompensa, rechazo fuera de cripto, bloque del ejercicio |
| `tests/test_irpf_lucrativas.py` | 15 | donación lote a lote (STS 616/2024), herencia, derechos, liberadas, DT 9ª, identidad con compute() |
| `tests/test_irpf_informativas.py` | 10 | 720/721: umbral conjunto, entidad ES, sin precio, media del 4.º trimestre, +20.000 €, extinción, OKX |
| `tests/test_irpf_cuenta_fe.py` | 20 | 95 ter: cola propia, sin integrar dentro, fórmula total y parcial, 5 años estrictos, más antiguas primero, tope de 10.000 €, pérdida en espera, 150.000 €, identidad |
| `tests/test_irpf_cuenta_fe_api.py` | 7 | movimiento dentro, lados rechazados, límite, VL obligatorio, borrado comprobado, ejercicio |
| `tests/test_irpf_informativas_api.py` | 7 | alta de los lados nuevos, entidades, declarado, CSV de ida y vuelta y de antes |
| `tests/test_cartera_backup.py` | 18 | copia, verificación, rotación |
| `tests/test_geo.py` | 18 | transparencia por país |
| `tests/test_instrument_name.py` | 16 | identidad del instrumento |
| `tests/test_cartera_layout.py` | 16 | el armazón de dos columnas y el mapa que se muda |
| `tests/test_alertas_cartera.py` | 13 | cuándo avisa y, sobre todo, cuándo calla |
| `tests/test_cartera_movimientos_page.py` | 9 | el alta va arriba, no al final |
| `tests/test_cartera_correlacion_nombres.py` | 9 | la matriz se rotula por nombre, no por símbolo |
| `tests/test_history_proxy.py` | 7 | histórico prestado |

**Verificaciones externas, que valen más que un test propio:**

- La TIR reproduce el ejemplo publicado de la función `XIRR` de Excel con
  **desvío 1,5e-9**.
- El reparto activo/divisa **suma el resultado no realizado al céntimo**.
- El producto de los años reconstruye el TWR total.
- Al extraer la reconstrucción del gráfico, se comprobó que los puntos
  existentes salían **idénticos** antes y después.

---

## 10. Operación

| Pieza | Cuándo | Qué hace |
|---|---|---|
| `market-zones.service` | siempre | el panel (loopback) |
| `market-zones-cartera-backup.timer` | 05:15 UTC | copia en línea de SQLite, verificada, 14 estados **distintos** |
| `market-zones-alertas.timer` | 23:30 UTC | avisa al entrar o salir de una zona extrema |
| `market-zones-ciclo.timer` | domingo 07:30 (Madrid) | foto **semanal** del ciclo en `data/macro/ciclo.json`; el panel sólo la recalcula si tiene más de 8 días |
| `market-zones-liquidez.timer` | 16:15 (Madrid) | foto **diaria** de liquidez en `data/macro/liquidez.json`; avisa por Telegram (texto) si cambia el régimen |

- La copia usa `Connection.backup()`, **no `cp`**: la base está viva y un `cp` a
  mitad de escritura da un fichero que abre sin quejarse y al que le faltan
  filas.
- La alerta **siembra en silencio la primera vez**. Un aviso que no corresponde
  a un cambio enseña a ignorar los avisos.
- Sólo habla de transiciones que tocan Capitulación o Euforia: Equilibrio y
  Precaución es donde vive un activo la mayor parte del tiempo.
- **`PrivateNetwork=true` NO se aplica en unidades de usuario** (el journal lo
  avisa). La garantía real es que el script de copia sólo importa `argparse`,
  `hashlib`, `os`, `sqlite3`, `sys` y `time`.

---

## 11. Criterios para juzgar una propuesta

En orden de peso:

1. **¿Puede producir un número equivocado en vez de un error?** Es la clase de
   fallo que este apartado ha tenido una y otra vez, y la que más caro sale.
2. **¿Se puede comprobar contra algo externo** —una fórmula publicada, una
   identidad que tenga que cumplirse, un resultado de una hoja de cálculo—
   o sólo contra sí misma?
3. **¿Dice lo que NO cubre?** Una media sobre el 60 % del capital que se
   presenta como si cubriera el 100 % es peor que no dar el número: parece
   medido.
4. **¿Añade una dimensión nueva o repite una que ya está?** El estudio de
   redundancia rechazó cuatro indicadores por correlacionar 0,61–0,92 con lo
   que ya había.
5. **¿Responde una pregunta que alguien con dinero dentro se hace de verdad?**

## Futuros de OKX

`GET /api/cartera/futuros` lee en vivo las posiciones de derivados abiertas en OKX
(`/api/v5/account/positions`, clave de solo lectura) y las valora en EUR como
margen + P&L abierto, al cambio del contado `<moneda>-EUR` de OKX. No se guardan
como movimientos: un futuro no es poseer el activo. La tarjeta «Futuros (OKX)» de
`/cartera` las lista y suma «cartera + futuros» aparte de los totales de contado.

Sin claves responde 400 y la tarjeta no aparece. Una instancia con base propia
(`CARTERA_DB`) nunca usa las claves del propietario: necesita su propio
`CARTERA_OKX_ENV`.

## Botón «i» de las tarjetas

Cada tarjeta de todas las páginas lleva una «i» junto al título que abre un globo con qué mide, en una o dos frases. Los textos están en `static/info-textos.js` (clave = principio del título visible o `data-info`; gana la más larga); el componente es `static/info.js`. Una tarjeta nueva necesita su texto: `tests/test_info_tarjetas.py` falla si falta.

## Orden de las tarjetas en todas las páginas

En todas las páginas cada tarjeta se arrastra por su asa ⠿ (o ↑ ↓ con el asa enfocada). Se mueve dentro de su columna; las tarjetas de una fila se reordenan dentro de la fila, y la fila entera se mueve con el asa de su izquierda. El orden se guarda en el navegador por página (`orden:<ruta>`; /cartera conserva `cartera-orden`) y «Restablecer el orden de las tarjetas» lo deshace. Código: `static/orden.js`.
