// Fakturace — vanilla JS, no build step. Talks to the local JSON API in interfaces/web/api.py.
"use strict";

const SVG = "http://www.w3.org/2000/svg";
// Every profile (issuer) lives under /p/<slug>/ — the slug in the URL makes each tab unambiguous.
const PROFILE = (location.pathname.match(/^\/p\/([a-z0-9-]+)\//) || [])[1] || null;
const BASE = PROFILE ? `/p/${PROFILE}` : null;
const state = { clients: [], clientColor: new Map(), meta: null, invoices: [], sort: { key: "number", dir: -1 } };
const $ = (sel) => document.querySelector(sel);

// ── formatting ───────────────────────────────────────────────────────
const nf = new Intl.NumberFormat("cs-CZ", { maximumFractionDigits: 0 });
const nf2 = new Intl.NumberFormat("cs-CZ", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const compact = new Intl.NumberFormat("cs-CZ", { notation: "compact", maximumFractionDigits: 1 });
const money = (v) => `${nf.format(Number(v))} Kč`;
const money2 = (v) => `${nf2.format(Number(v))} Kč`;
const czDate = (iso) => { const [y, m, d] = iso.split("-"); return `${d}.${m}.${y}`; };
const MONTHS = ["led", "úno", "bře", "dub", "kvě", "čvn", "čvc", "srp", "zář", "říj", "lis", "pro"];
const MONTHS_LONG = ["leden", "únor", "březen", "duben", "květen", "červen", "červenec", "srpen", "září", "říjen", "listopad", "prosinec"];
const monthLabel = (key, long = false) => { const [y, m] = key.split("-"); return `${(long ? MONTHS_LONG : MONTHS)[Number(m) - 1]} ${y}`; };

// ── DOM helpers (textContent only — never innerHTML with data) ───────
function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") el.className = v;
    else if (k === "color") el.style.setProperty("--c", v);
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c != null) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}
function s(tag, attrs = {}, ...children) {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "fill") el.style.fill = v; // CSSOM: CSP-safe and supports var()
    else if (k === "class") el.setAttribute("class", v);
    else el.setAttribute(k, v);
  }
  for (const c of children) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}

async function api(path, options = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) { const err = new Error(data.error || res.statusText); err.status = res.status; err.code = data.code; throw err; }
  return data;
}

// ── tooltip ──────────────────────────────────────────────────────────
const tip = $("#tooltip");
function showTip(evt, title, rows) {
  tip.replaceChildren(h("b", {}, title), ...rows.map(([k, v]) => h("div", { class: "row" }, h("span", {}, k), h("span", {}, v))));
  tip.hidden = false;
  const pad = 14, w = tip.offsetWidth, hgt = tip.offsetHeight;
  let x = evt.clientX + pad, y = evt.clientY + pad;
  if (x + w > innerWidth - 8) x = evt.clientX - w - pad;
  if (y + hgt > innerHeight - 8) y = evt.clientY - hgt - pad;
  tip.style.left = `${x}px`; tip.style.top = `${y}px`;
}
const hideTip = () => { tip.hidden = true; };

// ── charts (inline SVG; marks per docs: ≤24px bars, 4px rounded data-end, 2px surface gaps) ──
// Round tick step (1/2/2.5/5 × 10^n) so every axis label is a clean number.
function niceStep(v) {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v)), n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
}
// Rect with only the top corners rounded (data-end), square at the baseline.
function topRounded(x, y, w, hgt, r) {
  r = Math.min(r, w / 2, hgt);
  return `M${x},${y + hgt}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + hgt}Z`;
}
function rightRounded(x, y, w, hgt, r) {
  r = Math.min(r, hgt / 2, w);
  return `M${x},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + hgt - r}Q${x + w},${y + hgt} ${x + w - r},${y + hgt}H${x}Z`;
}

