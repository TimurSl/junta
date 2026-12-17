"use strict";

let S = null;          // последнее состояние с сервера
let tab = "me";
let selected = null;   // выбранная страна
let cell = null;       // выбранная клетка {col,row}

const TERRAIN_COLOR = { plain: "#4a5a43", forest: "#33503a", hills: "#5e5544", swamp: "#3c4d4a" };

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
const svgNS = "http://www.w3.org/2000/svg";
function s(tag, attrs) {
  const el = document.createElementNS(svgNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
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
const key = (col, row) => `${col},${row}`;

// гексы «odd-r»: соседи и расстояние, как на сервере
function neighbors(col, row) {
  const d = row % 2 === 0
    ? [[1, 0], [-1, 0], [0, -1], [-1, -1], [0, 1], [-1, 1]]
    : [[1, 0], [-1, 0], [1, -1], [0, -1], [1, 1], [0, 1]];
  return d.map(([dc, dr]) => [col + dc, row + dr]);
}
function axial(col, row) { return [col - (row - (row & 1)) / 2, row]; }
function hexDist(a, b) {
  const [q1, r1] = axial(a[0], a[1]), [q2, r2] = axial(b[0], b[1]);
  const dq = q1 - q2, dr = r1 - r2;
  return Math.max(Math.abs(dq), Math.abs(dr), Math.abs(dq + dr));
}
function cellsMap() { return new Map(S.provinces.map((p) => [key(p.col, p.row), p])); }

// клетки, где сейчас можно основать страну
function foundable() {
  const owned = S.provinces.filter((p) => p.owner !== null).map((p) => [p.col, p.row]);
  const ok = new Set();
  for (const p of S.provinces) {
    if (p.owner !== null) continue;
    if (owned.every((o) => hexDist(o, [p.col, p.row]) >= S.settle_distance)) ok.add(key(p.col, p.row));
  }
  return ok;
}
// свободные клетки рядом с моей страной
function settleable() {
  const ok = new Set();
  if (!S.me || !S.me.is_ruler) return ok;
  const at = cellsMap();
  for (const p of S.provinces) {
    if (p.owner !== null) continue;
    if (neighbors(p.col, p.row).some(([c, r]) => { const q = at.get(key(c, r)); return q && q.owner === S.me.country; })) {
      ok.add(key(p.col, p.row));
    }
  }
  return ok;
}

// ---------------------------------------------------------------- map
function drawMap() {
  const svg = document.getElementById("map");
  svg.replaceChildren();
  const R = 15, W = Math.sqrt(3) * R, H = 1.5 * R;
  svg.setAttribute("viewBox", `0 0 ${W * (S.width + 0.5) + 4} ${H * (S.height - 1) + 2 * R + 4}`);
  const myC = S.me ? S.me.country : null;
  const hint = S.me && !myC ? foundable() : settleable();
  const tip = document.getElementById("tooltip");
  const centre = (p) => [W * (p.col + (p.row % 2 ? 1 : 0.5)) + 2, H * p.row + R + 2];
  for (const p of S.provinces) {
    const [cx, cy] = centre(p);
    const pts = [];
    for (let i = 0; i < 6; i++) {
      const a = Math.PI / 180 * (60 * i - 30);
      pts.push(`${(cx + R * Math.cos(a)).toFixed(1)},${(cy + R * Math.sin(a)).toFixed(1)}`);
    }
    const c = p.owner !== null ? C(p.owner) : null;
    const poly = s("polygon", { points: pts.join(" "), fill: c ? c.color : TERRAIN_COLOR[p.terrain] || "#445" });
    if (c && p.owner === myC) poly.classList.add("mine");
    if (!c) poly.classList.add("free");
    if (hint.has(key(p.col, p.row))) poly.classList.add("hint");
    if (cell && cell.col === p.col && cell.row === p.row) poly.classList.add("sel");
    poly.addEventListener("mousemove", (e) => {
      const box = svg.parentElement.getBoundingClientRect();
      tip.textContent = `${p.capital ? "★ " : ""}${p.name} · ${S.terrain[p.terrain]}` + (c ? ` · ${c.emoji} ${c.name}` : " · ничья земля");
      tip.style.left = (e.clientX - box.left + 12) + "px";
      tip.style.top = (e.clientY - box.top + 12) + "px";
      tip.classList.remove("hidden");
    });
    poly.addEventListener("mouseleave", () => tip.classList.add("hidden"));
    poly.addEventListener("click", () => {
      cell = { col: p.col, row: p.row };
      if (c) { selected = c.id; tab = "world"; } else { tab = "me"; }
      render();
    });
    svg.append(poly);
    if (p.capital && c) {
      const t = s("text", { x: cx, y: cy + 5, "text-anchor": "middle" });
      t.textContent = c.emoji;
      svg.append(t);
    }
  }
  // линии фронта
  const at = cellsMap();
  const warSet = new Set(S.wars.flatMap((w) => [`${w.attacker}-${w.defender}`, `${w.defender}-${w.attacker}`]));
  for (const p of S.provinces) {
    if (p.owner === null) continue;
    for (const [c2, r2] of neighbors(p.col, p.row)) {
      const q = at.get(key(c2, r2));
      if (!q || q.owner === null || q.owner <= p.owner || !warSet.has(`${p.owner}-${q.owner}`)) continue;
      const [x1, y1] = centre(p), [x2, y2] = centre(q);
      const mx = (x1 + x2) / 2, my = (y1 + y2) / 2, dx = (y2 - y1) / 2, dy = (x1 - x2) / 2;
      const k = R / Math.hypot(dx, dy) * 0.55;
      svg.append(s("line", { x1: mx - dx * k, y1: my - dy * k, x2: mx + dx * k, y2: my + dy * k,
        stroke: "#ff2d2d", "stroke-width": 3, "stroke-dasharray": "3 2" }));
    }
  }
  const legend = document.getElementById("legend");
  const items = S.countries.map((c) => {
    const sw = h("span", { class: "sw" });
    sw.style.background = c.color;
    return h("span", { class: "lg", onclick: () => { selected = c.id; tab = "world"; render(); } }, sw, `${c.emoji} ${c.name}`);
  });
  legend.replaceChildren(...(items.length ? items : [h("span", { class: "muted" }, "Стран пока нет. Земля ждёт первых поселенцев.")]));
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
function stat(v, label) { return h("div", { class: "stat" }, h("b", {}, v), h("span", {}, label)); }

function countryStats(c) {
  return h("div", { class: "stats" },
    stat(c.citizens, "граждан"), stat(c.provinces, "провинций"), stat(c.soldiers, "солдат"),
    stat(c.gold, "золота"), stat(c.happiness + "%", "счастья"), stat(c.tax + "%", "налог"));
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
  const free = cell && foundable().has(key(cell.col, cell.row));
  const at = cellsMap();
  const where = free ? at.get(key(cell.col, cell.row)) : null;
  const name = h("input", { placeholder: "название страны", maxlength: 30 });
  const emoji = h("select", {}, ...S.emojis.map((e) => h("option", { value: e }, e)));
  emoji.selectedIndex = Math.floor(Math.random() * S.emojis.length);
  out.push(h("h3", {}, "Основать страну"));
  out.push(h("div", {}, where ? `Место: ${where.name} (${S.terrain[where.terrain]})` :
    me.free_spots ? "Место: случайное, или кликни по подсвеченной клетке" : "Свободной земли не осталось"));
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
    countryStats(c), relTags(c),
    h("h3", {}, "Смена на сегодня"),
  ];
  if (me.checked_in) {
    out.push(h("div", {}, `Ты отметился: ${S.duties[me.checked_in]}. Следующая смена после хода.`));
  } else {
    out.push(h("div", { class: "row" }, ...Object.entries(S.duties).map(([k, v]) =>
      h("button", { class: "btn", onclick: () => act("/api/checkin", { duty: k }, "Отметился!") }, v))));
    out.push(h("div", { class: "muted" },
      "Работа приносит золото, служба даёт солдат, агитация поднимает счастье. Страна без смен за неделю разваливается."));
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
  const target = cell && can.has(key(cell.col, cell.row)) ? cellsMap().get(key(cell.col, cell.row)) : null;
  out.push(h("div", {}, `Освоить соседнюю клетку: ${me.settle_cost} золота, осталось сегодня ${me.settle_left}.`));
  out.push(h("div", { class: "row" },
    target ? h("button", { class: "btn primary", disabled: me.settle_left <= 0 || c.gold < me.settle_cost,
      onclick: async () => { if (await act("/api/ruler/settle", { col: target.col, row: target.row }, "Земля освоена")) cell = null; } },
      `Освоить ${target.name}`) : h("span", { class: "muted" }, can.size ? "Кликни по подсвеченной клетке у границы." : "Свободной земли рядом нет.")));

  const tax = h("select", {}, ...S.tax_options.map((t) => h("option", { value: t, selected: t === c.tax }, `налог ${t}%`)));
  const mil = h("select", {}, ...S.military_options.map((t) => h("option", { value: t, selected: t === c.military }, `на армию ${t}%`)));
  const borders = h("select", {}, h("option", { value: "1", selected: c.open_borders }, "границы открыты"),
    h("option", { value: "0", selected: !c.open_borders }, "границы закрыты"));
  const motto = h("input", { placeholder: "девиз страны", maxlength: 60, value: c.motto });
  out.push(h("div", { class: "row" }, tax, mil, borders));
  out.push(h("div", { class: "row" }, motto, h("button", { class: "btn primary", onclick: () => act("/api/ruler/policy", {
    tax: Number(tax.value), military: Number(mil.value), open_borders: borders.value === "1",
    motto: motto.value || null }, "Указ подписан") }, "Сохранить")));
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
      h("span", {}, `${n.emoji} ${n.name} · ${n.soldiers} солд.`),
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
      h("div", {}, `Правитель: ${c.ruler} · основана в день ${c.founded_day}`), countryStats(c), relTags(c));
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
    h("li", {}, `Селишься на свободной земле не ближе ${S.settle_distance} клеток от других и основываешь страну. Ты её первый правитель.`),
    h("li", {}, "Правитель тратит золото, чтобы осваивать соседние клетки, ставит налоги, бюджет армии и решает, пускать ли новых граждан."),
    h("li", {}, "Каждый день граждане отмечаются: работа даёт золото, служба даёт солдат, агитация поднимает счастье."),
    h("li", {}, `Раз в ${S.term_days} дня граждане выбирают правителя. Петиция с 3 подписями и большинством активных свергает его досрочно.`),
    h("li", {}, "Когда границы сойдутся, можно воевать с соседями, мириться и заключать союзы. Победитель забирает пограничные клетки."),
    h("li", {}, "Страна без граждан или без смен 7 дней разваливается, земля снова свободна."),
    h("li", {}, `Раз в день проходит ход. Вестник мира приходит в Telegram-канал, а ${bot} присылает личную сводку.`),
    h("li", {}, "Голосовать можно через сутки после регистрации и переезда.")),
  ];
}

function render() {
  if (!S) return;
  drawUser();
  drawMap();
  for (const b of document.querySelectorAll("#tabs button")) b.classList.toggle("active", b.dataset.tab === tab);
  const panel = document.getElementById("panel");
  const content = tab === "me" ? panelMe() : tab === "world" ? panelWorld() : tab === "news" ?
    [h("h2", {}, "Вестник мира"), newsList(S.news)] : panelHelp();
  panel.replaceChildren(...content.filter(Boolean));
}

async function refresh() {
  try { S = await api("/api/state"); render(); } catch (e) { toast(e.message, true); }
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
