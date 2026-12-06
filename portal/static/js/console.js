'use strict';
/* Console: searchable log, error filter, timestamps, autocomplete, history, favourites */
(() => {
  const RCON_NOISE = /RCON (Client|Listener)|Thread RCON Client|\[Rcon\]/i;
  const st = { text: '', paused: false, errorsOnly: false, times: load('bw-times') !== 'false', hideRcon: load('bw-hide-rcon') !== 'false',
               query: '', history: [], hIndex: -1, suggestions: [], sIndex: -1, extra: '' };
  let suggestTimer, searchTimer;

  function classify(line) {
    if (/^> /.test(line)) return 'l-cmd';
    if (/\b(ERROR|FATAL|SEVERE)\b|Exception\b|^\s+at\s/.test(line)) return 'l-err';
    if (/\bWARN(ING)?\b/.test(line)) return 'l-warn';
    if (/ (joined|left) the game\b/.test(line)) return 'l-join';
    return '';
  }
  function render() {
    const view = $('log-output');
    const pinned = view.scrollHeight - view.scrollTop - view.clientHeight < 60;
    let lines = (st.text + st.extra || 'No log output yet.').split('\n');
    if (st.hideRcon) lines = lines.filter((l) => !RCON_NOISE.test(l));
    if (st.errorsOnly) lines = lines.filter((l) => /l-err|l-warn/.test(classify(l)));
    const q = st.query.toLowerCase();
    const frag = document.createDocumentFragment();
    let matches = 0;
    lines.forEach((line, i) => {
      const cls = classify(line);
      const span = el('span', cls);
      let body = line, prefix = '';
      const m = line.match(/^(\s*\[[^\]]*\]\s*)+(:\s*)?/);
      if (m && m[0].length < line.length) { prefix = m[0]; body = line.slice(m[0].length); }
      if (prefix && st.times) span.append(el('span', 'l-dim', prefix));
      else if (prefix) {
        const lvl = prefix.match(/\/(INFO|WARN|ERROR|FATAL|DEBUG)\]/);
        if (lvl && lvl[1] !== 'INFO') span.append(el('span', 'l-dim', `[${lvl[1]}] `));
      }
      if (q && body.toLowerCase().includes(q)) {
        matches++;
        let idx = 0, low = body.toLowerCase();
        while (true) {
          const at = low.indexOf(q, idx); if (at < 0) break;
          span.append(body.slice(idx, at), el('mark', '', body.slice(at, at + q.length))); idx = at + q.length;
        }
        span.append(body.slice(idx));
      } else span.append(body);
      frag.append(span); if (i < lines.length - 1) frag.append('\n');
    });
    view.replaceChildren(frag);
    const flag = $('match-flag');
    flag.hidden = !q; flag.textContent = q ? `${matches} match${matches === 1 ? '' : 'es'}` : '';
    if (pinned || !view.dataset.init) view.scrollTop = view.scrollHeight;
    view.dataset.init = '1';
  }
  async function refresh() {
    if (st.paused) return;
    try {
      const params = new URLSearchParams({ tail: st.query ? '3000' : '400' });
      if (st.query) params.set('q', st.query);
      const { text } = await api(`logs?${params}`);
      st.text = cleanText(text, true); st.extra = '';
      render();
    } catch (err) { st.text = `Unable to load the log: ${err.message}`; render(); }
  }

  /* ---- commands ---- */
  async function run(cmd) {
    cmd = cmd.trim().replace(/^\//, ''); if (!cmd) return;
    try {
      const { output } = await api('command', { method: 'POST', body: { command: cmd } });
      st.extra += `\n> ${cmd}\n${cleanText(output || '(no output)', true)}`;
      render(); $('log-output').scrollTop = $('log-output').scrollHeight;
      if (st.history[0] !== cmd) st.history.unshift(cmd);
      st.hIndex = -1;
      return true;
    } catch (err) { tell(err.message, true); return false; }
  }
  function hideSuggest() { $('suggest-list').hidden = true; st.suggestions = []; st.sIndex = -1; }
  function showSuggest(items) {
    const ul = $('suggest-list'); ul.replaceChildren();
    st.suggestions = items; st.sIndex = -1;
    if (!items.length) { ul.hidden = true; return; }
    items.forEach((s, i) => {
      const li = el('li', 'suggest-item'); li.setAttribute('role', 'option'); li.id = `sg-${i}`;
      li.append(el('code', '', s.command), el('span', '', s.description));
      li.addEventListener('mousedown', (e) => { e.preventDefault(); pick(i); });
      ul.append(li);
    });
    ul.hidden = false;
  }
  function pick(i) {
    const s = st.suggestions[i]; if (!s) return;
    const inp = $('command-input');
    const placeholder = s.command.indexOf('<');
    inp.value = placeholder > 0 ? s.command.slice(0, placeholder) : s.command;
    hideSuggest(); inp.focus();
  }
  function highlight() { $$('.suggest-item').forEach((li, i) => li.classList.toggle('active', i === st.sIndex)); }

  async function loadFavs() {
    if (!App.can('console')) return;
    try {
      const { favorites } = await api('favorites');
      const box = $('fav-chips');
      $$('.fav-chip', box).forEach((n) => n.remove());
      $('fav-empty').hidden = favorites.length > 0;
      favorites.forEach((f) => {
        const c = el('span', 'fav-chip');
        const b = el('button', 'chip', f.label); b.type = 'button'; b.title = f.command;
        b.addEventListener('click', () => { $('command-input').value = f.command; $('command-input').focus(); });
        const x = el('button', 'chip chip-x'); x.type = 'button'; x.setAttribute('aria-label', `Remove ${f.label}`); x.append(icon('x'));
        x.addEventListener('click', async () => { await api(`favorites/${f.id}`, { method: 'DELETE' }); loadFavs(); });
        c.append(b, x); box.append(c);
      });
    } catch {}
  }
  async function loadHistory() {
    if (!App.can('console')) return;
    try { st.history = (await api('console/history')).history; } catch {}
  }

  function wire() {
    $('log-search').addEventListener('input', (e) => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { st.query = e.target.value.trim(); refresh(); }, 300); });
    const toggle = (id, key, storeKey) => {
      const b = $(id); b.setAttribute('aria-pressed', String(st[key]));
      b.addEventListener('click', () => { st[key] = !st[key]; b.setAttribute('aria-pressed', String(st[key])); if (storeKey) store(storeKey, String(st[key])); render(); });
    };
    toggle('log-errors', 'errorsOnly'); toggle('log-times', 'times', 'bw-times'); toggle('hide-rcon', 'hideRcon', 'bw-hide-rcon');
    $('pause-logs').addEventListener('click', () => {
      st.paused = !st.paused;
      const b = $('pause-logs');
      b.replaceChildren(icon(st.paused ? 'play' : 'pause', st.paused ? 'ico-fill' : ''), el('span', '', st.paused ? 'Resume' : 'Pause'));
      b.setAttribute('aria-pressed', String(st.paused)); $('paused-flag').hidden = !st.paused;
      if (!st.paused) refresh();
    });
    $('copy-logs').addEventListener('click', async () => tell((await copyText(st.text + st.extra)) ? 'Log copied.' : 'Copy failed; select the text instead.', false, { title: 'Console', icon: 'copy' }));

    const inp = $('command-input');
    inp.addEventListener('input', () => {
      clearTimeout(suggestTimer);
      const v = inp.value;
      if (!v.trim()) { hideSuggest(); return; }
      suggestTimer = setTimeout(async () => { try { showSuggest((await api(`console/suggest?text=${encodeURIComponent(v)}`)).suggestions); } catch {} }, 150);
    });
    inp.addEventListener('blur', () => setTimeout(hideSuggest, 120));
    inp.addEventListener('keydown', (e) => {
      const open = !$('suggest-list').hidden && st.suggestions.length;
      if (e.key === 'Tab' && open) { e.preventDefault(); pick(st.sIndex >= 0 ? st.sIndex : 0); return; }
      if (e.key === 'Escape') { hideSuggest(); return; }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        if (open) { st.sIndex = (st.sIndex + (e.key === 'ArrowDown' ? 1 : -1) + st.suggestions.length) % st.suggestions.length; highlight(); return; }
        if (!st.history.length) return;
        st.hIndex = e.key === 'ArrowUp' ? Math.min(st.history.length - 1, st.hIndex + 1) : Math.max(-1, st.hIndex - 1);
        inp.value = st.hIndex >= 0 ? st.history[st.hIndex] : '';
        return;
      }
      if (e.key === 'Enter' && open && st.sIndex >= 0) { e.preventDefault(); pick(st.sIndex); }
    });
    $('command-form').addEventListener('submit', async (e) => {
      e.preventDefault(); hideSuggest();
      const b = e.submitter || $('command-form').querySelector('[type=submit]');
      await withLoading(b, async () => { if (await run(inp.value)) inp.value = ''; });
      inp.focus();
    });
    $('fav-add').addEventListener('click', async () => {
      const cmd = inp.value.trim().replace(/^\//, '');
      if (!cmd) { tell('Type a command first, then press ★ to save it.', true); return; }
      const res = await confirmAction({ title: 'Save favourite', message: `/${cmd}`, confirmLabel: 'Save', input: { label: 'Button label', value: cmd.slice(0, 40), required: true } });
      if (!res) return;
      try { await api('favorites', { method: 'POST', body: { command: cmd, label: res.value } }); loadFavs(); tell('Saved to favourites.', false, { title: 'Console', icon: 'star' }); }
      catch (err) { tell(err.message, true); }
    });
    $$('[data-run]').forEach((b) => b.addEventListener('click', async () => {
      if (b.dataset.confirm && !(await confirmAction({ title: 'Are you sure?', message: b.dataset.confirm, confirmLabel: 'Run it', danger: true }))) return;
      await withLoading(b, () => run(b.dataset.run));
    }));
  }

  App.pages.console = {
    init: wire,
    show(first) { refresh(); if (first) { loadFavs(); loadHistory(); } },
  };
  App.on('tick8', () => { if (App.current === 'console') refresh(); });
})();