function columnChart(container, columns, { stacked = false, height = 220, labelFn = (k) => k, tipTitle = (k) => k, countLabel = "Faktur", extraRows = () => [] } = {}) {
  container.replaceChildren();
  const W = Math.max(container.clientWidth, 280), H = height, m = { t: 16, r: 8, b: 26, l: 52 };
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img" });
  const totals = columns.map((c) => c.segments.reduce((a, sg) => a + sg.value, 0));
  const step = niceStep(Math.max(0, ...totals) / 4);
  const ticks = Math.max(1, Math.ceil(Math.max(0, ...totals) / step));
  const max = step * ticks;
  if (!columns.length || totals.every((t) => t === 0)) {
    svg.append(s("text", { x: W / 2, y: H / 2, "text-anchor": "middle", class: "empty" }, "Žádná data"));
    container.append(svg); return;
  }
  const iw = W - m.l - m.r, ih = H - m.t - m.b, band = iw / columns.length;
  const bw = Math.min(24, band * 0.6), y = (v) => m.t + ih - (v / max) * ih;
  const axis = s("g", { class: "axis" });
  for (let i = 0; i <= ticks; i++) {
    const v = step * i, yy = y(v);
    axis.append(s("line", { x1: m.l, x2: W - m.r, y1: yy, y2: yy, class: i === 0 ? "baseline" : "grid" }));
    axis.append(s("text", { x: m.l - 8, y: yy + 4, "text-anchor": "end" }, v >= 10000 ? compact.format(v) : nf.format(v)));
  }
  svg.append(axis);
  const every = Math.ceil(columns.length / Math.max(1, Math.floor(iw / 44)));
  columns.forEach((col, i) => {
    const cx = m.l + band * i + band / 2;
    if (i % every === 0) svg.append(s("text", { x: cx, y: H - 8, "text-anchor": "middle", class: "label" }, labelFn(col.key)));
    let acc = 0;
    const segs = col.segments.filter((sg) => sg.value > 0);
    segs.forEach((sg, j) => {
      const top = y(acc + sg.value), bottom = y(acc);
      const gap = j > 0 ? 2 : 0; // 2px surface gap between stacked segments
      const hgt = Math.max(0, bottom - top - gap);
      const isTop = j === segs.length - 1;
      const d = isTop ? topRounded(cx - bw / 2, top, bw, hgt, 4) : `M${cx - bw / 2},${top}h${bw}v${hgt}h${-bw}Z`;
      svg.append(s("path", { d, fill: sg.color }));
      acc += sg.value;
    });
    // hit target: the whole band, bigger than the mark
    const hit = s("rect", { x: m.l + band * i, y: m.t, width: band, height: ih, class: "hit" });
    hit.addEventListener("mousemove", (e) => showTip(e, tipTitle(col.key), [
      ...(stacked ? segs.map((sg) => [sg.name, money(sg.value)]) : []),
      ["Celkem", money(totals[i])],
      [countLabel, String(col.count ?? "")],
      ...extraRows(col),
    ].filter((r) => r[1] !== "")));
    hit.addEventListener("mouseleave", hideTip);
    svg.insertBefore(hit, svg.firstChild.nextSibling);
  });
  container.append(svg);
}

function barChart(container, rows) {
  container.replaceChildren();
  const W = Math.max(container.clientWidth, 260), rowH = 34, labelW = Math.min(170, W * 0.42);
  const H = Math.max(rows.length * rowH + 8, 60);
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img" });
  if (!rows.length) {
    svg.append(s("text", { x: W / 2, y: H / 2, "text-anchor": "middle", class: "empty" }, "Žádná data"));
    container.append(svg); return;
  }
  const max = Math.max(...rows.map((r) => r.value)), valueW = 92;
  const iw = W - labelW - valueW;
  rows.forEach((r, i) => {
    const y0 = i * rowH + 4, bh = 16, by = y0 + (rowH - bh) / 2 - 4;
    const label = r.name.length > 26 ? `${r.name.slice(0, 25)}…` : r.name;
    svg.append(s("text", { x: 0, y: by + 12, class: "label" }, label));
    const w = Math.max(2, (r.value / max) * iw);
    svg.append(s("path", { d: rightRounded(labelW, by, w, bh, 4), fill: r.color }));
    svg.append(s("text", { x: labelW + w + 6, y: by + 12, class: "value-label" }, money(r.value)));
    const hit = s("rect", { x: 0, y: y0 - 2, width: W, height: rowH, class: "hit" });
    hit.addEventListener("mousemove", (e) => showTip(e, r.name, [["Celkem", money(r.value)], ["Faktur", String(r.count)]]));
    hit.addEventListener("mouseleave", hideTip);
    svg.insertBefore(hit, svg.firstChild);
  });
  container.append(svg);
}

