"use strict";

let S = null;          // последнее состояние с сервера
let tab = "me";
let selected = null;   // выбранная на карте страна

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
  toast._t = setTimeout(() => t.className = "hidden", 3500);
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
  } catch (e) { toast(e.message, true); }
}
const C = (id) => S.countries.find((c) => c.id === id);
const cn = (id) => { const c = C(id); return c ? `${c.emoji} ${c.name}` : "?"; };

// ---------------------------------------------------------------- map
function drawMap() {
  const svg = document.getElementById("map");
  svg.replaceChildren();
  const R = 26, W = Math.sqrt(3) * R, H = 1.5 * R;
  svg.setAttribute("viewBox", `0 0 ${W * (S.width + 0.5) + 4} ${H * (S.height - 1) + 2 * R + 4}`);
  const myC = S.me ? S.me.country : null;
  const tip = document.getElementById("tooltip");
  for (const p of S.provinces) {
    const cx = W * (p.col + (p.row % 2 ? 1 : 0.5)) + 2, cy = H * p.row + R + 2;
    const pts = [];
    for (let i = 0; i < 6; i++) {
      const a = Math.PI / 180 * (60 * i - 30);
      pts.push(`${(cx + R * Math.cos(a)).toFixed(1)},${(cy + R * Math.sin(a)).toFixed(1)}`);
    }
    const c = C(p.owner);
    const poly = s("polygon", { points: pts.join(" "), fill: c.color });
    if (p.owner === myC) poly.classList.add("mine");
    poly.addEventListener("mousemove", (e) => {
      const box = svg.parentElement.getBoundingClientRect();
      tip.textContent = `${p.capital ? "★ " : ""}${p.name} · ${c.emoji} ${c.name}`;
      tip.style.left = (e.clientX - box.left + 12) + "px";
      tip.style.top = (e.clientY - box.top + 12) + "px";
      tip.classList.remove("hidden");
    });
    poly.addEventListener("mouseleave", () => tip.classList.add("hidden"));
    poly.addEventListener("click", () => { selected = p.owner; tab = "world"; render(); });
    svg.append(poly);
    if (p.capital) {
      const t = s("text", { x: cx, y: cy + 5, "text-anchor": "middle" });
      t.textContent = c.emoji;
      svg.append(t);
    }
  }
  // линии фронта: середины общих рёбер окрашиваем в красный пунктир
  const at = new Map(S.provinces.map((p) => [`${p.col},${p.row}`, p]));
  const warSet = new Set(S.wars.flatMap((w) => [`${w.attacker}-${w.defender}`, `${w.defender}-${w.attacker}`]));
  for (const p of S.provinces) {
    const deltas = p.row % 2 === 0
      ? [[1, 0], [0, 1], [-1, 1]] : [[1, 0], [1, 1], [0, 1]];
    for (const [dc, dr] of deltas) {
      const q = at.get(`${p.col + dc},${p.row + dr}`);
      if (!q || q.owner === p.owner || !warSet.has(`${p.owner}-${q.owner}`)) continue;
      const x1 = W * (p.col + (p.row % 2 ? 1 : 0.5)) + 2, y1 = H * p.row + R + 2;
      const x2 = W * (q.col + (q.row % 2 ? 1 : 0.5)) + 2, y2 = H * q.row + R + 2;
      const mx = (x1 + x2) / 2, my = (y1 + y2) / 2, dx = (y2 - y1) / 2, dy = (x1 - x2) / 2;
      const k = R / Math.hypot(dx, dy) * 0.55;
      svg.append(s("line", { x1: mx - dx * k, y1: my - dy * k, x2: mx + dx * k, y2: my + dy * k,
        stroke: "#ff2d2d", "stroke-width": 4, "stroke-dasharray": "4 3" }));
    }
  }
  const legend = document.getElementById("legend");
  legend.replaceChildren(...S.countries.filter((c) => c.alive).map((c) => {
    const sw = h("span", { class: "sw" });
    sw.style.background = c.color;
    return h("span", {}, sw, `${c.emoji} ${c.name}`);
  }));
}

