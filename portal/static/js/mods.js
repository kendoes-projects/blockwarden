'use strict';
/* Mods: installed list with update checks, Modrinth browser with dependency-aware installs, removal bin */
(() => {
  let mods = [], checked = false, tab = 'installed', mrOffset = 0, mrTimer;
  const running = () => !!App.status?.running;
  const fmtNum = (n) => n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(0)}K` : String(n || 0);

  function setTab(t) {
    tab = t;
    $$('[data-tab]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === t)));
    $$('[data-tabpanel]').forEach((p) => { p.hidden = p.dataset.tabpanel !== t; });
    if (t === 'browse' && !$('mr-results').dataset.loaded) search(true);
    if (t === 'bin') loadBin();
  }

  function notice() {
    const n = $('mod-notice');
    if (!App.can('mods')) { n.dataset.tone = 'info'; $('mod-notice-text').textContent = 'You can browse mods. Only admins can install or remove them.'; }
    else if (running()) { n.dataset.tone = 'warn'; $('mod-notice-text').textContent = 'The server is running. Stop it (top right) before installing, updating or removing mods.'; }
    else { n.dataset.tone = 'info'; $('mod-notice-text').textContent = 'Server is stopped, so mods can be changed. Back up the world first for big changes.'; }
    const lock = running() || !App.can('mods');
    $('mod-file').disabled = lock; $('upload-btn').disabled = lock; $('dropzone').classList.toggle('disabled', lock);
    $$('[data-needs-stop]').forEach((b) => { b.disabled = lock; });
  }

  function renderInstalled() {
    const q = $('mod-search').value.trim().toLowerCase();
    const list = $('mods-list'); list.replaceChildren();
    const shown = mods.filter((m) => !q || `${m.file} ${m.name || ''} ${(m.mod_ids || []).join(' ')}`.toLowerCase().includes(q));
    if (!shown.length) list.append(el('div', 'empty', q ? 'No mods match.' : 'No mods installed.'));
    for (const m of shown) {
      const row = el('div', 'tr mtr'); row.setAttribute('role', 'row');
      const name = el('div', 'mod-name');
      if (m.modrinth?.icon_url) { const img = el('img', 'mod-icon'); img.src = m.modrinth.icon_url; img.alt = ''; img.loading = 'lazy'; name.append(img); }
      else name.append(icon('file'));
      const txt = el('div', 'mod-txt'); txt.append(el('strong', '', m.modrinth?.title || m.name || m.file), el('small', '', m.file));
      name.append(txt);
      const ver = el('div', 'mod-meta', m.version || '—');
      const status = el('div', 'mod-status');
      if (m.loader === 'fabric') status.append(el('span', 'pill pill-bad', 'Fabric mod (won\'t load)'));
      else if (m.loader && !['bukkit', 'paper', 'broken'].includes(m.loader) && m.loader !== App.me?.server?.loader && !(m.loader === 'fabric' && App.me?.server?.loader === 'quilt')) status.append(el('span', 'pill pill-bad', `${cap(m.loader)} ${addonNoun(false)}`));
      else if (m.loader === 'broken') status.append(el('span', 'pill pill-bad', 'Damaged file'));
      if (m.side === 'client') { const p = el('span', 'pill pill-warn', 'Client-only'); p.title = 'This mod only belongs on players\' PCs. On a server it does nothing at best, and can stop the server from starting.'; status.append(p); }
      else if (m.side === 'server') { const p = el('span', 'pill pill-dim', 'Server-only'); p.title = 'Players don\'t need this one installed.'; status.append(p); }
      if (m.missing_deps?.length) { const p = el('span', 'pill pill-warn', `Needs ${m.missing_deps.join(', ')}`); p.title = 'A required mod is missing'; status.append(p); }
      if (m.update) {
        const u = el('span', 'pill pill-up', `Update ${m.update.version_number}`); u.title = (m.update.changelog || '').slice(0, 400);
        status.append(u);
      } else if (checked && m.modrinth) status.append(el('span', 'pill', 'Up to date'));
      else if (checked) status.append(el('span', 'pill pill-dim', 'Not on Modrinth'));
      const actions = el('div', 'mod-actions');
      if (m.modrinth) actions.append(btn('', 'btn btn-secondary btn-sm btn-icon', () => openProject(m.modrinth.project_id), 'info'));
      if (App.can('mods')) {
        if (m.update) { const ub = btn('Update', 'btn btn-primary btn-sm', () => planAndInstall(m.update.version_id, [m.file]), 'download'); ub.dataset.needsStop = '1'; actions.append(ub); }
        const rb = el('button', 'icon-danger'); rb.type = 'button'; rb.title = `Remove ${m.file}`; rb.setAttribute('aria-label', `Remove ${m.file}`); rb.append(icon('trash')); rb.dataset.needsStop = '1';
        rb.addEventListener('click', () => removeMod(m.file)); actions.append(rb);
      }
      row.append(name, ver, status, actions); list.append(row);
    }
    const clientOnly = mods.filter((m) => m.side === 'client');
    const missing = [...new Set(mods.flatMap((m) => m.missing_deps || []))];
    const w = $('dep-warning');
    w.hidden = !missing.length;
    if (missing.length) {
      w.replaceChildren(icon('alert'), el('span', '', `Missing required mods: ${missing.join(', ')}. The server may fail to start. `));
      const fb = btn('Find on Modrinth', 'btn btn-secondary btn-sm', () => { setTab('browse'); $('mr-query').value = missing[0]; search(true); });
      w.append(fb);
    } else if (clientOnly.length) {
      w.hidden = false;
      w.replaceChildren(icon('alert'), el('span', '', `${clientOnly.length} client-only mod${clientOnly.length === 1 ? '' : 's'} on the server: ${clientOnly.map((m) => m.modrinth?.title || m.name || m.file).join(', ')}. These belong on players' PCs, not here, and can stop the server from starting.`));
    }
    $('mod-count').textContent = String(mods.length);
    notice();
  }

  async function loadInstalled() {
    try {
      const d = await api('mods'); mods = d.mods; if (d.checked) checked = true;
      const ups = mods.filter((m) => m.update).length;
      $('mods-sub').textContent = `${d.loader_label} ${d.loader_version || ''} · Minecraft ${d.mc_version} · ${mods.length} files in ${d.folder}/`
        + (d.checked ? ` · checked for updates ${ago(d.checked)}${d.auto_check ? ' (daily)' : ''}` : '');
      App.emit('mod-updates', ups); renderInstalled();
    }
    catch (err) { $('mods-list').replaceChildren(el('div', 'empty', err.message)); }
  }
  async function checkUpdates(b) {
    await withLoading(b, async () => {
      try {
        mods = (await api('mods/check', { method: 'POST' })).mods; checked = true; renderInstalled();
        const n = mods.filter((m) => m.update).length; App.emit('mod-updates', n);
        tell(n ? `${n} update${n === 1 ? '' : 's'} available.` : 'Everything on Modrinth is up to date.', false, { title: 'Mod updates', icon: 'refresh' });
      } catch (err) { tell(err.message, true); }
    });
  }
  async function removeMod(file) {
    const ok = await confirmAction({ title: `Remove ${file}?`, message: 'It moves to the Removed tab, so you can restore it later.', confirmLabel: 'Remove', danger: true });
    if (!ok) return;
    try { await api(`mods/${encodeURIComponent(file)}`, { method: 'DELETE' }); tell(`Removed ${file}.`, false, { title: 'Mods', icon: 'trash' }); loadInstalled(); }
    catch (err) { tell(err.message, true); }
  }

  /* ---- install with dependency plan ---- */
  async function planAndInstall(versionId, replace = []) {
    if (running()) { tell('Stop the server before changing mods.', true); return; }
    let plan;
    try { plan = await api('mods/plan', { method: 'POST', body: { version_id: versionId } }); }
    catch (err) { tell(err.message, true); return; }
    if (!plan.items.length) { tell(plan.problems.join(' ') || 'Nothing to install.', true); return; }
    const list = el('ul', 'plan-list');
    plan.items.forEach((it) => {
      const li = el('li');
      li.append(el('strong', '', it.title), el('span', '', ` ${it.version_number} · ${fmtBytes(it.size)}`), el('span', 'pill' + (it.reason === 'selected' ? ' pill-up' : ''), it.reason === 'selected' ? (it.replaces || replace.length ? 'update' : 'selected') : 'required'));
      if (it.replaces) li.append(el('small', 'muted-note', `replaces ${it.replaces}`));
      list.append(li);
    });
    if (plan.problems.length) { const p = el('p', 'field-error'); p.textContent = plan.problems.join(' '); list.append(p); }
    const ok = await confirmAction({ title: plan.items.length > 1 ? `Install ${plan.items.length} mods?` : `Install ${plan.items[0].title}?`,
      message: plan.items.length > 1 ? 'Required dependencies are included automatically.' : `Checked compatible with ${serverLabel()}.`, confirmLabel: 'Install', extra: list });
    if (!ok) return;
    const replaces = [...new Set([...replace, ...plan.items.map((i) => i.replaces).filter(Boolean)])];
    tell('Downloading from Modrinth…', false, { title: 'Installing', icon: 'download' });
    try {
      const r = await api('mods/install', { method: 'POST', body: { version_ids: plan.items.map((i) => i.version_id), replace: replaces } });
      if (r.installed.length) tell(`Installed ${r.installed.join(', ')}. Start the server to load ${r.installed.length === 1 ? 'it' : 'them'}.`, false, { title: 'Mods installed', icon: 'download' });
      if (r.errors.length) tell(r.errors.join(' · '), true);
      loadInstalled(); closeSheet();
    } catch (err) { tell(err.message, true); }
  }

  /* ---- browse ---- */
  function card(h) {
    const c = el('article', 'mr-card');
    const top = el('div', 'mr-top');
    if (h.icon_url) { const img = el('img', 'mr-icon'); img.src = h.icon_url; img.alt = ''; img.loading = 'lazy'; top.append(img); }
    else { const ph = el('span', 'mr-icon mr-ph'); ph.textContent = (h.title || '?').slice(0, 1); top.append(ph); }
    const t = el('div'); t.append(el('strong', '', h.title), el('small', '', `by ${h.author} · ${fmtNum(h.downloads)} downloads`));
    top.append(t);
    const installed = mods.some((m) => m.modrinth?.project_id === h.project_id);
    c.append(top, el('p', '', h.description || ''));
    const foot = el('div', 'mr-foot');
    const cats = el('div', 'mr-cats'); (h.categories || []).filter((x) => !['forge', 'fabric', 'neoforge', 'quilt'].includes(x)).slice(0, 3).forEach((x) => cats.append(el('span', 'pill pill-dim', x)));
    foot.append(cats);
    const b = btn(installed ? 'Installed' : 'Details', installed ? 'btn btn-secondary btn-sm' : 'btn btn-primary btn-sm', () => openProject(h.project_id));
    foot.append(b);
    c.append(foot);
    return c;
  }
  async function search(reset) {
    if (reset) mrOffset = 0;
    const box = $('mr-results');
    if (reset) box.replaceChildren(el('div', 'empty', 'Searching Modrinth…'));
    try {
      const q = $('mr-query').value.trim();
      const d = await api(`modrinth/search?q=${encodeURIComponent(q)}&offset=${mrOffset}&sort=${q ? $('mr-sort').value : ($('mr-sort').value === 'relevance' ? 'downloads' : $('mr-sort').value)}`);
      if (reset) box.replaceChildren();
      box.dataset.loaded = '1';
      if (!d.hits.length && reset) box.append(el('div', 'empty', `No ${addonNoun()} for ${serverLabel()} found.`));
      d.hits.forEach((h) => box.append(card(h)));
      mrOffset += d.hits.length;
      $('mr-total').textContent = `${d.total.toLocaleString()} compatible mods`;
      $('mr-more').hidden = mrOffset >= d.total;
    } catch (err) { box.replaceChildren(el('div', 'empty', err.message)); }
  }
  async function openProject(pid) {
    const body = openSheet('Mod details', el('div', 'empty', 'Loading from Modrinth…'));
    let d;
    try { d = await api(`modrinth/project/${encodeURIComponent(pid)}`); } catch (err) { body.replaceChildren(el('div', 'empty', err.message)); return; }
    const p = d.project, root = el('div', 'mr-detail');
    $('sheet-title').textContent = p.title;
    const head = el('div', 'mr-top');
    if (p.icon_url) { const img = el('img', 'mr-icon lg'); img.src = p.icon_url; img.alt = ''; head.append(img); }
    const t = el('div'); t.append(el('strong', '', p.title), el('small', '', `${fmtNum(p.downloads)} downloads · server: ${p.server_side} · client: ${p.client_side}`));
    head.append(t); root.append(head, el('p', '', p.description || ''));
    if (d.client_only) root.append(el('p', 'field-error', 'This mod is client-only. It does nothing on a server and can stop it from starting.'));
    if (d.installed) root.append(el('p', 'pill pill-ok', `Installed: ${d.installed}`));
    if (p.client_side === 'required') root.append(el('p', 'muted-note', 'Players also need this mod installed on their own PCs.'));
    const links = el('p', 'muted-note');
    const a = el('a', '', 'View on Modrinth'); a.href = `https://modrinth.com/mod/${p.slug}`; a.target = '_blank'; a.rel = 'noopener noreferrer'; links.append(a);
    root.append(links);
    if (d.dependencies.length) {
      root.append(el('h5', '', 'Dependencies'));
      const ul = el('ul', 'plan-list');
      d.dependencies.forEach((x) => { const li = el('li'); li.append(el('strong', '', x.title), el('span', 'pill' + (x.type === 'required' ? ' pill-warn' : ' pill-dim'), x.type), x.installed ? el('span', 'pill pill-ok', 'installed') : el('span', '', '')); ul.append(li); });
      root.append(ul);
    }
    root.append(el('h5', '', `Versions for ${serverLabel()}`));
    const vl = el('ul', 'plan-list');
    if (!d.versions.length) vl.append(empty(`No ${serverLabel()} version available.`));
    d.versions.slice(0, 10).forEach((v, i) => {
      const li = el('li');
      li.append(el('strong', '', v.version_number), el('span', 'pill' + (v.type === 'release' ? '' : ' pill-warn'), v.type), el('small', 'muted-note', fmtDate(Date.parse(v.date) / 1000)));
      if (App.can('mods') && !d.client_only) {
        const b = btn(d.installed ? 'Install this version' : (i === 0 ? 'Install' : 'Install'), i === 0 ? 'btn btn-primary btn-sm' : 'btn btn-secondary btn-sm', () => planAndInstall(v.id, d.installed ? [d.installed] : []), 'download');
        b.dataset.needsStop = '1'; b.disabled = running(); li.append(b);
      }
      vl.append(li);
    });
    root.append(vl);
    if (App.can('mods') && running()) root.append(el('p', 'muted-note', 'Stop the server to install.'));
    body.replaceChildren(root);
  }

  async function loadBin() {
    try {
      const { items } = await api('mods/trash');
      const ul = $('mod-bin'); ul.replaceChildren();
      if (!items.length) ul.append(empty('Nothing removed yet.'));
      items.forEach((it) => {
        const li = el('li', 'log-row');
        li.append(el('span', 'log-time', fmtTime(it.removed)), el('span', 'log-target', it.original), el('span', 'log-reason', fmtBytes(it.bytes)));
        const b = btn('Restore', 'btn btn-secondary btn-sm', async () => {
          try { await api('mods/restore', { method: 'POST', body: { file: it.file } }); tell(`Restored ${it.original}.`, false, { title: 'Mods', icon: 'refresh' }); loadBin(); loadInstalled(); }
          catch (err) { tell(err.message, true); }
        });
        b.dataset.needsStop = '1'; b.disabled = running(); li.append(b); ul.append(li);
      });
    } catch {}
  }

  function wire() {
    $$('[data-tab]').forEach((b) => b.addEventListener('click', () => setTab(b.dataset.tab)));
    $('mod-search').addEventListener('input', renderInstalled);
    $('check-updates').addEventListener('click', (e) => checkUpdates(e.currentTarget));
    $('mr-query').addEventListener('input', () => { clearTimeout(mrTimer); mrTimer = setTimeout(() => search(true), 400); });
    $('mr-sort').addEventListener('change', () => search(true));
    $('mr-more').addEventListener('click', () => search(false));
    const setChosen = (f) => { $('chosen-mod-label').textContent = f ? f.name : 'Upload a .jar file'; $('chosen-mod-sub').textContent = f ? `${fmtBytes(f.size)} · ready to upload` : "or drag it here · for mods that aren't on Modrinth"; };
    $('mod-file').addEventListener('change', () => setChosen($('mod-file').files[0]));
    const dz = $('dropzone');
    ['dragenter', 'dragover'].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); if (!$('mod-file').disabled) dz.classList.add('drag'); }));
    ['dragleave', 'drop'].forEach((t) => dz.addEventListener(t, () => dz.classList.remove('drag')));
    dz.addEventListener('drop', (e) => {
      e.preventDefault(); if ($('mod-file').disabled) return;
      const f = e.dataTransfer?.files[0]; if (!f || !/\.jar$/i.test(f.name)) { tell('Only .jar files can be uploaded.', true); return; }
      try { const dt = new DataTransfer(); dt.items.add(f); $('mod-file').files = dt.files; setChosen(f); } catch {}
    });
    $('upload-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const f = $('mod-file').files[0]; if (!f) return;
      const ok = await confirmAction({ title: `Upload ${f.name}?`, message: `Make sure it's built for ${serverLabel()} and works on a server.`, confirmLabel: 'Upload' });
      if (!ok) return;
      const fd = new FormData(); fd.append('file', f);
      await withLoading($('upload-btn'), async () => {
        try { const r = await api('mods/upload', { method: 'POST', body: fd }); tell(`Uploaded ${r.installed}.`, false, { title: 'Mods', icon: 'upload' }); $('mod-file').value = ''; setChosen(null); loadInstalled(); }
        catch (err) { tell(err.message, true); }
      });
    });
  }

  App.pages.mods = { init: wire, show(first) { loadInstalled(); if (first) setTab(tab); } };
  App.on('status', () => { if (App.current === 'mods') notice(); });
})();
