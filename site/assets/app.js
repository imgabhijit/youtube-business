/* YouTube Business Radar: one script for every page (roadmap sections 7.5 and 9).
   Each page sets <body data-page="...">. Data comes from data/*.json, written by
   scripts/build_site_data.py. Lists use {cols, rows}; videos point at channels by
   their row number in channels.json. */
"use strict";

// Theme: "auto" follows the system, or the reader picks light or dark (kept in localStorage).
const THEMES = { auto: "Auto", light: "Light", dark: "Dark" };
function applyTheme(t) {
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
}
const savedTheme = () => { try { return localStorage.getItem("theme") || "auto"; } catch { return "auto"; } };
let theme = new URLSearchParams(location.search).get("theme") || savedTheme();   // ?theme=light for one page
if (!THEMES[theme]) theme = "auto";
applyTheme(theme);
document.addEventListener("click", (e) => {
  const b = e.target.closest("button.theme");
  if (!b) return;
  const order = Object.keys(THEMES);
  const next = order[(order.indexOf(theme) + 1) % order.length];
  theme = next;
  try { localStorage.setItem("theme", next); } catch { /* private mode: this page only */ }
  applyTheme(next);
  for (const x of document.querySelectorAll("button.theme")) x.textContent = `Theme: ${THEMES[next]}`;
  if (document.body.dataset.page === "video") render();   // the chart takes its colours when drawn
});

const PAGE_SIZE = 100;
const TAG = { T: "Trending", R: "Rising", E: "Evergreen", S: "Strong evergreen" };
const FMT_NAME = { L: "Long videos", S: "Shorts" };
// Long and Shorts are scored apart and shown apart: every list has a Long / Shorts switch
// (default Long). The choice travels in the URL (?format=S) and through the menu links.
let FMT = new URLSearchParams(location.search).get(document.body.dataset.page === "channel" ? "vf" : "format") === "S" ? "S" : "L";

const NAV = [
  ["trending", "index.html", "Trending", "trending"],
  ["rising", "rising.html", "Rising", "rising"],
  ["evergreen", "evergreen.html", "Evergreen", "evergreen"],
  ["strong", "strong-evergreen.html", "Strong evergreen", "strong_evergreen"],
  ["movers", "movers.html", "Movers", "movers"],
  ["promoted", "promoted.html", "Promoted", "promoted"],
  ["links", "links.html", "Links", null],
  ["videos", "videos.html", "All videos", null],
  ["channels", "channels.html", "Channels", null],
  ["topics", "topics.html", "Topics", null],
];
// Pages whose links carry the Long / Shorts choice.
const FMT_PAGES = new Set(["trending", "rising", "evergreen", "strong", "movers", "promoted", "videos"]);

// Movers: the gain windows (days) and their names.
const WINDOWS = [["1", "24 h"], ["2", "48 h"], ["3", "72 h"], ["7", "1 week"], ["14", "2 weeks"], ["28", "4 weeks"]];
const winName = (w) => (WINDOWS.find(([k]) => k === String(w)) || WINDOWS[0])[1];

// Columns: [key, header, cell(row) -> html, extra td class, tooltip]
const COLS = {
  thumb: ["thumb", "", (r) => `<a href="${yt(r.id)}" target="_blank" rel="noopener"><img loading="lazy" alt="" src="https://i.ytimg.com/vi/${encodeURIComponent(r.id)}/mqdefault.jpg"></a>`, "thumb"],
  title: ["title", "Video", (r) => titleCell(r), "title l"],
  age: ["age", "Age", (r) => age(r.p), "m"],
  ageMo: ["age", "Age", (r) => ageMonths(r.p), "m"],
  views: ["views", "Views", (r) => num(r.v), "m"],
  n: ["n", "Normal", (r) => num(r.n), "m", "The channel's normal: median views of the 10 uploads before this one, same format"],
  g1: ["g1", "24 h gain", (r) => gain(r.g1), "m"],
  g7: ["g7", "7-day gain", (r) => gain(r.g7), "m"],
  rec: ["rec", "Views from last 7 d", (r) => recentShare(r), "m", "Share of all its views gained in the last 7 days: Rising needs 10% or more (still gaining)"],
  vph: ["vph", "Views/hour", (r) => (r.vph == null ? dash() : num(r.vph)), "m"],
  o: ["o", "Outlier", (r) => outlier(r), "m", "Views ÷ expected views. Expected = the channel's normal (10 uploads before it) × the age shape for videos under 28 days"],
  x7: ["x7", "Week vs new uploads", (r) => xNew(r.x7, META.thresholds.evergreen), "m", "Views gained in the last 7 days ÷ the median 7-day gain of the channel's uploads aged 8–90 days (same format). Evergreen needs 3×"],
  weeks: ["weeks", "Weeks tagged", (r) => `${r.weeks ?? 0} of 4`, "m"],
  w: ["w", "Weekly vs new (now, −1, −2, −3 wk)", (r) => weekly(r.w), "m"],
  mg: ["mg", "Views gained", (r) => gain(r.mg), "m", "Views gained in the chosen window"],
  mx: ["mx", "vs new uploads", (r) => xNew(r.mx, 1), "m", "Views gained in the window ÷ the median gain over the same window of the channel's uploads aged 8–90 days (same format)"],
  sh: ["sh", "Share of channel's day", (r) => (r.sh24 == null ? dash() : `${Math.round(r.sh24 * 100)}%`), "m", "Its part of all the views the channel gained in the last 24 h"],
  d7: ["d7", "Days beating new (7)", (r) => daysCell(r.d7, META.thresholds.daily_beat_min), "m"],
  d28: ["d28", "Days beating new (28)", (r) => daysCell(r.d28, META.thresholds.strong_beat_min), "m"],
  link: ["link", "Promotion link", (r) => linkCell(r.link, r.dom) + (r.lt ? `<div>${typeBadge(r.lt, r.short)}</div>` : ""), "m link"],
};

const PAGES = {
  trending: { file: "trending.json", h: "Trending", blurb: "New videos (0–7 days old) doing at least 2× better than their channel's normal. Normal = the median views of the 10 uploads just before it, same format. Young videos are judged at their age: a 2-day-old video is expected to have only part of the normal so far (the age shape, learned every day from all channels). Outlier = views ÷ expected. {TRENDING_MIN}.",
    cols: ["thumb", "title", "age", "views", "n", "o", "g1", "vph"] },
  rising: { file: "rising.json", h: "Rising", blurb: "Videos 8–90 days old that are 2× or more their channel's normal (views ÷ expected, same rule as Trending) and still gaining: at least 10% of their views came in the last 7 days. 50+ views in 7 days needed.",
    cols: ["thumb", "title", "age", "views", "n", "o", "g7", "rec"] },
  evergreen: { file: "evergreen.json", h: "Evergreen", blurb: "Hidden gems: videos over 90 days old gaining at least 3× as many views this week as the channel's new uploads (8–90 days old, same format), and steady: they beat the new uploads on at least 4 of the last 7 days, day by day. A single spike day does not count. 100+ views in 7 days needed.",
    cols: ["thumb", "title", "ageMo", "views", "g7", "x7", "d7", "o"], sort: "x7" },
  strong: { file: "strong_evergreen.json", h: "Strong evergreen", blurb: "Evergreen today, and beat the channel's new uploads on at least 20 of the last 28 days (21+ of those days must be known; a missed daily run counts as unknown). Old videos that keep winning all month.",
    cols: ["thumb", "title", "ageMo", "views", "g7", "x7", "d28", "w"], sort: "x7", tie: true },
  movers: { file: "movers.json", h: "Movers", blurb: "Videos of any age by the views they gained in a window: 24 h, 48 h, 72 h, 1, 2 or 4 weeks (snapshots are kept 29 days). “vs new uploads” = the gain ÷ the median gain over the same window of the channel's uploads aged 8–90 days, same format; for example 200 ÷ 100 = 2×. Old beating new = over 90 days old and 1× or more. Listed when it gained 100+ views a day in any window.",
    cols: ["thumb", "title", "age", "views", "mg", "mx", "o", "sh"], movers: true, sort: "mg" },
  promoted: { file: "promoted.json", h: "Promoted", blurb: "Videos whose creator declared paid promotion, with the description link most likely to be the promotion (a sponsor link first, then affiliate, short link, booking, own product). Creators who don't tick the box are not listed. The summary shows which sites appear most, across how many channels; the Links page has every link.",
    cols: ["thumb", "title", "age", "views", "n", "o", "g7", "link"], promoted: true, sort: "p" },
  videos: { file: "all_videos.json", h: "All videos", blurb: "Every tracked video with its outlier score (views ÷ expected; expected = the median views of the 10 uploads before it × the age shape under 28 days). Near-misses are marked: within 80% of the score a tag needs.",
    cols: ["thumb", "title", "age", "views", "n", "o", "g1", "g7"], all: true },
};

let META = null, CHANNELS = [], CH_BY_ID = {};
const $ = (s, el = document) => el.querySelector(s);

