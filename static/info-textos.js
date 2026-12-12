// Qué mide cada tarjeta, en palabras sencillas. La clave es el principio del
// título visible (o el valor de data-info); gana la clave más larga que encaje.
window.CARD_INFO = {
  // ── Zonas de Mercado (/) ──
  "Ajustes": "Tres mandos para probar el índice: cuánto pesa la volatilidad en el score y qué hace falta para dar por «confirmada» una zona extrema. No cambia los datos, solo cómo se leen.",
  "Gráfico principal": "El precio del activo (en escala logarítmica) y, encima, el score de 0 a 100: verde es barato, rojo es caro. Ojo: usa toda la historia para puntuar el pasado, así que no sirve como señal en tiempo real.",
  "Precio objetivo por zona": "A qué precio tendría que llegar el activo para que el índice lo viera en zona de compra (capitulación) o de venta (euforia). Es un nivel, no una predicción de cuándo llegará.",
  "Qué dice el índice": "En qué zona está hoy el activo (de Capitulación a Euforia), qué quiere decir y si la señal extrema está confirmada.",
  "Cómo se arma el score · zonas": "Cuánto aporta cada ingrediente al score de esta página: estiramiento del precio, RSI, caída desde máximos, desvío de la tendencia y volatilidad, cada uno con su peso.",

  // ── Régimen (/regime) ──
  "Score": "Un número de 0 a 100: bajo es pánico o capitulación (barato), alto es euforia (caro).",
  "Régimen": "El «estado de ánimo» del mercado en este activo: si la tendencia sube o baja, cuántos días lleva así y lo habitual que es ese estado.",
  "Ejes (percentil histórico)": "Cómo están hoy la volatilidad, el ciclo y la inestabilidad comparados con toda la historia del activo (0 = lo más bajo visto, 100 = lo más alto).",
  "Confianza": "Cuánto fiarse de la estimación: depende de cuántos casos parecidos hubo antes y de lo ancho que sale el margen de error.",
  "Oportunidad": "Una nota de 0 a 100 que dice si, históricamente, desde este régimen el activo rindió más o menos que simplemente mantenerlo. Baja cuando hay pocos datos.",
  "Robustez de la señal": "Lo fiable que es la señal, no lo grande: cuántos datos hay, el margen de error, si el signo se mantiene, cuánto dura el régimen y si el modelo acierta.",
  "Consenso entre horizontes": "Si los distintos plazos (de 1 semana a 12 meses) dicen lo mismo o se contradicen.",
  "Qué invalidaría esta señal": "Lo que tendría que pasar para que la conclusión de hoy dejara de valer.",
  "Liquidez": "Cuánto dinero pone en el sistema el banco central de EE. UU. (Fed menos cuenta del Tesoro menos repo inverso), quién lo mete o lo saca y dónde está guardado. Es contexto: no puntúa.",
  "Historia": "El precio y el score a lo largo del tiempo, con una franja de colores que marca en qué régimen estaba cada momento.",
  "Mapa de fase": "Un mapa de barato a caro y de calma a estrés: muestra el camino reciente del activo y dónde está hoy.",
  "Exceso sobre el mercado": "Cuánto más (o menos) rindió el activo, a cada plazo, desde momentos pasados con este mismo régimen, comparado con simplemente mantener el propio activo.",
  "¿Qué suele ocurrir después?": "A qué régimen se pasó otras veces desde el actual, con qué frecuencia, y cuánto suele durar.",
  "¿Está calibrado el modelo?": "Comprueba hacia atrás si lo que el modelo esperaba coincidió con lo que pasó de verdad.",
  "Evolución de la tesis": "Cómo ha ido cambiando el rendimiento esperado, calculado cada día solo con los datos que había ese día.",
  "Transparencia del modelo": "Los datos internos del cálculo (cuánta historia, cuántos casos, contra qué se compara) y sus limitaciones conocidas.",
  "Cómo se arma el score": "El score de esta página es la media, a partes iguales, de tres ingredientes: lo estirado que está el precio, la volatilidad (al revés) y la caída desde máximos.",

  // ── Screener ──
  "Screener de Régimen": "Todos los activos en una tabla con su oportunidad, régimen, score, confianza y robustez, ordenados de más a menos oportunidad. Pulsa dos filas para compararlos.",
  "Comparación relativa": "Dos activos lado a lado con las mismas métricas; la ★ marca el de mayor oportunidad.",

  // ── Comité ──
  "Resumen ejecutivo del comité": "En pocas líneas: qué reparto se propone, por qué, con qué evidencia, qué riesgos tiene y qué lo invalidaría.",
  "Asignación de capital sugerida": "Un reparto sugerido del dinero entre activos según su oportunidad y fiabilidad, con topes por activo y por grupo y un mínimo en efectivo.",
  "Salud de la cartera": "Lo concentrada y fiable que es la cartera propuesta: cuánto pesan las posiciones mayores y cuántas apuestas distintas hay de verdad.",
  "Calidad de la decisión": "Un radar de seis ejes que mide si la señal es fiable (no si el activo va a subir).",
  "Mi cartera real": "Las mismas notas de salud aplicadas a lo que tienes de verdad, y qué te falta o te sobra frente a la propuesta.",
  "Stress test": "Cuánto bajaría la oportunidad de cada activo si la señal empeorase: menos datos, márgenes más anchos o cambio de régimen.",
  "Evolución del proceso de decisión": "Para cada fecha pasada, lo que se esperaba entonces frente a lo que pasó de verdad 3 meses después.",
  "Registro de auditoría": "Los datos técnicos de cada activo (historia, casos, margen de error) y las limitaciones del modelo.",

  // ── Cartera ──
  "Invertido (abierto)": "El dinero que tienes metido ahora en posiciones abiertas, a precio de compra.",
  "P&L no realizado": "Lo que ganas o pierdes sobre el papel en lo que aún no has vendido.",
  "P&L realizado": "Lo que ya ganaste o perdiste de verdad en las ventas hechas.",
  "Dividendos cobrados": "Los dividendos que te han pagado tus posiciones.",
  "Estado de mi cartera": "La foto general: cuánto tienes, cuánto has puesto, cuánto has ganado, cómo va el año y tu peor caída.",
  "Añadir movimiento": "Formulario para apuntar a mano una compra, una venta, un dividendo u otro movimiento.",
  "Evolución de la cartera": "El valor de tu cartera en el tiempo frente a lo que has invertido y frente a un índice que tú eliges.",
  "Ciclo económico": "En qué fase está la economía de EE. UU. (auge, recesión, crisis o recuperación), según el reloj de la OCDE. Es contexto: no mira tu cartera.",
  "Rentabilidad por periodo": "Cuánto ha subido o bajado cada posición en 1 día, 1 semana, 1 mes, en el año, en 1 año y desde que la tienes.",
  "Rentabilidad": "Cuánto han rendido tus inversiones: sin contar cuándo metiste dinero (TWR) y contándolo (TIR, lo que te llevas tú), y frente a un índice.",
  "Mes a mes": "Lo que rindió tu cartera cada mes, con el índice debajo para comparar. Meter o sacar dinero no altera estas cifras.",
  "Resumen del periodo": "Para el mes o año que elijas: rentabilidad, ganancia, mejor y peor posición, dividendos y dinero aportado.",
  "Calendario de dividendos": "Los dividendos cobrados cada mes y los que se esperan en los próximos 12 meses.",
  "Posiciones actuales": "Una fila por activo que tienes: peso, cantidad, precio medio, valor, ganancia o pérdida y su zona de mercado.",
  "Futuros (OKX)": "Tus posiciones abiertas de futuros en OKX: apalancamiento, ganancia o pérdida y el precio al que te liquidarían.",
  "Si vendo…": "Simula una venta: qué resultado sale y cuánto impuesto pagarías, antes de hacerla.",
  "Ejercicio fiscal": "Lo que irá a tu declaración de la renta del año: ganancias, pérdidas, dividendos, retenciones y una estimación de lo que pagarías.",
  "Qué te cuesta": "Lo que pagas en comisiones, retenciones y gastos de los fondos, y lo que eso te restaría a 10 y 20 años.",
  "El activo y la divisa": "Separa tu ganancia o pérdida en lo que se movió el activo y lo que se movió el tipo de cambio.",
  "Diversificación real": "A cuántas apuestas realmente distintas equivalen tus posiciones, según lo que se mueven juntas.",
  "Importar / exportar CSV": "Cargar movimientos desde un archivo CSV o Excel, o descargar los tuyos.",
  "Qué merece tu atención": "Avisos sobre tus datos y lo que has declarado. Son hechos, no recomendaciones.",
  "De qué está hecha": "De qué se compone tu cartera: por países, tipo de activo, divisas, sectores y lo que hay dentro de los fondos.",
  "Quién ha puesto el dinero": "Cuántos euros ha ganado o perdido cada posición, sumando lo pendiente, lo vendido y los dividendos.",
  "Rebalanceo": "Cuánto se aleja cada activo de su peso objetivo y qué comprar con tu próxima aportación para corregirlo sin vender.",
  "Tus aportaciones": "Cuánto dinero has metido cada mes, la media mensual y la última aportación.",
  "Tu objetivo": "Cuánto llevas del capital que te has marcado y si cumples tu plan de aportaciones. No predice fechas.",

  // ── Movimientos ──
  "Diario de tu cartera": "La historia de tu cartera: tus movimientos y los hitos (nuevos máximos, peor caída y su recuperación).",
  "Movimientos": "La lista completa de tus operaciones: fecha, activo, tipo, cantidad, precio, comisión y nota.",
};
