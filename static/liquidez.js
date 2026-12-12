// Liquidez del sistema: cuánta hay, quién la mete y quién la drena.
//
// Es contexto: no entra en la puntuación de las zonas (lo dice la propia
// tarjeta). Todo lo que llega del servidor se escribe con textContent.
(() => {
  "use strict";
  const SVGNS = "http://www.w3.org/2000/svg";
  const $ = (id) => document.getElementById(id);
  const MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];

  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "class") n.className = v;
      else n.setAttribute(k, v);
    }
    for (const c of kids) if (c != null) n.append(c instanceof Node ? c : String(c));
    return n;
  }
  function svg(tag, attrs, text) {
    const n = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
    if (text != null) n.textContent = text;
    return n;
  }
  const num = (x, d = 0) => x == null ? "—" :
    // useGrouping "always": en español 5558 saldría sin punto junto a 14.862.
    x.toLocaleString("es-ES", { minimumFractionDigits: d, maximumFractionDigits: d, useGrouping: "always" });
  // El signo sale del valor YA redondeado: −0,4 se lee «0», no «−0».
  const signed = (x, d = 0) => {
    if (x == null) return "—";
    const r = Number(x.toFixed(d));
    return (r > 0 ? "+" : r < 0 ? "−" : "") + num(Math.abs(r), d);
  };
  const fecha = (s) => s ? `${+s.slice(8, 10) || 1} ${MESES[+s.slice(5, 7) - 1]} ${s.slice(0, 4)}` : "—";
  const mes = (s) => s ? `${MESES[+s.slice(5, 7) - 1]} ${s.slice(0, 4)}` : "—";
  const cuando = (a) => a.freq === "mensual" ? mes(a.as_of) : fecha(a.as_of);
  const amount = (a, k) => a.unit === "%" ? signed(a[k], 1) + " %" : signed(a[k]) + " mil M$";

  // Liquidez neta a la anchura real de su caja, con selector de periodo.
  // La foto trae 20 años; el selector sólo recorta lo que se dibuja.
  const RANGES = [["1A", 1], ["3A", 3], ["5A", 5], ["10A", 10], ["20A", 20]];
  function chart(net) {
    let years = 3;
    try { years = +localStorage.getItem("liquidez-rango") || 3; } catch (e) { /* sin almacenamiento */ }
    if (!RANGES.some((r) => r[1] === years)) years = 3;
    const wrap = el("div", { class: "liq-chart-wrap" });
    const seg = el("span", { class: "liq-seg", role: "group", "aria-label": "Periodo de la gráfica" });
    const host = el("div", { class: "liq-chart" });
    wrap.append(el("div", { class: "liq-chart-h" }, el("span", {}, "Liquidez neta · mil M$"), seg), host);

    const draw = () => {
      host.replaceChildren();
      const all = net.history || [];
      if (all.length < 2) return;
      const last = new Date(all[all.length - 1][0]);
      const from = new Date(last); from.setFullYear(from.getFullYear() - years);
      const cut = from.toISOString().slice(0, 10);
      const pts = all.filter((p) => p[0] >= cut);
      if (pts.length < 2) return;
      const W = Math.max(280, host.clientWidth || 600), H = 180, L = 52, R = 10, T = 10, B = 22;
      const vs = pts.map((p) => p[1]);
      const lo = Math.min(...vs), hi = Math.max(...vs), pad = (hi - lo) * 0.08 || 1;
      const y = (v) => T + (H - T - B) * (1 - (v - lo + pad) / (hi - lo + 2 * pad));
      const x = (i) => L + (W - L - R) * i / (pts.length - 1);
      const s = svg("svg", { width: W, height: H, class: "liq-svg", role: "img",
        "aria-label": `Liquidez neta de EE. UU., últimos ${years} años` });
      for (const v of [lo, (lo + hi) / 2, hi]) {
        s.append(svg("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "grid" }));
        s.append(svg("text", { x: L - 6, y: y(v) + 3, "text-anchor": "end", class: "ylbl" }, num(v)));
      }
      // Etiquetas del eje X: meses en 1A; años en el resto, saltando los que
      // no caben (unos 60 px por etiqueta).
      const room = Math.max(1, Math.floor((W - L - R) / 60));
      const step = years <= 1 ? Math.max(1, Math.ceil(12 / room)) : Math.max(1, Math.ceil(years / room));
      let prev = "", k = 0;
      pts.forEach((p, i) => {
        const key = years <= 1 ? p[0].slice(0, 7) : p[0].slice(0, 4);
        if (key === prev) return;
        prev = key;
        if (i === 0 || k++ % step) return;
        const label = years <= 1 ? MESES[+p[0].slice(5, 7) - 1] : key;
        s.append(svg("text", { x: x(i), y: H - 6, "text-anchor": "middle", class: "xlbl" }, label));
      });
      const d = pts.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p[1]).toFixed(1)}`).join("");
      s.append(svg("path", { d, class: "line" }));
      s.append(svg("circle", { cx: x(pts.length - 1), cy: y(vs[vs.length - 1]), r: 3.5, class: "now" }));
      host.append(s);
    };

    for (const [label, n] of RANGES) {
      const b = el("button", { type: "button", class: n === years ? "on" : "" }, label);
      b.addEventListener("click", () => {
        years = n;
        for (const x of seg.children) x.classList.toggle("on", x === b);
        try { localStorage.setItem("liquidez-rango", String(n)); } catch (e) { /* sin almacenamiento */ }
        draw();
      });
      seg.append(b);
    }
    requestAnimationFrame(draw);
    window.addEventListener("resize", draw);
    return wrap;
  }

  // Barras divergentes: a la derecha inyecta, a la izquierda drena (13 semanas).
  function actors(list) {
    const box = el("div", { class: "liq-actors" });
    const bn = list.filter((a) => a.unit !== "%");
    const max = Math.max(1, ...bn.map((a) => Math.abs(a.chg_13w)));
    box.append(el("div", { class: "liq-actors-h" },
      el("span", {}, "Drena"), el("span", {}, "Quién mueve la liquidez · 13 semanas"), el("span", {}, "Inyecta")));
    for (const a of list) {
      const share = a.unit === "%" ? Math.min(1, Math.abs(a.chg_13w) / 10) : Math.abs(a.chg_13w) / max;
      const row = el("div", { class: "liq-row", title: a.role + (a.note ? " · " + a.note : "") });
      const bar = el("div", { class: "liq-bar " + (a.chg_13w >= 0 ? "in" : "out") });
      bar.style.width = (share * 50).toFixed(1) + "%";
      const track = el("div", { class: "liq-track" }, bar);
      row.append(el("span", { class: "liq-name" }, a.name),
        track,
        el("span", { class: "liq-val" }, amount(a, "chg_13w")),
        el("span", { class: "liq-sub" }, `4 sem: ${amount(a, "chg_4w")} · ${a.freq}, hasta ${cuando(a)}`));
      box.append(row);
    }
    return box;
  }

  // Dónde está el dinero líquido: por sector en EE. UU. (Z.1), los fondos
  // monetarios y los dólares fuera de EE. UU. (BIS). Son stocks, no flujos.
  const trimestre = (s) => s ? `T${Math.floor((+s.slice(5, 7) - 1) / 3) + 1} ${s.slice(0, 4)}` : "—";
  function holders(d) {
    const h = d.holders, m = d.money_funds, o = d.offshore;
    if (!h && !m && !o) return null;
    const box = el("div", { class: "liq-holders" });
    box.append(el("div", { class: "liq-actors-h" }, el("span", {}, ""),
      el("span", {}, "Dónde está el dinero líquido"), el("span", {}, "")));
    if (h) {
      const tbl = el("table", { class: "liq-tbl" });
      tbl.append(el("thead", {}, el("tr", {},
        el("th", {}, "EE. UU., " + trimestre(h.as_of)), el("th", {}, "Depósitos y efectivo"),
        el("th", {}, "Fondos monetarios"), el("th", {}, "Total"), el("th", {}, "Peso"),
        el("th", {}, "Interanual"))));
      const body = el("tbody");
      for (const s of h.sectors) {
        const bar = el("span", { class: "liq-share" }); bar.style.width = s.share_pct.toFixed(1) + "%";
        body.append(el("tr", {},
          el("td", {}, s.name), el("td", {}, num(s.deposits_bn)), el("td", {}, s.mmf_bn ? num(s.mmf_bn) : "—"),
          el("td", { class: "b" }, num(s.total_bn)),
          el("td", {}, el("span", { class: "liq-share-track" }, bar), " " + num(s.share_pct, 0) + " %"),
          el("td", {}, s.yoy_pct == null ? "—" : signed(s.yoy_pct, 1) + " %")));
      }
      body.append(el("tr", { class: "tot" }, el("td", {}, "Total"), el("td", {}), el("td", {}),
        el("td", { class: "b" }, num(h.total_bn)), el("td", {}, "100 %"), el("td", {})));
      tbl.append(body);
      box.append(tbl, el("p", { class: "liq-small" }, h.note + " Cifras en mil M$."));
    }
    const extra = [];
    if (m) extra.push(`Fondos monetarios, total: ${num(m.total_bn)} mil M$ (${signed(m.chg_1m_bn)} en el mes, ` +
      `${signed(m.yoy_pct, 1)} % interanual, ${mes(m.as_of)}). ${m.note}`);
    if (o) extra.push(`Fuera de EE. UU.: ${num(o.total_bn)} mil M$ de crédito en dólares a no bancos ` +
      `(${signed(o.yoy_pct, 1)} % interanual, ${trimestre(o.as_of)}, BIS).`);
    for (const x of extra) box.append(el("p", { class: "liq-small" }, x));
    return box;
  }

  function reading(d) {
    const r = d.regime, n = d.net;
    const box = el("div", { class: "liq-read" });
    box.append(el("div", { class: "liq-regime" },
      el("span", { class: "liq-sw liq-" + r.key }),
      el("span", { class: "liq-regime-name" }, r.label)));
    box.append(el("p", { class: "liq-why" }, r.reason));
    box.append(el("div", { class: "liq-kpis" },
      el("div", {}, el("b", {}, num(n.value_bn) + " mil M$"), el("small", {}, "liquidez neta (Fed − Tesoro − repo inverso)")),
      el("div", {}, el("b", {}, signed(n.chg_4w_bn) + " / " + signed(n.chg_13w_bn)), el("small", {}, "cambio 4 / 13 semanas, mil M$"))));
    if (d.tension) {
      const t = d.tension;
      box.append(el("p", { class: "liq-small" },
        `SOFR ${num(t.sofr, 2)} % frente al tipo de las reservas ${num(t.iorb, 2)} % ` +
        `(${signed(t.spread_bp, 1)} pb, mediana 5 sesiones)` +
        (t.reserves_bn != null ? ` · reservas de los bancos ${num(t.reserves_bn)} mil M$` : "")));
    }
    if (d.china) {
      const c = d.china;
      const parts = [];
      if (c.m2_usd_bn != null) parts.push(`M2 de China ${num(c.m2_usd_bn)} mil M$ (${signed(c.m2_yoy_pct, 1)} % interanual, ${mes(c.m2_as_of)})`);
      if (c.impulse != null) parts.push(`impulso de crédito ${signed(c.impulse * 100, 1)} pp (trimestre de ${mes(c.impulse_as_of)}, no validado)`);
      box.append(el("p", { class: "liq-small" }, parts.join(" · ")));
    }
    return box;
  }

  function foot(d) {
    const f = el("p", { class: "liq-foot" }, d.disclaimer);
    const failed = (d.sources && d.sources.failed) || [];
    if (failed.length) f.append(" Fuentes caídas: " + failed.join(", ") + ".");
    if (d.stale) f.append(" Foto antigua: el último recálculo falló.");
    return f;
  }

  async function load() {
    const host = $("liquidez"), legend = $("liquidez-legend");
    if (!host) return;
    try {
      const r = await fetch("/api/cartera/liquidez");
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || "error");
      legend.textContent = `datos hasta ${fecha(d.as_of)}${d.stale ? " · antigua" : ""}`;
      host.replaceChildren(el("div", { class: "liq-grid" }, reading(d), chart(d.net), actors(d.actors), holders(d)), foot(d));
    } catch (e) {
      legend.textContent = "no disponible";
      host.replaceChildren(el("p", { class: "liq-foot" }, String(e.message || e)));
    }
  }
  document.addEventListener("DOMContentLoaded", load);
})();
