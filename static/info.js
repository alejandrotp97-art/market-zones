// Botón «i» en cada tarjeta: un globo con qué mide, en una o dos frases.
//
// Los textos viven en static/info-textos.js (window.CARD_INFO), uno por título
// de tarjeta. El título se compara por PREFIJO y gana el más largo, porque
// algunos llevan coletillas («Liquidez del sistema · contexto, no puntúa») o
// los cambia el guion de la página. Una tarjeta sin texto no lleva botón.
// Todo se escribe con textContent.
(() => {
  "use strict";
  const TEXTS = window.CARD_INFO || {};
  const KEYS = Object.keys(TEXTS).sort((a, b) => b.length - a.length);
  const norm = (s) => (s || "").replace(/[⠿ⓘ]/g, "").replace(/\s+/g, " ").trim().toLowerCase();
  const NKEYS = KEYS.map((k) => [norm(k), k]);

  function lookup(title) {
    const t = norm(title);
    if (!t) return null;
    for (const [nk, k] of NKEYS) if (t.startsWith(nk)) return TEXTS[k];
    return null;
  }

  // Título visible: solo el texto propio del nodo. Así se quedan fuera el asa
  // de arrastre (⠿), el propio botón y las notas anidadas, como el «· pulsa
  // una fila…» de Futuros (OKX).
  function titleOf(node) {
    let s = "";
    for (const n of node.childNodes) if (n.nodeType === 3) s += n.textContent;
    return s.trim() ? s : node.textContent;
  }

  // El botón va justo detrás del texto del título, antes de cualquier nota.
  function place(node, btn) {
    const texts = [...node.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim());
    const last = texts[texts.length - 1];
    if (last && last.nextSibling) node.insertBefore(btn, last.nextSibling);
    else node.append(btn);
  }

  let open = null;   // { btn, pop }
  function close() {
    if (!open) return;
    open.btn.setAttribute("aria-expanded", "false");
    open.pop.remove();
    open = null;
  }

  function show(btn, title, text) {
    if (open && open.btn === btn) { close(); return; }
    close();
    const pop = document.createElement("div");
    pop.className = "info-pop";
    pop.setAttribute("role", "dialog");
    pop.setAttribute("aria-label", "Qué mide: " + title);
    const h = document.createElement("b");
    h.textContent = title;
    const p = document.createElement("p");
    p.textContent = text;
    pop.append(h, p);
    document.body.append(pop);
    const r = btn.getBoundingClientRect();
    const w = pop.offsetWidth;
    const left = Math.min(Math.max(8, r.left + window.scrollX - 12), window.scrollX + document.documentElement.clientWidth - w - 8);
    pop.style.left = left + "px";
    pop.style.top = (r.bottom + window.scrollY + 6) + "px";
    btn.setAttribute("aria-expanded", "true");
    open = { btn, pop };
  }

  function decorate(node) {
    if (!node || node.dataset.infoDone) return;
    const title = node.dataset.info || titleOf(node);
    const text = lookup(title);
    if (!text) return;
    node.dataset.infoDone = "1";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "info-i";
    btn.textContent = "i";
    const clean = title.replace(/[⠿]/g, "").replace(/\s+/g, " ").trim();
    btn.setAttribute("aria-label", "Qué mide: " + clean);
    btn.setAttribute("aria-expanded", "false");
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      show(btn, clean, text);
    });
    place(node, btn);
  }

  const SELECTOR = ".card-h > span:first-child, [data-info]";
  function scan(root) {
    if (root.matches && root.matches(SELECTOR)) decorate(root);
    root.querySelectorAll && root.querySelectorAll(SELECTOR).forEach(decorate);
  }

  document.addEventListener("click", (e) => {
    if (open && !open.pop.contains(e.target)) close();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && open) { const b = open.btn; close(); b.focus(); }
  });
  window.addEventListener("resize", close);

  function start() {
    scan(document);
    // Tarjetas que los guiones crean después (p. ej. orden.js, cartera.js).
    new MutationObserver((muts) => {
      for (const m of muts) for (const n of m.addedNodes) if (n.nodeType === 1) scan(n);
    }).observe(document.body, { childList: true, subtree: true });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();

  window.__cardInfoLookup = lookup;   // para los tests de la página
})();