// ── data loading & rendering ─────────────────────────────────────────
function filters() {
  return { client: $("#f-client").value, year: $("#f-year").value, q: $("#f-q").value.trim() };
}
function qs(obj) { const p = new URLSearchParams(); for (const [k, v] of Object.entries(obj)) if (v) p.set(k, v); return p.toString(); }

async function refresh() {
  const f = filters();
  const [list, ov] = await Promise.all([
    api(`${BASE}/api/invoices?${qs(f)}`),
    api(`${BASE}/api/overview?${qs({ client: f.client, year: f.year })}`),
  ]);
  syncYears([...new Set([...list.years, ...(ov.platform?.by_year || []).map((b) => Number(b.key))])].sort((a, b) => b - a));
  state.invoices = list.invoices;
  renderTiles(ov, f);
  renderTurnover(ov);
  renderCharts(ov, f);
  renderPlatform(ov, f);
  renderTable();
  $("#external-note").textContent = list.external_numbers.length
    ? `Čísla použitá mimo aplikaci (bez detailů, nezapočítávají se): ${list.external_numbers.join(", ")}` : "";
}

function syncYears(years) {
  const sel = $("#f-year"), current = sel.value;
  const existing = [...sel.options].map((o) => o.value).filter(Boolean);
  if (existing.join() === years.map(String).join()) return;
  sel.replaceChildren(h("option", { value: "" }, "Všechny roky"), ...years.map((y) => h("option", { value: y }, y)));
  sel.value = current;
}

function tile(label, value, hint) {
  return h("div", { class: "tile" }, h("div", { class: "label" }, label), h("div", { class: "value" }, value), hint ? h("div", { class: "hint" }, hint) : null);
}
function renderTiles(ov, f) {
  const scope = f.year ? `Vyfakturováno ${f.year}` : "Vyfakturováno celkem";
  const avg = ov.count ? Number(ov.total) / ov.count : 0;
  $("#tiles").replaceChildren(
    tile(scope, money(ov.total), `${ov.count} faktur`),
    tile("Klouzavých 12 měsíců", money(ov.rolling_12m.total), `od ${czDate(ov.rolling_12m.from_exclusive)} · ${ov.rolling_12m.count} faktur`),
    tile("Průměr na fakturu", money(avg), f.client ? "vybraný klient" : "všichni klienti"),
    tile("Další číslo", state.meta.next_number, `splatnost ${state.meta.defaults.due_days} dní`),
  );
}

// ── turnover for the VAT check (invoices + Stripe gross) ─────────────
function meter(label, value, threshold, hint) {
  const v = Number(value), thr = Number(threshold), pct = thr ? (v / thr) * 100 : 0;
  const fill = h("div", { class: `meter-fill${v >= thr ? " over" : pct >= 80 ? " near" : ""}` });
  fill.style.width = `${Math.min(100, pct)}%`; // CSSOM: allowed by the CSP
  return h("div", { class: "meter" },
    h("div", { class: "meter-head" }, h("span", {}, label), h("b", {}, `${money(v)} · ${Math.round(pct)} %`)),
    h("div", { class: "meter-track", role: "img", "aria-label": `${Math.round(pct)} % limitu` }, fill),
    h("div", { class: "muted small" }, hint));
}

