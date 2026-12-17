"use strict";

let S = null;          // последнее состояние с сервера
let tab = "me";
let selected = null;   // выбранная страна
let cell = null;       // выбранная клетка {col,row}

// ---------------------------------------------------------------- utils
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
function toast(msg, err) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = err ? "err" : "";
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.className = "hidden", 4000);
}
async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Junta": "1" },
    body: JSON.stringify(body),
  };
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({ error: "Сервер ответил странно" }));
  if (!r.ok) throw new Error(data.error || "Ошибка");
  return data;
}
async function act(path, body, okMsg) {
  try {
    await api(path, body || {});
    if (okMsg) toast(okMsg);
    await refresh();
    return true;
  } catch (e) { toast(e.message, true); return false; }
}
const C = (id) => S.countries.find((c) => c.id === id);
const cn = (id) => { const c = C(id); return c ? `${c.emoji} ${c.name}` : "?"; };


// ---------------------------------------------------------------- карта
// Карта приходит отдельно (/api/map): строка местности, хозяева клеток, столицы, имена.
let M = null;          // {w, h, t, o, n, cap, capSet}
let mapEtag = null;
let view = null;       // {x, y, s}: левый верхний угол в единицах мира и масштаб (px на радиус гекса)
const SQ3 = Math.sqrt(3);
// выцветшая карта из старого атласа: тёмное море, пепельная земля
const TERRAIN_COLOR = {
  o: "#0a0f16", c: "#121c27", i: "#9aa3a8", t: "#4d5249", g: "#263328", p: "#5e5f3e", f: "#253a2a",
  w: "#2f3a32", d: "#7a6a4c", s: "#6b5f3a", j: "#1d3523", h: "#4f4636", m: "#6a6560",
};
const RES = ["gold", "food", "wood", "iron"];
let CODE2T = {};

const key = (col, row) => `${col},${row}`;
const mod = (a, n) => ((a % n) + n) % n;

// гексы «odd-r», замкнутые по долготе: как на сервере
const DIRS_EVEN = [[1, 0], [0, 1], [-1, 1], [-1, 0], [-1, -1], [0, -1]];  // В, ЮВ, ЮЗ, З, СЗ, СВ
const DIRS_ODD = [[1, 0], [1, 1], [0, 1], [-1, 0], [0, -1], [1, -1]];
function neighbors(col, row) {
  const out = [];
  for (const [dc, dr] of (row & 1 ? DIRS_ODD : DIRS_EVEN)) {
    const r = row + dr;
    if (r >= 0 && r < M.h) out.push([mod(col + dc, M.w), r]);
  }
  return out;
}
const idx = (col, row) => row * M.w + col;
function cellAt(col, row) {
  if (!M || row < 0 || row >= M.h) return null;
  col = mod(col, M.w);
  const i = idx(col, row), code = M.t[i];
  return { col, row, name: M.n[i], code, terrain: CODE2T[code], owner: M.o[i] || null, capital: M.capSet.has(i),
    ore: M.oreSet.has(i), coastal: neighbors(col, row).some(([c, r]) => "oc".includes(M.t[idx(c, r)])) };
}
// что клетка даёт за ход, как на сервере
function cellYield(p) {
  const y = { ...(S.yields[p.terrain] || {}) };
  if (!settleableCode(p.code)) return { gold: y.gold || 0 };
  if (p.coastal) y.food += S.fish;
  if (p.ore) y.iron += S.ore_iron;
  return y;
}
const yieldText = (y) => RES.filter((k) => y[k]).map((k) => `+${y[k]}${S.res_icons[k]}`).join(" ");
const settleableCode = (code) => S.settleable.includes(CODE2T[code]);

let foundCache = null;
// клетки, где сейчас можно основать страну: дальше settle_distance от любой страны
function foundable() {
  if (foundCache) return foundCache;
  const blocked = new Uint8Array(M.w * M.h);
  let frontier = [];
  for (let i = 0; i < M.o.length; i++) if (M.o[i]) { blocked[i] = 1; frontier.push(i); }
  for (let d = 1; d < S.settle_distance; d++) {
    const next = [];
    for (const i of frontier) {
      for (const [c, r] of neighbors(i % M.w, Math.floor(i / M.w))) {
        const j = idx(c, r);
        if (!blocked[j]) { blocked[j] = 1; next.push(j); }
      }
    }
    frontier = next;
  }
  const ok = new Set();
  for (let i = 0; i < M.o.length; i++) if (!blocked[i] && settleableCode(M.t[i])) ok.add(i);
  return (foundCache = ok);
}
// свободные клетки рядом с моей страной
function settleable() {
  const ok = new Set();
  if (!S.me || !S.me.is_ruler || !M) return ok;
  for (let i = 0; i < M.o.length; i++) {
    if (M.o[i] || !settleableCode(M.t[i])) continue;
    if (neighbors(i % M.w, Math.floor(i / M.w)).some(([c, r]) => M.o[idx(c, r)] === S.me.country)) ok.add(i);
  }
  return ok;
}
function hints() {
  if (!S.me || !M) return new Set();
  return S.me.country ? settleable() : foundable();
}

async function loadMap() {
  const r = await fetch("/api/map", { cache: "no-cache" });
  if (!r.ok) throw new Error("Карта не загрузилась");
  const etag = r.headers.get("ETag");
  if (M && etag && etag === mapEtag) return false;
  const m = await r.json();
  m.capSet = new Set(m.cap);
  m.oreSet = new Set(m.ore || []);
  M = m;
  mapEtag = etag;
  foundCache = null;
  return true;
}

