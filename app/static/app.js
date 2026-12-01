"use strict";

const CARD_MS = 9000;
const ANON_KEY = "wrapped.anonymous";

const $ = (sel, root = document) => root.querySelector(sel);
const frame = $("#frame");
const cardsEl = $("#cards");
const progressEl = $("#progress");
const tooltip = $("#tooltip");
const anonToggle = $("#anonToggle");

const state = { data: null, cards: [], idx: 0, paused: false, timer: null, startedAt: 0, remaining: CARD_MS };

// ------------------------------------------------------------------ formatting
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const int = (n) => Math.round(n).toLocaleString("en-US");
const pct = (x, digits = 0) => `${(x * 100).toFixed(digits)}%`;
function compact(n) {
  const units = [[1e12, "trillion"], [1e9, "billion"], [1e6, "million"], [1e3, "thousand"]];
  for (const [v, word] of units) if (n >= v) return { value: n / v, unit: word, digits: n / v < 10 ? 2 : n / v < 100 ? 1 : 0 };
  return { value: n, unit: "", digits: 0 };
}
function bytes(n) {
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  let i = 0;
  while (n >= 1000 && i < units.length - 1) { n /= 1000; i++; }
  return { value: n, unit: units[i], digits: n < 10 ? 1 : 0 };
}
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
function niceDate(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return `${MONTHS[m - 1]} ${d}`;
}
// Tooltip payload: plain strings, rendered with textContent (never parsed as HTML).
const tip = (title, ...lines) => ` data-tip="${esc(JSON.stringify([title, ...lines]))}"`;
const breakable = (s) => esc(s).replace(/([_.])/g, "$1<wbr>");
const hourLabel = (h) => `${String(h).padStart(2, "0")}:00`;
const plural = (n, word, many = word + "s") => `${int(n)} ${n === 1 ? word : many}`;

// Animated number: <span data-count=value data-digits=d>
const count = (value, digits = 0) => `<span data-count="${value}" data-digits="${digits}">${digits ? (0).toFixed(digits) : "0"}</span>`;
const countCompact = (n) => { const c = compact(n); return `${count(c.value, c.digits)}${c.unit ? `<small> ${c.unit}</small>` : ""}`; };

// ------------------------------------------------------------------ decorations
// Drawn into the card's spacer (the gap between headline and data), so they never sit behind numbers.
const svg = (body) => `<svg class="deco" viewBox="0 0 400 240" preserveAspectRatio="xMaxYMid meet" aria-hidden="true">${body}</svg>`;
const deco = {
  rings: (t) => svg(`<g class="spin" style="transform-origin:300px 120px">${[34, 58, 82, 106].map((r, i) =>
    `<circle cx="300" cy="120" r="${r}" fill="none" stroke="${i % 2 ? t.ink : t.accent}" stroke-width="${14 - i * 2}" stroke-dasharray="${i % 2 ? "28 14" : "none"}" opacity="${i % 2 ? 0.35 : 0.95}"/>`).join("")}</g>
    <circle class="float" cx="140" cy="170" r="14" fill="${t.accent}" style="--fx:18px;--fy:-24px"/>`),
  blobs: (t) => svg(`<circle class="float" cx="310" cy="128" r="96" fill="${t.accent}"/>
    <circle class="float" cx="178" cy="78" r="38" fill="${t.ink}" opacity=".14" style="--fx:-20px;--fy:24px"/>
    <circle class="float" cx="214" cy="196" r="16" fill="${t.ink}" opacity=".85" style="--fx:14px;--fy:-10px"/>`),
  stripes: (t) => svg(`<g class="float" style="--fx:-16px;--fy:0px;--fr:0deg">${[0, 1, 2, 3].map((i) =>
    `<rect x="${130 + i * 28}" y="${36 + i * 46}" width="300" height="30" rx="15" fill="${i % 2 ? t.ink : t.accent}" opacity="${i % 2 ? 0.16 : 0.95}"/>`).join("")}</g>`),
  dots: (t) => svg(Array.from({ length: 5 }, (_, r) => Array.from({ length: 7 }, (_, c) =>
    `<circle cx="${178 + c * 34}" cy="${52 + r * 34}" r="${4 + ((r + c) % 3) * 4}" fill="${t.accent}" opacity="${0.45 + ((r * c) % 5) / 9}"/>`).join("")).join("")),
  star: (t) => svg(`<g class="spin" style="transform-origin:300px 120px"><path d="M300 10 L322 98 L410 120 L322 142 L300 230 L278 142 L190 120 L278 98Z" fill="${t.accent}"/></g>
    <path class="float" d="M150 150 l7 24 24 7 -24 7 -7 24 -7 -24 -24 -7 24 -7z" fill="${t.ink}" opacity=".8"/>`),
  wave: (t) => svg(`<path class="float" style="--fx:-24px;--fy:0px;--fr:0deg" d="M60 150 C 130 90, 190 210, 260 150 S 390 90, 460 150" fill="none" stroke="${t.accent}" stroke-width="26" stroke-linecap="round"/>
    <path class="float" style="--fx:20px;--fy:0px;--fr:0deg" d="M100 200 C 170 150, 230 250, 300 200 S 420 150, 480 200" fill="none" stroke="${t.ink}" stroke-width="12" stroke-linecap="round" opacity=".22"/>`),
  half: (t) => svg(`<circle class="float" cx="312" cy="120" r="100" fill="${t.accent}" style="--fx:0px;--fy:8px;--fr:0deg"/><circle cx="312" cy="120" r="52" fill="${t.bg.startsWith("#") ? t.bg : "#000"}"/>
    <rect class="float" x="150" y="150" width="46" height="46" rx="12" fill="${t.ink}" opacity=".16" style="--fr:30deg"/>`),
};

