/* YouTube Business Radar: one script for every page (roadmap sections 7.5 and 9).
   Each page sets <body data-page="...">. Data comes from data/*.json, written by
   scripts/build_site_data.py. Lists use {cols, rows}; videos point at channels by
   their row number in channels.json. */
"use strict";

const PAGE_SIZE = 100;
const BASIS = { c: "Channel norm", s: "Subs fallback", o: "Old catalogue" };
const BASIS_HELP = {
  c: "Compared with this channel's own videos of the same format",
  s: "Not enough channel history: views per 1,000 subscribers vs the niche",
  o: "No recent uploads: compared with 3x the channel's old catalogue",
};
const TAG = { T: "Trending", R: "Rising", E: "Evergreen", S: "Strong evergreen" };

const NAV = [
  ["trending", "index.html", "Trending", "trending"],
  ["rising", "rising.html", "Rising", "rising"],
  ["evergreen", "evergreen.html", "Evergreen", "evergreen"],
  ["strong", "strong-evergreen.html", "Strong evergreen", "strong_evergreen"],
  ["videos", "videos.html", "All videos", null],
  ["channels", "channels.html", "Channels", null],
  ["topics", "topics.html", "Topics", null],
];

// Columns: [key, header, cell(row) -> html, extra td class]
const COLS = {
  thumb: ["thumb", "", (r) => `<a href="${yt(r.id)}" target="_blank" rel="noopener"><img loading="lazy" alt="" src="https://i.ytimg.com/vi/${encodeURIComponent(r.id)}/mqdefault.jpg"></a>`, "thumb"],
  title: ["title", "Video", (r) => titleCell(r), "title l"],
  age: ["age", "Age", (r) => age(r.p), "m"],
  ageMo: ["age", "Age", (r) => ageMonths(r.p), "m"],
  views: ["views", "Views", (r) => num(r.v), "m"],
  g1: ["g1", "24 h gain", (r) => gain(r.g1), "m"],
  g7: ["g7", "7-day gain", (r) => gain(r.g7), "m"],
  vph: ["vph", "Views/hour", (r) => (r.vph == null ? dash() : num(r.vph)), "m"],
  o: ["o", "Outlier", (r) => outlier(r), "m"],
  b: ["b", "Basis", (r) => r.b ? `<span class="basis" title="${BASIS_HELP[r.b]}">${BASIS[r.b]}</span>` : dash(), "m"],
  weeks: ["weeks", "Weeks tagged", (r) => `${r.weeks ?? 0} of 4`, "m"],
  w: ["w", "Weekly scores (now, −1, −2, −3 wk)", (r) => weekly(r.w), "m"],
  fmt: ["f", "Format", (r) => (r.f === "S" ? "Short" : "Long"), "m"],
};

const PAGES = {
  trending: { file: "trending.json", h: "Trending", blurb: "New videos (0–7 days) getting views faster than their channel's usual pace for the same age and format. Needs 2× the norm and 1,000+ views in 24 h.",
    cols: ["thumb", "title", "age", "views", "g1", "vph", "o", "b"], gain: "g1" },
  rising: { file: "rising.json", h: "Rising", blurb: "Videos 8–90 days old gaining 2× or more of their channel's 7-day norm, with 1,000+ views in 7 days.",
    cols: ["thumb", "title", "age", "views", "g7", "g1", "o", "b"], gain: "g7" },
  evergreen: { file: "evergreen.json", h: "Evergreen", blurb: "Videos over 90 days old earning more this week than the channel's new uploads, with 1,000+ views in 7 days.",
    cols: ["thumb", "title", "ageMo", "views", "g7", "g1", "o", "weeks", "b"], gain: "g7" },
  strong: { file: "strong_evergreen.json", h: "Strong evergreen", blurb: "Evergreen in at least 3 of the last 4 weekly checks: old videos that keep winning. Starts once 28 days of data exist.",
    cols: ["thumb", "title", "ageMo", "views", "g7", "g1", "o", "w", "b"], gain: "g7", tie: true },
  videos: { file: "all_videos.json", h: "All videos", blurb: "Every tracked video. Near-misses are marked: within 80% of the score a tag needs, or a passing score held back by the 1,000-view floor.",
    cols: ["thumb", "title", "age", "views", "g1", "g7", "o"], gain: "g7", all: true },
};