// Page and tab descriptions (p.blurb) stay folded behind a small (i) button: in the
// heading just above, else on their own line. #iblurb is a live count, always shown.
const BLURB_OF = new WeakMap();
function foldBlurbs() {
  document.querySelectorAll("p.blurb:not([data-fold]):not(#iblurb)").forEach((p) => {
    p.dataset.fold = "";
    const b = document.createElement("button");
    b.type = "button";
    b.className = "info";
    b.setAttribute("aria-expanded", "false");
    b.title = "What is this?";
    const h = p.previousElementSibling;
    b.setAttribute("aria-label", "What is this?");
    if (h && /^H[12]$/.test(h.tagName)) h.append(" ", b);
    else { b.classList.add("solo"); b.textContent = "About this list"; p.before(b); }
    BLURB_OF.set(b, p);
  });
}
new MutationObserver(foldBlurbs).observe(document.documentElement, { childList: true, subtree: true });
document.addEventListener("click", (e) => {
  const b = e.target.closest("button.info");
  const p = b && BLURB_OF.get(b);
  if (!p) return;
  const open = p.classList.toggle("open");
  b.setAttribute("aria-expanded", String(open));
});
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
const fx = (x) => (x >= 100 ? Math.round(x).toLocaleString("en-IN") : x.toFixed(1)) + "×";
function outlier(r) {
  if (r.o == null) return dash();
  const need = META.thresholds.trending;
  const cls = r.o >= need ? "hot" : r.o >= 0.8 * need ? "ok" : "";
  const how = r.n != null ? `${num0(r.v)} views ÷ expected ${num0(r.n * (r.sh ?? 1))} (normal ${num0(r.n)}${r.sh != null && r.sh < 1 ? ` × age shape ${r.sh}` : ""})` : "";
  return `<span class="x ${cls}"${how ? ` title="${esc(how)}"` : ""}>${fx(r.o)}</span>`;
}
const num0 = (n) => (n == null ? "–" : Math.round(n).toLocaleString("en-IN"));
function recentShare(r) {
  if (r.g7 == null || !r.v) return dash();
  const s = r.g7 / r.v;
  return `<span class="x ${s >= META.thresholds.rising_recent_share ? "ok" : ""}">${Math.round(s * 100)}%</span>`;
}
function weekly(w) {
  if (!w) return dash();
  const need = META.thresholds.evergreen;
  return w.map((x) => `<span class="wk ${x != null && x >= need ? "on" : ""}">${x == null ? "–" : x.toFixed(1)}</span>`).join("");
}
function xNew(x, need = 1) {
  if (x == null) return dash();
  return `<span class="x ${x >= need ? "hot" : x >= 1 ? "ok" : ""}">${fx(x)}</span>`;
}
function daysCell(d, need) {
  if (!d || d[1] == null) return dash();
  const [beat, known] = d;
  return `<span class="x ${beat >= need ? "hot" : ""}" title="Beat the channel's new uploads on ${beat} of ${known} days with data">${beat}/${known}</span>`;
}
// The tag a video of this age could get, and how close it is: [tag, score, need] or null.
function nearness(r) {
  const t = META.thresholds, b = bucketTag(r);
  if (b === "E") return r.x7 == null ? null : ["E", r.x7, t.evergreen];
  return r.o == null ? null : [b, r.o, b === "T" ? t.trending : t.rising];
}
function titleCell(r) {
  const ch = CHANNELS[r.c] || {};
  let badge = "";
  const nr = nearness(r);
  if (r.tag) badge = `<span class="tag">${TAG[r.tag]}</span>`;
  else if (nr && nr[1] >= nr[2])
    badge = `<span class="tag near" title="${nr[0] === "R" ? "The score passes, but it is no longer gaining 10% of its views a week, or gained under 50 in 7 days" : nr[0] === "E" ? "The weekly score passes, but it did not beat new uploads on 4 of the last 7 days, or gained under 100 in 7 days" : `The score passes, but it has under ${num0(META.thresholds.trending_min_views)} views${META.thresholds.trending_skip_zero_gain ? ", or gained none in the last 24 h" : ""}`}">near ${TAG[nr[0]]}</span>`;
  else if (nr && nr[1] >= 0.8 * nr[2])
    badge = `<span class="tag near" title="Within 80% of the score this tag needs">near ${TAG[nr[0]]}</span>`;
  return `<a href="${yt(r.id)}" target="_blank" rel="noopener" title="${esc(r.t)}">${esc(r.t)}</a>
    <div class="sub"><a href="channel.html?id=${encodeURIComponent(ch.id || "")}${r.f === "S" ? "&vf=S" : ""}" title="Channelytics: this channel at a glance">${esc(ch.name || "")}</a></div>
    <div class="badges">${r.f === "S" ? '<span class="fmt">Short</span>' : ""}${badge}<a class="det" href="video.html?id=${encodeURIComponent(r.id)}" target="_blank" rel="noopener" title="Open metrics and the 28-day chart in a new tab">Details ↗</a></div>`;
}
function linkCell(link, dom) {
  if (link && /^mailto:/i.test(link)) return `<a href="${esc(link)}" title="${esc(link.slice(7))}">${esc(link.slice(7))}</a>`;
  if (!link || !/^https?:\/\//i.test(link)) return dash();
  return `<a href="${esc(link)}" target="_blank" rel="noopener nofollow" title="${esc(link)}">${esc(dom || link)}</a>`;
}
function bucketTag(r) {
  const t = META.thresholds, d = ageDays(r.p);
  // Same buckets as classify.py: whole days of age, 0-7 trending, 8-90 rising, 91+ evergreen.
  const days = Math.floor(d);
  return days <= t.trending_max_age_days ? "T" : days <= t.rising_max_age_days ? "R" : "E";
}

// Files are kept for the visit, so a change of niche redraws without loading them again.
const FILES = {};
function getJSON(name) {
  return (FILES[name] ||= (async () => {
    const res = await fetch(`data/${name}`, { cache: "no-cache" });
    if (!res.ok) throw new Error(`${name}: HTTP ${res.status}`);
    return res.json();
  })().catch((e) => { delete FILES[name]; throw e; }));
}
const objects = ({ cols, rows }) => rows.map((row) => Object.fromEntries(cols.map((c, i) => [c, row[i]])));

function navHref(key, href) {
  return FMT === "S" && FMT_PAGES.has(key) ? `${href}?format=S` : href;
}
function navCount(countKey) {
  if (SCOPE.on && SCOPE_ROWS) return Object.entries(META.counts_c?.[countKey]?.[FMT] || {}).reduce((s, [c, n]) => s + (inScope(+c) ? n : 0), 0);
  const byF = META?.counts_f?.[countKey];
  if (byF) return byF[FMT] ?? 0;
  return META?.counts?.[countKey];
}
function header(active) {
  const asOf = META ? new Date(META.data_as_of).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" }) + " IST" : "…";
  const links = NAV.map(([key, href, label, countKey]) => {
    const c = countKey ? navCount(countKey) : null;
    const n = c != null ? `<span class="n" title="${FMT_NAME[FMT]}">${c}</span>` : "";
    return `<a href="${navHref(key, href)}" data-key="${key}" data-href="${href}" data-count="${countKey || ""}" class="${key === active ? "on" : ""}">${label}${n}</a>`;
  }).join("");
  return `<header><div class="wrap">
    <div class="top"><a class="brand" href="index.html">YouTube Business Radar</a>
      <span class="asof">Data as of ${asOf}${META ? ` · ${META.channels} channels · ${META.videos.toLocaleString("en-IN")} videos · ${META.snapshot_days} of 29 days of snapshots` : ""}</span>
      <button type="button" class="theme" title="Switch between following the system, light and dark">Theme: ${THEMES[theme]}</button></div>${nicheBar()}
    <nav>${links}</nav></div></header>`;
}
// After a Long / Shorts switch: menu links and counts follow the choice.
function setFormat(f) {
  FMT = f === "S" ? "S" : "L";
  for (const a of document.querySelectorAll("header nav a[data-key]")) {
    a.href = navHref(a.dataset.key, a.dataset.href);
    const n = a.querySelector(".n");
    if (n && a.dataset.count) { n.textContent = navCount(a.dataset.count); n.title = FMT_NAME[FMT]; }
  }
}

// ---------------------------------------------------------------- niches (roadmap section 20)
// One choice for the whole site: which niches, whether channels with it as their second
// niche count too, and active / inactive channels. It lives in the URL (?niche=a,b or
// ?niche=all, &related=1, &status=active) and in every link between pages. Lists are cut to
// these channels first and ranked after. A radar whose channels use no key of
// config/niches.csv (meta.niches empty) has no bar and keeps the plain niche filter.

const NICHE_HOME = "youtube_for_business";
const SCOPE = { on: false, keys: [], related: false, status: "" };      // keys []: all niches
let SCOPE_ROWS = null;        // channel rows in the choice, null = every channel
const nicheLabel = (k) => ((META?.niches || []).find((n) => n.key === k) || { label: k }).label;
const channelNiches = (c) => [c.niche, ...(c.also || [])].filter(Boolean).map(nicheLabel);

function readScope() {
  SCOPE.on = !!META.niches?.length;
  if (!SCOPE.on) return;
  const q = new URLSearchParams(location.search);
  const known = new Set(META.niches.map((n) => n.key));
  const asked = q.get("niche");
  // No niche in the address: the home niche, or all when the address names one channel.
  SCOPE.keys = asked == null ? (q.get("channel") ? [] : [NICHE_HOME]) : asked.split(",").filter((k) => known.has(k));
  SCOPE.related = q.get("related") === "1";
  SCOPE.status = ["active", "inactive"].includes(q.get("status")) ? q.get("status") : "";
  setScopeRows();
}
function setScopeRows() {
  const all = !SCOPE.keys.length && !SCOPE.status;
  SCOPE_ROWS = all ? null : new Set(CHANNELS.flatMap((c, i) => (channelInScope(c) ? [i] : [])));
}
function channelInScope(c) {
  if (!SCOPE.on) return true;
  if (SCOPE.status && (c.status || "active") !== SCOPE.status) return false;
  return !SCOPE.keys.length || SCOPE.keys.includes(c.niche) || (SCOPE.related && (c.also || []).some((k) => SCOPE.keys.includes(k)));
}
const inScope = (row) => !SCOPE_ROWS || SCOPE_ROWS.has(row);      // row = a channel's number in channels.json
const scopedChannels = () => CHANNELS.filter((_, i) => inScope(i));
function scopeName() {
  const n = !SCOPE.keys.length ? "All niches" : SCOPE.keys.length <= 2 ? SCOPE.keys.map(nicheLabel).join(" + ") : `${SCOPE.keys.length} niches`;
  return n + (SCOPE.related && SCOPE.keys.length ? ", with related channels" : "") + (SCOPE.status ? `, ${SCOPE.status} channels` : "");
}
// The choice as address parameters, added to `q`.
function scopeParams(q) {
  if (!SCOPE.on) return q;
  q.set("niche", SCOPE.keys.join(",") || "all");
  if (SCOPE.related) q.set("related", "1"); else q.delete("related");
  if (SCOPE.status) q.set("status", SCOPE.status); else q.delete("status");
  return q;
}
const queryString = (q) => q.toString().replace(/%2C/g, ",");
function withScope(href) {
  const [, path, query, hash] = /^([^?#]*)\??([^#]*)(.*)$/.exec(href);
  const q = queryString(scopeParams(new URLSearchParams(query)));
  return path + (q ? "?" + q : "") + hash;
}
// Every link to another page of this site carries the choice.
function scopeLinks() {
  if (!SCOPE.on) return;
  for (const a of document.querySelectorAll("a[href]")) {
    const h = a.getAttribute("href");
    if (!/^[\w-]+\.html(?=[?#]|$)/.test(h)) continue;
    const want = withScope(h);
    if (want !== h) a.setAttribute("href", want);
  }
}
new MutationObserver(scopeLinks).observe(document.documentElement, { childList: true, subtree: true });

// Links page tab counts: META.links_n has {mask: sites} per type (see build_site_data.link_masks).
function linkCount(type) {
  const by = META.links_n?.[type];
  if (!SCOPE.on || !SCOPE_ROWS || !by) return META.links?.[type];
  const n = META.niches.length;
  let want = 0;
  META.niches.forEach((x, i) => {
    if (SCOPE.keys.length && !SCOPE.keys.includes(x.key)) return;
    if (SCOPE.status !== "inactive") want += 2 ** i;
    if (SCOPE.status !== "active") want += 2 ** (i + n);
  });
  return Object.entries(by[SCOPE.related ? "any" : "main"]).reduce((s, [m, k]) => s + (Number(m) & want ? k : 0), 0);
}

const NICHE_PAGES = new Set(NAV.map(([key]) => key));
function nicheBar() {
  if (!SCOPE.on || !NICHE_PAGES.has(document.body.dataset.page)) return "";      // not on one video or one channel
  const size = (k) => CHANNELS.filter((c) => (!SCOPE.status || c.status === SCOPE.status) && (!k || c.niche === k || (SCOPE.related && (c.also || []).includes(k)))).length;
  const item = (k, label, tip) => `<li><input type="checkbox" data-nk="${esc(k)}" id="nk-${esc(k)}"${(k ? SCOPE.keys.includes(k) : !SCOPE.keys.length) ? " checked" : ""} aria-label="Add or remove: ${esc(label)}">
      <button type="button" data-only="${esc(k)}" title="${esc(tip)}">${esc(label)}<span class="n">${size(k)}</span></button></li>`;
  return `<div class="nbar"><details id="npick"><summary><span class="dim">Niche</span> <b>${esc(!SCOPE.keys.length ? "All niches" : SCOPE.keys.map(nicheLabel).join(" + "))}</b></summary>
      <div class="npanel"><p>Click a name to see only that niche. Tick boxes to combine several.</p><ul>${item("", "All niches", "Every channel")}${META.niches.map((n) => item(n.key, n.label, n.covers)).join("")}</ul></div></details>
    <label title="Also show channels that have the chosen niche as their second niche"><input type="checkbox" id="n-rel"${SCOPE.related ? " checked" : ""}${SCOPE.keys.length ? "" : " disabled"}> Include related channels</label>
    <select id="n-status" aria-label="Active or inactive channels" title="Inactive: the channel has stopped posting, or rarely posts">${opt("", "Active and inactive", SCOPE.status)}${opt("active", "Active channels", SCOPE.status)}${opt("inactive", "Inactive channels", SCOPE.status)}</select>
    <span class="dim">${scopedChannels().length} of ${CHANNELS.length} channels</span></div>`;
}
function applyScope(change, { keepOpen = false, focus = "" } = {}) {
  Object.assign(SCOPE, change);
  if (!SCOPE.keys.length) SCOPE.related = false;
  setScopeRows();
  const q = scopeParams(new URLSearchParams(location.search));
  q.delete("page"); q.delete("domain");
  const c = q.get("channel");
  if (c && CH_BY_ID[c] && !channelInScope(CH_BY_ID[c])) q.delete("channel");
  history.replaceState(null, "", "?" + queryString(q) + location.hash);
  render();
  if (keepOpen) { const d = document.getElementById("npick"); if (d) d.open = true; }
  if (focus) document.getElementById(focus)?.focus();
}
document.addEventListener("change", (e) => {
  const t = e.target;
  if (t.id === "n-rel") return applyScope({ related: t.checked }, { focus: "n-rel" });
  if (t.id === "n-status") return applyScope({ status: t.value }, { focus: "n-status" });
  if (t.dataset?.nk == null) return;
  const k = t.dataset.nk;
  const picked = !k ? [] : t.checked ? [...SCOPE.keys, k] : SCOPE.keys.filter((x) => x !== k);
  applyScope({ keys: META.niches.map((n) => n.key).filter((x) => picked.includes(x)) }, { keepOpen: true, focus: t.id });
});
document.addEventListener("click", (e) => {
  const b = e.target.closest?.("button[data-only]");
  if (b) return applyScope({ keys: b.dataset.only ? [b.dataset.only] : [] });
  const d = document.getElementById("npick");
  if (d?.open && document.contains(e.target) && !d.contains(e.target)) d.open = false;
});
document.addEventListener("keydown", (e) => {
  const d = document.getElementById("npick");
  if (e.key === "Escape" && d?.open) { d.open = false; $("summary", d).focus(); }
});

// ---------------------------------------------------------------- filters / URL state

function readState(defaults) {
  const q = new URLSearchParams(location.search);
  const s = { ...defaults };
  for (const k of Object.keys(defaults)) if (q.has(k) && !(SCOPE.on && k === "niche")) s[k] = q.get(k);
  s.page = Math.max(1, parseInt(q.get("page") || "1", 10) || 1);
  return s;
}
function writeState(state, defaults) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(state)) if (k !== "page" && typeof v !== "function" && v !== "" && v !== defaults[k]) q.set(k, v);
  if (state.page > 1) q.set("page", state.page);
  scopeParams(q);
  history.replaceState(null, "", q.toString() ? `?${queryString(q)}` : location.pathname);
}
const opt = (value, label, cur) => `<option value="${esc(value)}"${String(cur) === String(value) ? " selected" : ""}>${esc(label)}</option>`;
const uniq = (xs) => [...new Set(xs.filter(Boolean))].sort((a, b) => a.localeCompare(b));

const AGES = [["", "Any age"], ["0-7", "0–7 days"], ["8-30", "8–30 days"], ["31-90", "31–90 days"],
  ["91-365", "3–12 months"], ["366-1095", "1–3 years"], ["1096-", "Over 3 years"]];
const TAG_FILTER = [["", "Any tag"], ["T", "Trending"], ["R", "Rising"], ["E", "Evergreen (incl. strong)"], ["S", "Strong evergreen"], ["any", "Any tag at all"], ["none", "No tag"]];
const MINV_PRESETS = [100, 1000, 10000, 100000, 1000000];

// The Long / Shorts switch (radio buttons). `counts` = {L: n, S: n} shown beside each, optional.
function fmtSwitch(name, cur, counts) {
  const one = (v, label) => `<label><input type="radio" name="${name}" value="${v}"${cur === v ? " checked" : ""}><span>${label}${counts ? `<span class="n">${counts[v].toLocaleString("en-IN")}</span>` : ""}</span></label>`;
  return `<div class="seg" role="radiogroup" aria-label="Format">${one("L", "Long")}${one("S", "Shorts")}</div>`;
}
const tagMatch = (tag, want) => !want || (want === "any" ? !!tag : want === "none" ? !tag : want === "E" ? tag === "E" || tag === "S" : tag === want);
const minViewsInput = (id, cur) => `<input type="number" id="${id}" min="0" step="100" list="minv-presets" placeholder="Min views" title="Only videos with at least this many views (type any number)" aria-label="Minimum views" value="${esc(cur)}">
  <datalist id="minv-presets">${MINV_PRESETS.map((n) => `<option value="${n}">${compact.format(n)}</option>`).join("")}</datalist>`;

// Niche (only where there is no niche bar), language and country.
function channelSelects(state) {
  const one = (key, label, all) => `<select id="f-${key}" aria-label="${label}">${opt("", all, state[key])}${uniq(scopedChannels().map((c) => c[key])).map((n) => opt(n, n, state[key])).join("")}</select>`;
  return (SCOPE.on ? "" : one("niche", "Niche", "All niches")) + one("lang", "Language", "All languages") + one("country", "Country", "All countries");
}

function filterBar(state, { ages = true, channel = true, show = false, win = false, counts = null } = {}) {
  return `<div class="filters">
    ${fmtSwitch("f-format", state.format, counts)}
    ${win ? `<select id="f-win" aria-label="Window" title="Gain window">${WINDOWS.map(([v, l]) => opt(v, `Gained in ${l}`, state.win)).join("")}</select>` : ""}
    <input type="search" id="f-q" placeholder="Search titles" value="${esc(state.q)}" aria-label="Search titles">
    ${channelSelects(state)}
    ${channel ? `<select id="f-channel" aria-label="Channel">${opt("", "All channels", state.channel)}${scopedChannels().sort((a, b) => a.name.localeCompare(b.name)).map((c) => opt(c.id, c.name, state.channel)).join("")}</select>` : ""}
    ${ages ? `<select id="f-age" aria-label="Age">${AGES.map(([v, l]) => opt(v, l, state.age)).join("")}</select>` : ""}
    <select id="f-tag" aria-label="Tag">${TAG_FILTER.map(([v, l]) => opt(v, l, state.tag)).join("")}</select>
    ${minViewsInput("f-minv", state.minv)}
    ${show ? `<select id="f-show" aria-label="Show">${SHOW.map(([v, l]) => opt(v, l, state.show)).join("")}</select>` : ""}
    <button id="f-reset" type="button">Reset</button>
    <button id="f-csv" type="button" class="csv" title="Every video that passes the filters, in the current order, with all its numbers">Download CSV</button>
  </div>`;
}

function bindFilters(state, defaults, rerender) {
  const map = { q: "f-q", niche: "f-niche", lang: "f-lang", country: "f-country",
    channel: "f-channel", age: "f-age", show: "f-show", sort: "f-sort", tag: "f-tag", minv: "f-minv", win: "f-win" };
  let timer;
  for (const [key, id] of Object.entries(map)) {
    const el = document.getElementById(id);
    if (!el) continue;
    const apply = () => { state[key] = el.value; state.page = 1; writeState(state, defaults); rerender(); };
    el.addEventListener(el.tagName === "INPUT" ? "input" : "change", () => {
      clearTimeout(timer); timer = setTimeout(apply, el.tagName === "INPUT" ? 250 : 0);
    });
  }
  for (const r of document.querySelectorAll('input[name="f-format"]')) r.addEventListener("change", () => {
    state.format = r.value; state.page = 1; setFormat(r.value); writeState(state, defaults); rerender();
  });
  const reset = document.getElementById("f-reset");
  if (reset) reset.addEventListener("click", () => { location.href = withScope(location.pathname + (state.format === "S" ? "?format=S" : "")); });
}

function channelMatch(ch, s) {
  return (!s.niche || ch.niche === s.niche) && (!s.lang || ch.lang === s.lang) &&
    (!s.country || ch.country === s.country) && (!s.channel || ch.id === s.channel);
}

// ---------------------------------------------------------------- CSV export

const csvCell = (x) => { const s = String(x ?? ""); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
const isoDay = (p) => (p ? new Date(p * 1000).toISOString().slice(0, 10) : "");
const round2 = (x) => (x == null ? "" : Math.round(x * 100) / 100);
// One row per video, every number the list has. Same columns on every page where the
// data exists, so files from different tabs line up.
function videoCSV(list, extra = []) {
  const cols = [
    ["video_id", (r) => r.id], ["url", (r) => yt(r.id)], ["title", (r) => r.t],
    ["channel", (r) => (CHANNELS[r.c] || {}).name], ["channel_id", (r) => (CHANNELS[r.c] || {}).id],
    ["niche", (r) => nicheLabel((CHANNELS[r.c] || {}).niche)], ["second_niche", (r) => ((CHANNELS[r.c] || {}).also || []).map(nicheLabel).join("; ")], ["language", (r) => (CHANNELS[r.c] || {}).lang],
    ["format", (r) => (r.f === "S" ? "short" : "long")], ["published", (r) => isoDay(r.p)],
    ["age_days", (r) => (r.p == null ? "" : Math.floor(ageDays(r.p)))], ["views", (r) => r.v],
    ["normal", (r) => r.n], ["age_shape", (r) => r.sh], ["expected", (r) => (r.n == null ? "" : Math.round(r.n * (r.sh ?? 1)))],
    ["outlier", (r) => round2(r.o)], ["tag", (r) => (r.tag ? TAG[r.tag] : "")],
    ["gain_24h", (r) => r.g1], ["gain_48h", (r) => r.g2], ["gain_72h", (r) => r.g3], ["gain_7d", (r) => r.g7],
    ["gain_14d", (r) => r.g14], ["gain_28d", (r) => r.g28],
    ["x_new_24h", (r) => round2(r.x1)], ["x_new_48h", (r) => round2(r.x2)], ["x_new_72h", (r) => round2(r.x3)],
    ["x_new_7d", (r) => round2(r.x7)], ["x_new_14d", (r) => round2(r.x14)], ["x_new_28d", (r) => round2(r.x28)],
    ["share_of_channel_24h", (r) => r.sh24], ["views_per_hour", (r) => round2(r.vph)],
    ["days_beat_new_7", (r) => (r.d7 ? r.d7[0] : null)], ["days_known_7", (r) => (r.d7 ? r.d7[1] : null)],
    ["days_beat_new_28", (r) => (r.d28 ? r.d28[0] : null)], ["days_known_28", (r) => (r.d28 ? r.d28[1] : null)],
    ["promotion_link", (r) => r.link], ["promotion_domain", (r) => r.dom], ["promotion_type", (r) => r.lt],
    ...extra,
  ].filter(([k, f]) => ["video_id", "url", "title", "channel", "channel_id", "niche", "language", "format", "published", "age_days", "views", "tag"].includes(k)
    || list.some((r) => { const v = f(r); return v != null && v !== ""; }));
  return "\uFEFF" + [cols.map(([k]) => k).join(","), ...list.map((r) => cols.map(([, f]) => csvCell(f(r))).join(","))].join("\n") + "\n";
}
const csvName = (base, state) => `${base}-${state.format === "S" ? "shorts" : "long"}${state.win && state.win !== "1" ? "-" + winName(state.win).replace(" ", "") : ""}-${(META.score_date || "").slice(0, 10)}.csv`;

// ---------------------------------------------------------------- video list pages

const VIDEO_DEFAULTS = { q: "", niche: "", lang: "", country: "", format: "L", channel: "", age: "", tag: "", minv: "", domain: "", show: "", win: "1", sort: "o" };
// Movers: the Show filter.
const SHOW = [["", "All videos"], ["old", "Old beating new (91+ days, 1× or more)"], ["nonew", "Hide 0–7-day uploads"]];

async function videoPage(key) {
  const cfg = { ...PAGES[key], blurb: PAGES[key].blurb.replace("{TRENDING_MIN}", META.thresholds.trending_min_views.toLocaleString("en-IN")
    + (META.thresholds.trending_skip_zero_gain ? "+ views needed, and a video that gained no views in the last 24 h is left out" : "+ views needed")) };
  const app = $("#app");
  app.innerHTML = header(key) + `<main class="wrap"><h1>${cfg.h}</h1><p class="blurb">${cfg.blurb}</p><p class="loading">Loading videos…</p></main>`;
  let rows;
  try { rows = objects(await getJSON(cfg.file)); }
  catch (e) { $("main").innerHTML = `<h1>${cfg.h}</h1><div class="empty">No data yet (${esc(e.message)}).</div>`; return; }
  rows = rows.filter((r) => inScope(r.c));      // the chosen niches first, everything below ranks only these
  const pageTag = { trending: "T", rising: "R", evergreen: "E", strong: "S" }[key];
  for (const r of rows) {
    if (pageTag && !r.tag) r.tag = pageTag;   // tag lists: every row has the page's tag
    r.tl = (r.t || "").toLowerCase();
    if (cfg.movers) { r.sh24 = r.sh; r.sh = null; }   // movers' "sh" is the share of the channel's day
    const ch = CHANNELS[r.c];
    const subs = ch && ch.subs ? ch.subs / 1000 : null;
    r.per1k = subs && r.g7 != null ? r.g7 / subs : null;
    if (cfg.tie && r.w) {
      const ws = r.w.filter((x) => x != null);
      r.wavg = ws.length ? ws.reduce((a, b) => a + b, 0) / ws.length : 0;
    }
  }
  const counts = { L: rows.filter((r) => r.f !== "S").length, S: rows.filter((r) => r.f === "S").length };
  // With niches: All videos opens on the 7-day gain, Movers on "x the channel's own new uploads".
  const defaults = { ...VIDEO_DEFAULTS, sort: (SCOPE.on && { videos: "g7", movers: "mx" }[key]) || cfg.sort || "o" };
  const state = readState(defaults);
  if (state.format !== "S") state.format = "L";
  if (!WINDOWS.some(([k]) => k === state.win)) state.win = "1";
  let current = [];

  function draw() {
    const [lo, hi] = state.age ? state.age.split("-").map((x) => (x === "" ? Infinity : +x)) : [null, null];
    const q = state.q.trim().toLowerCase();
    const minv = Number(state.minv) || 0;
    if (cfg.movers) for (const r of rows) { r.mg = r["g" + state.win]; r.mx = r["x" + state.win]; }
    const base = rows.filter((r) => {
      if ((r.f === "S" ? "S" : "L") !== state.format) return false;
      const ch = CHANNELS[r.c];
      if (!ch || !channelMatch(ch, state)) return false;
      if (lo != null) { const d = Math.floor(ageDays(r.p)); if (d < lo || d > hi) return false; }
      if (q && !r.tl.includes(q)) return false;
      if (minv && !((r.v ?? 0) >= minv)) return false;
      if (!tagMatch(r.tag, state.tag)) return false;
      if (cfg.movers && r.mg == null) return false;
      if (state.show === "old" && !(ageDays(r.p) >= META.thresholds.movers_old_days && r.mx != null && r.mx >= 1)) return false;
      if (state.show === "nonew" && Math.floor(ageDays(r.p)) <= META.thresholds.trending_max_age_days) return false;
      return true;
    });
    if (cfg.promoted) drawDomains(base);
    const list = state.domain ? base.filter((r) => (r.dom || "(no link)") === state.domain) : base;
    const sk = { o: "o", g1: "g1", g7: "g7", per1k: "per1k", views: "v", mg: "mg", mx: "mx", sh: "sh24", x7: "x7", n: "n", p: "p", rec: "rec" }[state.sort] || "o";
    if (sk === "rec") for (const r of list) r.rec = r.g7 != null && r.v ? r.g7 / r.v : null;
    list.sort((a, b) => {
      const x = a[sk], y = b[sk];
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      return y - x || (cfg.tie ? (b.wavg || 0) - (a.wavg || 0) : 0);
    });
    current = list;
    const pages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
    state.page = Math.min(state.page, pages);
    const slice = list.slice((state.page - 1) * PAGE_SIZE, state.page * PAGE_SIZE);
    const cols = cfg.cols.filter((c) => !(cfg.movers && c === "sh" && state.win !== "1")).map((c) => COLS[c]);   // share: 24 h only
    const head = (k, h) => (cfg.movers && k === "mg" ? `Views gained, ${winName(state.win)}` : cfg.movers && k === "mx" ? `${winName(state.win)} vs new uploads` : h);
    const body = slice.map((r) => `<tr>${cols.map(([k, , cell, cls]) => `<td class="${cls}" data-k="${COLS_LABEL[k] || ""}">${cell(r)}</td>`).join("")}</tr>`).join("");
    $("#results").innerHTML = list.length
      ? `<table class="tbl"><thead><tr>${cols.map(([k, h, , cls, tip]) => `<th class="${cls.includes("l") || cls === "thumb" ? "l" : ""}"${tip ? ` title="${esc(tip)}"` : ""}>${head(k, h)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table>
         ${pages > 1 ? `<div class="pager"><button id="pg-prev" ${state.page <= 1 ? "disabled" : ""}>← Prev</button> Page ${state.page} of ${pages.toLocaleString("en-IN")} <button id="pg-next" ${state.page >= pages ? "disabled" : ""}>Next →</button></div>` : ""}`
      : `<div class="empty">${!counts[state.format] ? emptyText(key, state)
          : cfg.movers && !rows.some((r) => r.mg != null && (r.f === "S" ? "S" : "L") === state.format)
            ? `No ${winName(state.win)} gains in the data yet: that needs two snapshots about ${winName(state.win)} apart. Try another window.`
            : "No videos match these filters."}</div>`;
    $("#count").textContent = `${list.length.toLocaleString("en-IN")} of ${counts[state.format].toLocaleString("en-IN")} ${state.format === "S" ? "Shorts" : "long videos"}`;
    const go = (d) => { state.page += d; writeState(state, defaults); draw(); window.scrollTo({ top: 0 }); };
    $("#pg-prev")?.addEventListener("click", () => go(-1));
    $("#pg-next")?.addEventListener("click", () => go(1));
  }

  const sorts = cfg.movers
    ? opt("mg", "Views gained in the window", state.sort) + opt("mx", "vs new uploads", state.sort) + opt("sh", "Share of channel's day (24 h)", state.sort) + opt("o", "Outlier score", state.sort)
    : (cfg.sort === "x7" ? opt("x7", "Week vs new uploads", state.sort) : "") + opt("o", "Outlier score", state.sort) + opt("g1", "Gain, 24 h", state.sort) + opt("g7", "Gain, 7 days", state.sort)
      + (key === "rising" ? opt("rec", "Share of views from last 7 days", state.sort) : "") + (cfg.promoted ? opt("p", "Newest", state.sort) : "");
  $("main").innerHTML = `<h1>${cfg.h}</h1><p class="blurb">${cfg.blurb}</p>${filterBar(state, { show: cfg.movers, win: cfg.movers, counts })}
    <div class="bar"><span id="count"></span>
      <label>Sort by <select id="f-sort">${sorts}${opt("views", "Total views", state.sort)}${opt("n", "Channel normal", state.sort)}${opt("per1k", "7-day gain per 1,000 subscribers", state.sort)}
      </select></label></div>
    ${cfg.promoted ? '<div id="domains" class="domains"></div>' : ""}
    <div id="results"></div>
    <p class="note">${cfg.movers ? "vs new uploads = views gained in the window ÷ the median gain over the same window of the channel's 8–90-day uploads (same format)." : "Outlier = views ÷ expected views. Expected = the channel's normal (median views of the 10 uploads before this one, same format) × the age shape for videos under 28 days. Hover a score to see the sum."} Long videos and Shorts are scored separately. Raw views are shown beside every ratio.</p>`;
  // Promoted: which sites appear most (videos, channels, 7-day gain); click to filter.
  function drawDomains(base) {
    const by = new Map();
    for (const r of base) {
      const d = r.dom || "(no link)";
      const e = by.get(d) || { d, n: 0, ch: new Set(), g7: 0 };
      e.n++; e.ch.add(r.c); e.g7 += r.g7 || 0;
      by.set(d, e);
    }
    const top = [...by.values()].sort((a, b) => b.ch.size - a.ch.size || b.n - a.n).slice(0, 24);
    $("#domains").innerHTML = `<div class="sub" style="margin-bottom:6px">Most common promotion links (by number of channels). Click one to filter. <a href="links.html">Every site, sponsor and product: Links page →</a></div>
      <div class="chips">${top.map((e) => `<button type="button" class="dchip${state.domain === e.d ? " on" : ""}" data-d="${esc(e.d)}">
        <b>${esc(e.d)}</b> ${e.n} videos · ${e.ch.size} ch${e.g7 ? ` · ${gain(e.g7)} 7 d` : ""}</button>`).join("")}
        ${state.domain ? `<button type="button" class="dchip clear" data-d="">Clear site filter ×</button>` : ""}</div>`;
    for (const btn of document.querySelectorAll("#domains .dchip")) {
      btn.addEventListener("click", () => {
        state.domain = state.domain === btn.dataset.d ? "" : btn.dataset.d;
        state.page = 1; writeState(state, defaults); draw();
      });
    }
  }

  bindFilters(state, defaults, draw);
  $("#f-csv").addEventListener("click", () => download(csvName(key, state), videoCSV(current), "text/csv"));
  draw();
}

const COLS_LABEL = { age: "Age", views: "Views", n: "Normal", g1: "24 h", g7: "7 d", rec: "Last 7 d", vph: "VPH", o: "Outlier", x7: "vs new", weeks: "Weeks", w: "Weekly", link: "Link",
  mg: "Gained", mx: "vs new", sh: "Share", d7: "Days (7)", d28: "Days (28)" };

function emptyText(key, state) {
  const days = META?.snapshot_days ?? 0;
  const what = (state.format === "S" ? "Shorts" : "long videos") + (SCOPE_ROWS ? " from the chosen niches" : "");
  if (key === "trending") return `No ${what} are trending today.`;
  if (key === "strong") return `No strong evergreen ${what}. Strong evergreen needs at least 22 days of snapshots (21 daily gains; ${days} so far).`;
  if (key === "movers") return days < 2 ? `Needs two daily snapshots (${days} so far).` : `No ${what} gained 100+ views a day in any window.`;
  if (key === "evergreen" && days < 8) return `Needs 7 days of snapshots (${days} so far). This list fills in from day 8.`;
  if (key === "rising" && days < 8) return `Rising needs a 7-day gain: 7 days of snapshots (${days} so far).`;
  return `No ${what} have this tag today.`;
}

// ---------------------------------------------------------------- channels page

const CH_DEFAULTS = { q: "", niche: "", lang: "", country: "", sort: "tagged" };

function channelsPage() {
  const state = readState(CH_DEFAULTS);
  $("#app").innerHTML = header("channels") + `<main class="wrap"><h1>Channels</h1>
    <p class="blurb">All tracked channels. Click a channel for its Channelytics page: views gained, upload frequency, and every sponsor, affiliate, coupon and own product it promotes. Tag counts are for today.</p>
    <div class="filters">
      <input type="search" id="f-q" placeholder="Search channels" value="${esc(state.q)}" aria-label="Search channels">
      ${channelSelects(state)}
      <button id="f-reset" type="button">Reset</button>
    </div>
    <div class="bar"><span id="count"></span><label>Sort by <select id="f-sort">
      ${opt("tagged", "Tagged videos", state.sort)}${opt("subs", "Subscribers", state.sort)}${opt("subs_7d", "Subscriber change, 7 days", state.sort)}
      ${opt("v7", "Views gained, 7 days", state.sort)}${opt("v1", "Views gained, 24 hours", state.sort)}${opt("sp90", "Sponsors, 90 days", state.sort)}${opt("sp_last", "Latest sponsor", state.sort)}
      ${opt("uploads_30d", "Uploads, 30 days", state.sort)}${opt("last_upload", "Last upload", state.sort)}${opt("name", "Name", state.sort)}
    </select></label></div>
    <div id="results" class="chtbl"></div></main>`;

  function draw() {
    const q = state.q.trim().toLowerCase();
    const list = scopedChannels().filter((c) => channelMatch(c, state) &&
      (!q || c.name.toLowerCase().includes(q) || (c.handle || "").toLowerCase().includes(q)));
    for (const c of list) c.tagged = c.T + c.R + c.E;
    list.sort((a, b) => state.sort === "name" ? a.name.localeCompare(b.name)
      : (b[state.sort] ?? -Infinity) - (a[state.sort] ?? -Infinity) || b.subs - a.subs);
    $("#count").textContent = `${list.length} of ${scopedChannels().length} channels`;
    const tc = (n, cls = "") => n ? `<span class="x ${cls}">${n}</span>` : dash();
    $("#results").innerHTML = list.length ? `<table class="tbl"><thead><tr>
        <th class="l"></th><th class="l">Channel</th><th>Subscribers</th><th>7-day change</th><th title="Views gained in 24 hours (estimate)">Views, 24 h</th><th title="Views gained in 7 days (estimate)">Views, 7 d</th><th>Videos</th><th>Uploads, 30 d</th><th>Last upload</th><th title="Sponsor brands in videos from the last 90 days">Sponsors, 90 d</th><th title="Newest video with a sponsor link">Last sponsor</th>
        <th title="Trending">Trend.</th><th title="Rising">Rising</th><th title="Evergreen">Everg.</th><th title="Strong evergreen">Strong</th><th title="Paid-promotion videos">Promoted</th></tr></thead><tbody>
      ${list.map((c) => `<tr>
        <td class="thumb">${c.thumb ? `<img loading="lazy" alt="" src="${esc(c.thumb)}" style="width:44px;aspect-ratio:1;border-radius:50%">` : ""}</td>
        <td class="l"><a href="channel.html?id=${encodeURIComponent(c.id)}" title="Channelytics"><b>${esc(c.name)}</b></a>
          <div class="sub">${esc(channelNiches(c).join(" + "))}${c.status === "inactive" ? ' · <span class="tag near">Inactive</span>' : ""} · ${esc(c.lang)}${c.country ? " · " + esc(c.country) : ""} · <a href="videos.html?channel=${encodeURIComponent(c.id)}">Videos →</a> · <a href="${channelUrl(c)}" target="_blank" rel="noopener">YouTube ↗</a></div>${c.email ? `<div class="sub">✉ <a href="mailto:${esc(c.email)}">${esc(c.email)}</a></div>` : ""}</td>
        <td class="m" data-k="Subs">${num(c.subs)}</td>
        <td class="m${c.subs_7d == null ? " blank" : ""}" data-k="7 d">${c.subs_7d == null ? dash() : gain(c.subs_7d)}</td>
        <td class="m${c.v1 == null ? " blank" : ""}" data-k="Views 24 h">${num(c.v1)}</td>
        <td class="m${c.v7 == null ? " blank" : ""}" data-k="Views 7 d">${num(c.v7)}</td>
        <td class="m" data-k="Videos">${num(c.videos)}</td>
        <td class="m" data-k="30 d uploads">${c.uploads_30d}</td>
        <td class="m" data-k="Last">${c.last_upload ? age(c.last_upload) + " ago" : dash()}</td>
        <td class="m${c.sp90 ? "" : " blank"}" data-k="Sponsors 90 d">${c.sp90 ? c.sp90 : dash()}</td>
        <td class="m${c.sp_last ? "" : " blank"}" data-k="Last sponsor">${c.sp_last ? age(c.sp_last) + " ago" : dash()}</td>
        <td class="m${c.T ? "" : " blank"}" data-k="Trending">${tc(c.T, "hot")}</td>
        <td class="m${c.R ? "" : " blank"}" data-k="Rising">${tc(c.R, "hot")}</td>
        <td class="m${c.E ? "" : " blank"}" data-k="Evergreen">${tc(c.E, "ok")}</td>
        <td class="m${c.S ? "" : " blank"}" data-k="Strong">${tc(c.S, "ok")}</td>
        <td class="m${c.P ? "" : " blank"}" data-k="Promoted">${num(c.P)}</td></tr>`).join("")}
      </tbody></table>` : `<div class="empty">No channels match these filters.</div>`;
  }
  bindFilters(state, CH_DEFAULTS, draw);
  draw();
  $("main").insertAdjacentHTML("beforeend", runHistory());
  if (location.hash === "#runs") $("#runs")?.scrollIntoView();
}

// Last runs of the daily workflow (meta.json): when, quota, whether it stopped early, tags per day.
function runHistory() {
  const runs = META.runs || [], daily = META.daily || [];
  if (!runs.length) return "";
  const when = (t) => (t ? new Date(t * 1000).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" }) : "–");
  const mins = (a, b) => (a && b ? `${Math.max(1, Math.round((b - a) / 60))} min` : "–");
  return `<details class="runs" id="runs"${location.hash === "#runs" ? " open" : ""}><summary>Run history <span class="dim">(last ${runs.length} runs of the daily workflow${SCOPE.on ? ", all niches together" : ""})</span></summary>
    <div class="cgrid"><table class="tbl"><thead><tr><th class="l">Started (IST)</th><th>Took</th><th>Quota used</th><th class="l">Result</th></tr></thead><tbody>
      ${runs.map(([s, f, q, stopped, notes]) => `<tr><td class="l">${when(s)}</td><td class="m" data-k="Took">${mins(s, f)}</td>
        <td class="m" data-k="Quota">${q == null ? dash() : q.toLocaleString("en-IN")}</td>
        <td class="l">${!f ? `<span class="tag">Did not finish</span>` : stopped ? `<span class="tag" title="${esc(notes || "")}">Stopped: quota ran out</span>` : `<span class="x ok">OK</span>`}</td></tr>`).join("")}
    </tbody></table>
    ${daily.length ? `<table class="tbl"><thead><tr><th class="l">Day</th><th>Trending</th><th>Rising</th><th>Evergreen</th><th>Strong</th></tr></thead><tbody>
      ${daily.map(([d, t, r, e, s]) => `<tr><td class="l">${esc(d)}</td><td class="m" data-k="Trending">${t}</td><td class="m" data-k="Rising">${r}</td><td class="m" data-k="Evergreen">${e}</td><td class="m" data-k="Strong">${s}</td></tr>`).join("")}
    </tbody></table>` : ""}</div>
    <p class="note">The daily quota is 10,000 units; a normal day uses about 1,800. A run that stops early continues where it left off next time.</p></details>`;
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
  const titles = {}, owner = {};
  for (const f of SCOPE_ROWS ? ["all_videos.json"] : ["trending.json", "rising.json", "evergreen.json", "strong_evergreen.json"]) {
    try { for (const r of objects(await getJSON(f))) { titles[r.id] = r.t; owner[r.id] = r.c; } } catch { /* ignore */ }
  }
  // A chosen niche: each topic keeps only that niche's videos, and its channels are counted
  // from them. The session's totals cover every niche, so they are left out.
  if (SCOPE_ROWS) {
    data = { ...data, topics: data.topics.map((t) => {
      const videos = (t.videos || []).filter((id) => owner[id] != null && inScope(owner[id]));
      return { ...t, videos, channels: new Set(videos.map((id) => owner[id])).size, total_gain_7d: null, counts: { videos: videos.length } };
    }).filter((t) => t.videos.length) };
    if (!data.topics.length) { box.innerHTML = `<div class="empty">No topic has videos from the chosen niches.</div>`; return; }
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

// ---------------------------------------------------------------- video detail page (section 9A)

async function videoDetailPage() {
  const id = new URLSearchParams(location.search).get("id") || "";
  $("#app").innerHTML = header("") + `<main class="wrap"><p class="loading">Loading video…</p></main>`;
  const main = $("main");
  let d = null, row = null;
  try { d = await getJSON(`videos/${encodeURIComponent(id)}.json`); }
  catch {
    // Untagged, unpromoted videos have no detail file: show their All-videos row.
    try { row = objects(await getJSON("all_videos.json")).find((r) => r.id === id) || null; } catch { /* none */ }
  }
  if (!d && !row) { main.innerHTML = `<div class="empty">This video is not tracked (or the ID is wrong).</div>`; return; }
  const v = d || row;
  const ch = CHANNELS[v.c] || {};
  const s = d ? d.s : [];
  const last = s.length ? s[s.length - 1] : null;
  const views = last ? last[1] : v.v;
  const likes = last ? last[2] : null, comments = last ? last[3] : null;
  const pubDate = new Date(v.p * 1000).toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium" });
  const ageNowDays = ageDays(v.p);
  const hoursLive = last ? Math.max(1, (last[0] - v.p) / 3600) : Math.max(1, ageNowDays * 24);

  // Views at the snapshot nearest to a given age (within half a day), if any.
  const viewsAtAge = (days) => {
    let best = null;
    for (const [t, vw] of s) {
      const off = Math.abs((t - v.p) / 86400 - days);
      if (off <= 0.5 && (!best || off < best[0])) best = [off, vw];
    }
    return best ? best[1] : null;
  };
  const first7 = ageNowDays <= 28.5 ? viewsAtAge(7) : null;
  const first28 = ageNowDays <= 28.5 ? viewsAtAge(28) : null;
  const engagement = views && likes != null ? ((likes + (comments || 0)) / views) * 100 : null;
  const g1 = v.g1, vph = d ? d.vph : (g1 != null ? g1 / 24 : null);

  const TABS = {
    "24h": { label: "24 h", views: g1, vph: g1 != null ? g1 / 24 : (ageNowDays < 1 ? vph : null),
      note: g1 == null ? (ageNowDays < 1 ? "Day 1: views since upload" : "Needs two daily snapshots") : "Views gained in the last 24 hours" },
    "7d": { label: "First 7 days", views: first7, vph: first7 != null ? first7 / 168 : null,
      note: first7 == null ? "Only for videos tracked when 7 days old, while under 28 days old" : "Views at age 7 days" },
    "28d": { label: "First 28 days", views: first28, vph: first28 != null ? first28 / 672 : null,
      note: first28 == null ? "Only on the day a tracked video turns 28 days old" : "Views at age 28 days" },
    all: { label: "All time", views, vph: views != null ? views / hoursLive : null, note: "Since upload" },
  };
  let tab = "all";
  const tile = (k, val, h = "") => `<div class="tile"><div class="k">${k}</div><div class="v">${val}</div>${h ? `<div class="h">${h}</div>` : ""}</div>`;

  main.innerHTML = `<div class="vd">
      <a href="${yt(v.id)}" target="_blank" rel="noopener"><img alt="" src="https://i.ytimg.com/vi/${encodeURIComponent(v.id)}/mqdefault.jpg"></a>
      <div><h1><a href="${yt(v.id)}" target="_blank" rel="noopener" style="text-decoration:none">${esc(v.t)}</a></h1>
        <div class="sub"><a href="channel.html?id=${encodeURIComponent(ch.id || "")}">${esc(ch.name || "")}</a> · published ${pubDate} (${age(v.p)} ago)
          ${v.f === "S" ? '<span class="fmt">Short</span>' : ""}${v.tag ? `<span class="tag">${TAG[v.tag]}</span>` : ""}</div>
        ${d && d.paid ? `<div class="promo">Includes paid promotion (declared by the creator). Most likely promotion link: ${d.link ? linkCell(d.link, d.link) + " " + (d.lt ? typeBadge(d.lt) : "") : "none"}</div>` : ""}
      </div></div>
    <div class="tabs">${Object.entries(TABS).map(([k, t]) => `<button type="button" data-t="${k}" class="${k === tab ? "on" : ""}">${t.label}</button>`).join("")}</div>
    <div class="tiles" id="tiles"></div>
    <div class="chartbox"><div class="sub" style="margin-bottom:8px">Views per hour, by day (last 28 days of tracking)</div><div id="chart"></div></div>
    ${d && d.links && d.links.length ? `<h2 class="h2">Links in the description (${d.links.length})</h2>
      <table class="tbl lk"><thead><tr><th class="l">#</th><th class="l">Type</th><th class="l">Link</th><th class="l">Text around it</th></tr></thead><tbody>
      ${d.links.map(([pos, t, url, label, short, sub, line]) => `<tr><td class="l dim">${pos}</td><td class="l">${typeBadge(t, short)}${sub ? `<div>${subBadge(sub)}</div>` : ""}</td>
        <td class="l">${t === "coupon" ? `<b>${esc(label)}</b>` : `${t === "youtube" || url.startsWith("@") ? esc(label) + "<br>" : ""}${url.startsWith("@") ? "" : linkCell(url, url)}`}</td><td class="l line">${esc(line)}</td></tr>`).join("")}
      </tbody></table>` : ""}
    <p class="note">${d ? "" : "Only a summary is available for this video: detail with the chart is kept for tagged and promoted videos. "}Statistics are kept for 29 days (YouTube allows 30), so there is no lifetime curve.</p>`;

  function drawTiles() {
    const t = TABS[tab];
    $("#tiles").innerHTML = [
      tile(`Views · ${t.label}`, t.views == null ? dash() : t.views.toLocaleString("en-IN"), t.note),
      tile(`Views/hour · ${t.label}`, t.vph == null ? dash() : num(t.vph)),
      tile("Outlier", v.o == null ? dash() : fx(v.o), v.o == null ? "Not scored: fewer than 5 earlier uploads of this format" : `views ÷ expected ${num0(v.ex ?? (v.n != null ? v.n * (v.sh ?? 1) : null))}`),
      tile("Channel normal", num(v.n), v.n == null ? "" : `median views of the ${v.np ?? 10} uploads before it${v.sh != null && v.sh < 1 ? ` · age shape ${v.sh} (expected share of normal at this age)` : ""}`),
      ...(v.x7 != null ? [tile("Week vs new uploads", fx(v.x7), "7-day gain ÷ the median 7-day gain of the channel's 8–90-day uploads")] : []),
      tile("Engagement", engagement == null ? dash() : `${engagement.toFixed(2)}%`, "(likes + comments) ÷ views"),
      tile("Views now", num(views)),
      tile("Likes", likes == null ? dash() : num(likes), likes == null && d ? "Hidden by the creator" : ""),
      tile("Comments", comments == null ? dash() : num(comments)),
      tile("7-day gain", gain(v.g7)),
    ].join("");
    for (const b of document.querySelectorAll(".tabs button")) b.classList.toggle("on", b.dataset.t === tab);
  }
  for (const b of document.querySelectorAll(".tabs button")) b.addEventListener("click", () => { tab = b.dataset.t; drawTiles(); });
  drawTiles();

  // One point per day: views gained since the previous snapshot ÷ hours between them.
  const points = [];
  if (s.length && (s[0][0] - v.p) / 3600 <= 36) points.push([s[0][0], s[0][1] / Math.max(1, (s[0][0] - v.p) / 3600)]);
  for (let i = 1; i < s.length; i++) {
    const h = (s[i][0] - s[i - 1][0]) / 3600;
    if (h > 0) points.push([s[i][0], Math.max(0, (s[i][1] - s[i - 1][1]) / h)]);
  }
  const box = $("#chart");
  if (points.length < 2) { box.innerHTML = `<div class="dim">${d ? "The chart needs at least two daily snapshots." : "No chart for this video."}</div>`; return; }
  if (!window.Chart) { box.innerHTML = `<div class="dim">The chart library could not load.</div>`; return; }
  box.innerHTML = `<canvas></canvas>`;
  const css = getComputedStyle(document.documentElement);
  const accent = css.getPropertyValue("--accent").trim(), muted = css.getPropertyValue("--muted").trim(), line = css.getPropertyValue("--line").trim();
  new window.Chart($("canvas", box), {
    type: "line",
    data: {
      labels: points.map(([t]) => new Date(t * 1000).toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short" })),
      datasets: [{ data: points.map(([, y]) => Math.round(y * 10) / 10), borderColor: accent, backgroundColor: accent + "33", fill: true, tension: 0.25, pointRadius: 3 }],
    },
    options: {
      maintainAspectRatio: false, plugins: { legend: { display: false } },
      scales: { x: { ticks: { color: muted }, grid: { color: line } },
        y: { beginAtZero: true, ticks: { color: muted, callback: (x) => compact.format(x) }, grid: { color: line } } },
    },
  });
}


// ---------------------------------------------------------------- Channelytics (channel.html)

const CX_DEFAULTS = { id: "", tab: "overview", type: "", period: "", fresh: "", sort: "last", q: "",
  vq: "", vf: "L", vp: "", vtag: "", vminv: "", vsort: "d7" };
const CX_TABS = [["overview", "Overview"], ["promotions", "Promotions"], ["links", "Their links"], ["videos", "Videos"],
  ["promoted", "Promoted videos"]];
const CX_TYPES = [["sponsor", "Sponsors"], ["affiliate", "Affiliates"], ["coupon", "Coupons"], ["own", "Own products"],
  ["booking", "Booking & leads"], ["short", "Short links"]];
const CX_DISCLAIMER = "Estimate from our daily tracking of this channel's public videos. Excludes private and deleted videos and the first hours of brand-new uploads. Snapshot times vary by a few hours.";
const fmtDate = (p) => (p ? new Date(p * 1000).toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", year: "numeric" }) : "–");
const pct = (a, b) => (a == null || !b ? null : Math.round(((a - b) / b) * 100));
const channelUrl = (c) => `https://www.youtube.com/${c.handle ? "@" + encodeURIComponent(c.handle) : "channel/" + encodeURIComponent(c.id)}`;

async function channelPage() {
  const state = readState(CX_DEFAULTS);
  if (state.vf !== "S") state.vf = "L";
  const c = CH_BY_ID[state.id];
  $("#app").innerHTML = header("channels") + `<main class="wrap"><p class="loading">Loading channel…</p></main>`;
  const main = $("main");
  if (!c) { main.innerHTML = `<div class="empty">This channel is not tracked (or the link is wrong). <a href="channels.html">All channels →</a></div>`; return; }
  let d;
  try { d = await getJSON(`channels/${encodeURIComponent(c.id)}.json`); }
  catch (e) { main.innerHTML = `<div class="empty">Could not load this channel (${esc(e.message)}).</div>`; return; }
  document.title = `${c.name} · Channelytics`;
  const videos = objects(d.videos);
  // Lines are stored once per file: row.line and row.li[k] are numbers in d.texts.
  const promos = objects(d.promos).map((r) => ({ ...r, line: d.texts[r.line] || "", li: r.li.map((t) => d.texts[t] || "") }));
  const about = (d.about || "").trim();
  const ABOUT_MAX = 300;

  main.innerHTML = `
    <div class="crumb"><a href="channels.html">Channels</a> › <b>${esc(c.name)}</b></div>
    <div class="chead">
      ${c.thumb ? `<img alt="" src="${esc(c.thumb)}">` : `<span class="ph"></span>`}
      <div class="who"><h1><a href="${channelUrl(c)}" target="_blank" rel="noopener">${esc(c.name)}</a>
        ${c.handle ? `<span class="handle">@${esc(c.handle.replace(/^@/, ""))}</span>` : ""}</h1>
        <div class="chips">${[...channelNiches(c), c.lang, c.country, c.status === "inactive" ? "Inactive" : ""].filter(Boolean).map((x) => `<span class="chip">${esc(x)}</span>`).join("")}
          ${d.joined ? `<span class="chip">Joined ${esc(new Date(d.joined * 1000).toLocaleDateString("en-IN", { month: "short", year: "numeric" }))}</span>` : ""}</div></div>
      <div class="big">
        <div><b>${num(c.subs)}</b><span>subscribers</span></div>
        <div><b>${num(d.total_views)}</b><span>total views</span></div>
        <div><b>${num(c.videos)}</b><span>videos</span></div></div>
    </div>
    ${about ? `<div class="about"><div class="k">About</div><div id="about-text"></div></div>` : ""}
    ${cxContactStrip(d.contacts || [])}
    <div class="ctabs" role="tablist">${CX_TABS.map(([k, l]) => `<button type="button" role="tab" data-tab="${k}">${l}<span class="n" data-n="${k}"></span></button>`).join("")}</div>
    <div id="cbody"></div>`;

  if (about) {
    const box = $("#about-text");
    const short = about.length > ABOUT_MAX;
    const drawAbout = (open) => {
      box.innerHTML = `<span class="txt">${esc(open || !short ? about : about.slice(0, ABOUT_MAX).trimEnd() + "…")}</span>${short ? ` <button type="button" class="more">${open ? "less ▴" : "more ▾"}</button>` : ""}`;
      if (short) $(".more", box).addEventListener("click", () => drawAbout(!open));
    };
    drawAbout(false);
  }
  for (const b of document.querySelectorAll(".ctabs button")) b.addEventListener("click", () => { state.tab = b.dataset.tab; show(); });
  $("#all-contacts")?.addEventListener("click", (e) => { e.preventDefault(); state.tab = "links"; show(); $("#contacts")?.scrollIntoView(); });

  // Tab counts: promotions for the whole channel; videos for the chosen format.
  const tabCounts = () => {
    const ofF = videos.filter((x) => x.f === state.vf);
    const n = { promotions: promos.length, videos: ofF.length, promoted: ofF.filter((x) => x.paid).length };
    for (const el of document.querySelectorAll(".ctabs [data-n]")) {
      const k = el.dataset.n;
      el.textContent = n[k] != null ? n[k].toLocaleString("en-IN") : "";
      el.title = k === "videos" || k === "promoted" ? FMT_NAME[state.vf] : "";
    }
  };
  // The Long / Shorts switch inside a tab: redraws the tab, the counts and the menu links.
  state.setF = (f, redraw) => { state.vf = f === "S" ? "S" : "L"; setFormat(state.vf); tabCounts(); writeState(state, CX_DEFAULTS); redraw(); };

  function show() {
    tabCounts();
    for (const b of document.querySelectorAll(".ctabs button")) b.classList.toggle("on", b.dataset.tab === state.tab);
    writeState(state, CX_DEFAULTS);
    const body = $("#cbody");
    if (state.tab === "promotions") return cxPromotions(body, state, promos, videos, c, show);
    if (state.tab === "links") return cxLinks(body, d);
    if (state.tab === "videos") return cxVideos(body, state, videos);
    if (state.tab === "promoted") return cxPromoted(body, state, videos, promos);
    return cxOverview(body, state, d, c, promos, videos, show);
  }
  show();
}

function cxOverview(body, state, d, c, promos, videos, show) {
  const v = d.views, k = d.content;
  const tile = (label, w, prevLabel) => {
    if (w.g == null) return `<div class="tile wait"><div class="k">${label}</div><div class="v sm">${w.wait ? `Available in ${w.wait} more day${w.wait > 1 ? "s" : ""}` : "Not available (gap in snapshots)"}</div></div>`;
    const ch = pct(w.g, w.prev);
    return `<div class="tile"><div class="k">${label}</div><div class="v">${num(w.g)}</div>
      ${ch == null ? (prevLabel ? `<div class="h">${w.prev == null ? "Comparison needs more days" : ""}</div>` : "") : `<div class="h ${ch >= 0 ? "up" : "down"}">${ch >= 0 ? "▲" : "▼"} ${Math.abs(ch)}% vs ${prevLabel}</div>`}</div>`;
  };
  const perDay = v["7"].g != null ? v["7"].g / 7 : v["1"].g;
  const topKey = v["7"].g != null ? "d7" : "d1";
  const top = videos.filter((x) => x[topKey] != null && x.f === state.vf).sort((a, b) => b[topKey] - a[topKey]).slice(0, 5);
  const gainSum = v[topKey === "d7" ? "7" : "1"].g || 0;
  const maxM = Math.max(1, ...d.months.map(([, l, s]) => l + s));
  const yearMonths = d.months.filter((_, i) => i % 6 === 0 || i === d.months.length - 1);
  const money = CX_TYPES.map(([t, label]) => {
    const rows = t === "coupon" ? promos.filter((r) => r.codes.length) : promos.filter((r) => r.type === t);
    const n = t === "coupon" ? new Set(rows.flatMap((r) => r.codes)).size : rows.length;
    // Names of brands first: a short link (bit.ly) says nothing until opened.
    const names = rows.slice().sort((a, b) => a.short - b.short || b.last - a.last).slice(0, 3)
      .map((r) => t === "coupon" ? r.codes[0] : r.label);
    return [t, label, n, names];
  });
  body.innerHTML = `
    <h2 class="h2">Views gained</h2>
    <div class="tiles cx5">
      ${tile("Last 24 hours", v["1"], "the day before")}
      ${tile("Last 7 days", v["7"], "the 7 days before")}
      ${tile("Last 28 days", v["28"], "")}
      <div class="tile"><div class="k">Average per day${v["7"].g != null ? " (7 d)" : ""}</div><div class="v">${perDay == null ? dash() : num(perDay)}</div></div>
      <div class="tile"><div class="k">Subscribers, 7 days</div><div class="v">${c.subs_7d == null ? dash() : gain(c.subs_7d)}</div>${c.subs_7d == null ? `<div class="h">Needs 7 days of channel stats</div>` : ""}</div>
    </div>
    <p class="note disc">${CX_DISCLAIMER}</p>

    <div class="cgrid">
      <div class="card"><h3>Content and frequency</h3>
        <div class="kv">
          <div><span>Uploads per week (last 4 weeks)</span><b>${k.wk_now}</b><em>usually ${k.wk_usual}</em></div>
          <div><span>Usual gap between uploads</span><b>${k.gap == null ? "–" : `${k.gap} day${k.gap === 1 ? "" : "s"}`}</b><em>last 50 uploads</em></div>
          <div><span>Usual posting days</span><b>${k.days.length ? esc(k.days.join(", ")) : "No pattern"}</b><em>last 12 months, IST</em></div>
          <div><span>Last upload</span><b>${k.last ? age(k.last) + " ago" : "–"}</b><em>${fmtDate(k.last)}</em></div>
          <div><span>Median views, long</span><b>${num(k.med_long)}</b><em>last 30 over 7 days old</em></div>
          <div><span>Median views, Shorts</span><b>${num(k.med_short)}</b><em>last 30 over 7 days old</em></div>
        </div>
        <div class="split"><span style="flex:${k.long || 0}" class="L"></span><span style="flex:${k.short || 0}" class="S"></span></div>
        <div class="legend"><span><i class="L"></i>Long ${k.long.toLocaleString("en-IN")}</span><span><i class="S"></i>Shorts ${k.short.toLocaleString("en-IN")}</span>
          <span>Tags today: ${c.T} trending · ${c.R} rising · ${c.E} evergreen · ${c.S} strong</span></div>
      </div>
      <div class="card"><h3>Uploads per month <span class="dim">(last 24 months)</span></h3>
        <div class="bars">${d.months.map(([m, l, s]) => `<div title="${m}: ${l} long, ${s} Shorts"><span class="S" style="height:${(s / maxM) * 100}%"></span><span class="L" style="height:${(l / maxM) * 100}%"></span></div>`).join("")}</div>
        <div class="axis">${yearMonths.map(([m]) => `<span>${new Date(m + "-01").toLocaleDateString("en-IN", { month: "short", year: "numeric" })}</span>`).join("")}</div>
        <div class="legend"><span><i class="L"></i>Long</span><span><i class="S"></i>Shorts</span></div>
      </div>
    </div>

    <div class="fmtbar"><h2 class="h2" style="margin:0">What drove views ${topKey === "d7" ? "this week" : "in the last 24 hours"} <span class="dim">(top 5 ${state.vf === "S" ? "Shorts" : "long videos"} by views gained; share of all the channel's views)</span></h2>${fmtSwitch("o-format", state.vf)}</div>
    ${top.length ? `<table class="tbl"><thead><tr><th class="l"></th><th class="l">Video</th><th>Published</th><th>Gained</th><th>Share of channel</th></tr></thead><tbody>
      ${top.map((x) => `<tr><td class="thumb"><a href="${yt(x.id)}" target="_blank" rel="noopener"><img loading="lazy" alt="" src="https://i.ytimg.com/vi/${encodeURIComponent(x.id)}/mqdefault.jpg"></a></td>
        <td class="l title"><a href="${yt(x.id)}" target="_blank" rel="noopener">${esc(x.t)}</a><div class="badges">${x.f === "S" ? '<span class="fmt">Short</span>' : ""}${x.tag ? `<span class="tag">${TAG[x.tag]}</span>` : ""}<a class="det" href="video.html?id=${encodeURIComponent(x.id)}" target="_blank" rel="noopener">Details ↗</a></div></td>
        <td class="m" data-k="Published">${age(x.p)} ago</td><td class="m" data-k="Gained"><b>${gain(x[topKey])}</b></td>
        <td class="m" data-k="Share">${gainSum ? Math.round((x[topKey] / gainSum) * 100) + "%" : dash()}</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">${videos.some((x) => x[topKey] != null) ? `No ${state.vf === "S" ? "Shorts" : "long videos"} gained views in this period.` : "Needs two days of snapshots."}</div>`}

    <h2 class="h2">Money at a glance <span class="dim">(from the links in their video descriptions, all time; click a card to see the list)</span></h2>
    <div class="money">${money.map(([t, label, n, names]) => `<button type="button" class="mcard m-${t}" data-type="${t}">
        <span class="k">${label}</span><b>${n}</b><span class="names">${n ? esc(names.join(", ")) + (n > 3 ? "…" : "") : "None found"}</span></button>`).join("")}
    </div>`;
  for (const r of body.querySelectorAll('input[name="o-format"]')) r.addEventListener("change", () => state.setF(r.value, show));
  for (const b of body.querySelectorAll(".mcard[data-type]")) b.addEventListener("click", () => {
    Object.assign(state, { tab: "promotions", type: b.dataset.type, period: "", fresh: "" });
    show(); scrollTo(0, 0);
  });
}

function cxPromotions(body, state, promos, videos, c, show) {
  const open = new Set();
  let shownVids = {};
  body.innerHTML = `
    <div class="filters cxf">
      <select id="p-period" aria-label="Period">${PERIODS.map(([k, l]) => opt(k, l, state.period)).join("")}</select>
      <label class="chk"><input type="checkbox" id="p-fresh"${state.fresh ? " checked" : ""}> New only <span class="dim">(first seen in this period)</span></label>
      <select id="p-sort" aria-label="Sort">${opt("last", "Latest first", state.sort)}${opt("first", "Newest first seen", state.sort)}${opt("n", "Most videos", state.sort)}${opt("views", "Most views", state.sort)}</select>
      <input type="search" id="p-q" placeholder="Search brand, link or code" value="${esc(state.q)}" aria-label="Search promotions">
      <button type="button" id="p-csv">Download CSV</button>
    </div>
    <div class="dchips" id="p-types"></div>
    <div id="p-note" class="bar"></div>
    <div id="p-list"></div>
    <p class="note">One row per brand or link found in this channel's video descriptions. Coupon codes are shown with the brand they belong to. Click a row to see its videos. Types and markers follow the <a href="links.html">Links page</a> rules.</p>`;

  const cutoff = () => (state.period ? nowSec() - Number(state.period) * 86400 : null);
  function inPeriod(r) {
    const lo = cutoff();
    if (lo == null) return { ...r, pn: r.n, pv: r.views, pvids: r.vids };
    const pvids = r.vids.filter((i) => (videos[i].p || 0) >= lo);
    return { ...r, pn: pvids.length, pv: pvids.reduce((s, i) => s + (videos[i].v || 0), 0), pvids };
  }
  function base() {
    const q = state.q.trim().toLowerCase(), lo = cutoff();
    return promos.map(inPeriod).filter((r) => r.pn > 0 && (!state.fresh || lo == null || r.first >= lo) &&
      (!q || r.label.toLowerCase().includes(q) || r.url.toLowerCase().includes(q) || r.codes.some((x) => x.toLowerCase().includes(q))));
  }
  const ofType = (r, t) => (t === "coupon" ? r.codes.length > 0 : r.type === t);
  function draw() {
    writeState(state, CX_DEFAULTS);
    const all = base();
    $("#p-types").innerHTML = [["", "All", all.length], ...CX_TYPES.map(([t, l]) => [t, l, all.filter((r) => ofType(r, t)).length])]
      .map(([t, l, n]) => `<button type="button" class="dchip${state.type === t ? " on" : ""}${t ? ` dt-${t}` : ""}" data-t="${t}">${l} <b>${n}</b></button>`).join("");
    for (const b of $("#p-types").querySelectorAll("button")) b.addEventListener("click", () => { state.type = b.dataset.t; draw(); });
    const list = all.filter((r) => !state.type || ofType(r, state.type));
    const key = { last: (r) => r.last, first: (r) => r.first, n: (r) => r.pn, views: (r) => r.pv }[state.sort] || ((r) => r.last);
    list.sort((a, b) => key(b) - key(a) || b.pn - a.pn);
    $("#p-note").innerHTML = `<span>${list.length} of ${promos.length} promotions${state.period ? ` · counts for ${periodName(state.period)}` : ""}${state.fresh && state.period ? " · first seen in this period only" : ""}</span>`;
    $("#p-csv").onclick = () => download(`${c.name.replace(/[^\w-]+/g, "_")}-promotions.csv`, cxCSV(list, videos, c), "text/csv");
    if (!list.length) { $("#p-list").innerHTML = `<div class="empty">${promos.length ? "No promotions match these filters." : "No promotion links found in this channel's descriptions."}</div>`; return; }
    $("#p-list").innerHTML = `<table class="tbl lk cxp"><thead><tr><th class="l"></th><th class="l">Brand / link</th><th class="l">Type</th><th class="l">Code(s)</th><th>First seen</th><th>Last seen</th><th>Videos</th><th>Views</th><th title="Videos with YouTube's paid-promotion flag">Paid flag</th></tr></thead><tbody>
      ${list.map((r) => `<tr class="prow${open.has(r.key) ? " open" : ""}" data-k="${esc(r.key)}" tabindex="0" aria-expanded="${open.has(r.key)}">
        <td class="l caret">${open.has(r.key) ? "▾" : "▸"}</td>
        <td class="l"><b>${esc(r.label)}</b>${r.url && /^https?:/i.test(r.url) ? `<div class="sub">${linkCell(r.url, r.url.replace(/^https?:\/\/(www\.)?/i, "").slice(0, 60))}</div>` : ""}${r.subs ? `<div>${subBadge(r.subs)}</div>` : ""}</td>
        <td class="l">${typeBadge(r.type, r.short)}</td>
        <td class="l code">${r.codes.length ? r.codes.map((x) => `<code>${esc(x)}</code>`).join(" ") : dash()}</td>
        <td class="m" data-k="First">${fmtDate(r.first)}</td><td class="m" data-k="Last">${age(r.last)} ago</td>
        <td class="m" data-k="Videos">${r.pn}</td><td class="m" data-k="Views">${num(r.pv)}</td>
        <td class="m" data-k="Paid">${r.paid ? r.paid : dash()}</td></tr>
        ${open.has(r.key) ? `<tr class="pvids"><td colspan="9">${cxPromoVideos(r, videos, shownVids[r.key] || 25)}</td></tr>` : ""}`).join("")}
      </tbody></table>`;
    for (const tr of $("#p-list").querySelectorAll("tr.prow")) {
      const toggle = () => { const k = tr.dataset.k; open.has(k) ? open.delete(k) : open.add(k); draw(); };
      tr.addEventListener("click", (e) => { if (!e.target.closest("a")) toggle(); });
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
    }
    for (const b of $("#p-list").querySelectorAll("button.allv")) b.addEventListener("click", () => { shownVids[b.dataset.k] = Infinity; draw(); });
  }
  $("#p-period").addEventListener("change", (e) => { state.period = e.target.value; draw(); });
  $("#p-fresh").addEventListener("change", (e) => { state.fresh = e.target.checked ? "1" : ""; if (state.fresh && !state.period) { state.period = "90"; $("#p-period").value = "90"; } draw(); });
  $("#p-sort").addEventListener("change", (e) => { state.sort = e.target.value; draw(); });
  $("#p-q").addEventListener("input", (e) => { state.q = e.target.value; draw(); });
  draw();
}

function cxPromoVideos(r, videos, limit) {
  const ids = r.pvids;
  const lineOf = new Map(r.vids.map((i, k) => [i, r.li[k]]));
  const rows = ids.slice(0, limit).map((i) => {
    const x = videos[i];
    const line = lineOf.get(i) || r.line;
    return `<div class="pv"><a href="${yt(x.id)}" target="_blank" rel="noopener"><img loading="lazy" alt="" src="https://i.ytimg.com/vi/${encodeURIComponent(x.id)}/mqdefault.jpg"></a>
      <div><a href="${yt(x.id)}" target="_blank" rel="noopener" class="t">${esc(x.t)}</a>
        <div class="sub">${fmtDate(x.p)} · ${num(x.v)} views${x.paid ? " · paid-promotion flag" : ""} · <a class="det" href="video.html?id=${encodeURIComponent(x.id)}" target="_blank" rel="noopener">Details ↗</a></div>
        <div class="line">“${esc(line)}”</div></div></div>`;
  }).join("");
  const more = ids.length > limit ? `<button type="button" class="allv" data-k="${esc(r.key)}">Show all ${ids.length} videos</button>` : "";
  return `<div class="pvs"><div class="sub">Videos with this ${r.type === "coupon" ? "code" : "link"}, newest first, and the line from the description it sits on</div>${rows}${more}</div>`;
}

function cxCSV(list, videos, c) {
  const cols = ["brand", "type", "markers", "codes", "url", "first_seen", "last_seen", "videos", "views", "paid_flag_videos", "latest_line", "channel"];
  const q = (x) => { const s = String(x ?? ""); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
  const day = (p) => (p ? new Date(p * 1000).toISOString().slice(0, 10) : "");
  return "﻿" + [cols.join(","), ...list.map((r) => [r.label, r.type, r.subs, r.codes.join(" "), r.url, day(r.first), day(r.last), r.pn, r.pv, r.paid, r.line, c.name].map(q).join(","))].join("\n") + "\n";
}

function cxLinks(body, d) {
  const cts = d.contacts || [];
  const contactsHtml = `<h2 class="h2" id="contacts">Own emails and WhatsApp</h2>
    ${cts.length ? `<table class="tbl lk"><thead><tr><th class="l">Contact</th><th class="l">Marker</th><th>Videos</th><th>Share of videos</th><th>Last used</th></tr></thead><tbody>
      ${cts.map(([kind, label, url, n, share, subs, last]) => `<tr><td class="l">${kind === "email" ? "✉ " + linkCell(url) : "WhatsApp " + linkCell(url, label.replace(/^WhatsApp /, ""))}</td>
        <td class="l">${subBadge(subs.split(",").filter((x) => x !== "self").join(",")) || dash()}</td><td class="m" data-k="Videos">${n}</td><td class="m" data-k="Share">${share >= 0.01 ? Math.round(share * 100) + "%" : "under 1%"}</td>
        <td class="m" data-k="Last">${age(last)} ago</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">No own email or WhatsApp number found in this channel's descriptions.</div>`}
    <p class="note">Other people's emails and numbers found in the descriptions (sponsors, guests, companies) are on the <a href="links.html?tab=email">Links page</a>.</p>`;
  if (!d.links.length) { body.innerHTML = contactsHtml + `<h2 class="h2">Standing links</h2><div class="empty">No standing links: no link appears in at least a quarter of this channel's descriptions.</div>`; return; }
  const groups = {};
  for (const [g, label, url, n, share, t] of d.links) (groups[g] ||= []).push({ label, url, n, share, t });
  body.innerHTML = contactsHtml + `<h2 class="h2">Standing links</h2><p class="blurb">The links this channel puts on most of its videos (in at least a quarter of its descriptions): its standing footer. YouTube's API no longer gives out the About-page links, so this is the closest match.</p>
    <div class="topics">${Object.entries(groups).map(([g, items]) => `<div class="card"><h3>${esc(g)}</h3>
      <ul class="slinks">${items.map((x) => `<li><span>${/^https?:/i.test(x.url) ? linkCell(x.url, x.url.replace(/^https?:\/\/(www\.)?/i, "")) : `<b>${esc(x.label)}</b>`}</span>
        <span class="dim">on ${Math.round(x.share * 100)}% of videos (${x.n})</span></li>`).join("")}</ul></div>`).join("")}</div>`;
}

function cxVideos(body, state, videos) {
  let page = 1, current = [];
  const c = CH_BY_ID[state.id] || {};
  body.innerHTML = `
    <div class="filters cxf">
      ${fmtSwitch("v-f", state.vf, { L: videos.filter((x) => x.f === "L").length, S: videos.filter((x) => x.f === "S").length })}
      <input type="search" id="v-q" placeholder="Search titles" value="${esc(state.vq)}" aria-label="Search titles">
      <select id="v-tag" aria-label="Tag">${TAG_FILTER.map(([v, l]) => opt(v, l, state.vtag)).join("")}</select>
      ${minViewsInput("v-minv", state.vminv)}
      <select id="v-p" aria-label="Promotion">${opt("", "Any video", state.vp)}${opt("any", "Has a promotion", state.vp)}${opt("paid", "Paid-promotion flag", state.vp)}${CX_TYPES.map(([t, l]) => opt(t, `Has: ${l.toLowerCase()}`, state.vp)).join("")}</select>
      <select id="v-s" aria-label="Sort">${opt("d7", "Views gained, 7 days", state.vsort)}${opt("d1", "Views gained, 24 hours", state.vsort)}${opt("o", "Outlier score", state.vsort)}${opt("v", "Total views", state.vsort)}${opt("p", "Newest", state.vsort)}</select>
      <button type="button" id="v-csv" class="csv" title="Every video that passes the filters, in the current order">Download CSV</button>
    </div>
    <div class="bar"><span id="v-count"></span></div><div id="v-list"></div><div class="pager" id="v-pager"></div>
    <p class="note">Outlier = views ÷ expected (the median views of the 10 uploads before it, same format, × the age shape under 28 days). ${CX_DISCLAIMER}</p>`;
  function draw() {
    writeState(state, CX_DEFAULTS);
    const q = state.vq.trim().toLowerCase();
    const minv = Number(state.vminv) || 0;
    const ofF = videos.filter((x) => x.f === state.vf);
    const list = ofF.filter((x) => (!q || (x.t || "").toLowerCase().includes(q)) && tagMatch(x.tag, state.vtag) && (!minv || (x.v ?? 0) >= minv) &&
      (!state.vp || (state.vp === "any" ? !!x.pt : state.vp === "paid" ? !!x.paid : x.pt.split(",").includes(state.vp))));
    const k = state.vsort;
    list.sort((a, b) => (b[k] ?? -1) - (a[k] ?? -1) || (b.p || 0) - (a.p || 0));
    current = list;
    const pages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
    page = Math.min(page, pages);
    $("#v-count").textContent = `${list.length.toLocaleString("en-IN")} of ${ofF.length.toLocaleString("en-IN")} ${state.vf === "S" ? "Shorts" : "long videos"}`;
    const rows = list.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
    $("#v-list").innerHTML = rows.length ? `<table class="tbl"><thead><tr><th class="l"></th><th class="l">Video</th><th>Published</th><th>Views</th><th title="Views ÷ expected views">Outlier</th><th>+24 h</th><th>+7 d</th><th class="l">Promotion</th></tr></thead><tbody>
      ${rows.map((x) => `<tr><td class="thumb"><a href="${yt(x.id)}" target="_blank" rel="noopener"><img loading="lazy" alt="" src="https://i.ytimg.com/vi/${encodeURIComponent(x.id)}/mqdefault.jpg"></a></td>
        <td class="l title"><a href="${yt(x.id)}" target="_blank" rel="noopener" title="${esc(x.t)}">${esc(x.t)}</a>
          <div class="badges">${x.f === "S" ? '<span class="fmt">Short</span>' : ""}${x.tag ? `<span class="tag">${TAG[x.tag]}</span>` : ""}<a class="det" href="video.html?id=${encodeURIComponent(x.id)}" target="_blank" rel="noopener">Details ↗</a></div></td>
        <td class="m" data-k="Published">${age(x.p)} ago</td><td class="m" data-k="Views">${num(x.v)}</td>
        <td class="m${x.o == null ? " blank" : ""}" data-k="Outlier">${x.o == null ? dash() : `<span class="x ${x.o >= META.thresholds.trending ? "hot" : ""}">${fx(x.o)}</span>`}</td>
        <td class="m${x.d1 == null ? " blank" : ""}" data-k="24 h">${gain(x.d1)}</td><td class="m${x.d7 == null ? " blank" : ""}" data-k="7 d">${gain(x.d7)}</td>
        <td class="l">${x.pt ? x.pt.split(",").map((t) => typeBadge(t)).join("") : ""}${x.paid ? `<span class="ls" title="YouTube's includes-paid-promotion flag">Paid flag</span>` : ""}</td></tr>`).join("")}
      </tbody></table>` : `<div class="empty">No ${state.vf === "S" ? "Shorts" : "long videos"} match these filters.</div>`;
    $("#v-pager").innerHTML = pages > 1 ? `<button type="button" id="v-prev"${page <= 1 ? " disabled" : ""}>← Previous</button><span>Page ${page} of ${pages}</span><button type="button" id="v-next"${page >= pages ? " disabled" : ""}>Next →</button>` : "";
    if (pages > 1) {
      $("#v-prev").onclick = () => { page--; draw(); scrollTo(0, body.offsetTop); };
      $("#v-next").onclick = () => { page++; draw(); scrollTo(0, body.offsetTop); };
    }
  }
  let timer;
  $("#v-q").addEventListener("input", (e) => { state.vq = e.target.value; page = 1; draw(); });
  $("#v-minv").addEventListener("input", (e) => { clearTimeout(timer); timer = setTimeout(() => { state.vminv = e.target.value; page = 1; draw(); }, 250); });
  for (const r of body.querySelectorAll('input[name="v-f"]')) r.addEventListener("change", () => { page = 1; state.setF(r.value, draw); });
  $("#v-tag").addEventListener("change", (e) => { state.vtag = e.target.value; page = 1; draw(); });
  $("#v-p").addEventListener("change", (e) => { state.vp = e.target.value; page = 1; draw(); });
  $("#v-s").addEventListener("change", (e) => { state.vsort = e.target.value; page = 1; draw(); });
  $("#v-csv").addEventListener("click", () => download(`${(c.name || "channel").replace(/[^\w-]+/g, "_")}-videos-${state.vf === "S" ? "shorts" : "long"}.csv`,
    videoCSV(current.map((x) => ({ ...x, c: CHANNELS.indexOf(c), g1: x.d1, g7: x.d7 })),
      [["promotion_types", (r) => r.pt], ["paid_flag", (r) => (r.paid ? "yes" : "")]]), "text/csv"));
  draw();
}

// "on 83% of videos", or "on 2 videos" when that rounds to 0%.
const onVideos = (n, share) => (share >= 0.01 ? `on ${Math.round(share * 100)}% of videos` : `on ${n} video${n === 1 ? "" : "s"}`);

function cxContactStrip(cts) {
  // Only the channel's own contacts; other people's emails are on the Links page.
  if (!cts.length) return "";
  const shown = cts.slice(0, 4);
  return `<div class="contact"><span class="k">Contact</span>
    ${shown.map(([kind, label, url, n, share, subs]) => `<span class="ci">${kind === "email" ? "✉" : "WhatsApp"} ${linkCell(url, label.replace(/^WhatsApp /, ""))}
      ${subs.split(",").includes("biz") ? `<span class="ls">Business inquiries</span>` : ""}<span class="dim">${onVideos(n, share)}</span></span>`).join("")}
    ${cts.length > shown.length ? `<a href="#" id="all-contacts">${cts.length - shown.length} more →</a>` : ""}</div>`;
}

function cxPromoted(body, state, videos, promos) {
  // Each video's promotions, from the Promotions rows that list it.
  const promoOf = new Map();
  for (const r of promos) for (const i of r.vids) {
    if (!promoOf.has(i)) promoOf.set(i, []);
    promoOf.get(i).push(r);
  }
  const rank = { sponsor: 0, coupon: 1, affiliate: 2, short: 3, booking: 4, own: 5 };
  let page = 1;
  body.innerHTML = `
    <p class="blurb" style="margin-top:14px">Videos where the creator ticked YouTube's "includes paid promotion" box, newest first, with what the description promotes (sponsors first). Creators who don't tick the box are not listed: the Promotions tab has every link.</p>
    <div class="filters cxf">
      ${fmtSwitch("pp-f", state.vf)}
      <input type="search" id="pp-q" placeholder="Search titles or brands" value="${esc(state.vq)}" aria-label="Search promoted videos">
      <select id="pp-s" aria-label="Sort">${opt("p", "Newest", state.vsort === "p" ? "p" : "")}${opt("v", "Total views", state.vsort)}${opt("d7", "Views gained, 7 days", state.vsort)}</select>
    </div>
    <div class="bar"><span id="pp-count"></span></div><div id="pp-list"></div><div class="pager" id="pp-pager"></div>`;
  const all = videos.map((x, i) => ({ ...x, i })).filter((x) => x.paid);
  function draw() {
    writeState(state, CX_DEFAULTS);
    const q = state.vq.trim().toLowerCase();
    const list = all.filter((x) => x.f === state.vf).filter((x) => !q || (x.t || "").toLowerCase().includes(q) ||
      (promoOf.get(x.i) || []).some((r) => r.label.toLowerCase().includes(q) || r.codes.some((c) => c.toLowerCase().includes(q))));
    const k = ["v", "d7"].includes(state.vsort) ? state.vsort : "p";
    list.sort((a, b) => (b[k] ?? -1) - (a[k] ?? -1) || (b.p || 0) - (a.p || 0));
    const pages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
    page = Math.min(page, pages);
    $("#pp-count").textContent = `${list.length.toLocaleString("en-IN")} of ${all.filter((x) => x.f === state.vf).length.toLocaleString("en-IN")} paid-promotion ${state.vf === "S" ? "Shorts" : "long videos"}`;
    const rows = list.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
    $("#pp-list").innerHTML = rows.length ? `<table class="tbl lk"><thead><tr><th class="l"></th><th class="l">Video</th><th>Published</th><th>Views</th><th>+7 d</th><th class="l">What it promotes</th></tr></thead><tbody>
      ${rows.map((x) => {
        const ps = (promoOf.get(x.i) || []).slice().sort((a, b) => (rank[a.type] ?? 9) - (rank[b.type] ?? 9) || b.n - a.n);
        return `<tr><td class="thumb"><a href="${yt(x.id)}" target="_blank" rel="noopener"><img loading="lazy" alt="" src="https://i.ytimg.com/vi/${encodeURIComponent(x.id)}/mqdefault.jpg"></a></td>
        <td class="l title"><a href="${yt(x.id)}" target="_blank" rel="noopener" title="${esc(x.t)}">${esc(x.t)}</a>
          <div class="badges">${x.f === "S" ? '<span class="fmt">Short</span>' : ""}${x.tag ? `<span class="tag">${TAG[x.tag]}</span>` : ""}<a class="det" href="video.html?id=${encodeURIComponent(x.id)}" target="_blank" rel="noopener">Details ↗</a></div></td>
        <td class="m" data-k="Published">${fmtDate(x.p)}</td><td class="m" data-k="Views">${num(x.v)}</td>
        <td class="m${x.d7 == null ? " blank" : ""}" data-k="7 d">${gain(x.d7)}</td>
        <td class="l promo-list">${ps.length ? ps.slice(0, 4).map((r) => `<div>${typeBadge(r.type, r.short)} <b>${esc(r.label)}</b>${r.codes.length ? " " + r.codes.map((c) => `<code>${esc(c)}</code>`).join(" ") : ""}</div>`).join("") + (ps.length > 4 ? `<div class="dim">and ${ps.length - 4} more</div>` : "")
          : `<span class="dim">No promotion link found in the description</span>`}</td></tr>`;
      }).join("")}</tbody></table>` : `<div class="empty">${all.length ? "No paid-promotion videos match." : "This channel has no videos with YouTube's paid-promotion flag."}</div>`;
    $("#pp-pager").innerHTML = pages > 1 ? `<button type="button" id="pp-prev"${page <= 1 ? " disabled" : ""}>← Previous</button><span>Page ${page} of ${pages}</span><button type="button" id="pp-next"${page >= pages ? " disabled" : ""}>Next →</button>` : "";
    if (pages > 1) {
      $("#pp-prev").onclick = () => { page--; draw(); scrollTo(0, body.offsetTop); };
      $("#pp-next").onclick = () => { page++; draw(); scrollTo(0, body.offsetTop); };
    }
  }
  $("#pp-q").addEventListener("input", (e) => { state.vq = e.target.value; page = 1; draw(); });
  $("#pp-s").addEventListener("change", (e) => { state.vsort = e.target.value; page = 1; draw(); });
  for (const r of body.querySelectorAll('input[name="pp-f"]')) r.addEventListener("change", () => { page = 1; state.setF(r.value, draw); });
  draw();
}

// ---------------------------------------------------------------- links page (Phase 4c)

const LTYPES = {
  sponsor: ["Sponsors", "Sponsor", "Brands paying for the video: \u201csponsored by\u201d next to the link, a sponsor named anywhere in the description (\u201cThis video is sponsored by @opusclip\u201d), a SPONSORS heading, sponsor tracking tags. Promo wording (\u201cuse code\u201d, \u201c% off\u201d, \u201cfree trial\u201d) counts only when YouTube shows the video\u2019s paid-promotion flag; otherwise the link is an affiliate promo offer."],
  affiliate: ["Affiliate", "Affiliate", "Links that pay the creator a commission: amzn.to, ?tag= / ?ref= / ?via=, affiliate networks, \u201cgear I use\u201d, \u201caffiliate link\u201d."],
  coupon: ["Coupons", "Coupon", "Discount and promo codes (\u201cuse code KATE20 for 20% off\u201d), one row per code and brand. The brand comes from the link next to the code, else the sponsor the description names. A code in most of a channel\u2019s videos is a standing deal; a code tied to the creator\u2019s name is usually a paid-per-sale deal."],
  email: ["Emails", "Email", "Email addresses written in the descriptions, also the hidden forms (“name [at] site [dot] com”). “Own” is the creator’s (in most of their videos, or matching their name); “Someone else” is a guest, sponsor or company. “Business inquiries” means the line around it is about business, collabs, sponsorships or bookings."],
  own: ["Own products", "Own product", "What the creator sells: courses, communities (Skool), stores, newsletters, Patreon, their own website. A site in most of one channel's videos that no other channel uses counts as theirs."],
  booking: ["Booking & leads", "Booking", "Calls, forms and funnels: Calendly, Typeform, Google Forms, \u201cbook a call\u201d, \u201cfree training\u201d, webinars."],
  short: ["Short links", "Short link", "Every short link (bit.ly, tinyurl, geni.us \u2026), whatever its type. Short links are not followed: the words around each one decide its type, shown in the Type column. \u201cUnknown\u201d means nothing nearby says what it is: export them and ask an LLM."],
  youtube: ["YouTube", "YouTube", "Every YouTube link in the descriptions, grouped by kind: channels, videos, Shorts, live streams, playlists and other YouTube pages. Open a group to list its items, most used first; open one to see the videos linking it. A video linked from 3+ of a channel\u2019s videos is that channel\u2019s hero video: the one it keeps pushing."],
  people: ["Social", "Social", "Social profiles, pages, groups and @mentions, grouped by network and kind (Instagram profiles, Facebook groups, LinkedIn company pages, Telegram channels, @mentions …). Open a group to list its profiles, most used first; open a profile to see the videos linking it. The creator's own profiles (in most of their videos, or matching their name) are marked apart from other people: guests and collaborators."],
  other: ["Other", "Other", "Links no rule matched."],
};
const LSUB = { standing: ["In most videos", "In at least a quarter of this channel's descriptions: part of its footer"],
  self: ["Own", "The creator's own profile, channel or email"],
  biz: ["Business inquiries", "The line around this email is about business, collabs, sponsorships or bookings"], other: ["Someone else", "Another person: guest, collaborator or mention"],
  hero: ["Hero video", "Linked from 3 or more of this channel's videos"], cross: ["Other tracked channel", "A video or channel of another channel this site tracks"],
  channel: ["Channel link", "A link to a YouTube channel"],
  promo: ["Promo offer", "Promo wording (code, % off, free trial) without the video's paid-promotion flag or a named sponsor: most likely a referral or affiliate deal"],
  afftrack: ["Affiliate-tracked", "The description names this brand as the video's sponsor, and the link also carries affiliate tracking (?via=, ?ref= ...)"] };
function typeBadge(t, short) {
  const lab = t === "short" ? "Short link · unknown" : (LTYPES[t] || [t, t])[1] + (short ? " · short link" : "");
  return `<span class="lt lt-${esc(t)}">${esc(lab)}</span>`;
}
function subBadge(sub) {
  return sub.split(",").filter(Boolean).map((x) => `<span class="ls" title="${esc((LSUB[x] || ["", ""])[1])}">${esc((LSUB[x] || [x])[0])}</span>`).join("");
}

const LINK_DEFAULTS = { tab: "sponsor", q: "", sub: "", sort: "channels", item: "", period: "", group: "",
  niche: "", lang: "", country: "", channel: "" };
const PERIODS = [["", "All time"], ["30", "Last 30 days"], ["90", "Last 90 days"], ["365", "Last 12 months"]];
const PERIOD_IDX = { 30: 0, 90: 1, 365: 2 };
const NETS = { instagram: "Instagram", x: "X (Twitter)", tiktok: "TikTok", facebook: "Facebook", linkedin: "LinkedIn",
  threads: "Threads", telegram: "Telegram", whatsapp: "WhatsApp", discord: "Discord", snapchat: "Snapchat",
  pinterest: "Pinterest", twitch: "Twitch", reddit: "Reddit", bluesky: "Bluesky", medium: "Medium", substack: "Substack",
  youtube: "YouTube" };
const KINDS = { profiles: "profiles", posts: "posts", groups: "groups", channels: "channels", companies: "company pages",
  communities: "communities", servers: "servers", newsletters: "newsletters & blogs", contacts: "contact links",
  short: "profiles behind short links", other: "other links", videos: "videos", shorts: "Shorts", live: "live streams",
  playlists: "playlists" };
// Marker columns of the groups table, per tab: [marker, column, tooltip].
const GROUP_MARKS = {
  people: [["self", "Own", "The creator's own (in most of their videos, or matching their name). A profile can be someone's own and a guest on another channel, so Own + Someone else can exceed the total."],
    ["other", "Someone else", "Guests, collaborators and other people"]],
  youtube: [["hero", "Hero videos", "Videos a channel links from 3 or more of its videos"],
    ["self", "Own channel", "Links to the creator's own channel"],
    ["cross", "Other tracked channel", "Videos or channels of another channel this site tracks"]],
};
const GROUP_NOUN = { people: "profiles, pages and mentions", youtube: "channels, videos and playlists" };
function groupLabel(g) {
  if (g === "@:mentions") return "@mentions";
  const [net, kind] = g.split(":");
  if (net === "youtube" && kind === "other") return "YouTube · other pages (subscribe, community, search …)";
  return `${NETS[net] || net} · ${KINDS[kind] || kind}`;
}
const periodName = (p) => (PERIODS.find(([k]) => k === p) || PERIODS[0])[1].toLowerCase();
const chanFiltered = (s) => !!(s.niche || s.lang || s.country || s.channel);

// An item's counts for the chosen period and channels, added up from its
// per-channel breakdown `cs`: [channel, latest, then videos, views, paid for
// all time, 30, 90 and 365 days]. null when nothing is left.
function linkItemView(r, s) {
  const o = 2 + 3 * (PERIOD_IDX[s.period] == null ? 0 : PERIOD_IDX[s.period] + 1);
  let videos = 0, views = 0, paid = 0, channels = 0, last = 0;
  for (const e of r.cs || []) {
    if (!e[o] || !channelMatch(CHANNELS[e[0]] || {}, s)) continue;
    videos += e[o]; views += e[o + 1]; paid += e[o + 2]; channels += 1; last = Math.max(last, e[1]);
  }
  return videos ? { ...r, videos, views, paid, channels, last } : null;
}
// A row (one URL in one channel) for the chosen period and channels, or null.
function linkRowView(r, s) {
  if (!channelMatch(CHANNELS[r.c] || {}, s)) return null;
  const wi = PERIOD_IDX[s.period];
  if (wi == null || !r.w) return r;
  return r.w[wi][0] ? { ...r, n: r.w[wi][0], paid: r.w[wi][1] } : null;
}
function filterNote(s) {
  const parts = [];
  if (s.period) parts.push(periodName(s.period));
  if (s.niche) parts.push(s.niche);
  if (SCOPE.on && SCOPE_ROWS) parts.push(scopeName());
  if (s.lang) parts.push(s.lang);
  if (s.country) parts.push(s.country);
  if (s.channel) parts.push((CH_BY_ID[s.channel] || {}).name || s.channel);
  return parts.join(" · ");
}

async function linksPage() {
  const state = readState(LINK_DEFAULTS);
  if (!LTYPES[state.tab]) state.tab = "sponsor";
  const counts = META.links || {};
  $("#app").innerHTML = header("links") + `<main class="wrap"><h1>Links</h1>
    <p class="blurb">Every link and @mention in the tracked videos' descriptions, sorted into types by the link itself and the words around it. Short links are never opened. Rows count each site once per type; click one to see every link behind it, then copy or download them (for example, to ask an LLM what a group of bit.ly links promotes).</p>
    <div class="tabs" id="ltabs">${Object.entries(LTYPES).map(([k, [h]]) => `<button type="button" data-t="${k}" class="${k === state.tab ? "on" : ""}">${h}${counts[k] != null ? ` <span class="n">${linkCount(k).toLocaleString("en-IN")}</span>` : ""}</button>`).join("")}</div>
    <div id="lbody"><p class="loading">Loading…</p></div></main>`;
  // Switching tabs keeps the period and channel filters, and clears the rest.
  const KEEP = ["period", "niche", "lang", "country", "channel"];
  for (const b of document.querySelectorAll("#ltabs button")) b.addEventListener("click", () => {
    const kept = Object.fromEntries(KEEP.map((k) => [k, state[k]]));
    Object.assign(state, LINK_DEFAULTS, kept, { tab: b.dataset.t, page: 1 }); writeState(state, LINK_DEFAULTS);
    for (const x of document.querySelectorAll("#ltabs button")) x.classList.toggle("on", x === b);
    show();
  });
  const cache = {};
  const load = (name) => (cache[name] ||= getJSON(`links/${name}.json`));
  const set = (k, v, redraw) => { state[k] = v; state.page = 1; writeState(state, LINK_DEFAULTS); redraw(); };

  function periodChannelFilters() {
    return `<select id="f-period" aria-label="Period" title="Count only videos published in this period">${PERIODS.map(([k, l]) => opt(k, l, state.period)).join("")}</select>
      ${channelSelects(state)}
      <select id="f-channel" aria-label="Channel">${opt("", "All channels", state.channel)}${scopedChannels().sort((a, b) => a.name.localeCompare(b.name)).map((c) => opt(c.id, c.name, state.channel)).join("")}</select>`;
  }
  function bindPeriodChannel(redraw) {
    for (const k of ["period", "niche", "lang", "country", "channel"])
      $(`#f-${k}`)?.addEventListener("change", (e) => set(k, e.target.value, redraw));
  }

  async function show() {
    const box = $("#lbody");
    box.innerHTML = `<p class="loading">Loading…</p>`;
    let data;
    try { data = await load(state.tab); } catch (e) { box.innerHTML = `<div class="empty">No link data yet (${esc(e.message)}).</div>`; return; }
    if (state.item) return showItem(data);
    const all = objects(data).map((r) => (SCOPE_ROWS ? { ...r, cs: r.cs.filter((e) => inScope(e[0])) } : r)).filter((r) => r.cs.length);
    const subs = uniq(all.flatMap((r) => (r.subs || "").split(",")));
    const grouped = !!GROUP_MARKS[state.tab];
    const marks = GROUP_MARKS[state.tab] || [];
    const [h, , blurb] = LTYPES[state.tab];
    box.innerHTML = `<p class="blurb">${blurb}</p><p id="crumb"></p>
      <div class="filters"><input type="search" id="f-q" placeholder="Search ${esc(h.toLowerCase())}" value="${esc(state.q)}" aria-label="Search">
        ${periodChannelFilters()}
        ${subs.length ? `<select id="f-sub" aria-label="Marker">${opt("", "Any marker", state.sub)}${subs.map((x) => opt(x, (LSUB[x] || [x])[0], state.sub)).join("")}</select>` : ""}
        <button id="f-reset" type="button">Reset</button>
        <button id="dl-tab" type="button" title="Every link in this tab that passes the filters, one row per channel and URL">Download tab (.csv)</button></div>
      <div class="bar"><span id="count"></span><label>Sort by <select id="f-sort">
        ${opt("channels", grouped && !state.group ? "Items" : "Channels", state.sort)}${opt("videos", grouped && !state.group ? "Uses" : "Videos", state.sort)}${opt("views", "Views", state.sort)}${opt("last", "Latest use", state.sort)}${opt("paid", "Declared paid promotion", state.sort)}
      </select></label></div><div id="results"></div>`;

    function drawGroups(list) {
      // Social: one row per network and kind (Instagram profiles, Facebook groups, @mentions ...).
      const by = {};
      for (const r of list) {
        const key = r.group || "other:other";
        const g = (by[key] ||= { group: key, channels: 0, videos: 0, views: 0, paid: 0, last: 0, m: {} });
        g.channels += 1; g.videos += r.videos; g.views += r.views; g.paid += r.paid; g.last = Math.max(g.last, r.last);
        const ss = (r.subs || "").split(",");
        for (const [mk] of marks) if (ss.includes(mk)) g.m[mk] = (g.m[mk] || 0) + 1;
      }
      const k = state.sort;      // "channels" here means profiles / items, "videos" means uses
      const groups = Object.values(by).sort((a, b) => b[k] - a[k] || b.channels - a.channels || b.videos - a.videos);
      const note = filterNote(state);
      $("#count").textContent = `${groups.length} groups · ${list.length.toLocaleString("en-IN")} ${GROUP_NOUN[state.tab]}${note ? " · " + note : ""}`;
      $("#results").innerHTML = groups.length ? `<table class="tbl"><thead><tr><th class="l">Group</th><th>Items</th>
          ${marks.map(([, col, tip]) => `<th title="${esc(tip)}">${esc(col)}</th>`).join("")}
          <th title="Videos using them, summed over the group's items">Uses</th><th title="Views of those videos, summed over the group's items">Views</th><th>Latest use</th><th title="Uses in videos where the creator declared paid promotion">Declared paid</th></tr></thead><tbody>
        ${groups.map((g) => `<tr><td class="l"><a href="#" class="grp" data-g="${esc(g.group)}"><b>${esc(groupLabel(g.group))}</b></a></td>
          <td class="m" data-k="Items">${num(g.channels)}</td>${marks.map(([mk, col]) => `<td class="m${g.m[mk] ? "" : " blank"}" data-k="${esc(col)}">${g.m[mk] ? num(g.m[mk]) : dash()}</td>`).join("")}
          <td class="m" data-k="Uses">${num(g.videos)}</td><td class="m" data-k="Views">${num(g.views)}</td><td class="m" data-k="Latest">${g.last ? age(g.last) + " ago" : dash()}</td>
          <td class="m${g.paid ? "" : " blank"}" data-k="Paid">${g.paid ? num(g.paid) : dash()}</td></tr>`).join("")}</tbody></table>`
        : `<div class="empty">Nothing matches.</div>`;
      for (const a of document.querySelectorAll("#results a.grp")) a.addEventListener("click", (e) => {
        e.preventDefault(); state.group = a.dataset.g; state.page = 1; state.sort = "channels"; writeState(state, LINK_DEFAULTS); window.scrollTo({ top: 0 }); show();
      });
    }

    function draw() {
      const q = state.q.trim().toLowerCase();
      const items = all.map((r) => linkItemView(r, state)).filter(Boolean);
      let list = items.filter((r) => (!q || String(r.label).toLowerCase().includes(q) || r.key.toLowerCase().includes(q)) &&
        (!state.sub || (r.subs || "").split(",").includes(state.sub)));
      $("#crumb").innerHTML = grouped && state.group ? `<a href="#" id="to-groups">← All groups</a> · <b>${esc(groupLabel(state.group))}</b>` : "";
      $("#to-groups")?.addEventListener("click", (e) => { e.preventDefault(); state.group = ""; state.page = 1; writeState(state, LINK_DEFAULTS); show(); });
      if (grouped && !state.group && !q) return drawGroups(list);
      if (grouped && state.group && !q) list = list.filter((r) => (r.group || "other:other") === state.group);
      const k = state.sort;
      list.sort((a, b) => (b[k] ?? 0) - (a[k] ?? 0) || b.channels - a.channels || b.videos - a.videos);
      const pages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
      state.page = Math.min(state.page, pages);
      const slice = list.slice((state.page - 1) * PAGE_SIZE, state.page * PAGE_SIZE);
      const note = filterNote(state);
      $("#count").textContent = `${list.length.toLocaleString("en-IN")} of ${all.length.toLocaleString("en-IN")}${note ? " · " + note + " (counts are for these filters)" : ""}`;
      $("#results").innerHTML = list.length ? `<table class="tbl"><thead><tr><th class="l">${state.tab === "youtube" ? "Linked video, playlist or channel" : state.tab === "people" ? "Profile or mention" : state.tab === "coupon" ? "Code · brand · offer" : state.tab === "email" ? "Email address" : "Site"}</th>
          <th>Channels</th><th>Videos</th><th>Views</th><th>Latest use</th><th title="Videos where the creator declared paid promotion">Declared paid</th><th class="l">Markers</th></tr></thead><tbody>
        ${slice.map((r) => `<tr><td class="l"><a href="#" class="item" data-k="${esc(r.key)}"><b>${esc(r.label)}</b></a>
            <div class="sub">${state.tab === "coupon" ? esc(r.subs.includes("standing") ? "Standing code in a channel's footer" : "Code in the video's own text") : state.tab === "email" ? `${r.channels === 1 ? "1 channel" : r.channels + " channels"}` : `${r.urls.toLocaleString("en-IN")} distinct link${r.urls === 1 ? "" : "s"}`}${r.short && state.tab !== "short" ? ` · ${r.short} via short links` : ""}${q && grouped && r.group ? ` · ${esc(groupLabel(r.group))}` : ""}</div></td>
          <td class="m" data-k="Channels">${r.channels}</td><td class="m" data-k="Videos">${num(r.videos)}</td><td class="m" data-k="Views">${num(r.views)}</td>
          <td class="m" data-k="Latest">${r.last ? age(r.last) + " ago" : dash()}</td><td class="m${r.paid ? "" : " blank"}" data-k="Paid">${r.paid ? num(r.paid) : dash()}</td>
          <td class="l">${subBadge(r.subs || "")}</td></tr>`).join("")}</tbody></table>
        ${pages > 1 ? `<div class="pager"><button id="pg-prev" ${state.page <= 1 ? "disabled" : ""}>← Prev</button> Page ${state.page} of ${pages} <button id="pg-next" ${state.page >= pages ? "disabled" : ""}>Next →</button></div>` : ""}`
        : `<div class="empty">Nothing matches${note ? " for " + esc(note) : ""}.</div>`;
      for (const a of document.querySelectorAll("#results a.item")) a.addEventListener("click", (e) => {
        e.preventDefault(); state.item = a.dataset.k; writeState(state, LINK_DEFAULTS); window.scrollTo({ top: 0 }); show();
      });
      const go = (d) => { state.page += d; writeState(state, LINK_DEFAULTS); draw(); window.scrollTo({ top: 0 }); };
      $("#pg-prev")?.addEventListener("click", () => go(-1));
      $("#pg-next")?.addEventListener("click", () => go(1));
    }
    let timer;
    $("#f-q").addEventListener("input", (e) => { clearTimeout(timer); timer = setTimeout(() => set("q", e.target.value, draw), 150); });
    $("#f-sort").addEventListener("change", (e) => set("sort", e.target.value, draw));
    $("#f-sub")?.addEventListener("change", (e) => set("sub", e.target.value, draw));
    bindPeriodChannel(draw);
    $("#f-reset").addEventListener("click", () => { location.href = withScope(`${location.pathname}?tab=${state.tab}${state.group ? "&group=" + encodeURIComponent(state.group) : ""}`); });
    $("#dl-tab").addEventListener("click", async (e) => {
      e.target.disabled = true; e.target.textContent = "Preparing…";
      const parts = await Promise.all(Array.from({ length: data.buckets }, (_, i) => load(`${state.tab}-${i}`)));
      const keys = state.group && grouped ? new Set(all.filter((r) => (r.group || "other:other") === state.group).map((r) => r.key)) : null;
      const rows = parts.flatMap(objects).filter((r) => inScope(r.c) && (!keys || keys.has(r.key))).map((r) => linkRowView(r, state)).filter(Boolean);
      download(`links-${state.tab}${state.group ? "-" + state.group.replace(/\W+/g, "_") : ""}.csv`, toCSV(rows), "text/csv");
      e.target.disabled = false; e.target.textContent = "Download tab (.csv)";
    });
    draw();
  }

  async function showItem(data) {
    const box = $("#lbody");
    const item = objects(data).find((r) => r.key === state.item);
    if (!item) { state.item = ""; writeState(state, LINK_DEFAULTS); return show(); }
    const allRows = objects(await load(`${state.tab}-${item.bucket}`)).filter((r) => r.key === state.item && inScope(r.c));
    box.innerHTML = `<p><a href="#" id="back">← ${state.group ? esc(groupLabel(state.group)) : "All " + esc(LTYPES[state.tab][0].toLowerCase())}</a></p>
      <h2 class="h2">${esc(item.label)} <span class="dim" style="font-weight:400">· ${esc(LTYPES[state.tab][0])}</span></h2>
      <p class="blurb" id="iblurb"></p>
      <div class="filters">${periodChannelFilters()}
        <button type="button" id="cp">Copy for an LLM</button><button type="button" id="dl-txt">Download .txt</button><button type="button" id="dl-csv">Download .csv</button>
        <span id="cp-msg" class="dim"></span></div>
      <div id="results"></div>`;
    const visible = () => allRows.map((r) => linkRowView(r, state)).filter(Boolean).sort((a, b) => b.n - a.n || b.p - a.p);
    function draw() {
      const list = visible();
      const nCh = new Set(list.map((r) => r.c)).size;
      const note = filterNote(state);
      $("#iblurb").textContent = `${list.length.toLocaleString("en-IN")} distinct links from ${nCh} channel${nCh === 1 ? "" : "s"}${note ? " · " + note : ""}. Each row is one link in one channel, with the text around it in the newest video that has it.`;
      $("#results").innerHTML = list.length ? `<table class="tbl lk"><thead><tr><th class="l">Link</th><th class="l">Text around it</th><th class="l">Channel</th><th>Videos</th><th class="l">Newest video with it</th>${state.tab === "short" ? '<th class="l">Type</th>' : ""}</tr></thead><tbody>
        ${list.slice(0, 1000).map((r) => `<tr><td class="l">${r.url.startsWith("@") || r.type === "coupon" ? esc(r.url) : linkCell(r.url, r.url)}${r.sub ? `<div>${subBadge(r.sub)}</div>` : ""}</td>
          <td class="l line">${r.head ? `<div class="dim">${esc(r.head)}</div>` : ""}${esc(r.line)}</td>
          <td class="l">${esc((CHANNELS[r.c] || {}).name || "")}</td><td class="m" data-k="Videos">${r.n}${r.paid ? `<div class="dim" title="Declared paid promotion">${r.paid} paid</div>` : ""}</td>
          <td class="l">${r.vid ? `<a href="${yt(r.vid)}" target="_blank" rel="noopener">${esc(r.vt)}</a><div class="sub">${age(r.p)} ago · <a class="det" href="video.html?id=${encodeURIComponent(r.vid)}" target="_blank" rel="noopener">Details ↗</a></div>` : dash()}</td>
          ${state.tab === "short" ? `<td class="l">${typeBadge(r.type, 0)}</td>` : ""}</tr>`).join("")}</tbody></table>
        ${list.length > 1000 ? `<p class="note">Showing 1,000 of ${list.length.toLocaleString("en-IN")}. Copy and Download include them all.</p>` : ""}`
        : `<div class="empty">No use of this link${note ? " for " + esc(note) : ""}.</div>`;
    }
    $("#back").addEventListener("click", (e) => { e.preventDefault(); state.item = ""; writeState(state, LINK_DEFAULTS); show(); });
    bindPeriodChannel(draw);
    const base = `links-${state.tab}-${String(item.label).replace(/[^\w.-]+/g, "_").slice(0, 40)}`;
    $("#cp").addEventListener("click", async () => {
      const text = toTXT(visible(), item, state.tab);
      try { await navigator.clipboard.writeText(text); $("#cp-msg").textContent = `Copied ${visible().length} links.`; }
      catch { $("#cp-msg").textContent = "The browser blocked copying; use Download .txt."; }
    });
    $("#dl-txt").addEventListener("click", () => download(`${base}.txt`, toTXT(visible(), item, state.tab), "text/plain"));
    $("#dl-csv").addEventListener("click", () => download(`${base}.csv`, toCSV(visible()), "text/csv"));
    draw();
  }
  show();
}

function toTXT(rows, item, tab) {
  const head = [`# ${item.label} (${LTYPES[tab][0]}): links from YouTube video descriptions, YouTube Business Radar, data as of ${META.data_as_of.slice(0, 10)}.`,
    "# One link per line: link | text around it in the description | channel | videos using it | newest video | type",
    "# Short links were not opened; the text around each one is the best clue to what it promotes.", ""];
  return head.join("\n") + rows.map((r) => [r.url, (r.head ? `[${r.head}] ` : "") + r.line, (CHANNELS[r.c] || {}).name || "", r.n, r.vt || "", (LTYPES[r.type] || [r.type, r.type])[1] + (r.short ? " (short link)" : "")]
    .map((x) => String(x ?? "").replace(/\s*\|\s*/g, " / ").replace(/\s+/g, " ").trim()).join(" | ")).join("\n") + "\n";
}
function toCSV(rows) {
  const cols = ["url", "type", "short_link", "marker", "line", "heading", "channel", "videos", "declared_paid", "views", "newest_video_id", "newest_video_title", "newest_video_date"];
  const q = (x) => { const s = String(x ?? ""); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
  return "\uFEFF" + [cols.join(","), ...rows.map((r) => [r.url, r.type, r.short ? "yes" : "", r.sub, r.line, r.head, (CHANNELS[r.c] || {}).name, r.n, r.paid, r.views, r.vid,
    r.vt, r.p ? new Date(r.p * 1000).toISOString().slice(0, 10) : ""].map(q).join(","))].join("\n") + "\n";
}
function download(name, text, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: `${type};charset=utf-8` }));
  a.download = name; document.body.appendChild(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

// ---------------------------------------------------------------- start

async function render() {
  const page = document.body.dataset.page;
  if (page === "video") return videoDetailPage();
  if (page === "channels") return channelsPage();
  if (page === "channel") return channelPage();
  if (page === "topics") return topicsPage();
  if (page === "links") return linksPage();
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
  readScope();
  if (SCOPE.on && NICHE_PAGES.has(document.body.dataset.page)) history.replaceState(null, "", withScope(location.pathname + location.search + location.hash));
  render();
  scopeLinks();
})();
