/* Orden de las tarjetas de cada página, a gusto de quien la mira.
 *
 * Cada tarjeta se arrastra por su asa (⠿) dentro de su contenedor; con el asa
 * enfocada, ↑ y ↓ la mueven de una en una. Contenedores:
 *   - /cartera: sus dos columnas (`.shell > .col-main` y `.rail`);
 *   - el resto de páginas: la columna `.wrap`;
 *   - y en todas, cada fila de tarjetas (`.two`, `.three`): sus tarjetas se
 *     reordenan dentro de la fila y la fila entera se mueve con su propia asa,
 *     a la izquierda.
 * Sólo dentro del contenedor: así una tarjeta nunca cambia de ancho y sus
 * gráficas no tienen que redibujarse.
 *
 * El orden se guarda en este navegador, por página, como lista de claves por
 * contenedor (el `id` de la tarjeta, su `data-card` o, si no tiene, su título):
 * es una preferencia de pantalla, no un dato. /cartera conserva su clave
 * antigua «cartera-orden» para no perder el orden ya guardado.
 *
 * Arrastre con eventos de puntero y no con el drag&drop de HTML: éste no anda
 * con el dedo en buena parte de los móviles, y además chocaría con la zona de
 * «arrastra un archivo aquí» de importar, que escucha esos mismos eventos.
 */