let META = null, CHANNELS = [], CH_BY_ID = {};
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const yt = (id) => `https://www.youtube.com/watch?v=${encodeURIComponent(id)}`;
const dash = () => `<span class="dim">–</span>`;
const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
const num = (n) => (n == null ? dash() : compact.format(n));
const gain = (n) => (n == null ? dash() : (n > 0 ? "+" : "") + compact.format(n));
const nowSec = () => (META ? Date.parse(META.data_as_of) / 1000 : Date.now() / 1000);
const ageDays = (p) => (p == null ? null : (nowSec() - p) / 86400);

function age(p) {
  const d = ageDays(p);
  if (d == null) return dash();
  if (d < 1) return `${Math.max(1, Math.round(d * 24))} h`;
  if (d < 60) return `${Math.floor(d)} d`;
  if (d < 730) return `${Math.floor(d / 30.4)} mo`;
  return `${(d / 365).toFixed(1)} y`;
}
function ageMonths(p) {
  const d = ageDays(p);
  return d == null ? dash() : `${Math.floor(d / 30.4)} mo`;
}
function threshold(r) {
  return META.thresholds[{ T: "trending", R: "rising", E: "evergreen" }[bucketTag(r)]];
}
function outlier(r) {
  if (r.o == null) return dash();
  const need = threshold(r);
  const cls = r.o >= need ? "hot" : r.o >= 0.8 * need ? "ok" : "";
  return `<span class="x ${cls}">${r.o >= 100 ? Math.round(r.o) : r.o.toFixed(1)}×</span>`;
}
function weekly(w) {
  if (!w) return dash();
  const need = META.thresholds.evergreen;
  return w.map((x) => `<span class="wk ${x != null && x >= need ? "on" : ""}">${x == null ? "–" : x.toFixed(1)}</span>`).join("");
}
function titleCell(r) {
  const ch = CHANNELS[r.c] || {};
  let badge = "";
  if (r.tag) badge = `<span class="tag">${TAG[r.tag]}</span>`;
  else if (r.o != null && r.o >= threshold(r))   // ratio passes, but too few views for the tag
    badge = `<span class="tag near" title="The score passes, but the video has fewer than 1,000 views in the period the tag measures">under 1,000-view floor</span>`;
  else if (r.o != null && r.o >= 0.8 * threshold(r))
    badge = `<span class="tag near" title="Within 80% of the score this tag needs">near ${TAG[bucketTag(r)]}</span>`;
  return `<a href="${yt(r.id)}" target="_blank" rel="noopener" title="${esc(r.t)}">${esc(r.t)}</a>
    <div class="sub"><a href="videos.html?channel=${encodeURIComponent(ch.id || "")}">${esc(ch.name || "")}</a>${r.f === "S" ? '<span class="fmt">Short</span>' : ""}${badge}</div>`;
}
function bucketTag(r) {
  const t = META.thresholds, d = ageDays(r.p);
  // Same buckets as classify.py: whole days of age, 0-7 trending, 8-90 rising, 91+ evergreen.
  const days = Math.floor(d);
  return days <= t.trending_max_age_days ? "T" : days <= t.rising_max_age_days ? "R" : "E";
}

async function getJSON(name) {
  const res = await fetch(`data/${name}`, { cache: "no-cache" });
  if (!res.ok) throw new Error(`${name}: HTTP ${res.status}`);
  return res.json();
}
const objects = ({ cols, rows }) => rows.map((row) => Object.fromEntries(cols.map((c, i) => [c, row[i]])));

function header(active) {
  const asOf = META ? new Date(META.data_as_of).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" }) + " IST" : "…";
  const links = NAV.map(([key, href, label, countKey]) => {
    const n = countKey && META?.counts ? `<span class="n">${META.counts[countKey]}</span>` : "";
    return `<a href="${href}" class="${key === active ? "on" : ""}">${label}${n}</a>`;
  }).join("");
  return `<header><div class="wrap">
    <div class="top"><a class="brand" href="index.html">YouTube Business Radar</a>
      <span class="asof">Data as of ${asOf}${META ? ` · ${META.channels} channels · ${META.videos.toLocaleString("en-IN")} videos · ${META.snapshot_days} of 28 days of snapshots` : ""}</span></div>
    <nav>${links}</nav></div></header>`;
}

// ---------------------------------------------------------------- filters / URL state