function renderTurnover(ov) {
  const t = ov.turnover;
  const thr = t.registration_threshold;
  const peak = t.rolling_12_peak;
  $("#vat-meters").replaceChildren(
    meter(`Kalendářní rok ${t.year}`, t.year_to_date, thr, `limit ${money(thr)} za kalendářní rok`),
    meter("Klouzavých 12 měsíců", t.rolling_12, thr,
      `${monthLabel(t.rolling_12_from, true)} – dosud` + (peak ? ` · nejvíc ${money(peak.total)} (12 měsíců do ${monthLabel(peak.period, true)})` : "")),
  );
  const hasPlatform = t.platform_until !== null;
  const months = t.months.slice(-24);
  columnChart($("#chart-turnover"), months.map((m) => ({
    key: m.period,
    segments: [
      { name: "Faktury", value: Number(m.invoiced), color: "var(--series-1)" },
      ...(hasPlatform ? [{ name: "Stripe", value: Number(m.platform), color: "var(--series-3)" }] : []),
    ],
    rolling: m.rolling_12,
  })), {
    stacked: true, height: 200, labelFn: (k) => monthLabel(k), tipTitle: (k) => monthLabel(k, true),
    countLabel: "", extraRows: (col) => [["Klouzavých 12 měs.", money(col.rolling)]],
  });
  $("#vat-legend").replaceChildren(h("span", { color: "var(--series-1)" }, "Faktury"),
    ...(hasPlatform ? [h("span", { color: "var(--series-3)" }, "Stripe (hrubě)")] : []));
  $("#vat-foot").textContent =
    `Od roku 2025: registrace k DPH při obratu nad ${money(thr)} za kalendářní rok; nad ${money(t.immediate_threshold)} plátcem hned následující den. ` +
    "Obrat se nemusí rovnat hrubým příjmům (osvobozená plnění, plnění s místem v zahraničí) — rozhoduje daňový poradce." +
    (hasPlatform ? ` Stripe data do ${monthLabel(t.platform_until, true)}.` : "");
}

// ── Stripe (platform income, never mixed into the invoice charts) ────
function renderPlatform(ov, f) {
  const p = ov.platform;
  $("#platform").hidden = !p;
  if (!p) return;
  $("#platform-note").textContent = `hrubě = platby zákazníků po refundacích, před poplatky · data do ${monthLabel(p.last_period, true)}`;
  columnChart($("#chart-platform"), p.by_month.map((b) => ({
    key: b.key, count: b.charge_count,
    segments: [{ name: "Hrubě", value: Number(b.gross), color: "var(--series-3)" }],
    fees: b.fees, net: b.net,
  })), {
    labelFn: (k) => (f.year ? MONTHS[Number(k.split("-")[1]) - 1] : monthLabel(k)),
    tipTitle: (k) => monthLabel(k, true), countLabel: "Plateb",
    extraRows: (col) => [["Poplatky", money(col.fees)], ["Čistě", money(col.net)]],
  });
  const num = (v) => h("td", { class: "num" }, v);
  $("#platform-years tbody").replaceChildren(...p.by_year.map((b) => h("tr", {},
    h("td", {}, b.label), num(String(b.months)), num(nf.format(b.charge_count)), num(money(b.gross)),
    num(money(b.fees)), num(money(b.net)), num(money(b.payouts)))));
}