const canvas = () => document.getElementById("map");
const worldH = () => 1.5 * (M.h - 1) + 2;   // от -1 до 1.5*(h-1)+1
const periodW = () => SQ3 * M.w;
function viewport() {
  const cv = canvas();
  return [cv.clientWidth, cv.clientHeight];
}
function minScale() {
  const [W, H] = viewport();
  return Math.max(1.2, Math.min(H / worldH(), W / periodW()));
}
function clampView() {
  const [W, H] = viewport();
  view.s = Math.min(48, Math.max(minScale(), view.s));
  view.x = mod(view.x, periodW());
  const vh = H / view.s, wh = worldH();
  view.y = vh >= wh ? -1 - (vh - wh) / 2 : Math.min(Math.max(view.y, -1), -1 + wh - vh);
}
function centreOn(col, row, s) {
  const [W, H] = viewport();
  if (s) view.s = s;
  view.x = SQ3 * (col + 0.5 * (row & 1)) - W / 2 / view.s;
  view.y = 1.5 * row - H / 2 / view.s;
  clampView();
}
function fitWorld() {
  const [W, H] = viewport();
  view.s = minScale();
  view.x = periodW() / 2 - W / 2 / view.s;
  view.y = 0;
  clampView();
}
function capitalOf(cid) {
  for (const i of M.cap) if (M.o[i] === cid) return [i % M.w, Math.floor(i / M.w)];
  return null;
}
function initView() {
  view = { x: 0, y: 0, s: 1 };
  const cap = S.me && S.me.country ? capitalOf(S.me.country) : null;
  if (cap) centreOn(cap[0], cap[1], 14); else fitWorld();
}

// экранная точка → клетка
function cellFromPoint(px, py) {
  const wx = view.x + px / view.s, wy = view.y + py / view.s;
  const q = SQ3 / 3 * wx - wy / 3, r = 2 / 3 * wy;
  let x = q, z = r, y = -x - z;
  let rx = Math.round(x), rz = Math.round(z), ry = Math.round(y);
  const dx = Math.abs(rx - x), dy = Math.abs(ry - y), dz = Math.abs(rz - z);
  if (dx > dy && dx > dz) rx = -ry - rz; else if (dy <= dz) rz = -rx - ry;
  const row = rz, col = rx + (row - (row & 1)) / 2;
  return cellAt(col, row);
}

let drawQueued = false;
function drawMap() {
  if (drawQueued) return;
  drawQueued = true;
  requestAnimationFrame(() => { drawQueued = false; paint(); });
}