// ---------------------------------------------------------------- header
function drawUser() {
  const box = document.getElementById("userbox");
  document.getElementById("day").textContent = `· Бардакия, день ${S.day}`;
  if (S.me) {
    box.replaceChildren(h("div", { class: "row" },
      h("span", {}, `${S.me.name} · ${cn(S.me.country)}${S.me.is_ruler ? " · 👑" : ""}`),
      h("button", { class: "btn", onclick: () => act("/api/logout", {}, "Пока!") }, "Выйти")));
    return;
  }
  const u = h("input", { placeholder: "ник", autocomplete: "username", maxlength: 20 });
  const p = h("input", { placeholder: "пароль", type: "password", autocomplete: "current-password" });
  const sel = h("select", {}, h("option", { value: "" }, "страна: любая"),
    ...S.countries.filter((c) => c.alive).map((c) => h("option", { value: c.id }, `${c.emoji} ${c.name}`)));
  box.replaceChildren(h("div", { class: "row" }, u, p, sel,
    h("button", { class: "btn primary", onclick: () => act("/api/login",
      { username: u.value, password: p.value }, "С возвращением!") }, "Войти"),
    h("button", { class: "btn", onclick: () => act("/api/register", {
      username: u.value, password: p.value, country_id: sel.value ? Number(sel.value) : null,
    }, "Добро пожаловать в Бардакию!") }, "Стать гражданином")));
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
  return out.length ? h("div", { class: "row" }, ...out) : null;
}

function panelMe() {
  if (!S.me) {
    return [h("h2", {}, "Добро пожаловать в Бардакию"),
      h("p", {}, "Здесь восемь стран, и каждой правит тот, за кого проголосовали граждане. " +
        "Каждый день ты выбираешь, работать, служить или агитировать, а раз в несколько дней идут выборы."),
      h("p", { class: "muted" }, "Заведи ник и пароль сверху. Пароль храним только в виде хэша."),
      h("h3", {}, "Последние новости"), newsList(S.news.slice(0, 8))];
  }
  const me = S.me, c = C(me.country);
  const out = [
    h("h2", {}, `${c.emoji} ${c.name}`),
    c.motto ? h("div", { class: "muted" }, `«${c.motto}»`) : null,
    h("div", {}, `Правитель: ${c.ruler}${c.ruler_is_npc ? " (временно, пока нет выборов)" : ""}`),
    countryStats(c), relTags(c),
    h("h3", {}, "Смена на сегодня"),
  ];
  if (me.checked_in) {
    out.push(h("div", {}, `Ты отметился: ${S.duties[me.checked_in]}. Следующая смена после хода.`));
  } else {
    out.push(h("div", { class: "row" }, ...Object.entries(S.duties).map(([k, v]) =>
      h("button", { class: "btn", onclick: () => act("/api/checkin", { duty: k }, "Отметился!") }, v))));
    out.push(h("div", { class: "muted" },
      "Работа приносит золото, служба даёт солдат и силу на фронте, агитация поднимает счастье."));
  }

  // выборы
  const el = me.election;
  out.push(h("h3", {}, `Выборы (итоги на ходу дня ${el.closes_day})`));
  if (!el.candidates.length) out.push(h("div", { class: "muted" }, "Пока никто не выдвинулся. Если так и останется, правителя выберет лотерея."));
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
      `Голосовать и выдвигаться можно с ${new Date(me.vote_from * 1000).toLocaleString("ru")}. Так мы отсекаем мультиаккаунты.`));
  }

  // петиция
  if (!c.ruler_is_npc && !me.is_ruler) {
    out.push(h("h3", {}, "Революция"));
    out.push(h("div", { class: "row" },
      h("span", {}, `Подписей за свержение: ${me.petition.signatures}`),
      h("button", { class: "btn danger", disabled: me.petition.signed || !me.can_vote,
        onclick: () => act("/api/petition", {}, "Подпись поставлена. Режим трепещет") },
        me.petition.signed ? "Подписано" : "Подписать")));
    out.push(h("div", { class: "muted" }, "Нужно хотя бы 3 подписи и больше половины активных граждан."));
  }

  if (me.is_ruler) out.push(...panelRuler(c));

  out.push(h("h3", {}, "Эмиграция"));
  const sel = h("select", {}, ...S.countries.filter((x) => x.alive && x.id !== c.id)
    .map((x) => h("option", { value: x.id }, `${x.emoji} ${x.name}`)));
  out.push(h("div", { class: "row" }, sel, h("button", { class: "btn",
    onclick: () => confirm("Переехать? Право голоса вернётся только через сутки, а переезжать можно раз в 7 дней.") &&
      act("/api/emigrate", { target: Number(sel.value) }, "Чемодан, вокзал, новая родина") }, "Переехать")));
  return out;
}

