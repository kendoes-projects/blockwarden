'use strict';
/* Server health & watchdog, leaderboard, chat history, join requests, lag finder, grief check,
   and the settings that go with them. Hooks into the existing pages. */
(() => {
  const LEVEL_TEXT = { ok: 'All good', warn: 'Needs a look', crit: 'Problem' };
  const pct = (a, b) => (b ? Math.round((100 * a) / b) : 0);
  const after = (page, fn) => {            // run fn after a page's own show()
    const p = App.pages[page]; if (!p) return;
    const orig = p.show; p.show = function (...args) { const r = orig?.apply(this, args); try { fn(...args); } catch (e) { console.error(e); } return r; };
  };
  const toLocalInput = (ts) => { const d = new Date(ts * 1000); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };
  const fromLocalInput = (v) => (v ? new Date(v).getTime() / 1000 : 0);

  /* =============================== SERVER HEALTH =============================== */
  function meter(label, used, total, extra) {
    const wrap = el('div', 'hmeter');
    const p = pct(used, total);
    const head = el('div', 'hmeter-head'); head.append(el('span', '', label), el('span', 'hmeter-num', `${p}%${extra ? ' · ' + extra : ''}`));
    const bar = el('div', 'meter'); const fill = el('div'); fill.style.width = `${Math.min(100, p)}%`;
    fill.dataset.level = p >= 90 ? 'crit' : p >= 75 ? 'warn' : 'ok'; bar.append(fill);
    wrap.append(head, bar); return wrap;
  }
  function svcRow(name, ok, text, action) {
    const r = el('div', 'svc'); r.dataset.ok = ok ? '1' : '0';
    const dot = el('span', 'svc-dot'); r.append(dot, el('strong', '', name), el('span', 'svc-text', text));
    if (action) r.append(action);
    return r;
  }
  function cmdChip(cmd) {
    const c = btn(cmd, 'btn btn-secondary btn-sm mono', async () => tell((await copyText(cmd)) ? `Copied: ${cmd}` : cmd, false, { title: 'Run this on the server machine', icon: 'copy' }), 'copy');
    c.title = 'Copy. Paste it into a terminal on the server machine.'; return c;
  }

  async function loadHealth(fresh = false) {
    if (!App.can('health')) { $('health-card').hidden = true; return; }
    let d;
    try { if (fresh) await api('health/check', { method: 'POST' }); d = await api('health'); }
    catch (err) { $('health-card').hidden = false; $('health-body').replaceChildren(el('p', 'empty', err.message)); return; }
    renderHealth(d);
  }
  function renderHealth(d) {
    const card = $('health-card'); card.hidden = false;
    const unseen = (d.incidents || []).filter((i) => !i.seen);
    $('health-dot').dataset.level = d.level;
    $('health-sub').textContent = `${LEVEL_TEXT[d.level]} · checked ${ago(d.storage?.checked || Date.now() / 1000)}`;
    card.dataset.level = d.level;
    const body = $('health-body'); body.replaceChildren();

    // services
    const svcs = el('div', 'hsect');
    svcs.append(el('h3', '', 'Services'));
    const mc = d.minecraft || {};
    let mcAction = null;
    if (!mc.running && App.can('server')) mcAction = btn('Start', 'btn btn-primary btn-sm', () => serverAction('start'), 'play');
    svcs.append(
      svcRow('Minecraft', mc.running, mc.running ? 'Running' : `Stopped${mc.oom_killed ? ' · out of memory' : mc.exit_code ? ` · exit code ${mc.exit_code}` : ''}`, mcAction),
      svcRow('Blockwarden', true, `Up for ${fmtDuration(Date.now() / 1000 - d.portal_started)}`),
      svcRow('Control helper', d.helper_ok, d.helper_ok ? 'Responding' : 'Not responding', d.helper_ok ? null : cmdChip(d.containers.helper_start)),
    );
    const rc = d.rcon || {};
    if (rc.state && rc.state !== 'stopped') {
      const row = svcRow('Console link', rc.state === 'ok', { ok: 'Connected', starting: 'Waiting for the server to finish starting', problem: 'Not connected' }[rc.state]);
      if (rc.state === 'starting') row.dataset.ok = 'wait';
      svcs.append(row);
      if (rc.state === 'problem') {
        // without RCON the console, player tools and TPS stay empty, so say why and how to fix it
        svcs.append(el('p', 'hmsg warn', `${rc.message} The console, player actions and TPS need this link.`), el('p', 'hmsg', `How to fix it: ${rc.fix}`));
      }
    }
    body.append(svcs);

    // storage
    const st = el('div', 'hsect'); st.append(el('h3', '', 'Storage'));
    for (const p of d.storage?.pools || []) {
      const box = el('div', 'hpool'); box.dataset.level = p.level;
      const title = el('div', 'hpool-head');
      title.append(el('strong', '', p.pool ? `${p.pool} pool` : 'Disk'), el('span', 'muted-note', `holds ${p.holds.join(' + ').toLowerCase()}`));
      if (p.level !== 'ok') title.append(el('span', `pill ${p.level === 'crit' ? 'pill-bad' : 'pill-warn'}`, LEVEL_TEXT[p.level]));
      box.append(title);
      if (p.total) box.append(meter('Space', p.used, p.total, `${fmtBytes(p.free)} free`));
      if (p.metadata) box.append(meter('Metadata', p.metadata.used + (p.metadata.busy || 0), p.metadata.total,
        `${p.metadata.profiles.join('/').toUpperCase() || '?'}${p.small_device_free != null && p.metadata.profiles.includes('raid1') ? ` · ${fmtBytes(p.small_device_free)} left on the smaller drive` : p.unallocated != null ? ` · ${fmtBytes(p.unallocated)} unallocated` : ''}`));
      // the first message is the headline; any explanations fold away so the card stays short on phones
      p.messages.forEach((m, i) => {
        const cmd = m.match(/(btrfs balance start [^\n]+)$/);
        const parts = [el('p', 'hmsg', cmd ? m.slice(0, cmd.index) : m)];
        if (cmd) parts.push(cmdChip(cmd[1].trim()));
        if (i === 0) { box.append(...parts); return; }
        let more = box.querySelector('.health-more');
        if (!more) { more = el('details', 'health-more'); more.append(el('summary', '', 'Why, and how to fix it')); box.append(more); }
        more.append(...parts);
      });
      st.append(box);
    }
    if (!(d.storage?.pools || []).length) st.append(el('p', 'muted-note', 'Checking…'));
    if (d.storage?.backups_same_pool) st.append(el('p', 'hmsg warn', 'Backups are on the same pool as the world. Keep them on another pool (see Automation → World backups).'));
    body.append(st);

    // backups + schedule
    const bk = el('div', 'hsect'); bk.append(el('h3', '', 'Backups'));
    const b = d.backups || {};
    const nc = b.newest_check;
    bk.append(svcRow('Newest', !!b.newest && b.level !== 'crit', b.newest ? `${ago(b.newest.created)} · ${fmtBytes(b.newest.bytes)}${nc ? (nc.ok ? ' · checked' : ' · FAILED check') : ''}` : 'None yet'),
      svcRow('Scheduled', b.scheduled, b.scheduled ? 'Daily backup is on' : 'No backup scheduled'),
      svcRow('Restarts', d.restart_scheduled, d.restart_scheduled ? 'Scheduled restart is on' : 'No scheduled restart'));
    for (const m of b.messages || []) bk.append(el('p', 'hmsg', m));
    if (App.can('tab_automation') && (!b.scheduled || !d.restart_scheduled)) { const a = el('a', 'btn btn-secondary btn-sm', 'Set up on the Automation page'); a.href = '#automation'; bk.append(a); }
    body.append(bk);

    // incidents
    const inc = el('div', 'hsect hsect-wide');
    const ih = el('div', 'hsect-head'); ih.append(el('h3', '', unseen.length ? `What happened (${unseen.length} new)` : 'What happened'));
    if (unseen.length) ih.append(btn('Mark as read', 'btn btn-secondary btn-sm', async () => { await api('health/seen', { method: 'POST' }); loadHealth(); }));
    inc.append(ih);
    const ul = el('ul', 'incidents');
    if (!(d.incidents || []).length) ul.append(empty('Nothing has stopped unexpectedly.'));
    for (const i of (d.incidents || []).slice(0, 8)) {
      const li = el('li', i.seen ? '' : 'new');
      li.append(el('span', 'log-time', fmtTime(i.at)), el('strong', '', i.title), el('small', '', i.detail || ''));
      ul.append(li);
    }
    inc.append(ul);
    body.append(inc);
  }

  /* =============================== PLAYERS: tabs =============================== */
  let ptab = 'list';
  function setPTab(t) {
    if ((t === 'chat' && !App.can('chat')) || (t === 'joins' && !App.can('joins'))) t = 'list';
    ptab = t;
    $$('[data-ptab]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.ptab === t)));
    $$('[data-ppane]').forEach((p) => { p.hidden = p.dataset.ppane !== t; });
    if (t === 'board') loadBoard();
    if (t === 'chat') loadChat(true);
    if (t === 'joins') loadJoins();
  }

  /* ---- leaderboard ---- */
  let board = 'play_time';
  function fmtStat(v, unit) {
    if (unit === 'time') return fmtDuration(v);
    if (unit === 'distance') return v >= 1000 ? `${(v / 1000).toFixed(1)} km` : `${v} m`;
    return Number(v).toLocaleString();
  }
  async function loadBoard() {
    let d;
    try { d = await api(`stats/leaderboard?board=${board}`); } catch (err) { $('board-list').replaceChildren(empty(err.message)); return; }
    const pick = $('board-pick');
    if (!pick.options.length) d.boards.forEach((b) => pick.append(new Option(b.label, b.id)));
    pick.value = d.board;
    const unit = d.boards.find((b) => b.id === d.board)?.unit;
    const tot = $('board-totals'); tot.replaceChildren();
    for (const [k, label] of [['play_time', 'Played'], ['blocks_mined', 'Mined'], ['mob_kills', 'Mobs killed'], ['deaths', 'Deaths']]) {
      const t = el('div', 'tile'); t.append(el('strong', '', fmtStat(d.totals[k] || 0, d.boards.find((b) => b.id === k)?.unit)), el('span', '', `${label} · all players`)); tot.append(t);
    }
    const ol = $('board-list'); ol.replaceChildren();
    if (!d.rows.length) ol.append(empty('No stats yet. The game saves them every few minutes while people play.'));
    const top = d.rows[0]?.[d.board] || 1;
    d.rows.forEach((r, i) => {
      const li = el('li', `board-row${i < 3 ? ` top${i + 1}` : ''}`);
      const bar = el('i', 'board-bar'); bar.style.width = `${Math.max(2, (100 * r[d.board]) / top)}%`;
      li.append(el('span', 'board-rank', String(i + 1)), playerHead(r.name), el('strong', 'board-name', r.name), el('span', 'board-val', fmtStat(r[d.board], unit)), bar);
      li.addEventListener('click', () => App.pages.players?.openProfile?.(r.name));
      ol.append(li);
    });
    $('board-sub').textContent = `${d.players} players · from the world's stats files, saved by the game every few minutes`;
  }

  /* ---- chat history ---- */
  let chatOldest = 0;
  function chatQuery(before) {
    const p = new URLSearchParams();
    const q = $('chat-q').value.trim(), who = $('chat-player').value.trim();
    if (q) p.set('q', q); if (who) p.set('player', who);
    const f = $('chat-from').value, t = $('chat-to').value;
    if (f) p.set('start', String(new Date(`${f}T00:00`).getTime() / 1000));
    if (t) p.set('end', String(new Date(`${t}T23:59:59`).getTime() / 1000));
    if (before) p.set('before', String(before));
    return p.toString();
  }
  function chatRow(m, words) {
    const li = el('li', 'chat-row');
    li.append(el('span', 'log-time', fmtTime(m.ts)), playerHead(m.player));
    const who = el('button', 'chat-who', m.player); who.type = 'button';
    who.addEventListener('click', () => { $('chat-player').value = m.player; loadChat(true); });
    const msg = el('span', 'chat-msg');
    // highlight search words without innerHTML
    const text = m.message; let i = 0;
    const re = words.length ? new RegExp(words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'gi') : null;
    if (re) { for (const mm of text.matchAll(re)) { msg.append(document.createTextNode(text.slice(i, mm.index)), el('mark', '', mm[0])); i = mm.index + mm[0].length; } }
    msg.append(document.createTextNode(text.slice(i)));
    const ctx = btn('', 'btn btn-secondary btn-sm btn-icon', () => chatContext(m), 'list'); ctx.setAttribute('aria-label', 'Show the conversation around this'); ctx.title = 'Show the conversation around this';
    li.append(who, msg, ctx);
    return li;
  }
  async function chatContext(m) {
    let d; try { d = await api(`chat/${m.id}/context`); } catch (err) { tell(err.message, true); return; }
    const ul = el('ul', 'chat-list');
    d.messages.forEach((x) => { const r = chatRow(x, []); if (x.id === m.id) r.classList.add('hit'); r.lastChild.remove(); ul.append(r); });
    openSheet(`Chat around ${fmtTime(m.ts)}`, ul);
  }
  async function loadChat(reset) {
    if (reset) chatOldest = 0;
    let d;
    try { d = await api(`chat?${chatQuery(chatOldest)}`); } catch (err) { $('chat-list').replaceChildren(empty(err.message)); return; }
    const ul = $('chat-list'); if (reset) ul.replaceChildren();
    const words = $('chat-q').value.trim().split(/\s+/).filter(Boolean);
    if (reset && !d.messages.length) ul.append(empty('No messages found. Chat is read from the server log, including older logs.'));
    d.messages.forEach((m) => ul.append(chatRow(m, words)));
    if (d.messages.length) chatOldest = d.messages[d.messages.length - 1].ts;
    $('chat-more-wrap').hidden = !d.more;
    $('chat-sub').textContent = `${d.total.toLocaleString()} message${d.total === 1 ? '' : 's'}${$('chat-q').value || $('chat-player').value ? ' match' : ' saved'} · from the server log`;
    const dl = $('chat-players'); if (!dl.options.length) d.talkers.forEach((t) => dl.append(new Option(`${t.n} messages`, t.player)));
  }

  /* ---- join requests ---- */
  async function loadJoins() {
    let d;
    try { d = await api('joins'); } catch (err) { $('joins-list').replaceChildren(empty(err.message)); return; }
    setJoinBadge(d.pending);
    const n = $('joins-notice');
    const notes = [];
    if (!d.settings.enabled) notes.push(App.can('settings') ? 'The public page is off. Turn it on in Settings → Join requests.' : 'The public page is off right now.');
    if (!d.whitelist_enabled) notes.push('The whitelist is off on the server, so anyone can join anyway. Turn it on from the Players tab.');
    n.hidden = !notes.length; n.className = 'notice notice-warn'; n.textContent = notes.join(' ');
    $('joins-sub').textContent = `${d.pending} waiting · people asking to be whitelisted at ${location.origin}/join`;
    const ul = $('joins-list'); ul.replaceChildren();
    if (!d.requests.length) ul.append(empty('No requests yet.'));
    for (const r of d.requests) {
      const li = el('li', `log-row join-row ${r.status}`);
      li.append(el('span', 'log-time', fmtTime(r.ts)), playerHead(r.name));
      const main = el('div', 'join-main'); main.append(el('strong', '', r.name));
      if (r.note) main.append(el('small', '', r.note));
      if (r.contact) main.append(el('small', 'muted-note', `Contact: ${r.contact}`));
      li.append(main);
      if (r.status === 'pending') {
        const acts = el('div', 'join-actions');
        if (App.can('moderate')) acts.append(btn('Approve', 'btn btn-primary btn-sm', () => decide(r, 'approve'), 'plus'));
        acts.append(btn('Decline', 'btn btn-secondary btn-sm', () => decide(r, 'deny'), 'x'));
        li.append(acts);
      } else li.append(el('span', `pill ${r.status === 'approved' ? 'pill-ok' : 'pill-dim'}`, `${r.status === 'approved' ? 'Approved' : 'Declined'} by ${r.decided_by}`));
      ul.append(li);
    }
  }
  async function decide(r, decision) {
    if (decision === 'deny' && !(await confirmAction({ title: `Decline ${r.name}?`, message: 'They won\'t be told. They can ask again later.', confirmLabel: 'Decline' }))) return;
    try { const res = await api(`joins/${r.id}/${decision}`, { method: 'POST' }); tell(res.message, false, { title: r.name, icon: decision === 'approve' ? 'shield' : 'x' }); loadJoins(); }
    catch (err) { tell(err.message, true); }
  }
  function setJoinBadge(n) {
    for (const id of ['join-badge', 'join-count']) { const b = $(id); if (b) { b.hidden = !n; b.textContent = String(n); } }
  }
  async function pollJoins() { if (!App.can('joins')) return; try { setJoinBadge((await api('joins')).pending); } catch {} }

  /* =============================== PERFORMANCE: busiest chunks =============================== */
  let lagTimer = 0;
  async function loadLag() {
    clearTimeout(lagTimer);
    let d;
    try { d = await api(`lag${$('lag-dim').value ? `?dim=${encodeURIComponent($('lag-dim').value)}` : ''}`); } catch (err) { $('lag-list').replaceChildren(empty(err.message)); return; }
    const s = d.status;
    $('lag-scan').disabled = s.running;
    $('lag-sub').textContent = s.running ? `Scanning the world… ${s.progress} of ${s.total} files`
      : s.finished ? `From the saved world · scanned ${ago(s.finished)}` : 'Chunks packed with mobs, items, machines or hoppers, from the saved world';
    if (s.running) lagTimer = setTimeout(loadLag, 3000);
    const dims = App.map?.dims?.() || {};
    const sel = $('lag-dim');
    if (sel.options.length < 2) Object.entries(dims).forEach(([k, v]) => sel.append(new Option(v, k)));
    const ul = $('lag-list'); ul.replaceChildren();
    if (!d.chunks.length) ul.append(empty(s.running ? 'Scanning…' : s.has_results ? 'Nothing busy found. Nice and tidy.' : 'No scan yet. Press “Scan now”. Big worlds take a few minutes.'));
    for (const c of d.chunks) {
      const li = el('li', 'log-row lag-row');
      const where = el('div', 'lag-where'); where.append(el('strong', '', `${c.x}, ${c.z}`), el('small', '', `${c.dim_label} · chunk ${c.cx}, ${c.cz}`));
      const what = el('div', 'lag-what');
      const parts = [];
      if (c.ent) parts.push(`${c.ent} entities`); if (c.be) parts.push(`${c.be} machines/containers`); if (c.ticks) parts.push(`${c.ticks} pending ticks`);
      what.append(el('span', '', parts.join(' · ')));
      const types = el('small', 'muted-note', c.types.map(([t, n]) => `${n}× ${t}`).join(', ')); what.append(types);
      li.append(where, what);
      if (App.can('tab_world')) li.append(btn('Map', 'btn btn-secondary btn-sm', () => { location.hash = '#world'; setTimeout(() => { App.map?.show(c.dim, c.x, c.z, 4); App.map?.heat(true); }, 250); }, 'map'));
      const cp = btn('', 'btn btn-secondary btn-sm btn-icon', async () => tell((await copyText(`/tp @s ${c.x} ~ ${c.z}`)) ? `Copied /tp @s ${c.x} ~ ${c.z}` : `${c.x} ~ ${c.z}`, false, { title: 'Coordinates', icon: 'copy' }), 'copy');
      cp.setAttribute('aria-label', 'Copy teleport command'); li.append(cp);
      ul.append(li);
    }
    if (d.spark === false) ul.append(el('li', 'muted-note pad', 'Tip: install the spark mod to see which mod uses the most tick time.'));
  }

  /* =============================== WORLD: grief check =============================== */
  let lastGrief = null;
  function griefDims() {
    const sel = $('grief-dim'); const dims = App.map?.dims?.() || { overworld: 'Overworld' };
    const cur = sel.value;
    sel.replaceChildren(); Object.entries(dims).forEach(([k, v]) => sel.append(new Option(v, k)));
    sel.value = cur || App.map?.dim?.() || 'overworld';
  }
  function griefDefaults() {
    if (!$('grief-to').value) { const now = Date.now() / 1000; $('grief-to').value = toLocalInput(now); $('grief-from').value = toLocalInput(now - 86400); }
  }
  async function runGrief() {
    const q = new URLSearchParams({ dim: $('grief-dim').value, x: $('grief-x').value, z: $('grief-z').value, radius: $('grief-r').value || '32',
      start: String(fromLocalInput($('grief-from').value)), end: String(fromLocalInput($('grief-to').value)) });
    let d;
    try { d = await api(`grief?${q}`); } catch (err) { tell(err.message, true); return; }
    lastGrief = { d, dim: $('grief-dim').value, x: Number($('grief-x').value), z: Number($('grief-z').value) };
    const out = $('grief-results'); out.replaceChildren();
    const cov = d.coverage;
    const note = el('p', 'muted-note pad',
      cov.first ? `Positions are saved every ${cov.every} seconds while people are online, kept ${cov.keep_days} days. Recording since ${fmtTime(cov.first)}.`
        : 'Nothing recorded yet. Positions are saved every 30 seconds while people are online, starting from this update.');
    out.append(note);
    if (cov.first && d.window[1] < cov.first) out.append(el('p', 'notice notice-warn', 'That time is before recording started, so there\'s nothing to show.'));
    const ul = el('ul', 'logtable grief-list');
    if (!d.people.length) ul.append(empty(`Nobody was recorded within ${d.radius} blocks in that time.`));
    for (const p of d.people) {
      const li = el('li', 'log-row');
      li.append(playerHead(p.player));
      const main = el('div', 'join-main');
      main.append(el('strong', '', p.player), el('small', '', `${fmtTime(p.first)} → ${fmtTime(p.last)} · about ${p.minutes} min nearby · closest ${p.closest.d} blocks at ${Math.round(p.closest.x)}, ${Math.round(p.closest.y)}, ${Math.round(p.closest.z)} (${fmtTime(p.closest.ts)})`));
      li.append(main, btn('Path', 'btn btn-secondary btn-sm', () => showPaths([p.player]), 'map'));
      ul.append(li);
    }
    out.append(ul);
    const others = d.online_in_window.filter((n) => !d.people.some((p) => p.player === n));
    if (others.length) out.append(el('p', 'muted-note pad', `Also online then, but not nearby: ${others.join(', ')}.`));
    if (d.chat?.length) {
      const h = el('h3', 'pad grief-h', 'Chat in that time'); out.append(h);
      const cl = el('ul', 'chat-list grief-chat');
      d.chat.slice(0, 40).reverse().forEach((m) => { const li = el('li', 'chat-row'); li.append(el('span', 'log-time', fmtTime(m.ts)), el('strong', 'chat-who', m.player), el('span', 'chat-msg', m.message)); cl.append(li); });
      out.append(cl);
    }
    $('grief-map').hidden = !d.people.length && !lastGrief;
  }
  async function showPaths(names) {
    if (!lastGrief) return;
    const [s, e] = lastGrief.d.window;
    const paths = [];
    for (const n of names) {
      try { const r = await api(`grief/path?player=${encodeURIComponent(n)}&start=${s}&end=${e}`); paths.push({ player: n, points: r.points.filter((pt) => pt.dim === lastGrief.dim) }); } catch {}
    }
    App.map?.setGrief({ dim: lastGrief.dim, x: lastGrief.x, z: lastGrief.z, radius: lastGrief.d.radius, paths });
    App.map?.show(lastGrief.dim, lastGrief.x, lastGrief.z, lastGrief.d.radius > 100 ? 0.5 : 2);
  }

  /* =============================== SETTINGS =============================== */
  async function loadSettingsExtras() {
    if (!App.can('settings')) return;
    try {
      const d = await api('joins');
      $('joins-enabled').checked = d.settings.enabled; $('joins-message').value = d.settings.message || ''; $('joins-code').value = d.settings.code || '';
      $('joins-link').textContent = d.settings.enabled ? `On: ${location.origin}/join` : 'Off. When on, anyone with the link can ask.';
    } catch {}
    try { $('mods-auto').checked = (await api('mods')).auto_check; } catch {}
  }
  async function saveJoins(extra = {}) {
    try {
      const s = await api('settings/joins', { method: 'PUT', body: { enabled: $('joins-enabled').checked, message: $('joins-message').value, code: $('joins-code').value.trim(), ...extra } });
      $('joins-code').value = s.code || '';
      $('joins-link').textContent = s.enabled ? `On: ${location.origin}/join` : 'Off. When on, anyone with the link can ask.';
      tell(s.enabled ? `Join requests are on. Share ${location.origin}/join${s.code ? ` with the code ${s.code}` : ''}.` : 'Join requests are off.', false, { title: 'Join requests', icon: 'shield' });
    } catch (err) { tell(err.message, true); }
  }

  /* =============================== SETTINGS: sections and theme =============================== */
  const SEC_KEY = 'bw-settings-sec';
  function setSec(sec) {
    const tabs = $$('[data-sec-tab]').filter((t) => !t.hidden);
    if (!tabs.some((t) => t.dataset.secTab === sec)) sec = tabs[0]?.dataset.secTab || 'account';
    tabs.forEach((t) => t.setAttribute('aria-selected', String(t.dataset.secTab === sec)));
    $$('[data-page="settings"] [data-sec]').forEach((c) => c.classList.toggle('sec-off', c.dataset.sec !== sec));
    try { localStorage.setItem(SEC_KEY, sec); } catch {}
  }
  function syncLookCards() {
    $$('[data-look-pick]').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.lookPick === lookPref)));
    $$('[data-theme-pref]').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.themePref === themePref)));
    $$('[data-deco-pref]').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.decoPref === decoPref)));
    $('daynight-row').hidden = !hasDayNight(); $('deco-row').hidden = lookPref === 'stone';
  }
  function openSettingsAnchor() {
    const [page, anchor] = location.hash.replace('#', '').split('#');
    if (page !== 'settings') return;
    const target = anchor && $(anchor);
    const sec = target?.closest('[data-sec]')?.dataset.sec;
    let saved = null; try { saved = localStorage.getItem(SEC_KEY); } catch {}
    setSec(sec || saved || 'account');
  }

  /* =============================== WIRING =============================== */
  function wire() {
    $$('[data-sec-tab]').forEach((t) => t.addEventListener('click', () => setSec(t.dataset.secTab)));
    $$('[data-look-pick]').forEach((b) => b.addEventListener('click', () => setStylePref(b.dataset.lookPick)));
    $$('[data-theme-pref]').forEach((b) => b.addEventListener('click', () => setThemePref(b.dataset.themePref)));
    $$('[data-deco-pref]').forEach((b) => b.addEventListener('click', () => setDecoPref(b.dataset.decoPref)));
    App.on('style', syncLookCards);
    App.on('deco', syncLookCards);
    App.on('theme', syncLookCards);
    syncLookCards();
    $('health-refresh').addEventListener('click', (e) => withLoading(e.currentTarget, () => loadHealth(true)));
    $$('[data-ptab]').forEach((b) => b.addEventListener('click', () => setPTab(b.dataset.ptab)));
    $('board-pick').addEventListener('change', (e) => { board = e.target.value; loadBoard(); });
    $('chat-form').addEventListener('submit', (e) => { e.preventDefault(); loadChat(true); });
    $('chat-more').addEventListener('click', () => loadChat(false));
    $('lag-scan').addEventListener('click', async (e) => { try { await api('lag/scan', { method: 'POST' }); tell('Scanning the saved world. This runs in the background.', false, { title: 'Lag finder', icon: 'chart' }); setTimeout(loadLag, 800); } catch (err) { tell(err.message, true); } });
    $('lag-dim').addEventListener('change', loadLag);
    $('lag-heat').addEventListener('click', () => { location.hash = '#world'; setTimeout(() => App.map?.heat(true), 250); });
    $('grief-form').addEventListener('submit', (e) => { e.preventDefault(); runGrief(); });
    $('grief-map').addEventListener('click', () => showPaths(lastGrief?.d.people.map((p) => p.player) || []));
    $$('[data-world-tab="grief"]').forEach((b) => b.addEventListener('click', () => { griefDims(); griefDefaults(); }));
    App.on('grief-at', ({ dim, x, z }) => {
      App.map?.showTab('grief'); griefDims(); griefDefaults();
      $('grief-dim').value = dim; $('grief-x').value = x; $('grief-z').value = z; runGrief();
    });
    $('joins-form').addEventListener('submit', (e) => { e.preventDefault(); saveJoins(); });
    $('joins-enabled').addEventListener('change', () => saveJoins());
    $('joins-newcode').addEventListener('click', () => saveJoins({ new_code: true }));
    $('mods-auto').addEventListener('change', async (e) => { try { await api('settings/mods', { method: 'PUT', body: { auto_check: e.target.checked } }); tell(e.target.checked ? 'Mods are checked for updates every day.' : 'Daily mod update check is off.', false, { title: 'Mod updates', icon: 'refresh' }); } catch (err) { tell(err.message, true); } });
    App.on('mod-updates', (n) => { const b = $('mod-badge'); b.hidden = !n; b.textContent = String(n); b.title = `${n} mod update${n === 1 ? '' : 's'} available`; });
  }

  // run after the other pages have registered, before boot.js calls init()
  App.pages.extras = { init: wire };
  after('overview', () => loadHealth());
  after('players', (first) => { if (first) setPTab(ptab); else if (ptab !== 'list') setPTab(ptab); });
  after('performance', () => loadLag());
  after('settings', () => { openSettingsAnchor(); loadSettingsExtras(); });
  window.addEventListener('hashchange', openSettingsAnchor);
  App.on('tick45', () => { if (App.current === 'overview') loadHealth(); pollJoins(); });
  App.on('tick30', () => { if (App.current === 'players' && ptab === 'chat' && !$('chat-q').value && !$('chat-player').value && !$('chat-from').value && !$('chat-to').value && window.scrollY < 200) loadChat(true); });
  // first look after sign-in: badges
  let primed = false;
  App.on('status', () => {
    if (primed || !App.me) return; primed = true;
    pollJoins();
    if (App.can('tab_mods')) api('mods').then((d) => App.emit('mod-updates', d.mods.filter((m) => m.update).length)).catch(() => {});
  });
})();