const CORNERS = [0, 1, 2, 3, 4, 5].map((i) => {
  const a = Math.PI / 180 * (60 * i - 30);
  return [Math.cos(a), Math.sin(a)];
});
function paint() {
  if (!M || !S) return;
  const cv = canvas(), dpr = window.devicePixelRatio || 1;
  const [W, H] = viewport();
  if (!view) initView();
  if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
    cv.width = Math.round(W * dpr);
    cv.height = Math.round(H * dpr);
    clampView();
  }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = TERRAIN_COLOR.o;
  ctx.fillRect(0, 0, W, H);
  const s = view.s, R = s * 1.02;
  const r0 = Math.max(0, Math.floor((view.y - 1) / 1.5)), r1 = Math.min(M.h - 1, Math.ceil((view.y + H / s + 1) / 1.5));
  const c0 = Math.floor(view.x / SQ3) - 1, c1 = Math.ceil((view.x + W / s) / SQ3) + 1;
  const visible = [];   // [col (без заворота), row, i, sx, sy]
  const paths = new Map();
  const add = (color, sx, sy, rad) => {
    let p = paths.get(color);
    if (!p) paths.set(color, (p = new Path2D()));
    p.moveTo(sx + rad * CORNERS[0][0], sy + rad * CORNERS[0][1]);
    for (let k = 1; k < 6; k++) p.lineTo(sx + rad * CORNERS[k][0], sy + rad * CORNERS[k][1]);
    p.closePath();
  };
  for (let r = r0; r <= r1; r++) {
    const sy = (1.5 * r - view.y) * s;
    for (let c = c0; c <= c1; c++) {
      const i = idx(mod(c, M.w), r);
      const sx = (SQ3 * (c + 0.5 * (r & 1)) - view.x) * s;
      visible.push([c, r, i, sx, sy]);
      const code = M.t[i];
      if (code !== "o") add(TERRAIN_COLOR[code], sx, sy, R);
    }
  }
  for (const [color, p] of paths) { ctx.fillStyle = color; ctx.fill(p); }
  // страны поверх местности, полупрозрачно, чтобы рельеф читался
  const own = new Map();
  for (const [, , i, sx, sy] of visible) {
    const o = M.o[i];
    if (!o) continue;
    const c = C(o);
    if (!c) continue;
    let p = own.get(c.color);
    if (!p) own.set(c.color, (p = new Path2D()));
    p.moveTo(sx + R * CORNERS[0][0], sy + R * CORNERS[0][1]);
    for (let k = 1; k < 6; k++) p.lineTo(sx + R * CORNERS[k][0], sy + R * CORNERS[k][1]);
    p.closePath();
  }
  ctx.globalAlpha = 0.68;
  for (const [color, p] of own) { ctx.fillStyle = color; ctx.fill(p); }
  ctx.globalAlpha = 1;
  // рудные жилы: тусклая искра, видна вблизи
  if (s >= 9) {
    const ore = new Path2D();
    for (const [, , i, sx, sy] of visible) {
      if (!M.oreSet.has(i)) continue;
      const x = sx + s * 0.42, y = sy - s * 0.38, d = Math.max(2.5, s * 0.24);
      ore.moveTo(x, y - d); ore.lineTo(x + d, y); ore.lineTo(x, y + d); ore.lineTo(x - d, y); ore.closePath();
    }
    ctx.fillStyle = "#b8c2cc"; ctx.strokeStyle = "#05070a"; ctx.lineWidth = Math.max(1, s * 0.05);
    ctx.fill(ore); ctx.stroke(ore);
  }
  // границы стран и линии фронта
  const myC = S.me ? S.me.country : null;
  const war = new Set(S.wars.flatMap((w) => [`${w.attacker}-${w.defender}`, `${w.defender}-${w.attacker}`]));
  const border = new Path2D(), mine = new Path2D(), front = new Path2D();
  for (const [c, r, i, sx, sy] of visible) {
    const o = M.o[i];
    if (!o) continue;
    const dirs = r & 1 ? DIRS_ODD : DIRS_EVEN;
    for (let k = 0; k < 6; k++) {
      const nr = r + dirs[k][1];
      const no = nr >= 0 && nr < M.h ? M.o[idx(mod(c + dirs[k][0], M.w), nr)] : 0;
      if (no === o) continue;
      const a = CORNERS[k], b = CORNERS[(k + 1) % 6];
      const target = no && war.has(`${o}-${no}`) ? front : o === myC ? mine : border;
      target.moveTo(sx + s * a[0], sy + s * a[1]);
      target.lineTo(sx + s * b[0], sy + s * b[1]);
    }
  }
  ctx.lineCap = "round";
  ctx.strokeStyle = "#020304"; ctx.lineWidth = Math.max(1, s * 0.12); ctx.stroke(border);
  ctx.strokeStyle = "#e8dcc0"; ctx.lineWidth = Math.max(1.5, s * 0.2); ctx.stroke(mine);
  ctx.strokeStyle = "#c1121f"; ctx.lineWidth = Math.max(2, s * 0.25); ctx.setLineDash([s * 0.3, s * 0.2]);
  ctx.stroke(front); ctx.setLineDash([]);
  // где можно селиться или осваивать
  const hint = hints();
  if (hint.size) {
    const hp = new Path2D();
    for (const [, , i, sx, sy] of visible) {
      if (!hint.has(i)) continue;
      const rad = s * 0.62;
      hp.moveTo(sx + rad * CORNERS[0][0], sy + rad * CORNERS[0][1]);
      for (let k = 1; k < 6; k++) hp.lineTo(sx + rad * CORNERS[k][0], sy + rad * CORNERS[k][1]);
      hp.closePath();
    }
    ctx.strokeStyle = "#d4a24c"; ctx.lineWidth = Math.max(1, s * 0.14); ctx.stroke(hp);
  }
  // выбранная клетка
  if (cell) {
    for (const [c, r, , sx, sy] of visible) {
      if (mod(c, M.w) !== cell.col || r !== cell.row) continue;
      ctx.beginPath();
      ctx.moveTo(sx + s * CORNERS[0][0], sy + s * CORNERS[0][1]);
      for (let k = 1; k < 6; k++) ctx.lineTo(sx + s * CORNERS[k][0], sy + s * CORNERS[k][1]);
      ctx.closePath();
      ctx.strokeStyle = "#f2ead8"; ctx.lineWidth = Math.max(2, s * 0.22); ctx.stroke();
    }
  }
  // столицы: герб, а издалека точка
  ctx.textAlign = "center"; ctx.textBaseline = "middle";
  for (const [, , i, sx, sy] of visible) {
    if (!M.capSet.has(i) || !M.o[i]) continue;
    const c = C(M.o[i]);
    if (!c) continue;
    if (s >= 7) {
      ctx.font = `${Math.round(Math.min(s * 1.3, 40))}px system-ui, sans-serif`;
      ctx.fillText(c.emoji, sx, sy + s * 0.05);
    } else {
      ctx.beginPath(); ctx.arc(sx, sy, Math.max(1.8, s * 0.5), 0, 2 * Math.PI);
      ctx.fillStyle = "#e8dcc0"; ctx.fill();
    }
  }
}

function drawLegend() {
  const legend = document.getElementById("legend");
  const items = S.countries.map((c) => {
    const sw = h("span", { class: "sw" });
    sw.style.background = c.color;
    return h("span", { class: "lg", onclick: () => {
      selected = c.id; tab = "world";
      const cap = M && capitalOf(c.id);
      if (cap && view) centreOn(cap[0], cap[1], Math.max(view.s, 10));
      render();
    } }, sw, `${c.emoji} ${c.name}`);
  });
  legend.replaceChildren(...(items.length ? items : [h("span", { class: "muted" }, "Стран пока нет. Земля ждёт первых поселенцев.")]));
}