function renderCharts(ov, f) {
  const colorOf = (id) => state.clientColor.get(id) || "var(--muted)";
  const nameOf = (id) => state.clients.find((c) => c.id === id)?.name || id;
  // months: stacked by client (identity colors fixed per client, never by rank)
  const byMonth = new Map(ov.by_month.map((b) => [b.key, { key: b.key, count: b.count, segments: [] }]));
  for (const cell of ov.by_month_client) {
    byMonth.get(cell.period)?.segments.push({ id: cell.client_id, name: nameOf(cell.client_id), value: Number(cell.total), color: colorOf(cell.client_id) });
  }
  const cols = [...byMonth.values()];
  for (const c of cols) c.segments.sort((a, b) => state.clients.findIndex((x) => x.id === a.id) - state.clients.findIndex((x) => x.id === b.id));
  $("#month-title").textContent = f.year ? `Po měsících ${f.year}` : "Po měsících";
  const present = new Set(ov.by_month_client.map((c) => c.client_id));
  $("#month-legend").replaceChildren(...state.clients.filter((c) => present.has(c.id)).map((c) => h("span", { color: colorOf(c.id) }, c.name)));
  columnChart($("#chart-months"), cols, {
    stacked: true,
    labelFn: (k) => (f.year ? MONTHS[Number(k.split("-")[1]) - 1] : monthLabel(k)),
    tipTitle: (k) => monthLabel(k, true),
  });
  barChart($("#chart-clients"), ov.by_client.map((b) => ({ name: b.label, value: Number(b.total), count: b.count, color: colorOf(b.key) })));
  columnChart($("#chart-years"), ov.by_year.map((b) => ({ key: b.key, count: b.count, segments: [{ name: b.key, value: Number(b.total), color: "var(--single)" }] })), { height: 180 });
}

function renderTable() {
  const { key, dir } = state.sort;
  const rows = [...state.invoices].sort((a, b) => {
    const av = key === "total" ? Number(a[key]) : a[key], bv = key === "total" ? Number(b[key]) : b[key];
    return (av < bv ? -1 : av > bv ? 1 : 0) * dir;
  });
  document.querySelectorAll("th[data-sort]").forEach((th) => {
    th.setAttribute("aria-sort", th.dataset.sort === key ? (dir > 0 ? "ascending" : "descending") : "none");
  });
  $("#invoices tbody").replaceChildren(...rows.map((inv) => h("tr", {
    class: inv.has_pdf ? "" : "no-pdf",
    title: inv.has_pdf ? "Otevřít PDF" : "PDF chybí — spusť `accounting invoices regenerate`",
    onclick: () => inv.has_pdf && window.open(`${BASE}/pdf/${inv.number}`, "_blank", "noopener"),
  },
    h("td", {}, inv.number, inv.amended ? h("span", { class: "badge" }, "opraveno") : null),
    h("td", {}, h("span", { class: "dot", color: state.clientColor.get(inv.client_id) || "var(--muted)" }), inv.client_name),
    h("td", {}, czDate(inv.issue_date)),
    h("td", {}, czDate(inv.due_date)),
    h("td", { class: "num" }, money2(inv.total)),
    h("td", { class: "items" }, inv.description),
  )));
  const total = rows.reduce((a, r) => a + Number(r.total), 0);
  $("#table-summary").textContent = `${rows.length} faktur · ${money(total)}`;
}

// ── new invoice dialog ───────────────────────────────────────────────
const dlg = $("#new-dialog");
let previewed = null;

function itemRow(desc = "", qty = "1", price = "") {
  const row = h("div", { class: "item-row" },
    h("input", { placeholder: "Popis položky", value: desc, "aria-label": "Popis", "data-f": "description" }),
    h("input", { type: "number", min: "0", step: "any", value: qty, "aria-label": "Počet", "data-f": "quantity" }),
    h("input", { type: "number", min: "0", step: "0.01", placeholder: "Cena", value: price, "aria-label": "Cena za m.j.", "data-f": "unit_price" }),
    h("button", { type: "button", title: "Odebrat", onclick: () => { row.remove(); invalidate(); } }, "×"),
  );
  row.addEventListener("input", invalidate);
  return row;
}
function invalidate() { previewed = null; $("#n-issue-btn").disabled = true; $("#n-recap").hidden = true; $("#n-error").hidden = true; }