// ------------------------------------------------------------------ themes
const T = {
  violet: { bg: "linear-gradient(160deg,#2a0e73 0%,#7b1fa2 55%,#e0407b 100%)", ink: "#ffffff", accent: "#c6f432", glow: "#9b3cc4", d: "rings" },
  lime: { bg: "#c6f432", ink: "#14120f", accent: "#5b2ee6", glow: "#a4d61e", d: "blobs" },
  cobalt: { bg: "#1f2bd6", ink: "#ffffff", accent: "#ff8ad8", glow: "#3341ff", d: "wave" },
  orange: { bg: "#ff5a2c", ink: "#16110e", accent: "#fff1b8", glow: "#ff6a3d", d: "half" },
  pink: { bg: "#ff9be0", ink: "#2b0b3d", accent: "#5b13a8", glow: "#ff7fd4", d: "dots" },
  forest: { bg: "#0d3b2c", ink: "#e9ffe0", accent: "#c6f432", glow: "#11704f", d: "stripes" },
  purple: { bg: "#4b1fb0", ink: "#ffffff", accent: "#ffd23f", glow: "#6a33e6", d: "star" },
  black: { bg: "#121212", ink: "#ffffff", accent: "#ff6b57", glow: "#ff6b57", d: "rings" },
  teal: { bg: "#13c2b3", ink: "#06211f", accent: "#ffffff", glow: "#13c2b3", d: "wave" },
  yellow: { bg: "#ffd93b", ink: "#17140b", accent: "#e5203a", glow: "#ffcf1f", d: "dots" },
  red: { bg: "#e5203a", ink: "#ffffff", accent: "#ffd93b", glow: "#ff2e4a", d: "stripes" },
  navy: { bg: "#0b1f4a", ink: "#e8f4ff", accent: "#4fe3ff", glow: "#1d4fb8", d: "half" },
  magenta: { bg: "#d6247a", ink: "#ffffff", accent: "#ffe45c", glow: "#ea2f8a", d: "star" },
  sky: { bg: "#8fd3ff", ink: "#0c1b2b", accent: "#ff4f87", glow: "#6cc4ff", d: "blobs" },
  ink: { bg: "linear-gradient(170deg,#101418 0%,#17202b 100%)", ink: "#f3f6f9", accent: "#7cf0b0", glow: "#1f7a58", d: "dots" },
  aurora: { bg: "linear-gradient(155deg,#15104a 0%,#2443c4 50%,#13c2b3 100%)", ink: "#ffffff", accent: "#c6f432", glow: "#2f6bd6", d: "wave" },
  wine: { bg: "#3b0a17", ink: "#ffe3ea", accent: "#ff5c8a", glow: "#8a1838", d: "rings" },
  noir: { bg: "#0a0a0a", ink: "#fafafa", accent: "#ffd93b", glow: "#4c4c4c", d: "star" },
  poster: { bg: "linear-gradient(165deg,#c6f432 0%,#5fe0c4 50%,#8fd3ff 100%)", ink: "#0e0e10", accent: "#4b1fb0", glow: "#5fe0c4", d: "blobs" },
};

// ------------------------------------------------------------------ cards
function barList(items, valueOf, labelOf, shownValue) {
  const max = Math.max(...items.map(valueOf), 1);
  return `<div class="bars">${items.map((it, i) => `
    <div class="bar-row in" style="--i:${i + 2}"${tip(labelOf(it), shownValue(it))}>
      <div class="meta"><b>${esc(labelOf(it))}</b><span>${esc(shownValue(it))}</span></div>
      <div class="bar-track"><div class="bar-fill" style="--w:${(valueOf(it) / max).toFixed(4)};--i:${i}"></div></div>
    </div>`).join("")}</div>`;
}