// ---------------------------------------------------------------- управление картой
function tooltipFor(p) {
  if (!p) return "";
  const c = p.owner ? C(p.owner) : null;
  if (p.code === "o" || p.code === "c") return p.code === "c" ? "мелководье" : "море";
  const y = yieldText(cellYield(p));
  return `${p.capital ? "★ " : ""}${p.name} · ${S.terrain[p.terrain]}${p.ore ? " · руда" : ""}${y ? ` · ${y}` : ""}` +
    (c ? ` · ${c.emoji} ${c.name}` : " · ничья земля");
}
function selectCell(p) {
  if (!p) return;
  cell = { col: p.col, row: p.row };
  if (p.owner) { selected = p.owner; tab = "world"; } else { tab = "me"; }
  render();
  const info = document.getElementById("cellinfo");
  info.textContent = tooltipFor(p);
  info.classList.toggle("hidden", !info.textContent);
}
function zoomAt(px, py, f) {
  const wx = view.x + px / view.s, wy = view.y + py / view.s;
  view.s *= f;
  clampView();
  view.x = wx - px / view.s;
  view.y = wy - py / view.s;
  clampView();
  drawMap();
}
function setupMap() {
  const cv = canvas(), tip = document.getElementById("tooltip");
  const pts = new Map();
  let moved = 0, pinch = null;
  const local = (e) => { const b = cv.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
  cv.addEventListener("pointerdown", (e) => {
    if (!view) return;
    cv.setPointerCapture(e.pointerId);
    pts.set(e.pointerId, local(e));
    moved = pts.size > 1 ? 99 : 0;
    pinch = null;
  });
  cv.addEventListener("pointermove", (e) => {
    if (!view) return;
    const [x, y] = local(e);
    if (!pts.has(e.pointerId)) {
      if (e.pointerType === "mouse") {
        const text = tooltipFor(cellFromPoint(x, y));
        tip.textContent = text;
        tip.style.left = (x + 14) + "px";
        tip.style.top = (y + 14) + "px";
        tip.classList.toggle("hidden", !text);
      }
      return;
    }
    const [ox, oy] = pts.get(e.pointerId);
    pts.set(e.pointerId, [x, y]);
    if (pts.size === 1) {
      moved += Math.abs(x - ox) + Math.abs(y - oy);
      view.x -= (x - ox) / view.s;
      view.y -= (y - oy) / view.s;
      clampView();
      drawMap();
    } else if (pts.size === 2) {
      const [[ax, ay], [bx, by]] = [...pts.values()];
      const d = Math.hypot(ax - bx, ay - by), mx = (ax + bx) / 2, my = (ay + by) / 2;
      if (pinch) {
        view.x -= (mx - pinch.mx) / view.s;
        view.y -= (my - pinch.my) / view.s;
        zoomAt(mx, my, d / pinch.d);
      }
      pinch = { d, mx, my };
    }
  });
  const up = (e) => {
    if (!pts.has(e.pointerId)) return;
    const [x, y] = pts.get(e.pointerId);
    pts.delete(e.pointerId);
    pinch = null;
    if (pts.size === 0 && moved < 8 && e.type === "pointerup") selectCell(cellFromPoint(x, y));
  };
  cv.addEventListener("pointerup", up);
  cv.addEventListener("pointercancel", up);
  cv.addEventListener("pointerleave", () => tip.classList.add("hidden"));
  cv.addEventListener("wheel", (e) => {
    if (!view) return;
    e.preventDefault();
    const [x, y] = local(e);
    zoomAt(x, y, Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0015)));
  }, { passive: false });
  const [W, H] = [() => viewport()[0], () => viewport()[1]];
  document.getElementById("zoom-in").addEventListener("click", () => view && zoomAt(W() / 2, H() / 2, 1.5));
  document.getElementById("zoom-out").addEventListener("click", () => view && zoomAt(W() / 2, H() / 2, 1 / 1.5));
  document.getElementById("zoom-world").addEventListener("click", () => { if (view) { fitWorld(); drawMap(); } });
  document.getElementById("zoom-home").addEventListener("click", () => {
    const cap = S && S.me && S.me.country && capitalOf(S.me.country);
    if (cap) { centreOn(cap[0], cap[1], 14); drawMap(); } else toast("У тебя пока нет страны");
  });
  new ResizeObserver(() => { if (view) clampView(); drawMap(); }).observe(cv);
}

// ---------------------------------------------------------------- header
function drawUser() {
  const box = document.getElementById("userbox");
  document.getElementById("day").textContent = `· день ${S.day}`;
  if (S.me) {
    box.replaceChildren(h("div", { class: "row" },
      h("span", {}, `${S.me.name}${S.me.country ? " · " + cn(S.me.country) : ""}${S.me.is_ruler ? " · 👑" : ""}`),
      h("button", { class: "btn", onclick: () => act("/api/logout", {}, "Пока!") }, "Выйти")));
  } else {
    box.replaceChildren(h("button", { class: "btn primary", onclick: () => { tab = "me"; render(); } }, "Войти через Telegram"));
  }
}

// ---------------------------------------------------------------- вход
function loginPanel() {
  const out = [h("h2", {}, "Вход через Telegram"),
    h("p", {}, "Один Telegram-аккаунт — один игрок. Пароли не нужны.")];
  if (S.bot) {
    out.push(h("h3", {}, "Способ 1. Кнопка Telegram"));
    const slot = h("div", { id: "tg-widget" });
    const sc = document.createElement("script");
    sc.async = true;
    sc.src = "https://telegram.org/js/telegram-widget.js?22";
    sc.setAttribute("data-telegram-login", S.bot);
    sc.setAttribute("data-size", "large");
    sc.setAttribute("data-radius", "8");
    sc.setAttribute("data-request-access", "write");
    sc.setAttribute("data-auth-url", location.origin + "/auth/telegram");
    slot.append(sc);
    out.push(slot);
    out.push(h("h3", {}, "Способ 2. Код от бота"));
    out.push(h("p", {}, "Напиши боту ",
      h("a", { href: `https://t.me/${S.bot}?start=login`, target: "_blank", rel: "noopener" }, `@${S.bot}`),
      " команду /login. Он пришлёт шесть цифр, введи их здесь."));
  } else {
    out.push(h("p", { class: "muted" }, "Бот ещё не подключён, поэтому вход через Telegram пока не работает."));
    out.push(h("h3", {}, "Код от бота"));
  }
  const code = h("input", { placeholder: "123456", inputmode: "numeric", maxlength: 7, autocomplete: "one-time-code" });
  const send = () => act("/api/auth/code", { code: code.value }, "Добро пожаловать!");
  code.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
  out.push(h("div", { class: "row" }, code, h("button", { class: "btn primary", onclick: send }, "Войти")));
  if (S.dev_login) {
    const name = h("input", { placeholder: "имя для теста" });
    out.push(h("h3", {}, "Тестовый вход (только локально)"),
      h("div", { class: "row" }, name, h("button", { class: "btn", onclick: () => act("/api/auth/dev", { name: name.value }) }, "Войти")));
  }
  out.push(h("h3", {}, "Что происходит в мире"), newsList(S.news.slice(0, 8)));
  return out;
}

