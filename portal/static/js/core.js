'use strict';
/* Blockwarden: shared helpers, state, router */

const SKIN_URL = 'https://mc-heads.net/avatar/{name}/128';
const $ = (id) => document.getElementById(id);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const App = {
  me: null,            // {username, role, perms, server_name, ...}
  status: null,        // latest /api/status
  online: [],
  listeners: {},
  pages: {},
  current: null,
  on(evt, fn) { (this.listeners[evt] ||= []).push(fn); },
  emit(evt, data) { (this.listeners[evt] || []).forEach((fn) => { try { fn(data); } catch (e) { console.error(e); } }); },
  can(perm) { return !!(this.me && this.me.perms.includes(perm)); },
};

/* ---------------- API ---------------- */
/* Which server the page is looking at: remembered per browser, and sent with every request (the hub
   passes each request to that server's own copy of the panel). Images and links use the bw_server cookie. */
const SERVER_KEY = 'bw-server';
function serverSlug() { return App.me?.current || load(SERVER_KEY) || ''; }
function rememberServer(slug) {
  store(SERVER_KEY, slug || '');
  document.cookie = `bw_server=${encodeURIComponent(slug || '')}; path=/; SameSite=Strict${location.protocol === 'https:' ? '; Secure' : ''}`;
}
function switchServer(slug) {
  rememberServer(slug);
  location.hash = '#overview';
  location.reload();
}

async function api(path, options = {}) {
  const config = { credentials: 'same-origin', ...options, headers: { 'X-Blockwarden': '1', ...(options.headers || {}) } };
  const slug = serverSlug();
  if (slug && !config.headers['X-Blockwarden-Server']) config.headers['X-Blockwarden-Server'] = slug;
  if (config.body && !(config.body instanceof FormData) && typeof config.body !== 'string') {
    config.body = JSON.stringify(config.body);
    config.headers['Content-Type'] = 'application/json';
  }
  let response;
  try { response = await fetch(`/api/${path}`, config); }
  catch { throw Error('Cannot reach Blockwarden. Check your connection.'); }
  let data;
  try { data = await response.json(); } catch { data = {}; }
  if (response.status === 401 && !path.startsWith('login')) { showLogin(); throw Error(data.detail || 'Please sign in again.'); }
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : `Request failed (${response.status})`);
  return data;
}

/* ---------------- DOM helpers ---------------- */
function el(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text != null) n.textContent = text;
  return n;
}
function icon(name, extra = '') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', `ico ${extra}`.trim());
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', `#i-${name}`);
  svg.append(use);
  return svg;
}
function btn(label, cls = 'btn btn-secondary btn-sm', onClick, iconName) {
  const b = el('button', cls);
  b.type = 'button';
  if (iconName) b.append(icon(iconName));
  if (label) b.append(el('span', '', label));
  if (onClick) b.addEventListener('click', onClick);
  return b;
}
/* light tap feedback on phones (ignored elsewhere) */
function haptic(ms = 8) { try { if (navigator.vibrate && window.matchMedia('(pointer: coarse)').matches) navigator.vibrate(ms); } catch {} }
function empty(text) { return el('li', 'empty', text); }
function setLoading(b, on) { if (b) b.classList.toggle('is-loading', on); }
async function withLoading(b, fn) { setLoading(b, true); try { return await fn(); } finally { setLoading(b, false); } }