function readState(defaults) {
  const q = new URLSearchParams(location.search);
  const s = { ...defaults };
  for (const k of Object.keys(defaults)) if (q.has(k)) s[k] = q.get(k);
  s.page = Math.max(1, parseInt(q.get("page") || "1", 10) || 1);
  return s;
}
function writeState(state, defaults) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(state)) if (k !== "page" && v !== "" && v !== defaults[k]) q.set(k, v);
  if (state.page > 1) q.set("page", state.page);
  history.replaceState(null, "", q.toString() ? `?${q}` : location.pathname);
}
const opt = (value, label, cur) => `<option value="${esc(value)}"${String(cur) === String(value) ? " selected" : ""}>${esc(label)}</option>`;
const uniq = (xs) => [...new Set(xs.filter(Boolean))].sort((a, b) => a.localeCompare(b));

const AGES = [["", "Any age"], ["0-7", "0–7 days"], ["8-30", "8–30 days"], ["31-90", "31–90 days"],
  ["91-365", "3–12 months"], ["366-1095", "1–3 years"], ["1096-", "Over 3 years"]];

function filterBar(state, { ages = true, basis = true, channel = true } = {}) {
  return `<div class="filters">
    <input type="search" id="f-q" placeholder="Search titles" value="${esc(state.q)}" aria-label="Search titles">
    <select id="f-niche" aria-label="Niche">${opt("", "All niches", state.niche)}${uniq(CHANNELS.map((c) => c.niche)).map((n) => opt(n, n, state.niche)).join("")}</select>
    <select id="f-lang" aria-label="Language">${opt("", "All languages", state.lang)}${uniq(CHANNELS.map((c) => c.lang)).map((n) => opt(n, n, state.lang)).join("")}</select>
    <select id="f-country" aria-label="Country">${opt("", "All countries", state.country)}${uniq(CHANNELS.map((c) => c.country)).map((n) => opt(n, n, state.country)).join("")}</select>
    <select id="f-format" aria-label="Format">${opt("", "Long + Shorts", state.format)}${opt("L", "Long videos", state.format)}${opt("S", "Shorts", state.format)}</select>
    ${channel ? `<select id="f-channel" aria-label="Channel">${opt("", "All channels", state.channel)}${[...CHANNELS].sort((a, b) => a.name.localeCompare(b.name)).map((c) => opt(c.id, c.name, state.channel)).join("")}</select>` : ""}
    ${ages ? `<select id="f-age" aria-label="Age">${AGES.map(([v, l]) => opt(v, l, state.age)).join("")}</select>` : ""}
    ${basis ? `<select id="f-basis" aria-label="Basis">${opt("", "Any basis", state.basis)}${Object.entries(BASIS).map(([k, l]) => opt(k, l, state.basis)).join("")}</select>` : ""}
    <button id="f-reset" type="button">Reset</button>
  </div>`;
}

function bindFilters(state, defaults, rerender) {
  const map = { q: "f-q", niche: "f-niche", lang: "f-lang", country: "f-country", format: "f-format",
    channel: "f-channel", age: "f-age", basis: "f-basis", sort: "f-sort" };
  let timer;
  for (const [key, id] of Object.entries(map)) {
    const el = document.getElementById(id);
    if (!el) continue;
    const apply = () => { state[key] = el.value; state.page = 1; writeState(state, defaults); rerender(); };
    el.addEventListener(el.tagName === "INPUT" ? "input" : "change", () => {
      clearTimeout(timer); timer = setTimeout(apply, el.tagName === "INPUT" ? 150 : 0);
    });
  }
  const reset = document.getElementById("f-reset");
  if (reset) reset.addEventListener("click", () => { location.href = location.pathname; });
}

function channelMatch(ch, s) {
  return (!s.niche || ch.niche === s.niche) && (!s.lang || ch.lang === s.lang) &&
    (!s.country || ch.country === s.country) && (!s.channel || ch.id === s.channel);
}

// ---------------------------------------------------------------- video list pages

const VIDEO_DEFAULTS = { q: "", niche: "", lang: "", country: "", format: "", channel: "", age: "", basis: "", sort: "o" };