// ---------------------------------------------------------------- panels
function plural(n, one, few, many) {
  const m = Math.abs(n) % 100, d = m % 10;
  return `${n} ${m > 10 && m < 20 ? many : d === 1 ? one : d >= 2 && d <= 4 ? few : many}`;
}
function stat(v, label) { return h("div", { class: "stat" }, h("b", {}, v), h("span", {}, label)); }

function countryStats(c) {
  const b = c.balance, net = b.food_net;
  const r = c.roles;
  return [h("div", { class: "stats" },
    stat(c.citizens, "игроков"), stat(`${c.peasants}/${b.housing}`, "крестьян/мест"), stat(c.soldiers, "рядовых"),
    stat(c.provinces, "провинций"), stat(c.gold, "золота"), stat(c.happiness + "%", "счастья")),
  h("div", { class: "muted roles" }, `⭐ ${r.officer} из ${c.officer_slots} офицеров · 🪖 ${r.soldier} солдат · 👷 ${r.worker} жителей`),
  h("div", { class: "stats res" },
    stat(`${c.food}`, `еды · ${net >= 0 ? "+" : ""}${net}/ход`), stat(c.wood, `дерева · +${b.income.wood}`),
    stat(c.iron, `железа · +${b.income.iron}`), stat(b.armed + "%", "вооружено")),
  c.hungry_days ? h("div", { class: "alarm" }, `☠️ Голод уже ${plural(c.hungry_days, "день", "дня", "дней")}. ` +
    "Солдаты разбегаются, счастье падает. Нужны пахари или еда с рынка.") :
    b.labour < 100 ? h("div", { class: "warn" }, `Земле не хватает рук: крестьяне обрабатывают ${b.labour}% полей, ` +
      "и урожай с ними. Нужна еда и время, чтобы деревни подросли.") :
    net < 0 ? h("div", { class: "warn" }, (c.food + net < 0 ? "Амбары почти пусты: на следующем ходу начнётся голод. " :
      `Еды хватит примерно на ${plural(Math.floor(c.food / -net), "ход", "хода", "ходов")}. `) +
      "Рты едят больше, чем родит земля.") : null];
}

function relTags(c) {
  const out = [];
  for (const w of S.wars) {
    if (w.attacker === c.id) out.push(h("span", { class: "tag war" }, `⚔️ против ${cn(w.defender)}`));
    if (w.defender === c.id) out.push(h("span", { class: "tag war" }, `🛡 от ${cn(w.attacker)}`));
  }
  for (const a of c.allies) out.push(h("span", { class: "tag ally" }, `💞 ${cn(a)}`));
  if (!c.open_borders) out.push(h("span", { class: "tag" }, "🚧 границы закрыты"));
  return out.length ? h("div", { class: "row" }, ...out) : null;
}

function foundPanel() {
  const me = S.me;
  const out = [h("h2", {}, "Ты пока нигде не живёшь")];
  out.push(h("p", {}, "Выбери свободную клетку на карте (подсвечены) и основай там свою маленькую страну. " +
    "Или вступи в чужую."));
  const free = cell && M && foundable().has(idx(cell.col, cell.row));
  const where = free ? cellAt(cell.col, cell.row) : null;
  const name = h("input", { placeholder: "название страны", maxlength: 30 });
  const emoji = h("select", {}, ...S.emojis.map((e) => h("option", { value: e }, e)));
  emoji.selectedIndex = Math.floor(Math.random() * S.emojis.length);
  out.push(h("h3", {}, "Основать страну"));
  out.push(h("div", {}, where ? `Место: ${where.name} (${S.terrain[where.terrain]})` :
    me.free_spots ? "Место: случайное, или нажми на клетку с оранжевым контуром" : "Свободной земли не осталось"));
  out.push(h("div", { class: "row" }, emoji, name,
    h("button", { class: "btn primary", disabled: !me.free_spots, onclick: async () => {
      const body = { name: name.value, emoji: emoji.value };
      if (where) { body.col = where.col; body.row = where.row; }
      if (await act("/api/found", body, "Страна основана! Ты её правитель")) cell = null;
    } }, "Основать")));
  if (me.move_from * 1000 > Date.now()) {
    out.push(h("div", { class: "muted" }, `Переезжать можно с ${new Date(me.move_from * 1000).toLocaleString("ru")}.`));
  }
  const open = S.countries.filter((c) => c.open_borders);
  if (open.length) {
    out.push(h("h3", {}, "Вступить в страну"));
    for (const c of open) {
      out.push(h("div", { class: "cand" },
        h("span", {}, `${c.emoji} ${c.name} · 👥 ${c.citizens} · 🗺 ${c.provinces}`),
        h("button", { class: "btn", onclick: () => act("/api/join", { target: c.id }, `Добро пожаловать в ${c.name}`) }, "Вступить")));
    }
  }
  return out;
}