function onClientChange() {
  const c = state.clients.find((x) => x.id === $("#n-client").value);
  invalidate();
  const rec = c?.recurring;
  $("#n-recurring-row").hidden = !rec;
  $("#n-recurring").checked = Boolean(rec);
  if (rec) $("#n-recurring-text").textContent = `${rec.next_description} — ${money(rec.amount)}`;
  $("#n-items").replaceChildren(itemRow(rec ? "" : state.meta.defaults.item_description));
  const hasPref = Boolean(c?.preferred_bank_account);
  $("#n-account-row").hidden = !hasPref;
  dlg.querySelectorAll("input[name=account]").forEach((r) => { r.checked = false; });
  if (hasPref) {
    $("#n-acc-preferred").textContent = `Preferovaný účet klienta: ${c.preferred_bank_account}`;
    $("#n-acc-default").textContent = `Výchozí účet: ${state.meta.supplier.default_account}`;
    $("#n-account-hint").textContent = c.confirm_bank_account ? "— u tohoto klienta vždy potvrdit" : "";
    if (!c.confirm_bank_account) dlg.querySelector("input[name=account][value=preferred]").checked = true;
  }
}

function formBody() {
  const items = [...$("#n-items").children].map((row) => Object.fromEntries([...row.querySelectorAll("[data-f]")].map((i) => [i.dataset.f, i.value])));
  return {
    client_id: $("#n-client").value,
    recurring: $("#n-recurring").checked && !$("#n-recurring-row").hidden,
    items,
    issue_date: $("#n-issue").value || null,
    due_days: $("#n-due").value,
    account: dlg.querySelector("input[name=account]:checked")?.value || "auto",
    note: $("#n-note").value,
  };
}

function renderRecap(res) {
  const inv = res.invoice;
  const line = (k, v) => h("div", {}, h("span", { class: "muted" }, `${k}: `), v);
  $("#n-recap").replaceChildren(
    line("Dodavatel", inv.supplier.name),
    line("Číslo", `${inv.number} (VS ${inv.variable_symbol}, KS ${inv.constant_symbol ?? "–"})`),
    line("Odběratel", `${inv.client.name}${inv.client.company_id ? `, IČ ${inv.client.company_id}` : ""}`),
    line("Vystaveno / splatnost", `${czDate(inv.issue_date)} → ${czDate(inv.due_date)}`),
    line("Účet", inv.bank_account.number),
    ...inv.items.map((it) => line("Položka", `${it.description} — ${Number(it.quantity) === 1 ? "" : `${it.quantity} × `}${money2(it.unit_price)}`)),
    h("div", { class: "total" }, `Celkem ${money2(inv.total)}`),
    ...res.warnings.map((w) => h("div", { class: "warn" }, w)),
  );
  $("#n-recap").hidden = false;
}

async function preview() {
  $("#n-error").hidden = true;
  try {
    const res = await api(`${BASE}/api/invoices/preview`, { method: "POST", body: JSON.stringify(formBody()) });
    previewed = res.invoice.number;
    renderRecap(res);
    $("#n-issue-btn").disabled = false;
  } catch (err) {
    showError(err.code === "account_confirmation_required" ? "Vyber, na který účet má klient platit." : err.message);
  }
}
async function issue() {
  if (!previewed) return;
  $("#n-issue-btn").disabled = true;
  try {
    const res = await api(`${BASE}/api/invoices`, { method: "POST", body: JSON.stringify({ ...formBody(), confirm: true, expected_number: previewed, profile: PROFILE }) });
    dlg.close();
    await loadMeta();
    await refresh();
    window.open(`${BASE}/pdf/${res.invoice.number}`, "_blank", "noopener");
  } catch (err) { showError(err.message); }
}
function showError(msg) { const e = $("#n-error"); e.textContent = msg; e.hidden = false; }

