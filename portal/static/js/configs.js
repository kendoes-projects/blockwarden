'use strict';
/* Configs: browse server and mod config files, quick-edit settings with real controls, or edit as text */
(() => {
  const AREA_SHORT = { server: 'Server', mods: 'Mods', world: 'World', defaults: 'Defaults' };
  let files = [], areas = [], areaFilter = 'all', query = '', searchHits = null, searchTimer = null;
  let cur = null;           // file currently open (server response)
  let changes = new Map();  // field id -> {field, value}
  let textDirty = false, tab = 'form', jumpLine = null;

  /* ---------- helpers ---------- */
  const human = (key) => String(key).replace(/^"|"$/g, '').replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[_\-.]+/g, ' ')
    .replace(/\s+/g, ' ').trim().replace(/^./, (c) => c.toUpperCase());
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  function isDefault(f) {
    if (f.default == null) return null;
    const d = String(f.default).replace(/^"|"$/g, '');
    if (f.type === 'bool') return String(f.value) === d;
    if (f.type === 'int' || f.type === 'float') return Number(d) === Number(f.value);
    if (f.type === 'list') return d.replace(/[\s"]/g, '') === JSON.stringify(f.value).replace(/[\s"]/g, '');
    return d === String(f.value);
  }
  function dirtyCount() { return tab === 'text' ? (textDirty ? 1 : 0) : changes.size; }
  function updateSavebar() {
    const n = dirtyCount();
    $('cfg-savebar').hidden = !n;
    $('cfg-dirty').textContent = tab === 'text' ? 'Unsaved text changes' : `${n} unsaved change${n === 1 ? '' : 's'}`;
    document.body.classList.toggle('has-savebar', !!n);
  }
  function confirmLeave() {
    if (!dirtyCount()) return Promise.resolve(true);
    return confirmAction({ title: 'Discard your changes?', message: 'You have unsaved changes in this file.', confirmLabel: 'Discard', danger: true }).then(Boolean);
  }

  /* ---------- file list ---------- */
  async function loadFiles() {
    try {
      const d = await api('configs');
      files = d.files; areas = d.areas;
      $('cfg-sub').textContent = `${files.length} config file${files.length === 1 ? '' : 's'} · server, mods and world`;
      renderAreas(); renderTree();
    } catch (err) { $('cfg-tree').replaceChildren(el('div', 'empty', err.message)); }
  }
  function renderAreas() {
    const box = $('cfg-areas'); box.replaceChildren();
    const counts = files.reduce((m, f) => (m[f.area] = (m[f.area] || 0) + 1, m), {});
    for (const [id, label] of [['all', 'All'], ...areas.filter((a) => counts[a.id]).map((a) => [a.id, AREA_SHORT[a.id] || a.label])]) {
      const b = el('button', `toggle-chip${areaFilter === id ? ' on' : ''}`, label);
      b.type = 'button'; b.setAttribute('aria-pressed', String(areaFilter === id));
      if (id !== 'all') b.title = areas.find((a) => a.id === id)?.help || '';
      b.addEventListener('click', () => { areaFilter = id; renderAreas(); renderTree(); });
      box.append(b);
    }
  }
  function fileRow(f, extra) {
    const a = el('button', `cfg-file${cur && cur.path === f.path ? ' active' : ''}${f.client_only ? ' dim' : ''}`);
    a.type = 'button'; a.dataset.path = f.path;
    const ic = el('span', `cfg-ext ext-${f.kind}`, (f.name.split('.').pop() || '').slice(0, 4).toUpperCase());
    const txt = el('span', 'cfg-file-text');
    txt.append(el('strong', '', f.name), el('small', '', extra || [f.folder, f.client_only ? 'players\' game only' : ''].filter(Boolean).join(' · ')));
    a.append(ic, txt);
    if (!f.editable) a.append(el('span', 'pill pill-dim', 'too big'));
    a.addEventListener('click', () => openFile(f.path));
    return a;
  }
  function renderTree() {
    const tree = $('cfg-tree'); tree.replaceChildren();
    if (searchHits) return renderHits(tree);
    const q = query.toLowerCase();
    const list = files.filter((f) => (areaFilter === 'all' || f.area === areaFilter) &&
      (!q || f.path.toLowerCase().includes(q) || f.mod_name.toLowerCase().includes(q)));
    if (!list.length) { tree.append(el('div', 'empty', files.length ? 'No matching files.' : 'No config files found yet. Start the server once so mods create them.')); return; }
    const groups = new Map();
    for (const f of list) {
      const key = f.area === 'server' ? 'Server settings' : f.mod_name;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(f);
    }
    const keys = [...groups.keys()].sort((a, b) => (a === 'Server settings' ? -1 : b === 'Server settings' ? 1 : a.localeCompare(b)));
    for (const k of keys) {
      const g = el('details', 'cfg-group'); g.open = keys.length <= 12 || !!q || k === 'Server settings' || groups.get(k).some((f) => cur && f.path === cur.path);
      const s = el('summary', ''); s.append(el('span', '', k), el('span', 'count-dim', String(groups.get(k).length)));
      g.append(s);
      groups.get(k).sort((a, b) => a.client_only - b.client_only || a.name.localeCompare(b.name)).forEach((f) => g.append(fileRow(f)));
      tree.append(g);
    }
  }
  function renderHits(tree) {
    if (!searchHits.length) { tree.append(el('div', 'empty', 'Nothing found. Try another word, like a mod name or "spawn".')); return; }
    const head = el('div', 'cfg-hit-head', `${searchHits.length}${searchHits.length >= 150 ? '+' : ''} matching settings`);
    tree.append(head);
    for (const h of searchHits) {
      const f = files.find((x) => x.path === h.path) || { path: h.path, name: h.name, kind: 'text', folder: '', area: h.area, editable: true, mod_name: h.mod_name };
      const row = fileRow(f, h.key ? `${h.section ? h.section + ' › ' : ''}${h.key} = ${h.value}` : `${h.mod_name}`);
      row.classList.add('hit');
      row.addEventListener('click', () => { jumpLine = h.line; }, { capture: true });
      tree.append(row);
    }
  }
  function onSearch() {
    query = $('cfg-q').value.trim();
    clearTimeout(searchTimer);
    if (query.length < 3) { searchHits = null; renderTree(); return; }
    renderTree();
    searchTimer = setTimeout(async () => {
      try { const d = await api(`configs/search?q=${encodeURIComponent(query)}`); if ($('cfg-q').value.trim() === query) { searchHits = d.hits; renderTree(); } } catch {}
    }, 300);
  }

  /* ---------- open a file ---------- */
  async function openFile(path, keepTab = false) {
    if (cur && cur.path !== path && !(await confirmLeave())) return;
    let d;
    try { d = await api(`configs/file?path=${encodeURIComponent(path)}`); }
    catch (err) { tell(err.message, true); return; }
    showFile(d, keepTab);
    document.getElementById('cfg').classList.add('editing');
    if (window.matchMedia('(max-width: 900px)').matches) window.scrollTo({ top: 0 });
    store('bw-cfg-last', path);
  }
  function showFile(d, keepTab) {
    cur = d; changes = new Map(); textDirty = false;
    $('cfg-placeholder').hidden = true; $('cfg-open').hidden = false;
    $('cfg-name').textContent = d.name;
    const f = files.find((x) => x.path === d.path);
    $('cfg-meta').textContent = [f?.mod_name && d.area !== 'server' ? f.mod_name : null, d.path, `saved ${ago(d.modified)}`].filter(Boolean).join(' · ');
    const notes = $('cfg-notes'); notes.replaceChildren();
    if (d.client_only) notes.append(note('info', 'This file is for players\' own game. The server doesn\'t use it, so changing it here does nothing.'));
    if (d.area === 'world') notes.append(note('info', 'World config: only used by this world. Most of these apply after a restart.'));
    if (d.area === 'defaults') notes.append(note('info', 'Defaults are copied into new worlds only. To change the current world, edit its World config instead.'));
    if (d.parse_error) notes.append(note('warn', `This file has a mistake in it, so only the text editor is available: ${d.parse_error}`));
    const formOk = Array.isArray(d.fields) && d.fields.some((x) => x.id != null);
    $$('[data-cfg-tab="form"]')[0].hidden = !formOk;
    $('cfg-field-q').value = ''; $('cfg-changed-only').checked = false;
    $('cfg-changed-only').closest('label').hidden = !d.fields?.some((x) => x.default != null);
    renderFields();
    setText(d.text);
    $$('.cfg-file').forEach((b) => b.classList.toggle('active', b.dataset.path === d.path));
    switchTab(keepTab ? tab : (formOk && jumpLine == null ? 'form' : formOk && fieldAtLine(jumpLine) ? 'form' : 'text'), true);
    if (jumpLine != null) { const l = jumpLine; jumpLine = null; setTimeout(() => jumpTo(l), 60); }
    updateSavebar();
  }
  function note(tone, text) { const n = el('div', `notice notice-${tone}`); n.append(icon(tone === 'warn' ? 'alert' : 'info'), el('span', '', text)); return n; }
  function fieldAtLine(line) { return cur?.fields?.find((f) => f.id === line); }
  function jumpTo(line) {
    if (tab === 'form') {
      const row = document.querySelector(`.cfg-field[data-line="${line}"]`);
      if (row) { row.scrollIntoView({ block: 'center', behavior: 'smooth' }); row.classList.add('flash'); setTimeout(() => row.classList.remove('flash'), 1600); return; }
    }
    const ta = $('cfg-text'); const lines = ta.value.split('\n');
    const pos = lines.slice(0, line).join('\n').length + (line ? 1 : 0);
    ta.focus(); ta.setSelectionRange(pos, pos + (lines[line] || '').length);
    ta.scrollTop = Math.max(0, line * 20 - ta.clientHeight / 2);
  }

  /* ---------- quick edit ---------- */
  function control(f) {
    const set = (v) => {
      if (same(v, f.value)) changes.delete(String(f.id)); else changes.set(String(f.id), { field: f, value: v });
      row(f).classList.toggle('changed', changes.has(String(f.id)));
      updateSavebar();
    };
    const locked = !!f.locked;
    if (f.type === 'bool') {
      const sw = el('input', 'switch'); sw.type = 'checkbox'; sw.checked = !!f.value; sw.disabled = locked;
      sw.setAttribute('aria-label', human(f.label || f.key));
      sw.addEventListener('change', () => set(sw.checked));
      return [sw, () => { sw.checked = !!f.value; }];
    }
    if (f.options) {
      const s = el('select', 'input select input-sm'); s.disabled = locked;
      const opts = f.options.includes(String(f.value)) ? f.options : [String(f.value), ...f.options];
      opts.forEach((o) => { const op = el('option', '', o); op.value = o; s.append(op); });
      s.value = String(f.value);
      s.addEventListener('change', () => set(f.type === 'int' ? parseInt(s.value, 10) : s.value));
      return [s, () => { s.value = String(f.value); }];
    }
    if (f.type === 'int' || f.type === 'float') {
      const wrap = el('div', 'num-wrap');
      const minus = el('button', 'btn btn-secondary btn-sm btn-icon step', '−'); minus.type = 'button'; minus.setAttribute('aria-label', 'Decrease');
      const plus = el('button', 'btn btn-secondary btn-sm btn-icon step', '+'); plus.type = 'button'; plus.setAttribute('aria-label', 'Increase');
      const i = el('input', 'input input-sm num'); i.type = 'number'; i.inputMode = f.type === 'int' ? 'numeric' : 'decimal';
      i.step = f.type === 'int' ? '1' : 'any'; i.value = String(f.value); i.disabled = locked;
      if (f.min != null) i.min = String(f.min); if (f.max != null) i.max = String(f.max);
      i.setAttribute('aria-label', human(f.label || f.key));
      const read = () => { const v = f.type === 'int' ? parseInt(i.value, 10) : parseFloat(i.value); return Number.isFinite(v) ? v : null; };
      const check = () => {
        const v = read();
        const bad = v == null || (f.min != null && v < f.min) || (f.max != null && v > f.max);
        i.classList.toggle('invalid', bad);
        if (!bad) set(v);
      };
      i.addEventListener('input', check);
      const bump = (dir) => {
        if (locked) return;
        const cur0 = read() ?? 0;
        let step = f.type === 'int' ? 1 : (Math.abs(cur0) >= 10 ? 1 : 0.1);
        if (f.type === 'int' && Math.abs(cur0) >= 1000) step = 100; else if (f.type === 'int' && Math.abs(cur0) >= 100) step = 10;
        let v = +(cur0 + dir * step).toFixed(4);
        if (f.min != null) v = Math.max(f.min, v); if (f.max != null) v = Math.min(f.max, v);
        i.value = String(v); check(); haptic();
      };
      minus.addEventListener('click', () => bump(-1)); plus.addEventListener('click', () => bump(1));
      minus.disabled = plus.disabled = locked;
      wrap.append(minus, i, plus);
      return [wrap, () => { i.value = String(f.value); i.classList.remove('invalid'); }];
    }
    if (f.type === 'list') {
      const ta = el('textarea', 'input list-input'); ta.rows = Math.min(8, Math.max(2, f.value.length + 1));
      ta.value = f.value.join('\n'); ta.placeholder = 'One entry per line'; ta.disabled = locked; ta.spellcheck = false;
      ta.setAttribute('aria-label', human(f.key));
      ta.addEventListener('input', () => {
        const isNum = f.value.length && typeof f.value[0] === 'number';
        const v = ta.value.split('\n').map((s) => s.trim()).filter(Boolean).map((s) => (isNum ? Number(s) : s));
        set(v);
      });
      return [ta, () => { ta.value = f.value.join('\n'); }];
    }
    if (f.type === 'complex') {
      const b = btn('Edit as text', 'btn btn-secondary btn-sm', () => { switchTab('text'); jumpTo(f.id); }, 'edit');
      return [b, () => {}];
    }
    const i = el('input', 'input input-sm'); i.type = 'text'; i.value = String(f.value); i.disabled = locked;
    i.setAttribute('aria-label', human(f.label || f.key)); i.spellcheck = false;
    i.addEventListener('input', () => set(i.value));
    return [i, () => { i.value = String(f.value); }];
  }
  const rows = new Map(), resets = new Map();
  function row(f) { return rows.get(String(f.id)); }
  function renderFields() {
    const box = $('cfg-fields'); box.replaceChildren(); rows.clear(); resets.clear();
    if (!cur.fields) return;
    let sectionEl = null;
    for (const f of cur.fields) {
      if (f.type === 'section') {
        sectionEl = el('div', 'cfg-section');
        const h = el('h3', '', human(f.key.split('.').pop()));
        h.title = f.key;
        sectionEl.append(h);
        if (f.description) sectionEl.append(el('p', '', f.description));
        box.append(sectionEl);
        continue;
      }
      if (f.id == null) continue;
      const r = el('div', `cfg-field${f.locked ? ' locked' : ''}${f.type === 'list' ? ' wide' : ''}`);
      r.dataset.line = f.id; r.dataset.search = `${f.key} ${f.label || ''} ${f.section} ${f.description}`.toLowerCase();
      const def = isDefault(f); if (def === false) r.dataset.custom = '1';
      const info = el('div', 'cfg-info');
      const title = el('div', 'cfg-label');
      title.append(el('strong', '', f.label || human(f.key)));
      if (f.label || human(f.key) !== f.key) title.append(el('code', '', f.key));
      info.append(title);
      if (f.description) {
        const p = el('p', 'cfg-desc', f.description);
        if (f.description.length > 140) { p.classList.add('clamp'); p.addEventListener('click', () => p.classList.toggle('clamp')); p.title = 'Tap to show all'; }
        info.append(p);
      }
      const bits = [];
      if (f.min != null || f.max != null) bits.push(f.min != null && f.max != null ? `Range ${fmtNum(f.min)} – ${fmtNum(f.max)}` : f.min != null ? `At least ${fmtNum(f.min)}` : `At most ${fmtNum(f.max)}`);
      if (f.default != null) bits.push(`Default ${String(f.default).replace(/^"|"$/g, '')}`);
      if (bits.length) info.append(el('small', 'cfg-hint', bits.join(' · ')));
      if (f.locked) { const l = el('small', 'cfg-lock', ` ${f.locked}`); l.prepend(icon('lock')); info.append(l); }
      if (f.managed) info.append(el('small', 'cfg-managed', f.managed));
      const [ctrl, reset] = control(f);
      const side = el('div', 'cfg-ctrl'); side.append(ctrl);
      if (f.default != null && def === false && !f.locked && f.type !== 'complex') {
        const u = el('button', 'link-btn', 'Use default'); u.type = 'button';
        u.addEventListener('click', () => useDefault(f));
        side.append(u);
      }
      r.append(info, side);
      rows.set(String(f.id), r); resets.set(String(f.id), reset);
      (sectionEl || box).append(r);
    }
    filterFields();
  }
  function fmtNum(n) { return Number.isInteger(n) ? n.toLocaleString() : String(n); }
  function useDefault(f) {
    const d = String(f.default).replace(/^"|"$/g, '');
    let v = d;
    if (f.type === 'bool') v = d === 'true'; else if (f.type === 'int') v = parseInt(d, 10); else if (f.type === 'float') v = parseFloat(d);
    else if (f.type === 'list') { try { v = JSON.parse(d.replace(/'/g, '"')); } catch { return tell('Couldn\'t read the default for this list. Edit it by hand.', true); } }
    const r = row(f); const c = r.querySelector('input, select, textarea');
    if (f.type === 'bool') { c.checked = v; c.dispatchEvent(new Event('change')); }
    else if (f.type === 'list') { c.value = v.join('\n'); c.dispatchEvent(new Event('input')); }
    else { c.value = String(v); c.dispatchEvent(new Event(c.tagName === 'SELECT' ? 'change' : 'input')); }
  }
  function filterFields() {
    const q = $('cfg-field-q').value.trim().toLowerCase(), onlyCustom = $('cfg-changed-only').checked;
    let shown = 0;
    rows.forEach((r) => { const ok = (!q || r.dataset.search.includes(q)) && (!onlyCustom || r.dataset.custom); r.hidden = !ok; if (ok) shown++; });
    $$('.cfg-section', $('cfg-fields')).forEach((s) => { s.hidden = (q || onlyCustom) && ![...s.querySelectorAll('.cfg-field')].some((r) => !r.hidden); });
    let e = $('cfg-fields').querySelector(':scope > .empty');
    if (!shown) { if (!e) { e = el('div', 'empty'); $('cfg-fields').append(e); } e.textContent = onlyCustom ? 'Everything here is on its default value.' : 'No settings match.'; }
    else e?.remove();
  }

  /* ---------- text editor ---------- */
  function setText(t) { $('cfg-text').value = t; renderLines(); $('cfg-text-note').textContent = 'Checked for mistakes before saving.'; $('cfg-text-note').classList.remove('bad'); }
  function renderLines() {
    const n = $('cfg-text').value.split('\n').length;
    let s = ''; for (let i = 1; i <= n; i++) s += i + '\n';
    $('cfg-lines').textContent = s;
    syncScroll();
  }
  function syncScroll() { $('cfg-lines').scrollTop = $('cfg-text').scrollTop; }

  /* ---------- tabs ---------- */
  async function switchTab(t, silent) {
    if (!silent && t !== tab && dirtyCount()) {
      if (!(await confirmAction({ title: 'Switch without saving?', message: 'Your unsaved changes in this view will be lost.', confirmLabel: 'Switch', danger: true }))) return;
      if (tab === 'form') { changes.clear(); resets.forEach((fn) => fn()); rows.forEach((r) => r.classList.remove('changed')); }
      if (tab === 'text') { setText(cur.text); textDirty = false; }
    }
    tab = t;
    $$('[data-cfg-tab]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.cfgTab === t)));
    $$('[data-cfg-pane]').forEach((p) => { p.hidden = p.dataset.cfgPane !== t; });
    if (t === 'history') loadHistory();
    if (t === 'text') renderLines();
    updateSavebar();
  }

  /* ---------- save / discard / history ---------- */
  async function save() {
    if (!cur) return;
    const body = { path: cur.path, sha: cur.sha };
    if (tab === 'text') body.text = $('cfg-text').value;
    else body.changes = [...changes.values()].map(({ field, value }) => ({ id: field.id, key: field.key, value }));
    await withLoading($('cfg-save'), async () => {
      try {
        const r = await api('configs/file', { method: 'PUT', body });
        haptic(12);
        showFile(r.file, true);
        savedNote();
        tell(r.changed ? 'Saved. The old version is in History if you need it.' : 'Nothing changed.', false, { title: cur.name, icon: 'save' });
      } catch (err) {
        if (tab === 'text') { $('cfg-text-note').textContent = err.message; $('cfg-text-note').classList.add('bad'); }
        tell(err.message, true);
      }
    });
  }
  function savedNote() {
    const n = el('div', 'notice notice-ok saved-note');
    n.append(icon('save'));
    const t = el('span', '', cur.area === 'server' ? 'Saved. Server settings apply after a restart.' : cur.area === 'mods' ? 'Saved. Many mods reload mod settings straight away; the rest apply after a restart.' : 'Saved. Applies after a restart.');
    n.append(t);
    if (App.can('server') && App.status?.running) n.append(btn('Restart now', 'btn btn-secondary btn-sm', () => serverAction('restart'), 'refresh'));
    $('cfg-notes').querySelector('.saved-note')?.remove();
    $('cfg-notes').prepend(n);
  }
  function discard() {
    if (tab === 'text') { setText(cur.text); textDirty = false; }
    else { changes.clear(); resets.forEach((fn) => fn()); rows.forEach((r) => r.classList.remove('changed')); }
    updateSavebar();
  }
  async function loadHistory() {
    const ul = $('cfg-history'); ul.replaceChildren(empty('Loading…'));
    let d; try { d = await api(`configs/history?path=${encodeURIComponent(cur.path)}`); } catch (err) { ul.replaceChildren(empty(err.message)); return; }
    ul.replaceChildren();
    if (!d.versions.length) { ul.append(empty('No earlier versions yet. Each time you save, the previous version is kept here.')); return; }
    d.versions.forEach((v, i) => {
      const li = el('li', 'log-row cfg-ver');
      li.append(el('span', 'log-time', fmtTime(v.at)), el('span', 'log-target', i === 0 ? 'Before your last save' : `Version from ${ago(v.at)}`), el('span', 'log-reason', v.by ? `saved by ${v.by}` : ''));
      const acts = el('div', 'btn-row');
      acts.append(btn('View', 'btn btn-secondary btn-sm', async () => {
        try {
          const t = await api(`configs/version?path=${encodeURIComponent(cur.path)}&id=${encodeURIComponent(v.id)}`);
          const pre = el('pre', 'code-view', t.text); openSheet(`${cur.name} · ${fmtTime(v.at)}`, pre);
        } catch (err) { tell(err.message, true); }
      }), btn('Restore', 'btn btn-secondary btn-sm', async () => {
        if (!(await confirmAction({ title: 'Restore this version?', message: `${cur.name} goes back to how it was at ${fmtTime(v.at)}. The current version is kept in History too.`, confirmLabel: 'Restore' }))) return;
        try { const r = await api('configs/restore', { method: 'POST', body: { path: cur.path, id: v.id } }); showFile(r.file, true); savedNote(); tell('Restored.', false, { title: cur.name, icon: 'history' }); loadHistory(); }
        catch (err) { tell(err.message, true); }
      }, 'history'));
      li.append(acts); ul.append(li);
    });
  }

  function closeEditor() {
    confirmLeave().then((ok) => {
      if (!ok) return;
      document.getElementById('cfg').classList.remove('editing');
      changes.clear(); textDirty = false; updateSavebar();
    });
  }

  /* ---------- wire ---------- */
  function wire() {
    $('cfg-q').addEventListener('input', onSearch);
    $('cfg-reload').addEventListener('click', (e) => withLoading(e.currentTarget, loadFiles));
    $$('[data-cfg-tab]').forEach((b) => b.addEventListener('click', () => switchTab(b.dataset.cfgTab)));
    $('cfg-field-q').addEventListener('input', filterFields);
    $('cfg-changed-only').addEventListener('change', filterFields);
    $('cfg-save').addEventListener('click', save);
    $('cfg-discard').addEventListener('click', discard);
    $('cfg-back').addEventListener('click', closeEditor);
    const ta = $('cfg-text');
    ta.addEventListener('input', () => { textDirty = ta.value !== cur?.text; renderLines(); updateSavebar(); });
    ta.addEventListener('scroll', syncScroll);
    ta.addEventListener('keydown', (e) => {
      if (e.key === 'Tab' && !e.shiftKey) { e.preventDefault(); ta.setRangeText('\t', ta.selectionStart, ta.selectionEnd, 'end'); ta.dispatchEvent(new Event('input')); }
    });
    document.addEventListener('keydown', (e) => {
      if (App.current === 'configs' && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's' && dirtyCount()) { e.preventDefault(); save(); }
    });
    window.addEventListener('beforeunload', (e) => { if (App.current === 'configs' && dirtyCount()) { e.preventDefault(); e.returnValue = ''; } });
  }

  App.pages.configs = {
    init: wire,
    show(first) {
      if (first || !files.length) loadFiles().then(() => {
        const last = load('bw-cfg-last');
        if (!cur && last && files.some((f) => f.path === last) && window.matchMedia('(min-width: 901px)').matches) openFile(last);
      });
    },
    hide() { document.body.classList.remove('has-savebar'); },
  };
})();