(() => {
  "use strict";
  const ITEM = ".card, .hero, .two, .three, .chart-card, .target-card, .verdict-card";
  const shell = document.querySelector(".shell");
  const wrap = document.querySelector(".wrap");
  const KEY = shell ? "cartera-orden" : "orden:" + location.pathname;

  const roots = shell
    ? [...shell.children].filter(c => c.matches(".col-main, .rail"))
    : wrap ? [wrap] : [];
  if (!roots.length) return;
  const rows = [...document.querySelectorAll(".two, .three")]
    .filter(r => roots.some(c => c.contains(r)));
  const cols = [...roots, ...rows];

  const ownText = n => [...n.childNodes].filter(x => x.nodeType === 3).map(x => x.textContent).join("").trim();
  const titleOf = e => {
    const h = e.querySelector(":scope > .card-h > span:first-child");
    return h ? ownText(h) : "";
  };

  // Clave estable de cada elemento: id, data-card, título, la de sus hijos
  // (filas) o, en último caso, su clase y su posición.
  const keys = new WeakMap();
  const isItem = e => e.matches(ITEM);
  function computeKeys(c) {
    const seen = new Map();
    [...c.children].filter(isItem).forEach((e, i) => {
      let k = e.id || e.dataset.card || titleOf(e);
      if (!k && e.matches(".two, .three")) k = "fila:" + [...e.children].filter(isItem).map(x => x.id || titleOf(x)).join("+");
      if (!k) k = (e.className.split(" ")[0] || e.tagName) + "@" + i;
      const n = seen.get(k) || 0;
      seen.set(k, n + 1);
      keys.set(e, n ? `${k}#${n}` : k);
    });
  }
  // Primero las filas (su clave depende de los títulos de dentro), luego el resto.
  rows.forEach(computeKeys);
  roots.forEach(computeKeys);
  const keyOf = e => keys.get(e) || "";
  const colName = c => (c.classList.contains("rail") ? "rail" : c.classList.contains("col-main") ? "main"
    : c === wrap ? "wrap" : keyOf(c));
  const items = c => [...c.children].filter(e => isItem(e) && keyOf(e));
  const visible = c => items(c).filter(e => !e.hidden);
  const defaults = {};
  cols.forEach(c => { defaults[colName(c)] = items(c).map(keyOf); });

  function read() {
    try { return JSON.parse(localStorage.getItem(KEY) || "null"); } catch (e) { return null; }
  }
  function write(v) {
    try {
      if (v) localStorage.setItem(KEY, JSON.stringify(v)); else localStorage.removeItem(KEY);
    } catch (e) { /* sin almacenamiento: el orden dura lo que la pestaña */ }
  }

  // El orden guardado, sin claves que ya no existen; una tarjeta nueva (que no
  // estaba cuando se guardó) entra detrás de la que la precede por defecto.
  function merge(saved, def) {
    const out = (Array.isArray(saved) ? saved : [])
      .filter((k, i, a) => def.includes(k) && a.indexOf(k) === i);
    def.forEach((k, i) => {
      if (out.includes(k)) return;
      const prev = def.slice(0, i).reverse().find(p => out.includes(p));
      out.splice(prev ? out.indexOf(prev) + 1 : 0, 0, k);
    });
    return out;
  }

  // Reordena sólo los huecos que ocupan las tarjetas: lo demás del contenedor
  // (cabecera, avisos, navegación) se queda donde estaba.
  function apply(order) {
    cols.forEach(c => {
      const cur = items(c);
      const byKey = new Map(cur.map(e => [keyOf(e), e]));
      const want = merge(order && order[colName(c)], defaults[colName(c)]).map(k => byKey.get(k));
      const marks = cur.map(e => { const m = document.createComment(""); c.insertBefore(m, e); return m; });
      marks.forEach((m, i) => { m.replaceWith(want[i]); });
    });
  }

  const reset = document.createElement("div");
  reset.className = "orden-reset";
  const resetBtn = document.createElement("button");
  resetBtn.type = "button";
  resetBtn.className = "link";
  resetBtn.textContent = "Restablecer el orden de las tarjetas";
  reset.append(resetBtn);
  if (shell) shell.after(reset); else wrap.append(reset);

  function save() {
    const v = {};
    let custom = false;
    cols.forEach(c => {
      const now = items(c).map(keyOf);
      v[colName(c)] = now;
      if (now.join("\u0001") !== defaults[colName(c)].join("\u0001")) custom = true;
    });
    write(custom ? v : null);
    reset.hidden = !custom;
  }
  resetBtn.addEventListener("click", () => { apply(null); save(); });

  const owner = new WeakMap();   // asa → elemento que mueve
  function addGrip(item) {
    const g = document.createElement("span");
    const row = item.matches(".two, .three");
    const title = row ? "" : titleOf(item);
    g.className = "grip";
    g.textContent = "⠿";
    g.tabIndex = 0;
    g.setAttribute("role", "button");
    g.setAttribute("aria-label", row ? "Mover esta fila de tarjetas"
      : title ? `Mover la tarjeta «${title}»` : "Mover la tarjeta");
    g.title = row ? "Arrastra para mover la fila entera (o ↑ ↓ con el teclado)"
      : "Arrastra para cambiarla de sitio (o ↑ ↓ con el teclado)";
    owner.set(g, item);
    const head = row ? null : item.querySelector(":scope > .card-h > span:first-child");
    if (head) head.prepend(g);
    else { item.classList.add("has-grip"); if (row) item.classList.add("fila"); item.append(g); }
  }

  let drag = null;

  // Mientras se arrastra, la tarjeta se coloca delante de la primera hermana
  // visible cuya mitad queda por encima del puntero (o a su izquierda, en una
  // fila).
  function place() {
    const { card, col, x, y } = drag;
    const horiz = col.matches(".two, .three") && getComputedStyle(col).display === "grid"
      && visible(col).some(e => e !== card && Math.abs(e.getBoundingClientRect().top - card.getBoundingClientRect().top) < 4);
    const others = visible(col).filter(e => e !== card);
    const before = others.find(e => {
      const r = e.getBoundingClientRect();
      return horiz ? (y < r.bottom && x < r.left + r.width / 2) || y < r.top : y < r.top + r.height / 2;
    });
    if (before) {
      if (card.nextElementSibling !== before) col.insertBefore(card, before);
    } else if (others.length && others[others.length - 1].nextElementSibling !== card) {
      others[others.length - 1].after(card);
    }
  }

  // Cerca del borde de la ventana la página se desplaza sola, para poder
  // llevar una tarjeta de abajo arriba sin soltarla.
  function tick() {
    if (!drag) return;
    const edge = 70, dy = drag.y < edge ? -14 : drag.y > innerHeight - edge ? 14 : 0;
    if (dy) { scrollBy(0, dy); place(); }
    requestAnimationFrame(tick);
  }

  function end() {
    if (!drag) return;
    drag.card.classList.remove("dragging");
    document.body.classList.remove("ordenando");
    drag = null;
    save();
  }

  const itemOf = g => {
    const card = owner.get(g);
    return card && cols.includes(card.parentElement) ? card : null;
  };

  document.addEventListener("pointerdown", e => {
    const g = e.target.closest(".grip");
    if (!g || e.button > 0) return;
    const card = itemOf(g);
    if (!card) return;
    e.preventDefault();
    g.setPointerCapture?.(e.pointerId);
    drag = { card, col: card.parentElement, x: e.clientX, y: e.clientY };
    card.classList.add("dragging");
    document.body.classList.add("ordenando");
    requestAnimationFrame(tick);
  });
  document.addEventListener("pointermove", e => {
    if (!drag) return;
    drag.x = e.clientX;
    drag.y = e.clientY;
    place();
  });
  document.addEventListener("pointerup", end);
  document.addEventListener("pointercancel", end);

  // El asa de un enlace-tarjeta («Diario y movimientos») vive dentro del
  // enlace: pulsarla no debe navegar.
  document.addEventListener("click", e => {
    if (e.target.closest(".grip")) e.preventDefault();
  }, true);

  document.addEventListener("keydown", e => {
    const g = e.target.closest?.(".grip");
    if (!g || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
    const card = itemOf(g);
    if (!card) return;
    const col = card.parentElement, vis = visible(col), i = vis.indexOf(card);
    const j = e.key === "ArrowUp" ? i - 1 : i + 1;
    e.preventDefault();
    if (j < 0 || j >= vis.length) return;
    if (j < i) col.insertBefore(card, vis[j]); else vis[j].after(card);
    g.focus();
    card.scrollIntoView({ block: "nearest" });
    save();
  });

  cols.forEach(c => items(c).forEach(addGrip));
  apply(read());
  save();
})();