function rankList(items, nameOf, subOf, valOf, big = false) {
  return `<ol class="ranks ${big ? "big" : ""}">${items.map((it, i) => `
    <li class="in" style="--i:${i + 2}"><span class="n">${i + 1}</span>
      <div style="min-width:0"><div class="name">${esc(nameOf(it))}</div>${subOf ? `<div class="sub">${esc(subOf(it))}</div>` : ""}</div>
      <span class="val">${valOf ? esc(valOf(it)) : ""}</span></li>`).join("")}</ol>`;
}

const CARDS = [
  {
    id: "intro", theme: T.violet,
    render: (d) => `
      <p class="eyebrow in" style="--i:0">${esc(d.meta.org)} workspace</p>
      <h1 class="hero in" style="--i:1;font-size:clamp(56px,21cqi,120px)">${d.meta.year}<br><span class="accent">Wrapped</span></h1>
      <p class="lede in" style="--i:2">Every query, job and notebook from the whole workspace, wrapped up into one story. Plot twists included.</p>
      <div class="spacer"></div>
      <div class="in" style="--i:3"><button class="cta" data-action="next">Press play
        <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4l13 8-13 8z" fill="currentColor"/></svg></button></div>`,
  },
  {
    id: "glance", theme: T.lime,
    render: (d) => {
      const g = d.glance, b = bytes(g.bytes_read);
      return `
      <p class="eyebrow in" style="--i:0">Your year at a glance</p>
      <h2 class="title in" style="--i:1">We pressed Run</h2>
      <div class="hero in" style="--i:2">${count(g.queries)}<small>times</small></div>
      <div class="spacer"></div>
      <div class="stats">
        <div class="stat wide in" style="--i:3"><div class="l">rows read</div><div class="v">${countCompact(g.rows_read)}</div></div>
        <div class="stat in" style="--i:4"><div class="v">${count(b.value, b.digits)} ${b.unit}</div><div class="l">of data scanned</div></div>
        <div class="stat in" style="--i:5"><div class="v">${count(g.job_runs)}</div><div class="l">job runs</div></div>
        <div class="stat in" style="--i:6"><div class="v">${count(g.active_people)}</div><div class="l">people in the workspace</div></div>
        <div class="stat in" style="--i:7"><div class="v">${count(g.notebook_edits)}</div><div class="l">notebook edits</div></div>
      </div>
      <p class="foot in" style="--i:8">${niceDate(d.meta.from)} to ${niceDate(d.meta.to)}, ${d.meta.year}</p>`;
    },
  },
  {
    id: "monthly", theme: T.cobalt,
    render: (d) => {
      const m = d.monthly;
      if (!m.length) return null;
      const max = Math.max(...m.map((x) => x.queries));
      const top = m.find((x) => x.queries === max);
      return `
      <p class="eyebrow in" style="--i:0">Monthly listening</p>
      <h2 class="title in" style="--i:1">${MONTHS[Number(top.month.slice(5)) - 1]} was on heavy rotation</h2>
      <p class="lede in" style="--i:2"><b>${int(top.queries)}</b> queries in a single month.</p>
      <div class="spacer"></div>
      <div class="in" style="--i:3">
        <div class="months" role="img" aria-label="Queries per month">${m.map((x, i) => `
          <div class="month ${x === top ? "top" : ""}" style="--i:${i}"${tip(MONTHS[Number(x.month.slice(5)) - 1], `${int(x.queries)} queries`, `${int(x.people)} people active`)}>
            ${x === top ? `<span class="peak-label">${compactLabel(x.queries)}</span>` : ""}
            <div class="col" style="--h:${(x.queries / max).toFixed(4)}"></div><span>${esc(x.label[0])}</span></div>`).join("")}
        </div>
        <p class="chart-caption">Queries per month</p>
        <div class="people-row">${m.map((x) => `<span>${x.people}</span>`).join("")}</div>
        <p class="chart-caption">People active each month</p>
      </div>`;
    },
  },
  {
    id: "peak", theme: T.orange,
    render: (d) => {
      const p = d.peak;
      const max = Math.max(...p.grid.flat(), 1);
      const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
      const full = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
      let k = 0;
      const cells = p.grid.map((row, di) => `<span class="d">${days[di]}</span>` + row.map((n, h) => {
        const hot = full[di] === p.day && h === p.hour;
        return `<span class="c ${hot ? "hot" : ""}" style="--a:${n ? (0.12 + 0.88 * Math.sqrt(n / max)).toFixed(3) : 0.05};--i:${k++}"${tip(`${full[di]} ${hourLabel(h)}`, `${int(n)} queries`)}></span>`;
      }).join("")).join("");
      return `
      <p class="eyebrow in" style="--i:0">Peak listening time</p>
      <h2 class="title in" style="--i:1">${p.day}s at ${hourLabel(p.hour)}</h2>
      <p class="lede in" style="--i:2">That's when the workspace hums loudest. Weekends? Just <b>${pct(p.weekend_share, 1)}</b> of what people ran.</p>
      <div class="spacer"></div>
      <div class="heat in" style="--i:3" role="img" aria-label="Queries by weekday and hour">${cells}
        <span></span><span class="h">00</span><span class="h">06</span><span class="h">12</span><span class="h">18</span></div>
      <p class="foot in" style="--i:4">Queries people ran by hand, ${esc(d.meta.timezone)} time</p>`;
    },
  },
  {
    id: "genres", theme: T.pink,
    render: (d) => {
      const g = d.genres;
      if (!g.length) return null;
      return `
      <p class="eyebrow in" style="--i:0">Top genre</p>
      <div class="hero in" style="--i:1;font-size:clamp(54px,17cqi,92px)">${esc(g[0].label)}</div>
      <p class="lede in" style="--i:2"><b>${pct(g[0].share)}</b> of everything we ran. The rest of the playlist:</p>
      <div class="spacer"></div>
      ${barList(g, (x) => x.n, (x) => x.label, (x) => int(x.n))}`;
    },
  },
  {
    id: "listeners", theme: T.forest,
    render: (d) => {
      const l = d.listeners;
      if (!l.top.length) return null;
      return `
      <p class="eyebrow in" style="--i:0">Most loyal listeners</p>
      <h2 class="title in" style="--i:1">${int(l.people)} people tuned in. These never left.</h2>
      <div class="spacer"></div>
      ${rankList(l.top, (x) => x.name, null, (x) => `${x.active_days} days`, true)}
      <p class="foot in" style="--i:8">Days with hands-on activity in the workspace UI.${d.meta.anonymous ? " Names hidden." : ""}</p>`;
    },
  },
  {
    id: "artists", theme: T.purple,
    render: (d) => {
      const c = d.top_catalogs;
      if (!c.length) return null;
      return `
      <p class="eyebrow in" style="--i:0">Top artists</p>
      <h2 class="title in" style="--i:1">The catalogs everyone queued up</h2>
      <div class="spacer"></div>
      ${rankList(c, (x) => x.name, (x) => `${plural(x.reader_days, "listening day")}`, (x) => plural(x.readers, "listener"), true)}
      <p class="foot in" style="--i:8">Ranked by how many different people read from them in notebooks, queries and dashboards.</p>`;
    },
  },
  {
    id: "tracks", theme: T.black,
    render: (d) => {
      const t = d.top_tables;
      if (!t.length) return null;
      return `
      <p class="eyebrow in" style="--i:0">Top tracks</p>
      <h2 class="title in" style="--i:1">The tables we couldn't stop reading</h2>
      <div class="spacer"></div>
      ${rankList(t, (x) => x.name.split(".").pop(), (x) => [x.name.split(".").slice(0, -1).join("."), x.new ? `new in ${d.meta.year}` : ""].filter(Boolean).join(" · "), (x) => plural(x.readers, "reader"))}`;
    },
  },
  {
    id: "comeback", theme: T.teal,
    render: (d) => {
      const c = d.comeback;
      if (!c) return null;
      const parts = c.name.split(".");
      return `
      <p class="eyebrow in" style="--i:0">The comeback</p>
      <h2 class="title in" style="--i:1">An oldie but a goodie</h2>
      <div class="spacer"></div>
      <div class="track-card in" style="--i:2">
        ${parts.length > 1 ? `<div class="pill" style="justify-self:start">${esc(parts.slice(0, -1).join("."))}</div>` : ""}
        <div class="title" style="margin:0;overflow-wrap:anywhere;font-size:clamp(28px,8cqi,40px)">${breakable(parts[parts.length - 1])}</div>
      </div>
      <p class="lede in" style="--i:3;margin-top:18px">Created before ${d.meta.year}, and still read by <b>${plural(c.readers, "person", "people")}</b> on <b>${plural(c.reader_days, "different day")}</b>.</p>`;
    },
  },
  {
    id: "repeat", theme: T.yellow,
    render: (d) => {
      const r = d.on_repeat;
      if (!r) return null;
      return `
      <p class="eyebrow in" style="--i:0">On repeat</p>
      <h2 class="title in" style="--i:1">One query shape, played</h2>
      <div class="hero in" style="--i:2">${count(r.runs)}<small>times</small></div>
      <div class="spacer"></div>
      <div class="track-card in" style="--i:3">
        <div class="play-row"><div class="play-dot"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4l13 8-13 8z"/></svg></div>
          <div><b>${esc(r.app)}</b><div style="font-size:13px;opacity:.75">${plural(r.principals, "listener")}</div></div>
          <div class="eq" aria-hidden="true"><i></i><i></i><i></i><i></i></div></div>
        <div class="code">${esc(r.pattern)}</div>
      </div>
      <p class="foot in" style="--i:4">Values and literals stripped: it's the shape of the query, not the query.</p>`;
    },
  },
  {
    id: "breakout", theme: T.red,
    render: (d) => {
      const b = d.breakout;
      if (!b) return null;
      const max = Math.max(b.first_half, b.second_half);
      return `
      <p class="eyebrow in" style="--i:0">Breakout artist</p>
      <h2 class="title in" style="--i:1">${esc(b.app)}</h2>
      <div class="hero in" style="--i:2">${count(b.growth, 1)}<small>× growth</small></div>
      <p class="lede in" style="--i:3">From <b>${int(b.first_half)}</b> queries in the first half of the year to <b>${int(b.second_half)}</b> in the second.</p>
      <div class="spacer"></div>
      <div class="bars">
        <div class="bar-row in" style="--i:4"><div class="meta"><b>First half</b><span>${int(b.first_half)}</span></div>
          <div class="bar-track"><div class="bar-fill" style="--w:${(b.first_half / max).toFixed(4)};--i:0;background:var(--ink)"></div></div></div>
        <div class="bar-row in" style="--i:5"><div class="meta"><b>Second half</b><span>${int(b.second_half)}</span></div>
          <div class="bar-track"><div class="bar-fill" style="--w:1;--i:1;background:var(--accent)"></div></div></div>
      </div>`;
    },
  },
  {
    id: "longest", theme: T.navy,
    render: (d) => {
      const l = d.longest;
      if (!l) return null;
      return `
      <p class="eyebrow in" style="--i:0">Longest track</p>
      <div class="hero in" style="--i:1">${count(l.minutes, 1)}<small>minutes</small></div>
      <p class="lede in" style="--i:2">The longest successful query of the year: one <b>${esc(l.statement_type || "statement")}</b> from <b>${esc(l.app)}</b> on ${niceDate(l.day)}.${l.who ? ` Respect for the patience, <b>${esc(l.who)}</b>${l.who.endsWith(".") ? "" : "."}` : ""}</p>
      <div class="spacer"></div>
      <div class="track-card in" style="--i:3">
        <div class="play-row"><div class="play-dot"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4l13 8-13 8z"/></svg></div>
          <div style="flex:1"><div class="bar-track" style="height:6px"><div class="bar-fill" style="--w:.62;background:var(--accent)"></div></div>
          <div style="display:flex;justify-content:space-between;font-size:12px;margin-top:6px;opacity:.75"><span>0:00</span><span>${Math.floor(l.minutes)}:${String(Math.round((l.minutes % 1) * 60)).padStart(2, "0")}</span></div></div></div>
      </div>`;
    },
  },
  {
    id: "main-character", theme: T.magenta,
    render: (d) => {
      const m = d.main_character;
      if (!m) return null;
      return `
      <p class="eyebrow in" style="--i:0">Main character energy</p>
      <h2 class="title in" style="--i:1;overflow-wrap:anywhere">${breakable(m.name)}</h2>
      <div class="hero in" style="--i:2">${count(m.ok)}<small>wins</small></div>
      <p class="lede in" style="--i:3">The job with the most successful runs, at a <b>${pct(m.rate)}</b> success rate.</p>
      <div class="spacer"></div>
      <div class="stats in" style="--i:4">
        <div class="stat"><div class="v">${count(d.jobs.runs)}</div><div class="l">job runs in total</div></div>
        <div class="stat"><div class="v">${count(d.jobs.jobs)}</div><div class="l">different jobs</div></div>
      </div>`;
    },
  },
  {
    id: "releases", theme: T.sky,
    render: (d) => {
      const r = d.new_releases;
      if (!r.length) return null;
      return `
      <p class="eyebrow in" style="--i:0">New releases</p>
      <h2 class="title in" style="--i:1">Fresh drops this year</h2>
      <p class="lede in" style="--i:2">Everything we built from scratch in ${d.meta.year}.</p>
      <div class="spacer"></div>
      <div class="chips">${r.map((x, i) => `<div class="chip in ${i === 0 ? "lead" : ""}" style="--i:${i + 3}"><b>${count(x.n)}</b><span>${esc(x.label)}</span></div>`).join("")}</div>`;
    },
  },
  {
    id: "sound", theme: T.ink,
    render: (d) => {
      const s = d.sound.items;
      if (!s.length) return null;
      return `
      <p class="eyebrow in" style="--i:0">Your sound</p>
      <h2 class="title in" style="--i:1">Mostly ${esc(s[0].label)}</h2>
      <p class="lede in" style="--i:2">How the workspace's compute was spent, by product.</p>
      <div class="spacer"></div>
      ${barList(s, (x) => x.share, (x) => x.label, (x) => pct(x.share, 1))}
      <p class="foot in" style="--i:9">Share of DBUs. ${pct(d.sound.serverless_share)} of it ran on serverless.</p>`;
    },
  },
  {
    id: "ai", theme: T.aurora,
    render: (d) => {
      const a = d.ai;
      const tiles = [
        [a.assistant_interactions, "Assistant interactions"],
        [a.assistant_people, "people asked the Assistant"],
        [a.genie_messages, "questions asked to Genie"],
        [a.mlflow_runs, "MLflow runs logged"],
        [a.tokens, "model-serving tokens"],
      ].filter(([v]) => v > 0).slice(0, 4);
      if (!tiles.length) return null;
      return `
      <p class="eyebrow in" style="--i:0">The AI era</p>
      <h2 class="title in" style="--i:1">We talked to the machines</h2>
      <div class="hero in" style="--i:2">${count(a.assistant_days)}<small>days with AI</small></div>
      <div class="spacer"></div>
      <div class="stats">${tiles.map(([v, l], i) => `<div class="stat in" style="--i:${i + 3}"><div class="v">${v >= 100000 ? countCompact(v) : count(v)}</div><div class="l">${esc(l)}</div></div>`).join("")}</div>`;
    },
  },
  {
    id: "heartbreak", theme: T.wine,
    render: (d) => {
      const h = d.heartbreak;
      if (!h.items.length) return null;
      return `
      <p class="eyebrow in" style="--i:0">Top heartbreak hits</p>
      <h2 class="title in" style="--i:1">${int(h.failed)} queries didn't make it</h2>
      <p class="lede in" style="--i:2">A <b>${pct(h.rate, 1)}</b> failure rate. We've all been there. The chart toppers:</p>
      <div class="spacer"></div>
      ${rankList(h.items, (x) => x.label, (x) => x.code, (x) => int(x.n))}`;
    },
  },
  {
    id: "plot-twist", theme: T.noir,
    render: (d) => {
      const p = d.plot_twist;
      if (!p || !p.failed) return null;
      return `
      <p class="eyebrow in" style="--i:0">Plot twist of the year</p>
      <div class="hero in" style="--i:1;font-size:clamp(60px,20cqi,104px)">${niceDate(p.day).replace(" ", "<br>")}</div>
      <p class="lede in" style="--i:2"><b class="accent">${int(p.failed)}</b> failed queries in a single day. That's <b>${p.times_average}×</b> an average day.${p.top_error ? ` Prime suspect: <b>${esc(p.top_error)}</b>.` : ""}</p>
      <div class="spacer"></div>
      <div class="stats in" style="--i:3">
        <div class="stat"><div class="v">${count(p.total)}</div><div class="l">queries that day</div></div>
        <div class="stat"><div class="v">${pct(p.failed / p.total)}</div><div class="l">of them failed</div></div>
      </div>`;
    },
  },
  {
    id: "summary", theme: T.poster, final: true,
    render: (d) => {
      const g = d.glance;
      const cell = (k, x, wide = false) => x ? `<div class="cell in ${wide ? "wide" : ""}"><div class="k">${k}</div><div class="x">${x}</div></div>` : "";
      return `
      <p class="eyebrow in" style="--i:0">${esc(d.meta.org)} · Wrapped ${d.meta.year}</p>
      <div class="poster">
        ${cell("Queries", int(g.queries))}
        ${cell("Rows read", `${compactLabel(g.rows_read)}`)}
        ${cell("Top genre", esc(d.genres[0]?.label))}
        ${cell("Peak time", `${esc(d.peak.day.slice(0, 3))} ${hourLabel(d.peak.hour)}`)}
        ${d.listeners.top.length ? `<div class="cell in"><div class="k">Top listeners</div><ol>${d.listeners.top.slice(0, 5).map((x) => `<li>${esc(x.name)}</li>`).join("")}</ol></div>` : ""}
        ${d.top_tables.length ? `<div class="cell in"><div class="k">Top tracks</div><ol>${d.top_tables.slice(0, 5).map((x) => `<li>${esc(x.name.split(".").pop())}</li>`).join("")}</ol></div>` : ""}
        ${cell("Breakout artist", esc(d.breakout?.app), true)}
        ${cell("Main character", esc(d.main_character?.name), true)}
        ${cell("Plot twist", d.plot_twist ? `${niceDate(d.plot_twist.day)}, ${int(d.plot_twist.failed)} fails` : "", true)}
      </div>
      <div class="spacer"></div>
      <div class="in" style="display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap">
        <button class="cta" data-action="replay"><svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5V1L7 6l5 5V7a6 6 0 1 1-6 6H4a8 8 0 1 0 8-8z" fill="currentColor"/></svg>Replay</button>
        <span style="font-size:12px;font-weight:600;opacity:.8">See you in ${d.meta.year + 1}.</span>
      </div>`;
    },
  },
];