function panelMe() {
  if (!S.me) return loginPanel();
  if (!S.me.country) return foundPanel();
  const me = S.me, c = C(me.country);
  const out = [
    h("h2", {}, `${c.emoji} ${c.name}`),
    c.motto ? h("div", { class: "muted" }, `«${c.motto}»`) : null,
    h("div", {}, `Правитель: ${c.ruler}`),
    ...countryStats(c), relTags(c),
    h("h3", {}, "Твоя роль"),
  ];
  const ROLE_TEXT = {
    worker: `Рабочий класс: работа приносит золото, пахота +${S.farm_food} еды, агитация поднимает счастье.`,
    soldier: "Служба обучает двух крестьян в рядовые и добавляет силы в бою в этот день. Правитель может сделать тебя офицером.",
    officer: "Офицер на смене обучает четырёх рядовых и ведёт армию: +10% к силе в бою, до трёх офицеров. Подпись офицера под петицией весит вдвое.",
  };
  const other = me.role === "worker" ? ["soldier", "🪖 Записаться в армию"] : ["worker", "👷 Вернуться к мирной жизни"];
  out.push(h("div", { class: "row" }, h("b", {}, S.roles[me.role]),
    h("button", { class: "btn", disabled: me.role_locked, onclick: () => act("/api/role", { role: other[0] }, "Роль сменена") }, other[1]),
    me.role === "officer" ? h("button", { class: "btn", disabled: me.role_locked,
      onclick: () => act("/api/role", { role: "soldier" }, "Погоны сложены") }, "Сложить погоны") : null));
  out.push(h("div", { class: "muted" }, ROLE_TEXT[me.role] + (me.role_locked ? " Сменить роль можно на следующем ходу." : "")));
  out.push(h("h3", {}, "Смена на сегодня"));
  if (me.checked_in) {
    out.push(h("div", {}, `Ты отметился: ${S.duties[me.checked_in]}. Следующая смена после хода.`));
  } else {
    out.push(h("div", { class: "row" }, ...S.role_duties[me.role].map((k) =>
      h("button", { class: "btn", onclick: () => act("/api/checkin", { duty: k }, "Отметился!") }, S.duties[k]))));
    out.push(h("div", { class: "muted" }, "Страна без смен за неделю разваливается."));
  }

  if (me.is_ruler) out.push(...panelRuler(c));

  const el = me.election;
  out.push(h("h3", {}, `Выборы (итоги на ходу дня ${el.closes_day})`));
  if (!el.candidates.length) out.push(h("div", { class: "muted" }, "Кандидатов нет. Если так и останется, правитель сохранит пост."));
  for (const cand of el.candidates) {
    const mine = el.my_vote === cand.id;
    out.push(h("div", { class: "cand" },
      h("div", {}, h("b", {}, cand.name), " ", h("span", { class: "muted" }, `· ${cand.votes} гол.`),
        h("div", { class: "slogan" }, `«${cand.slogan}»`)),
      h("button", { class: mine ? "btn primary" : "btn", disabled: !me.can_vote || mine,
        onclick: () => act("/api/vote", { candidate: cand.id }, "Голос учтён") }, mine ? "Твой голос" : "Голосовать")));
  }
  const slogan = h("input", { placeholder: "лозунг, до 80 символов", maxlength: 80 });
  const running = el.candidates.some((x) => x.id === me.id);
  out.push(h("div", { class: "row" }, slogan,
    h("button", { class: "btn", disabled: !me.can_vote,
      onclick: () => act("/api/run", { slogan: slogan.value }, "Ты в бюллетене!") }, running ? "Сменить лозунг" : "Выдвинуться"),
    running ? h("button", { class: "btn", onclick: () => act("/api/withdraw", {}, "Снялся с выборов") }, "Сняться") : null));
  if (!me.can_vote) {
    out.push(h("div", { class: "muted" },
      `Голосовать и выдвигаться можно с ${new Date(me.vote_from * 1000).toLocaleString("ru")}. Так мы отсекаем накрутку.`));
  }

  if (!me.is_ruler && c.ruler_id) {
    out.push(h("h3", {}, "Революция"));
    out.push(h("div", { class: "row" },
      h("span", {}, `Подписей за свержение: ${me.petition.signatures}`),
      h("button", { class: "btn danger", disabled: me.petition.signed || !me.can_vote,
        onclick: () => act("/api/petition", {}, "Подпись поставлена. Режим трепещет") },
        me.petition.signed ? "Подписано" : "Подписать")));
    out.push(h("div", { class: "muted" }, "Нужно хотя бы 3 подписи и больше половины активных граждан."));
  }

  out.push(h("h3", {}, "Переезд"));
  out.push(h("div", { class: "row" }, h("button", { class: "btn",
    onclick: () => confirm(c.citizens === 1 ? "Ты последний житель. Если уедешь, страна исчезнет. Уехать?" :
      "Уехать из страны? Переезжать можно раз в 3 дня.") && act("/api/leave", {}, "Чемодан, вокзал, новая жизнь") },
    "Уехать из страны")));
  return out;
}