function openDialog() {
  $("#n-client").replaceChildren(...state.clients.map((c) => h("option", { value: c.id }, c.name)));
  if ($("#f-client").value) $("#n-client").value = $("#f-client").value;
  $("#n-issue").value = state.meta.today;
  $("#n-due").value = state.meta.defaults.due_days;
  $("#n-note").value = "";
  onClientChange();
  dlg.showModal();
}

// ── boot ─────────────────────────────────────────────────────────────
async function loadMeta() {
  state.meta = await api(`${BASE}/api/meta`);
  $("#supplier-name").textContent = state.meta.supplier.name;
  $("#dialog-issuer").textContent = state.meta.supplier.name;
  document.title = `${state.meta.supplier.name} · Fakturace`;
}

// ── profile switcher (one book per issuer) ────────────────────────────
async function loadProfiles() {
  const { profiles } = await api("/api/profiles");
  const sel = $("#profile-switch");
  sel.replaceChildren(
    ...(PROFILE ? [] : [h("option", { value: "" }, "Vyber vystavovatele…")]),
    ...profiles.map((p) => h("option", { value: p.slug }, p.issuer ? `${p.issuer} (${p.slug})` : `${p.slug} — nenastaveno`)),
  );
  sel.value = PROFILE || "";
  $("#profile-row").hidden = profiles.length < 2 && Boolean(PROFILE);
  sel.addEventListener("change", () => { if (sel.value) location.assign(`/p/${sel.value}/`); });
  return profiles;
}

async function boot() {
  const profiles = await loadProfiles();
  if (!PROFILE) {
    // start page without a profile in the URL: nothing to show until one is picked
    $("#new-invoice-btn").hidden = true;
    $("main").replaceChildren(h("section", { class: "card picker" },
      h("h2", {}, "Vyber vystavovatele"),
      h("p", { class: "muted" }, profiles.length ? "Každý vystavovatel má vlastní faktury, klienty i číselnou řadu." : "Zatím neexistuje žádný profil: `accounting profiles create <název>`."),
      ...profiles.map((p) => h("a", { class: "btn", href: `/p/${p.slug}/` }, p.issuer || p.slug)),
    ));
    return;
  }
  await loadMeta();
  state.clients = await api(`${BASE}/api/clients`);
  state.clients.forEach((c, i) => state.clientColor.set(c.id, `var(--series-${(i % 8) + 1})`));
  $("#f-client").append(...state.clients.map((c) => h("option", { value: c.id }, c.name)));
  $("#f-year").append(h("option", { value: state.meta.today.slice(0, 4) }, state.meta.today.slice(0, 4)));
  $("#f-year").value = state.meta.today.slice(0, 4);

  $("#f-client").addEventListener("change", refresh);
  $("#f-year").addEventListener("change", refresh);
  let t; $("#f-q").addEventListener("input", () => { clearTimeout(t); t = setTimeout(refresh, 200); });
  document.querySelectorAll("th[data-sort]").forEach((th) => th.addEventListener("click", () => {
    const k = th.dataset.sort;
    state.sort = { key: k, dir: state.sort.key === k ? -state.sort.dir : (k === "client_name" ? 1 : -1) };
    renderTable();
  }));
  $("#new-invoice-btn").addEventListener("click", openDialog);
  $("#n-client").addEventListener("change", onClientChange);
  $("#n-add-item").addEventListener("click", () => { $("#n-items").append(itemRow()); invalidate(); });
  ["#n-recurring", "#n-issue", "#n-due", "#n-note"].forEach((sel) => $(sel).addEventListener("input", invalidate));
  dlg.querySelectorAll("input[name=account]").forEach((r) => r.addEventListener("change", invalidate));
  $("#n-preview").addEventListener("click", preview);
  $("#n-issue-btn").addEventListener("click", issue);
  $("#n-cancel").addEventListener("click", () => dlg.close());
  let rt; addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(refresh, 150); });
  await refresh();
}

boot().catch((err) => {
  document.querySelector("main").prepend(h("p", { class: "error" }, `Nepodařilo se načíst data: ${err.message}`));
});