function compactLabel(n) {
  const c = compact(n);
  const short = { trillion: "T", billion: "B", million: "M", thousand: "K", "": "" }[c.unit];
  return `${c.value.toFixed(c.digits)}${short}`;
}

// ------------------------------------------------------------------ deck
function build(data) {
  state.data = data;
  const built = [];
  for (const card of CARDS) {
    const html = card.render(data);
    if (html) built.push({ ...card, html });
  }
  state.cards = built;
  cardsEl.innerHTML = built.map((c, i) => {
    const t = c.theme;
    return `<article class="card" data-i="${i}" aria-roledescription="slide" aria-label="${i + 1} of ${built.length}"
      style="--bg:${t.bg.startsWith("linear") ? t.bg.match(/#[0-9a-f]{6}/i)[0] : t.bg};--ink:${t.ink};--accent:${t.accent};background:${t.bg}">
      ${c.html.replace('<div class="spacer"></div>', `<div class="spacer">${deco[t.d](t)}</div>`)}</article>`;
  }).join("");
  progressEl.innerHTML = built.map(() => "<span><i></i></span>").join("");
  $("#brand").innerHTML = `<span class="org">${esc(data.meta.org)}</span>Wrapped ${data.meta.year}`;
  const sw = $("#anonSwitch");
  sw.classList.toggle("locked", !data.meta.names_allowed);
  anonToggle.disabled = !data.meta.names_allowed;
  anonToggle.checked = data.meta.anonymous;
  sw.title = data.meta.names_allowed ? "Hide everyone's names" : "Names are hidden for this workspace";
}