function panelRuler(c) {
  const me = S.me;
  const out = [h("h3", {}, "👑 Пульт правителя")];
  // освоение земли
  const can = settleable();
  const target = cell && can.has(idx(cell.col, cell.row)) ? cellAt(cell.col, cell.row) : null;
  out.push(h("div", {}, `Освоить соседнюю клетку: ${me.settle_cost} золота и ${Math.min(me.settle_wood, c.wood)} дерева` +
    (c.wood < me.settle_wood ? ` (недостающее дерево докупается золотом)` : "") + `, осталось сегодня ${me.settle_left}.`));
  out.push(h("div", { class: "row" },
    target ? h("button", { class: "btn primary", disabled: me.settle_left <= 0 || c.gold < me.settle_cost,
      onclick: async () => { if (await act("/api/ruler/settle", { col: target.col, row: target.row }, "Земля освоена")) cell = null; } },
      `Освоить ${target.name}`) : h("span", { class: "muted" }, can.size ? "Нажми на клетку с оранжевым контуром у границы." : "Свободной земли рядом нет.")));

  const tax = h("select", {}, ...S.tax_options.map((t) => h("option", { value: t, selected: t === c.tax }, `налог ${t}%`)));
  const mil = h("select", {}, ...S.military_options.map((t) => h("option", { value: t, selected: t === c.military }, `на армию ${t}%`)));
  const borders = h("select", {}, h("option", { value: "1", selected: c.open_borders }, "границы открыты"),
    h("option", { value: "0", selected: !c.open_borders }, "границы закрыты"));
  const motto = h("input", { placeholder: "девиз страны", maxlength: 60, value: c.motto });
  out.push(h("div", { class: "row" }, tax, mil, borders));
  out.push(h("div", { class: "row" }, motto, h("button", { class: "btn primary", onclick: () => act("/api/ruler/policy", {
    tax: Number(tax.value), military: Number(mil.value), open_borders: borders.value === "1",
    motto: motto.value || null }, "Указ подписан") }, "Сохранить")));
  // армия и офицеры
  out.push(h("h3", {}, "Армия и офицеры"));
  const officers = me.roster.filter((x) => x.role === "officer").length;
  out.push(h("div", { class: "muted" }, `Офицеров ${officers} из ${c.officer_slots}: один на каждые 50 рядовых. ` +
    "Офицером можно сделать только игрока-солдата."));
  for (const u of me.roster) {
    const btn = u.role === "soldier" ? h("button", { class: "btn", disabled: officers >= c.officer_slots,
      onclick: () => act("/api/ruler/appoint", { target: u.id, officer: true }, "Погоны вручены") }, "В офицеры") :
      u.role === "officer" ? h("button", { class: "btn danger", onclick: () => confirm(`Разжаловать ${u.name}?`) &&
        act("/api/ruler/appoint", { target: u.id, officer: false }, "Погоны сорваны") }, "Разжаловать") : null;
    out.push(h("div", { class: "cand" }, h("span", {}, `${S.roles[u.role]} · ${u.name}${u.id === me.id ? " (ты)" : ""}`), btn));
  }

  // мировой рынок
  out.push(h("h3", {}, "Чёрный рынок"));
  const item = h("select", {}, ...Object.entries(S.market).map(([k, p]) =>
    h("option", { value: k }, `${S.res_icons[k]} ${S.res_names[k]}: купить ${p.buy}, продать ${p.sell}`)));
  const qty = h("input", { type: "number", min: 1, max: S.market_max, value: 10, class: "qty" });
  const trade = (side) => act("/api/ruler/market", { item: item.value, qty: Number(qty.value), side },
    side === "buy" ? "Сделка заключена. Не спрашивай, откуда товар" : "Продано. Покупатель в капюшоне доволен");
  out.push(h("div", { class: "row" }, item, qty,
    h("button", { class: "btn", onclick: () => trade("buy") }, "Купить"),
    h("button", { class: "btn", onclick: () => trade("sell") }, "Продать")));
  out.push(h("div", { class: "muted" }, "Цены в золоте за штуку. Скупщик честен: дорого берёт, дёшево отдаёт."));

  const dec = h("input", { placeholder: "указ дня, до 140 символов", maxlength: 140 });
  out.push(h("div", { class: "row" }, dec, h("button", { class: "btn",
    onclick: () => act("/api/ruler/decree", { text: dec.value }, "Указ опубликован") }, "Издать указ")));

  for (const p of me.proposals) {
    const what = p.kind === "peace" ? "мир" : "союз";
    out.push(h("div", { class: "cand" }, h("span", {}, `${cn(p.from_id)} предлагает ${what}`),
      h("button", { class: "btn primary", onclick: () => act(p.kind === "peace" ? "/api/ruler/peace" : "/api/ruler/alliance",
        { target: p.from_id }, "Договорились") }, "Принять")));
  }
  out.push(h("h3", {}, "Соседи"));
  if (!c.neighbours.length) out.push(h("div", { class: "muted" }, "Пока ни с кем не граничишь. Воевать можно только с соседями."));
  for (const nid of c.neighbours) {
    const n = C(nid);
    if (!n) continue;
    const war = S.wars.some((w) => (w.attacker === c.id && w.defender === nid) || (w.defender === c.id && w.attacker === nid));
    const ally = c.allies.includes(nid);
    out.push(h("div", { class: "cand" },
      h("span", {}, `${n.emoji} ${n.name} · ${n.soldiers} солд. · вооружено ${n.balance.armed}%`),
      h("div", { class: "row" },
        war ? h("button", { class: "btn", onclick: () => act("/api/ruler/peace", { target: nid }, "Голубь мира вылетел") }, "Мир") :
          h("button", { class: "btn danger", disabled: ally, onclick: () => confirm(`Объявить войну: ${n.name}?`) &&
            act("/api/ruler/war", { target: nid }, "Война!") }, "Война"),
        ally ? h("button", { class: "btn", onclick: () => act("/api/ruler/break", { target: nid }, "Союз разорван") }, "Разорвать союз") :
          h("button", { class: "btn", disabled: war, onclick: () => act("/api/ruler/alliance", { target: nid }, "Предложение отправлено") }, "Союз"))));
  }
  return out;
}

function panelWorld() {
  const out = [];
  const c = selected ? C(selected) : null;
  if (c) {
    out.push(h("h2", {}, `${c.emoji} ${c.name}`),
      c.motto ? h("div", { class: "muted" }, `«${c.motto}»`) : null,
      h("div", {}, `Правитель: ${c.ruler} · основана в день ${c.founded_day}`), ...countryStats(c), relTags(c));
    if (S.me && S.me.country !== c.id && c.open_borders) {
      out.push(h("div", { class: "row" }, h("button", { class: "btn", onclick: () =>
        (!S.me.country || confirm(`Переехать в ${c.name}?`)) && act("/api/join", { target: c.id }, `Добро пожаловать в ${c.name}`) }, "Вступить")));
    }
  }
  out.push(h("h3", {}, "Все страны"));
  if (!S.countries.length) out.push(h("div", { class: "muted" }, "Пока ни одной. Стань первым."));
  const rows = [...S.countries].sort((a, b) => b.provinces - a.provinces || b.citizens - a.citizens);
  if (rows.length) {
    out.push(h("table", {}, h("tr", {}, h("th", {}, "Страна"), h("th", {}, "Пров."), h("th", {}, "Солд."), h("th", {}, "Граждан")),
      ...rows.map((x) => h("tr", { onclick: () => { selected = x.id; render(); } },
        h("td", {}, `${x.emoji} ${x.name}`), h("td", {}, x.provinces), h("td", {}, x.soldiers), h("td", {}, x.citizens)))));
  }
  return out;
}