async function videoPage(key) {
  const cfg = PAGES[key];
  const app = $("#app");
  app.innerHTML = header(key) + `<main class="wrap"><h1>${cfg.h}</h1><p class="blurb">${cfg.blurb}</p><p class="loading">Loading videos…</p></main>`;
  let rows;
  try { rows = objects(await getJSON(cfg.file)); }
  catch (e) { $("main").innerHTML = `<h1>${cfg.h}</h1><div class="empty">No data yet (${esc(e.message)}).</div>`; return; }
  const pageTag = { trending: "T", rising: "R", evergreen: "E", strong: "S" }[key];
  for (const r of rows) {
    if (pageTag && !r.tag) r.tag = pageTag;   // tag lists: every row has the page's tag
    r.tl = (r.t || "").toLowerCase();
    const ch = CHANNELS[r.c];
    const subs = ch && ch.subs ? ch.subs / 1000 : null;
    const g = r[cfg.gain] ?? r.g1 ?? null;
    r.per1k = subs && g != null ? g / subs : null;
    if (cfg.tie && r.w) {
      const ws = r.w.filter((x) => x != null);
      r.wavg = ws.length ? ws.reduce((a, b) => a + b, 0) / ws.length : 0;
    }
  }
  const state = readState(VIDEO_DEFAULTS);

  function draw() {
    const [lo, hi] = state.age ? state.age.split("-").map((x) => (x === "" ? Infinity : +x)) : [null, null];
    const q = state.q.trim().toLowerCase();
    const list = rows.filter((r) => {
      const ch = CHANNELS[r.c];
      if (!ch || !channelMatch(ch, state)) return false;
      if (state.format && r.f !== state.format) return false;
      if (state.basis && r.b !== state.basis) return false;
      if (lo != null) { const d = Math.floor(ageDays(r.p)); if (d < lo || d > hi) return false; }
      if (q && !r.tl.includes(q)) return false;
      return true;
    });
    const key = { o: "o", g1: "g1", g7: "g7", per1k: "per1k", views: "v" }[state.sort] || "o";
    list.sort((a, b) => {
      const x = a[key], y = b[key];
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      return y - x || (cfg.tie ? (b.wavg || 0) - (a.wavg || 0) : 0);
    });
    const pages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
    state.page = Math.min(state.page, pages);
    const slice = list.slice((state.page - 1) * PAGE_SIZE, state.page * PAGE_SIZE);
    const cols = cfg.cols.map((c) => COLS[c]);
    const body = slice.map((r) => `<tr>${cols.map(([k, , cell, cls]) => {
      const html = cell(r);
      return `<td class="${cls}" data-k="${COLS_LABEL[k] || ""}">${html}</td>`;
    }).join("")}</tr>`).join("");
    $("#results").innerHTML = list.length
      ? `<table class="tbl"><thead><tr>${cols.map(([k, h, , cls]) => `<th class="${cls.includes("l") || cls === "thumb" ? "l" : ""}">${h}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table>
         ${pages > 1 ? `<div class="pager"><button id="pg-prev" ${state.page <= 1 ? "disabled" : ""}>← Prev</button> Page ${state.page} of ${pages.toLocaleString("en-IN")} <button id="pg-next" ${state.page >= pages ? "disabled" : ""}>Next →</button></div>` : ""}`
      : `<div class="empty">${rows.length ? "No videos match these filters." : emptyText(key)}</div>`;
    $("#count").textContent = `${list.length.toLocaleString("en-IN")} of ${rows.length.toLocaleString("en-IN")} videos`;
    const go = (d) => { state.page += d; writeState(state, VIDEO_DEFAULTS); draw(); window.scrollTo({ top: 0 }); };
    $("#pg-prev")?.addEventListener("click", () => go(-1));
    $("#pg-next")?.addEventListener("click", () => go(1));
  }

  $("main").innerHTML = `<h1>${cfg.h}</h1><p class="blurb">${cfg.blurb}</p>${filterBar(state)}
    <div class="bar"><span id="count"></span>
      <label>Sort by <select id="f-sort">
        ${opt("o", "Outlier score", state.sort)}${opt("g1", "Gain, 24 h", state.sort)}${opt("g7", "Gain, 7 days", state.sort)}
        ${opt("per1k", "Gain per 1,000 subscribers", state.sort)}${cfg.all ? opt("views", "Total views", state.sort) : ""}
      </select></label></div>
    <div id="results"></div>
    <p class="note">Outlier = this video's measure ÷ its channel's norm for the same age and format. Raw gains are shown beside every ratio.</p>`;
  bindFilters(state, VIDEO_DEFAULTS, draw);
  draw();
}

const COLS_LABEL = { age: "Age", views: "Views", g1: "24 h", g7: "7 d", vph: "VPH", o: "Outlier", b: "", weeks: "Weeks", w: "Weekly", f: "" };

function emptyText(key) {
  const days = META?.snapshot_days ?? 0;
  if (key === "trending") return "No videos are trending today.";
  if (key === "strong") return `Strong evergreen needs 28 days of snapshots (${days} so far).`;
  if (days < 8) return `Needs 7 days of snapshots (${days} so far). This list fills in from day 8.`;
  return "No videos have this tag today.";
}

// ---------------------------------------------------------------- channels page

const CH_DEFAULTS = { q: "", niche: "", lang: "", country: "", sort: "tagged" };

function channelsPage() {
  const state = readState(CH_DEFAULTS);
  $("#app").innerHTML = header("channels") + `<main class="wrap"><h1>Channels</h1>
    <p class="blurb">All tracked channels. Tag counts are for today. Click a channel's "Videos" link to see its videos sorted by outlier score.</p>
    <div class="filters">
      <input type="search" id="f-q" placeholder="Search channels" value="${esc(state.q)}" aria-label="Search channels">
      <select id="f-niche" aria-label="Niche">${opt("", "All niches", state.niche)}${uniq(CHANNELS.map((c) => c.niche)).map((n) => opt(n, n, state.niche)).join("")}</select>
      <select id="f-lang" aria-label="Language">${opt("", "All languages", state.lang)}${uniq(CHANNELS.map((c) => c.lang)).map((n) => opt(n, n, state.lang)).join("")}</select>
      <select id="f-country" aria-label="Country">${opt("", "All countries", state.country)}${uniq(CHANNELS.map((c) => c.country)).map((n) => opt(n, n, state.country)).join("")}</select>
      <button id="f-reset" type="button">Reset</button>
    </div>
    <div class="bar"><span id="count"></span><label>Sort by <select id="f-sort">
      ${opt("tagged", "Tagged videos", state.sort)}${opt("subs", "Subscribers", state.sort)}${opt("subs_7d", "Subscriber change, 7 days", state.sort)}
      ${opt("uploads_30d", "Uploads, 30 days", state.sort)}${opt("last_upload", "Last upload", state.sort)}${opt("name", "Name", state.sort)}
    </select></label></div>
    <div id="results"></div></main>`;

  function draw() {
    const q = state.q.trim().toLowerCase();
    const list = CHANNELS.filter((c) => channelMatch(c, state) &&
      (!q || c.name.toLowerCase().includes(q) || (c.handle || "").toLowerCase().includes(q)));
    for (const c of list) c.tagged = c.T + c.R + c.E;
    list.sort((a, b) => state.sort === "name" ? a.name.localeCompare(b.name)
      : (b[state.sort] ?? -Infinity) - (a[state.sort] ?? -Infinity) || b.subs - a.subs);
    $("#count").textContent = `${list.length} of ${CHANNELS.length} channels`;
    const tc = (n, cls = "") => n ? `<span class="x ${cls}">${n}</span>` : dash();
    $("#results").innerHTML = list.length ? `<table class="tbl"><thead><tr>
        <th class="l"></th><th class="l">Channel</th><th>Subscribers</th><th>7-day change</th><th>Videos</th><th>Uploads, 30 d</th><th>Last upload</th>
        <th title="Trending">Trend.</th><th title="Rising">Rising</th><th title="Evergreen">Everg.</th><th title="Strong evergreen">Strong</th><th title="Paid-promotion videos">Promoted</th></tr></thead><tbody>
      ${list.map((c) => `<tr>
        <td class="thumb">${c.thumb ? `<img loading="lazy" alt="" src="${esc(c.thumb)}" style="width:44px;aspect-ratio:1;border-radius:50%">` : ""}</td>
        <td class="l"><a href="https://www.youtube.com/${c.handle ? "@" + encodeURIComponent(c.handle) : "channel/" + encodeURIComponent(c.id)}" target="_blank" rel="noopener"><b>${esc(c.name)}</b></a>
          <div class="sub">${esc(c.niche)} · ${esc(c.lang)}${c.country ? " · " + esc(c.country) : ""} · <a href="videos.html?channel=${encodeURIComponent(c.id)}">Videos →</a></div></td>
        <td class="m" data-k="Subs">${num(c.subs)}</td>
        <td class="m${c.subs_7d == null ? " blank" : ""}" data-k="7 d">${c.subs_7d == null ? dash() : gain(c.subs_7d)}</td>
        <td class="m" data-k="Videos">${num(c.videos)}</td>
        <td class="m" data-k="30 d uploads">${c.uploads_30d}</td>
        <td class="m" data-k="Last">${c.last_upload ? age(c.last_upload) + " ago" : dash()}</td>
        <td class="m${c.T ? "" : " blank"}" data-k="Trending">${tc(c.T, "hot")}</td>
        <td class="m${c.R ? "" : " blank"}" data-k="Rising">${tc(c.R, "hot")}</td>
        <td class="m${c.E ? "" : " blank"}" data-k="Evergreen">${tc(c.E, "ok")}</td>
        <td class="m${c.S ? "" : " blank"}" data-k="Strong">${tc(c.S, "ok")}</td>
        <td class="m${c.P ? "" : " blank"}" data-k="Promoted">${num(c.P)}</td></tr>`).join("")}
      </tbody></table>` : `<div class="empty">No channels match these filters.</div>`;
  }
  bindFilters(state, CH_DEFAULTS, draw);
  draw();
}

// ---------------------------------------------------------------- topics page

async function topicsPage() {
  $("#app").innerHTML = header("topics") + `<main class="wrap"><h1>Topics</h1>
    <p class="blurb">Subjects that keep winning across channels, from the latest manual topic session in Claude Code. Not computed automatically.</p>
    <div id="results"><p class="loading">Loading…</p></div></main>`;
  let data = null;
  try { data = await getJSON("topics.json"); } catch { /* no session yet */ }
  const box = $("#results");
  if (!data || !Array.isArray(data.topics) || !data.topics.length) {
    box.innerHTML = `<div class="empty">No topic session yet. Topics appear here after the first manual session (roadmap section 10).</div>`;
    return;
  }
  const ageDaysTopics = (Date.now() - Date.parse(data.generated_at)) / 86400000;
  if (ageDaysTopics > 30) {
    box.innerHTML = `<div class="empty">The last topic session is over 30 days old, so it is hidden. Run a new session to refresh it.</div>`;
    return;
  }
  const titles = {};
  for (const f of ["trending.json", "rising.json", "evergreen.json", "strong_evergreen.json"]) {
    try { for (const r of objects(await getJSON(f))) titles[r.id] = r.t; } catch { /* ignore */ }
  }
  const when = (s) => s ? new Date(s).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" }) + " IST" : "–";
  box.innerHTML = `<p class="note" style="margin-top:0">Session run ${when(data.generated_at)}, from data as of ${when(data.source_data_as_of)}.</p>
    <div class="topics">${data.topics.map((t) => `<div class="card">
      <h3>${esc(t.topic)}</h3><div class="sub">${esc(TAG[{ trending: "T", rising: "R", evergreen: "E", strong_evergreen: "S" }[t.signal]] || t.signal || "")} · ${t.channels ?? "?"} channels${t.total_gain_7d != null ? ` · ${gain(t.total_gain_7d)} views in 7 days` : ""}</div>
      ${t.summary ? `<p style="margin:8px 0 0">${esc(t.summary)}</p>` : ""}
      <div class="chips">${Object.entries(t.counts || {}).filter(([, n]) => n).map(([k, n]) => `<span class="chip">${esc(k.replace("_", " "))} ${n}</span>`).join("")}${(t.languages || []).map((l) => `<span class="chip">${esc(l)}</span>`).join("")}</div>
      ${(t.videos || []).length ? `<ul>${t.videos.slice(0, 8).map((id) => `<li><a href="${yt(id)}" target="_blank" rel="noopener">${esc(titles[id] || id)}</a></li>`).join("")}${t.videos.length > 8 ? `<li class="dim">and ${t.videos.length - 8} more</li>` : ""}</ul>` : ""}
    </div>`).join("")}</div>`;
}

// ---------------------------------------------------------------- start

async function render() {
  const page = document.body.dataset.page;
  if (page === "channels") return channelsPage();
  if (page === "topics") return topicsPage();
  return videoPage(page);
}

(async () => {
  try {
    const [meta, ch] = await Promise.all([getJSON("meta.json"), getJSON("channels.json")]);
    META = meta;
    CHANNELS = objects(ch);
    CHANNELS.forEach((c) => (CH_BY_ID[c.id] = c));
  } catch (e) {
    $("#app").innerHTML = header(document.body.dataset.page) +
      `<main class="wrap"><div class="empty">Could not load the site data (${esc(e.message)}). The daily run may not have finished yet.</div></main>`;
    return;
  }
  render();
})();