function panelRuler(c) {
  const out = [h("h3", {}, "👑 Пульт правителя")];
  const tax = h("select", {}, ...S.tax_options.map((t) => h("option", { value: t, selected: t === c.tax }, `налог ${t}%`)));
  const mil = h("select", {}, ...S.military_options.map((t) => h("option", { value: t, selected: t === c.military }, `на армию ${t}%`)));
  const motto = h("input", { placeholder: "девиз страны", maxlength: 60, value: c.motto });
  out.push(h("div", { class: "row" }, tax, mil));
  out.push(h("div", { class: "row" }, motto, h("button", { class: "btn primary", onclick: () => act("/api/ruler/policy", {
    tax: Number(tax.value), military: Number(mil.value), motto: motto.value || null }, "Указ подписан") }, "Сохранить")));
  const dec = h("input", { placeholder: "указ дня, до 140 символов", maxlength: 140 });
  out.push(h("div", { class: "row" }, dec, h("button", { class: "btn",
    onclick: () => act("/api/ruler/decree", { text: dec.value }, "Указ опубликован") }, "Издать указ")));

  for (const p of S.me.proposals) {
    const what = p.kind === "peace" ? "мир" : "союз";
    out.push(h("div", { class: "cand" }, h("span", {}, `${cn(p.from_id)} предлагает ${what}`),
      h("button", { class: "btn primary", onclick: () => act(p.kind === "peace" ? "/api/ruler/peace" : "/api/ruler/alliance",
        { target: p.from_id }, "Договорились") }, "Принять")));
  }
  out.push(h("h3", {}, "Соседи"));
  for (const nid of c.neighbours) {
    const n = C(nid);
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
  if (selected) {
    const c = C(selected);
    out.push(h("h2", {}, `${c.emoji} ${c.name}${c.alive ? "" : " ☠️"}`),
      c.motto ? h("div", { class: "muted" }, `«${c.motto}»`) : null,
      h("div", {}, `Правитель: ${c.ruler}`), countryStats(c), relTags(c));
  }
  out.push(h("h3", {}, "Рейтинг держав"));
  const rows = [...S.countries].sort((a, b) => b.provinces - a.provinces || b.soldiers - a.soldiers);
  out.push(h("table", {}, h("tr", {}, h("th", {}, "Страна"), h("th", {}, "Пров."), h("th", {}, "Солд."), h("th", {}, "Граждан")),
    ...rows.map((c) => h("tr", { onclick: () => { selected = c.id; render(); } },
      h("td", {}, `${c.emoji} ${c.name}${c.alive ? "" : " ☠️"}`), h("td", {}, c.provinces), h("td", {}, c.soldiers), h("td", {}, c.citizens)))));
  return out;
}

function newsList(items) {
  return h("ul", { class: "news" }, ...items.map((n) => h("li", {}, h("span", { class: "d" }, `день ${n.day}`), n.text)));
}

function panelHelp() {
  return [h("h2", {}, "Как играть"), h("ul", {},
    h("li", {}, "Каждый день отмечайся на смене: работа даёт золото, служба даёт солдат, агитация поднимает счастье."),
    h("li", {}, `Раз в ${S.term_days} дня каждая страна выбирает правителя. Выдвинуться может любой гражданин с лозунгом.`),
    h("li", {}, "Если никто не проголосовал, правителя выбирает лотерея среди активных граждан. Если активных нет, правит Голубь Геннадий."),
    h("li", {}, "Правитель ставит налоги, бюджет армии, девиз, издаёт указы, объявляет войны соседям и заключает союзы."),
    h("li", {}, "Не нравится правитель? Подпишите петицию: 3 подписи и больше половины активных граждан свергают его."),
    h("li", {}, "Раз в день проходит ход: считается экономика, бои на фронтах и выборы. Победитель боя забирает пограничную провинцию."),
    h("li", {}, "Новости дня публикуются в Telegram-канале."),
    h("li", {}, "Один человек — один аккаунт. Новые граждане голосуют только через сутки.")),
  ];
}

function render() {
  if (!S) return;
  drawUser();
  drawMap();
  for (const b of document.querySelectorAll("#tabs button")) b.classList.toggle("active", b.dataset.tab === tab);
  const panel = document.getElementById("panel");
  const content = tab === "me" ? panelMe() : tab === "world" ? panelWorld() : tab === "news" ?
    [h("h2", {}, "Вестник Бардакии"), newsList(S.news)] : panelHelp();
  panel.replaceChildren(...content.filter(Boolean));
}

async function refresh() {
  try { S = await api("/api/state"); render(); } catch (e) { toast(e.message, true); }
}

for (const b of document.querySelectorAll("#tabs button")) {
  b.addEventListener("click", () => { tab = b.dataset.tab; render(); });
}
refresh();
setInterval(() => { if (!document.activeElement || document.activeElement.tagName !== "INPUT") refresh(); }, 30000);