function cleanText(v, keepNewlines = false) {
  let s = String(v ?? '').replace(/\u001b\[[0-9;?]*[ -/]*[@-~]/g, '').replace(/\[(?:\d{1,3};)*\d{1,3}m/g, '').replace(/§[0-9a-fk-orx]/gi, '').replace(/\r/g, '');
  return keepNewlines ? s.replace(/[\u0000-\u0009\u000b-\u001f\u007f]/g, '') : s.replace(/[\u0000-\u001f\u007f]/g, '');
}

/* ---------------- formatting ---------------- */
function fmtBytes(b) {
  if (!Number.isFinite(b) || b <= 0) return '0 MB';
  if (b >= 1099511627776) return `${(b / 1099511627776).toFixed(2)} TB`;
  if (b >= 1073741824) return `${(b / 1073741824).toFixed(1)} GB`;
  if (b >= 1048576) return `${(b / 1048576).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(b / 1024))} KB`;
}
function fmtDuration(sec, compact = true) {
  if (!Number.isFinite(sec) || sec < 0) return '—';
  const m = Math.floor(sec / 60), h = Math.floor(m / 60), d = Math.floor(h / 24);
  if (compact && d >= 2) return `${d}d ${h % 24}h`;
  if (h) return `${h}h ${m % 60}m`;
  if (sec > 0 && sec < 60) return `${Math.round(sec)}s`;
  return `${m}m`;
}
function ago(ts) {
  if (!ts) return '—';
  const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (s < 60) return 'just now';
  const m = Math.round(s / 60); if (m < 60) return `${m}m ago`;
  const h = Math.round(m / 60); if (h < 24) return `${h}h ago`;
  const d = Math.round(h / 24); if (d < 30) return `${d}d ago`;
  return fmtDate(ts);
}
function fmtDate(ts, withTime = false) {
  if (!ts) return '—';
  const opts = { month: 'short', day: 'numeric', year: 'numeric' };
  if (withTime) Object.assign(opts, { hour: 'numeric', minute: '2-digit' });
  return new Date(ts * 1000).toLocaleString([], opts);
}
function fmtTime(ts) { return ts ? new Date(ts * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : '—'; }
function hue(name) { let h = 0; for (const ch of String(name)) h = (h * 31 + ch.charCodeAt(0)) % 360; return h; }
function cssVar(n) { return getComputedStyle(document.documentElement).getPropertyValue(n).trim(); }
function store(k, v) { try { localStorage.setItem(k, v); } catch {} }
function load(k) { try { return localStorage.getItem(k); } catch { return null; } }

/* ---------------- toasts & dialogs ---------------- */
function tell(message, error = false, opts = {}) {
  const t = el('div', `toast${error ? ' error' : ''}`);
  t.setAttribute('role', error ? 'alert' : 'status');
  let badge;
  if (opts.head) badge = playerHead(opts.head);
  else { badge = el('span', 'toast-icon'); badge.append(icon(error ? 'info' : (opts.icon || 'trophy'))); }
  const text = el('div', 'toast-text');
  text.append(el('span', 'toast-title', opts.title || (error ? 'Something went wrong' : 'Done!')), el('span', 'toast-body', message));
  t.append(badge, text);
  const stack = $('toasts');
  stack.append(t);
  while (stack.children.length > 4) stack.firstElementChild.remove();
  setTimeout(() => { t.classList.add('leaving'); setTimeout(() => t.remove(), 220); }, error ? 7000 : 4500);
}

/* confirmAction({title, message, confirmLabel, danger, input:{label, placeholder, value, required}, extra: Node})
   resolves to false (cancelled) or {value} */
function confirmAction({ title, message = '', confirmLabel = 'Confirm', danger = false, input = null, extra = null }) {
  const dlg = $('confirm-dialog');
  $('confirm-title').textContent = title;
  $('confirm-message').textContent = message;
  const ok = $('confirm-ok');
  ok.textContent = confirmLabel;
  ok.className = `btn ${danger ? 'btn-danger-solid' : 'btn-primary'}`;
  const field = $('confirm-field'), inp = $('confirm-input');
  field.hidden = !input;
  if (input) { $('confirm-field-label').textContent = input.label || 'Reason'; inp.placeholder = input.placeholder || ''; inp.value = input.value || ''; inp.required = !!input.required; }
  const ex = $('confirm-extra'); ex.replaceChildren(); if (extra) ex.append(extra);
  if (typeof dlg.showModal !== 'function') return Promise.resolve(window.confirm(`${title}\n\n${message}`) ? { value: '' } : false);
  return new Promise((resolve) => {
    dlg.returnValue = '';
    dlg.addEventListener('close', () => resolve(dlg.returnValue === 'confirm' ? { value: inp.value.trim() } : false), { once: true });
    dlg.showModal();
    (input ? inp : $('confirm-cancel')).focus();
  });
}

function openSheet(title, content) {
  $('sheet-title').textContent = title;
  const body = $('sheet-body');
  body.replaceChildren(content);
  const dlg = $('sheet');
  if (!dlg.open) dlg.showModal();
  body.scrollTop = 0;
  return body;
}
function closeSheet() { const d = $('sheet'); if (d.open) d.close(); }

async function copyText(text) {
  try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true; } } catch {}
  const ta = el('textarea'); ta.value = text; ta.setAttribute('readonly', ''); ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
  document.body.append(ta); ta.select();
  let ok = false; try { ok = document.execCommand('copy'); } catch {}
  ta.remove(); return ok;
}

/* ---------------- player heads ---------------- */
const skinLoaded = new Map(), skinFailed = new Set();
// 1) Blockwarden's own copy, fetched from Mojang by the player's UUID (right even after a name change)
// 2) mc-heads.net by name   3) coloured initials
const SKIN_SOURCES = [(n) => `/api/head/${encodeURIComponent(n)}.png`, (n) => SKIN_URL.replace('{name}', encodeURIComponent(n))];
function playerHead(name, size = '') {
  const head = el('span', `head ${size}`.trim());
  head.style.setProperty('--h', hue(name));
  head.textContent = String(name || '?').slice(0, 2).toUpperCase();
  head.setAttribute('aria-hidden', 'true');
  if (!/^[A-Za-z0-9_]{1,16}$/.test(name || '') || skinFailed.has(name)) return head;
  const img = new Image(); img.alt = ''; img.decoding = 'async'; img.referrerPolicy = 'no-referrer';
  let i = skinLoaded.has(name) ? skinLoaded.get(name) : 0;
  const show = () => { head.textContent = ''; head.append(img); head.classList.add('has-skin'); };
  img.onload = () => { skinLoaded.set(name, i); show(); };
  img.onerror = () => { i += 1; if (i < SKIN_SOURCES.length) img.src = SKIN_SOURCES[i](name); else skinFailed.add(name); };
  img.src = SKIN_SOURCES[i](name);
  return head;
}

/* ---------------- theme: which look, and day or night for the looks that have both ---------------- */
const THEME_KEY = 'bw-daynight', THEME_PREFS = ['system', 'light', 'dark'];
const THEME_NAMES = { light: 'Day', dark: 'Night', system: 'Auto' }, THEME_ICONS = { light: 'sun', dark: 'moon', system: 'auto' };
const lightQuery = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;
let themePref = THEME_PREFS.includes(load(THEME_KEY)) ? load(THEME_KEY) : 'system';
const BAR_COLOURS = { stone: { light: '#d0d0d4', dark: '#2c2c32' }, overgrown: { light: '#24361a', dark: '#1a2812' }, nether: '#2b1112', end: '#1a1424' };
function hasDayNight() { return typeof BAR_COLOURS[lookPref] !== 'string'; }   // Nether and End are always dark
function applyTheme() {
  const theme = themePref === 'system' ? (lightQuery && lightQuery.matches ? 'light' : 'dark') : themePref;
  const root = document.documentElement;
  root.dataset.theme = hasDayNight() ? theme : 'dark';
  const bar = BAR_COLOURS[lookPref];
  document.querySelector('meta[name="theme-color"]').setAttribute('content', hasDayNight() ? bar[root.dataset.theme] : bar);
  const t = $('theme-toggle');
  t.hidden = !hasDayNight();
  t.replaceChildren(icon(THEME_ICONS[themePref]), el('span', '', THEME_NAMES[themePref]));
  t.title = `Day or night: ${THEME_NAMES[themePref]}`;
  App.emit('theme');
}
function setThemePref(p) { themePref = THEME_PREFS.includes(p) ? p : 'system'; store(THEME_KEY, themePref); applyTheme(); }
/* ---------------- logo: a custom picture (Settings → Portal logo) or the built-in block ---------------- */
let logoVersion = 0;
function applyLogo(v) {
  logoVersion = v || 0;
  document.querySelectorAll('.logo-custom').forEach((img) => {
    const def = img.parentElement.querySelector('.logo-default');
    if (!logoVersion) { img.hidden = true; img.removeAttribute('src'); def?.removeAttribute('hidden'); return; }
    img.onload = () => { img.hidden = false; def?.setAttribute('hidden', ''); };   // svg elements need the attribute, not .hidden
    img.onerror = () => { img.hidden = true; def?.removeAttribute('hidden'); };
    img.src = `/api/logo.png?v=${logoVersion}`;
  });
  const fav = document.querySelector('link[rel="icon"]');
  if (fav) { if (!fav.dataset.orig) fav.dataset.orig = fav.href; fav.href = logoVersion ? `/api/logo.png?v=${logoVersion}` : fav.dataset.orig; }
}
async function loadLogo() { try { const r = await fetch('/api/logo', { credentials: 'same-origin' }); if (r.ok) applyLogo((await r.json()).version); } catch {} }

const LOOK_KEY = 'bw-look', LOOKS = ['stone', 'overgrown', 'nether', 'end'], LOOK_NAMES = { stone: 'Stone', overgrown: 'Overgrown', nether: 'Nether', end: 'End' };
let lookPref = LOOKS.includes(load(LOOK_KEY)) ? load(LOOK_KEY) : 'stone';
function applyStyle() {
  document.documentElement.dataset.look = lookPref;
  const pick = document.getElementById('look-pick'); if (pick) pick.value = lookPref;
  const m = document.getElementById('more-style'); if (m) m.querySelector('span').textContent = `Theme: ${LOOK_NAMES[lookPref]}`;
  applyTheme();
  applyDeco();
  App.emit('style');
}
function setStylePref(p) { lookPref = LOOKS.includes(p) ? p : 'stone'; store(LOOK_KEY, lookPref); applyStyle(); }
/* decorations: full (block frames, growth, scenery), simple, or automatic (full except on phones) */
const DECO_KEY = 'bw-deco', DECOS = ['auto', 'full', 'simple'];
let decoPref = DECOS.includes(load(DECO_KEY)) ? load(DECO_KEY) : 'auto';
const phoneQuery = window.matchMedia ? window.matchMedia('(max-width: 900px)') : null;
function applyDeco() {
  const full = lookPref !== 'stone' && (decoPref === 'full' || (decoPref === 'auto' && !(phoneQuery && phoneQuery.matches)));   // Stone has none
  document.documentElement.dataset.deco = full ? 'full' : 'simple';
  App.emit('deco');
}
function setDecoPref(p) { decoPref = DECOS.includes(p) ? p : 'auto'; store(DECO_KEY, decoPref); applyDeco(); }
if (phoneQuery) (phoneQuery.addEventListener ? phoneQuery.addEventListener('change', () => decoPref === 'auto' && applyDeco()) : phoneQuery.addListener(() => decoPref === 'auto' && applyDeco()));
if (lightQuery) (lightQuery.addEventListener ? lightQuery.addEventListener('change', () => themePref === 'system' && applyTheme()) : lightQuery.addListener(() => themePref === 'system' && applyTheme()));

/* ---------------- charts (tiny canvas line chart) ---------------- */
function hexToRgba(hex, a) {
  const h = (hex || '#ff9f0a').replace('#', '');
  const n = parseInt(h.length === 3 ? h.split('').map((c) => c + c).join('') : h, 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
}
function drawChart(canvas, points, opts = {}) {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const pts = points.filter((p) => p && Number.isFinite(p.y));
  const color = opts.color || cssVar('--chart-cpu') || '#ff9f0a';
  const grid = document.documentElement.dataset.theme === 'light' ? 'rgba(0,0,0,.12)' : 'rgba(255,255,255,.08)';
  const textCol = document.documentElement.dataset.theme === 'light' ? '#3f3f3f' : '#b9b9bb';
  const pad = { l: opts.compact ? 0 : 38, r: 4, t: 6, b: opts.compact ? 0 : 16 };
  const cw = w - pad.l - pad.r, ch = h - pad.t - pad.b;
  if (pts.length < 2) {
    if (!opts.compact) { ctx.fillStyle = textCol; ctx.font = '12px Inter, system-ui, sans-serif'; ctx.fillText('Not enough data yet', pad.l + 6, pad.t + ch / 2); }
    return;
  }
  const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
  const x0 = opts.xMin ?? Math.min(...xs), x1 = opts.xMax ?? Math.max(...xs);
  let y0 = opts.min ?? Math.min(...ys), y1 = opts.max ?? Math.max(...ys);
  if (opts.min == null) y0 = Math.min(y0, 0);
  if (y1 === y0) y1 = y0 + 1;
  if (opts.max == null) y1 = y1 + (y1 - y0) * 0.12;
  const X = (x) => pad.l + (x - x0) / Math.max(1, x1 - x0) * cw;
  const Y = (y) => pad.t + ch - (y - y0) / (y1 - y0) * ch;
  if (!opts.compact) {
    ctx.strokeStyle = grid; ctx.lineWidth = 1; ctx.fillStyle = textCol; ctx.font = '11px Inter, system-ui, sans-serif';
    for (let i = 0; i <= 3; i++) {
      const v = y0 + (y1 - y0) * i / 3, yy = Math.round(Y(v)) + 0.5;
      ctx.beginPath(); ctx.moveTo(pad.l, yy); ctx.lineTo(w - pad.r, yy); ctx.stroke();
      ctx.fillText((opts.format || ((n) => Math.round(n)))(v), 2, yy + 4);
    }
    if (opts.threshold != null) {
      ctx.save(); ctx.setLineDash([4, 4]); ctx.strokeStyle = hexToRgba('#ff5555', .7);
      const yy = Math.round(Y(opts.threshold)) + 0.5; ctx.beginPath(); ctx.moveTo(pad.l, yy); ctx.lineTo(w - pad.r, yy); ctx.stroke(); ctx.restore();
    }
  }
  ctx.beginPath();
  let started = false, lastX = null;
  for (const p of pts) {
    const gap = lastX != null && opts.gap && p.x - lastX > opts.gap;
    if (!started || gap) { ctx.moveTo(X(p.x), Y(p.y)); started = true; } else ctx.lineTo(X(p.x), Y(p.y));
    lastX = p.x;
  }
  ctx.lineWidth = 2; ctx.lineJoin = 'round'; ctx.strokeStyle = color; ctx.stroke();
  if (opts.fill !== false) {
    ctx.lineTo(X(pts[pts.length - 1].x), pad.t + ch); ctx.lineTo(X(pts[0].x), pad.t + ch); ctx.closePath();
    const g = ctx.createLinearGradient(0, pad.t, 0, pad.t + ch);
    g.addColorStop(0, hexToRgba(color, .25)); g.addColorStop(1, hexToRgba(color, 0));
    ctx.fillStyle = g; ctx.fill();
  }
}

/* ---------------- permissions ---------------- */
function applyPerms(root = document) {
  $$('[data-perm]', root).forEach((n) => { n.hidden = !App.can(n.dataset.perm); });
  $$('[data-noperm]', root).forEach((n) => { n.hidden = App.can(n.dataset.noperm); });
}

/* ---------------- router ---------------- */
const PAGE_NAMES = ['overview', 'console', 'players', 'mods', 'performance', 'automation', 'world', 'configs', 'crashes', 'settings', 'servers', 'new-server'];
const HUB_PAGES = new Set(['servers', 'new-server']);   // pages that work with no server at all
const PAGE_PERM = { console: 'tab_console', players: 'tab_players', mods: 'tab_mods', performance: 'tab_performance', automation: 'tab_automation', world: 'tab_world', configs: 'configs', crashes: 'tab_crashes', 'new-server': 'servers' };
function pageAllowed(p) { return !PAGE_PERM[p] || App.can(PAGE_PERM[p]); }
const PAGE_TITLES = { overview: 'Overview', console: 'Console', players: 'Players', mods: 'Mods', performance: 'Performance',
  automation: 'Automation', world: 'World', configs: 'Configs', crashes: 'Crashes', settings: 'Settings',
  servers: 'All servers', 'new-server': 'Add a server' };
/* What this server is: "Forge 1.20.1", "Paper 1.21.4"; and whether it has mods or plugins. */
function serverLabel() { const s = App.me?.server || {}; return `${s.loader_label || 'Minecraft'} ${s.mc_version || ''}`.trim(); }
function addonNoun(plural = true) { const n = App.me?.server?.addon_noun || 'mod'; return plural ? `${n}s` : n; }
function cap(s) { return s ? s[0].toUpperCase() + s.slice(1) : s; }

function route() {
  const [name, anchor] = (location.hash.replace('#', '') || 'overview').split('#');
  let page = PAGE_NAMES.includes(name) ? name : 'overview';
  if (App.me && !pageAllowed(page)) { page = 'overview'; history.replaceState(null, '', '#overview'); }
  if (App.me && !App.me.server && !HUB_PAGES.has(page)) {     // no server to show yet: the list (or the wizard)
    page = App.me.servers?.length || !App.can('servers') ? 'servers' : 'new-server';
    history.replaceState(null, '', `#${page}`);
  }
  if (App.current && App.current !== page) App.pages[App.current]?.hide?.();
  $$('[data-page]').forEach((s) => { s.hidden = s.dataset.page !== page; });
  $$('[data-nav]').forEach((a) => a.classList.toggle('active', a.dataset.nav === page));
  const first = App.current !== page;
  App.current = page;
  document.body.dataset.view = page;
  const title = $('page-title'); if (title) title.textContent = PAGE_TITLES[page] || '';
  document.title = `${PAGE_TITLES[page] || ''} · ${App.me?.server_name || 'Blockwarden'}`;
  App.pages[page]?.show?.(first);
  if (anchor) setTimeout(() => $(anchor)?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50);
  else if (first) window.scrollTo({ top: 0 });
}
window.addEventListener('hashchange', route);

/* ---------------- login state ---------------- */
function showLogin(setup = false) {
  App.me = null;
  $('app').hidden = true;
  $('login-screen').hidden = false;
  $('login-form').hidden = setup; $('setup-form').hidden = !setup;
  setTimeout(() => $(setup ? 'setup-code' : 'login-user').focus(), 0);
}
function showApp() { $('login-screen').hidden = true; $('app').hidden = false; }

/* ---------------- status polling & header ---------------- */
function describeState(s) {
  if (s.error && !s.running) return { label: 'Unknown', tone: 'warn' };
  if (s.running) return s.ready ? { label: 'Online', tone: 'ok' } : { label: 'Starting', tone: 'warn' };
  const raw = String(s.state || '').toLowerCase();
  if (raw === 'restarting') return { label: 'Restarting', tone: 'warn' };
  if (raw === 'paused') return { label: 'Paused', tone: 'warn' };
  return { label: 'Offline', tone: 'off' };
}
function uptimeOf(iso) { const t = Date.parse(iso || ''); return Number.isFinite(t) ? (Date.now() - t) / 1000 : NaN; }

let lastSync = 0, syncError = false;
async function refreshStatus() {
  if (!App.me) return;
  try {
    const s = await api('status');
    App.status = s;
    App.online = s.players?.names || [];
    lastSync = Date.now(); syncError = false;
    const { label, tone } = describeState(s);
    $('server-state').textContent = label;
    $('status-badge').dataset.tone = tone;
    $('sidebar-dot').dataset.tone = tone;
    $('runtime-note').textContent = s.running ? `Up ${fmtDuration(uptimeOf(s.started_at))}` : (s.error ? s.error : 'Stopped');
    $('start-btn').disabled = s.running;
    $('stop-btn').disabled = !s.running;
    $('restart-btn').disabled = !s.running;
    const n = s.unseen_crashes || 0;
    $('crash-badge').hidden = !n; $('crash-badge').textContent = String(n);
    $('crash-banner').hidden = !n || App.current === 'crashes' || !App.can('tab_crashes');
    $('crash-banner-text').textContent = n === 1 ? 'A crash or problem was detected' : `${n} crashes or problems were detected`;
    document.title = App.online.length ? `(${App.online.length}) ${App.me.server_name} · Portal` : `${App.me.server_name} · Portal`;
    App.emit('status', s);
  } catch (err) {
    if (App.me && !syncError) tell(err.message, true);
    syncError = true;
  }
  updateSync();
}
function updateSync() {
  const l = $('last-updated');
  if (syncError) { l.textContent = 'Connection issue'; l.classList.add('error'); return; }
  l.classList.remove('error');
  const s = Math.round((Date.now() - lastSync) / 1000);
  l.textContent = !lastSync ? 'Connecting…' : s < 5 ? 'Updated just now' : s < 60 ? `Updated ${s}s ago` : `Updated ${Math.round(s / 60)}m ago`;
}

/* ---------------- server buttons ---------------- */
function countdownPicker(defaultOn) {
  const wrap = el('label', 'check-line');
  const cb = el('input'); cb.type = 'checkbox'; cb.checked = defaultOn; cb.id = 'cd-check';
  const sel = el('select', 'input input-sm select');
  [['60,30,10', '1 minute'], ['300,60,30,10', '5 minutes'], ['600,300,60,30,10', '10 minutes'], ['900,600,300,60,30,10', '15 minutes']].forEach(([v, t]) => {
    const o = el('option', '', t); o.value = v; sel.append(o);
  });
  sel.value = '300,60,30,10';
  wrap.append(cb, el('span', '', 'Warn players first with a countdown of'), sel);
  return { node: wrap, get: () => (cb.checked ? sel.value.split(',').map(Number) : []) };
}
// With no server given it's the open one. Others are asked through their own panel, with the same rules.
async function serverAction(action, server = null, button = $(`${action}-btn`)) {
  const headers = server ? { 'X-Blockwarden-Server': server.slug } : {};
  let online = App.online.length;
  if (server && action !== 'start') online = await api('status', { headers }).then((d) => d.players.online || 0, () => 0);
  let body = {};
  if (action !== 'start') {
    const picker = countdownPicker(online > 0);
    const res = await confirmAction({
      title: `${action === 'stop' ? 'Stop' : 'Restart'} ${server ? server.name : 'the server'}?`,
      message: online ? `${online} player${online === 1 ? ' is' : 's are'} online and will be disconnected.` : 'Nobody is online right now.',
      confirmLabel: action === 'stop' ? 'Stop server' : 'Restart', danger: action === 'stop', extra: picker.node,
    });
    if (!res) return;
    body = { countdown: picker.get() };
  }
  await withLoading(button, async () => {
    try {
      const r = await api(`server/${action}`, { method: 'POST', body, headers });
      tell(r.countdown ? `Players have been warned. The server will ${action} in ${fmtDuration(r.countdown)}.` :
        action === 'start' ? 'Starting. Modded servers can take a few minutes to load.' : `Server ${action} requested.`, false, { title: 'Server', icon: 'refresh' });
    } catch (err) { tell(err.message, true); }
  });
  setTimeout(refreshStatus, 1500);
}