function show(i, { restart = true } = {}) {
  i = Math.max(0, Math.min(i, state.cards.length - 1));
  state.idx = i;
  const card = state.cards[i];
  const t = card.theme;
  cardsEl.querySelectorAll(".card").forEach((el, k) => el.classList.toggle("active", k === i));
  const el = cardsEl.children[i];
  frame.style.setProperty("--ink", t.ink);
  frame.style.setProperty("--bg", el.style.getPropertyValue("--bg"));
  document.body.style.setProperty("--glow", t.glow);
  $(".glow").style.setProperty("--glow", t.glow);
  [...progressEl.children].forEach((p, k) => {
    p.className = k < i ? "done" : "";
    if (k === i) { void p.offsetWidth; p.className = card.final ? "done" : "active"; }
  });
  $("#prevBtn").disabled = i === 0;
  $("#nextBtn").disabled = i === state.cards.length - 1;
  if (restart) animateCounters(el);
  schedule(card.final ? null : CARD_MS);
}

function schedule(ms) {
  clearTimeout(state.timer);
  state.timer = null;
  state.remaining = ms;
  if (ms == null || state.paused) return;
  state.startedAt = performance.now();
  state.timer = setTimeout(() => show(state.idx + 1), ms);
}

function setPaused(paused) {
  if (paused === state.paused) return;
  state.paused = paused;
  frame.classList.toggle("paused", paused);
  $("#pauseBtn").setAttribute("aria-label", paused ? "Play story" : "Pause story");
  if (paused) {
    if (state.timer) state.remaining -= performance.now() - state.startedAt;
    clearTimeout(state.timer);
    state.timer = null;
  } else if (state.remaining != null) {
    schedule(Math.max(state.remaining, 400));
  }
}