function newsList(items) {
  return h("ul", { class: "news" }, ...items.map((n) => h("li", {}, h("span", { class: "d" }, `день ${n.day}`), n.text)));
}

function panelHelp() {
  const bot = S.bot ? `@${S.bot}` : "бот игры";
  return [h("h2", {}, "Как играть"), h("ul", {},
    h("li", {}, "Входишь через Telegram. Один Telegram-аккаунт — один игрок."),
    h("li", {}, S.world === "earth" ? "Мир — планета в форме Земли: материки знакомые, а рельеф и климат свои. Карта замкнута, за правым краем снова левый."
      : "Мир — случайная планета. Карта замкнута, за правым краем снова левый."),
    h("li", {}, `Селишься на свободной земле не ближе ${S.settle_distance} клеток от других и основываешь страну. Ты её первый правитель.`),
    h("li", {}, "Правитель тратит золото, чтобы осваивать соседние клетки, ставит налоги, бюджет армии и решает, пускать ли новых граждан."),
    h("li", {}, "У каждого игрока роль. 👷 Житель — рабочий класс: работает, пашет или агитирует. 🪖 Солдат служит и обучает рядовых. ⭐ Офицер командует: обучает больше рядовых и даёт армии +10% в бою. Солдатом становишься сам, офицеров назначает правитель, один на каждые 50 рядовых. Роль меняется раз в ход."),
    h("li", {}, "Боты бывают только крестьянами и рядовыми. Крестьяне рождаются, пока еды в амбаре на 3 хода и есть жильё (по 6 мест на клетку). Они платят налог и обрабатывают землю: клетке нужно двое, иначе урожай меньше, но не ниже 30%. Рядовых набирают из лишних крестьян казна и солдаты на смене. Офицеры и правители — только живые люди."),
    h("li", {}, `Каждый день игроки отмечаются на смене своей роли. Пахота даёт +${S.farm_food} еды.`),
    h("li", {}, `Раз в ${S.term_days} дня граждане выбирают правителя. Петиция с 3 подписями и большинством активных свергает его досрочно.`),
    h("li", {}, "Когда границы сойдутся, можно воевать с соседями, мириться и заключать союзы. Победитель забирает пограничные клетки."),
    h("li", {}, "Каждая клетка что-то даёт за ход: степь и саванна — хлеб и золото, лес и тайга — дерево, холмы и горы — железо. Клетка у моря даёт ещё рыбу, а в клетке с рудой (серый ромбик) железа втрое больше. Наведи на клетку, чтобы увидеть доход. Ледник ничего не даёт, а на море и леднике селиться нельзя."),
    h("li", {}, "Еду едят все: игрок одну, пятеро крестьян одну, десяток рядовых одну. Когда амбары пустеют, начинается голод: солдаты разбегаются, счастье падает, работники приносят вдвое меньше, а в армию никто не идёт."),
    h("li", {}, "Дерево нужно, чтобы осваивать землю. Железо вооружает армию: один кусок на десяток солдат. Безоружная армия дерётся почти вдвое хуже, а каждый бой съедает железо."),
    h("li", {}, "Склады не бесконечны: больше земли — больше амбаров. Излишки достаются крысам. Лишнее можно продать на чёрном рынке, недостающее купить."),
    h("li", {}, "В горах, холмах, джунглях и болотах наступление часто застревает. Защищаться там проще."),
    h("li", {}, "Планета живёт: каждый ход у берегов земля поднимается или уходит под воду, ползут пустыни и ледники, иногда из моря вырастает вулканический остров. Твоя земля держится крепче ничьей, а столица не тонет никогда."),
    h("li", {}, "Страна без граждан или без смен 7 дней разваливается, земля снова свободна."),
    h("li", {}, `Раз в день проходит ход. Хроника упадка приходит в Telegram-канал, а ${bot} присылает личную сводку.`),
    h("li", {}, "Голосовать можно через сутки после регистрации и переезда.")),
  ];
}

function render() {
  if (!S) return;
  drawUser();
  drawLegend();
  drawMap();
  for (const b of document.querySelectorAll("#tabs button")) b.classList.toggle("active", b.dataset.tab === tab);
  const panel = document.getElementById("panel");
  const content = tab === "me" ? panelMe() : tab === "world" ? panelWorld() : tab === "news" ?
    [h("h2", {}, "Хроника упадка"), newsList(S.news)] : panelHelp();
  panel.replaceChildren(...content.filter(Boolean));
}

async function refresh() {
  try {
    S = await api("/api/state");
    CODE2T = Object.fromEntries(Object.entries(S.terrain_codes).map(([t, c]) => [c, t]));
    CODE2T.c = "ocean";
    foundCache = null;
    await loadMap();
    render();
  } catch (e) { toast(e.message, true); }
}

// игра открыта внутри Telegram как Mini App: входим автоматически
function tryWebApp() {
  if (!location.hash.includes("tgWebAppData")) return;
  const sc = document.createElement("script");
  sc.src = "https://telegram.org/js/telegram-web-app.js";
  sc.onload = async () => {
    const wa = window.Telegram && window.Telegram.WebApp;
    if (!wa || !wa.initData) return;
    wa.ready();
    if (!S || !S.me) await act("/api/auth/webapp", { init_data: wa.initData });
  };
  document.head.append(sc);
}

setupMap();
for (const b of document.querySelectorAll("#tabs button")) {
  b.addEventListener("click", () => { tab = b.dataset.tab; render(); });
}
const params = new URLSearchParams(location.search);
if (params.get("error")) {
  toast(params.get("error"), true);
  history.replaceState(null, "", "/");
}
refresh().then(tryWebApp);
setInterval(() => { if (!document.activeElement || document.activeElement.tagName !== "INPUT") refresh(); }, 30000);