function animateCounters(root) {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  root.querySelectorAll("[data-count]").forEach((el) => {
    const target = Number(el.dataset.count);
    const digits = Number(el.dataset.digits || 0);
    const fmt = (v) => digits ? v.toFixed(digits) : Math.round(v).toLocaleString("en-US");
    if (reduce) { el.textContent = fmt(target); return; }
    const start = performance.now(), dur = 1400, delay = 250;
    const tick = (now) => {
      const p = Math.min(Math.max((now - start - delay) / dur, 0), 1);
      el.textContent = fmt(target * (1 - Math.pow(1 - p, 4)));
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
}

// ------------------------------------------------------------------ input
let down = null;
frame.addEventListener("pointerdown", (e) => {
  if (e.target.closest("button, label, .topbar")) return;
  down = { x: e.clientX, y: e.clientY, t: performance.now() };
});
frame.addEventListener("pointerup", (e) => {
  if (!down) return;
  const dx = e.clientX - down.x, dy = e.clientY - down.y;
  down = null;
  if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy)) return show(state.idx + (dx < 0 ? 1 : -1));
  if (Math.abs(dx) > 10 || Math.abs(dy) > 10) return;
  const rect = frame.getBoundingClientRect();
  show(state.idx + (e.clientX - rect.left < rect.width * 0.3 ? -1 : 1));
});
frame.addEventListener("click", (e) => {
  const action = e.target.closest("[data-action]")?.dataset.action;
  if (action === "next") show(state.idx + 1);
  if (action === "replay") show(0);
});
$("#prevBtn").addEventListener("click", () => show(state.idx - 1));
$("#nextBtn").addEventListener("click", () => show(state.idx + 1));
$("#pauseBtn").addEventListener("click", () => setPaused(!state.paused));
document.addEventListener("keydown", (e) => {
  if (!state.cards.length) return;
  if (e.key === "ArrowRight") show(state.idx + 1);
  else if (e.key === "ArrowLeft") show(state.idx - 1);
  else if (e.key === " " && !e.target.closest("button, input")) { e.preventDefault(); setPaused(!state.paused); }
});
document.addEventListener("visibilitychange", () => { if (document.hidden) setPaused(true); });

anonToggle.addEventListener("change", async () => {
  try { localStorage.setItem(ANON_KEY, anonToggle.checked ? "1" : "0"); } catch { /* storage can be unavailable */ }
  const idx = state.idx;
  const data = await fetchStory(anonToggle.checked);
  build(data);
  show(Math.min(idx, state.cards.length - 1));
});

// Tooltips: mouse only, so touch taps keep navigating.
frame.addEventListener("pointermove", (e) => {
  const target = e.pointerType === "mouse" && e.target.closest("[data-tip]");
  if (!target) { tooltip.hidden = true; return; }
  const [title, ...lines] = JSON.parse(target.dataset.tip);
  const b = document.createElement("b");
  b.textContent = title;
  tooltip.replaceChildren(b, ...lines.flatMap((line) => [document.createElement("br"), line]));
  tooltip.hidden = false;
  const w = tooltip.offsetWidth, h = tooltip.offsetHeight;
  tooltip.style.left = `${Math.min(e.clientX + 14, innerWidth - w - 8)}px`;
  tooltip.style.top = `${Math.max(e.clientY - h - 12, 8)}px`;
});
frame.addEventListener("pointerleave", () => { tooltip.hidden = true; });

// ------------------------------------------------------------------ loading
function showMessage(title, text, spinning) {
  progressEl.innerHTML = "";
  cardsEl.innerHTML = `<article class="card active loader" style="--ink:#fff">
    ${spinning ? '<div class="vinyl" aria-hidden="true"></div>' : ""}
    <div><h2 class="title" style="font-size:30px">${esc(title)}</h2><p class="lede" style="margin:0 auto">${esc(text)}</p></div></article>`;
}

async function fetchStory(anonymous) {
  for (;;) {
    const res = await fetch(`api/wrapped?anon=${anonymous ? 1 : 0}`, { cache: "no-store" });
    if (res.status === 200) return res.json();
    if (res.status !== 202) throw new Error((await res.json().catch(() => ({}))).message || `HTTP ${res.status}`);
    await new Promise((r) => setTimeout(r, 3000));
  }
}

async function start() {
  let anonymous = false;
  try { anonymous = localStorage.getItem(ANON_KEY) === "1"; } catch { /* storage can be unavailable */ }
  anonToggle.checked = anonymous;
  showMessage("Wrapping up the year…", "Crunching a year of workspace activity. This takes a moment the first time.", true);
  try {
    build(await fetchStory(anonymous));
    show(0);
  } catch (err) {
    showMessage("The record skipped", `We couldn't load the stats right now (${err.message}). Try again in a few minutes.`, false);
  }
}

start();
