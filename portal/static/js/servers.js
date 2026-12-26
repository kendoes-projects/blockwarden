'use strict';
/* All servers, the server switcher, and the "Add a server" wizard */
(() => {
  const STEP_NAMES = [['versions', 'Versions'], ['java', 'Java'], ['download', 'Download'], ['modpack', 'Modpack'], ['install', 'Install'],
    ['container', 'Container'], ['world', 'World'], ['starters', 'Add-ons'], ['settings', 'Settings'], ['starting', 'First start'], ['done', 'Ready']];
  const CONTROL_NAMES = { docker: 'Docker', systemd: 'systemd service', process: 'run by Blockwarden' };

  function serverPic(s) {
    if (!s.logo) return icon('logo', 'server-pic');
    const img = el('img', 'server-pic'); img.alt = ''; img.src = `/api/servers/${s.slug}/logo.png?v=${s.logo}`;
    return img;
  }

  function changePicture(s) {
    const input = el('input'); input.type = 'file'; input.accept = 'image/png,image/jpeg,image/gif,image/webp';
    input.addEventListener('change', async () => {
      const body = new FormData(); body.append('file', input.files[0]);
      try {
        const d = await api('logo', { method: 'POST', body, headers: { 'X-Blockwarden-Server': s.slug } });
        if (s.slug === serverSlug()) applyLogo(d.version);
        tell(`New picture saved for ${s.name}.`, false, { title: 'Server picture', icon: 'star' });
        renderServers();
      } catch (e) { tell(e.message, true); }
    });
    input.click();
  }

  function stateLine(s) {
    if (s.status === 'creating') return { tone: 'pending', text: s.job?.step ? `Setting up: ${s.job.step}` : 'Setting up…' };
    if (s.status === 'failed') return { tone: 'bad', text: 'Setup failed' };
    if (s.error) return { tone: 'warn', text: 'Helper not answering' };
    if (s.running) return { tone: 'ok', text: s.started_at ? `Running · up ${fmtDuration(uptimeOf(s.started_at))}` : 'Running' };
    return { tone: 'off', text: s.state ? cap(s.state) : 'Stopped' };
  }

  /* ---------------- switcher (sidebar name, phone header) ---------------- */
  async function openSwitcher() {
    const list = el('div', 'switch-list');
    const body = openSheet('Servers', list);
    list.append(el('p', 'muted-note', 'Loading…'));
    let data;
    try { data = await api('servers'); } catch (e) { list.replaceChildren(el('p', 'field-error', e.message)); return; }
    list.replaceChildren();
    for (const s of data.servers) {
      const st = stateLine(s);
      const b = el('button', `switch-item${s.slug === serverSlug() ? ' current' : ''}`);
      b.type = 'button';
      const dot = el('span', 'dot'); dot.dataset.tone = st.tone;
      const txt = el('span', 'switch-text');
      txt.append(el('strong', '', s.name), el('small', '', [s.loader_label && `${s.loader_label} ${s.mc_version || ''}`.trim(), st.text].filter(Boolean).join(' · ')));
      b.append(serverPic(s), dot, txt);
      if (s.slug === serverSlug()) b.append(el('span', 'switch-here', 'Open'));
      b.disabled = s.status !== 'ready';
      b.addEventListener('click', () => { closeSheet(); if (s.slug !== serverSlug()) switchServer(s.slug); });
      list.append(b);
    }
    const foot = el('div', 'switch-foot');
    foot.append(btn('All servers', 'btn btn-secondary btn-sm', () => { closeSheet(); location.hash = '#servers'; }, 'list'));
    if (data.can_manage) foot.append(btn('Add a server', 'btn btn-primary btn-sm', () => { closeSheet(); location.hash = '#new-server'; }, 'plus'));
    list.append(foot);
    body.scrollTop = 0;
  }

  /* ---------------- All servers ---------------- */
  let listTimer = null;
  async function renderServers() {
    const box = $('server-cards');
    let data;
    try { data = await api('servers'); } catch (e) { box.replaceChildren(el('p', 'field-error', e.message)); return; }
    box.replaceChildren();
    if (!data.servers.length) {
      const e = el('div', 'server-empty');
      e.append(el('h2', '', 'No servers yet'),
        el('p', 'muted-note', data.can_manage ? 'Add your first one: pick a type and version or a modpack, and Blockwarden sets it all up.'
          : 'Ask the owner to add one.'));
      if (data.can_manage) { const a = el('a', 'btn btn-primary'); a.href = '#new-server'; a.append(icon('plus'), el('span', '', 'Add a server')); e.append(a); }
      box.append(e);
    }
    for (const s of data.servers) box.append(serverCard(s, data.can_manage));
    refreshUsage(data.servers);
    clearTimeout(listTimer);
    if (App.current === 'servers' && data.servers.some((s) => s.status === 'creating')) listTimer = setTimeout(renderServers, 4000);
  }

  /* ---------------- what each server is using ---------------- */
  let shown = [];
  const usageRow = (label, text, share) => {
    const row = el('div', 'usage-row');
    row.append(el('span', '', label), el('strong', '', text));
    if (share != null) { const m = el('div', 'meter'), fill = el('div'); fill.style.width = `${Math.min(100, Math.max(0, share * 100))}%`; m.append(fill); row.append(m); }
    return row;
  };
  const coresText = (n) => `${+n.toFixed(n < 10 ? 1 : 0)}`;
  async function refreshUsage(servers = shown) {
    shown = servers;
    const all = await Promise.all(servers.filter((s) => s.status === 'ready').map(async (s) => {
      const u = await api('status', { headers: { 'X-Blockwarden-Server': s.slug } }).catch(() => null);
      const box = $(`usage-${s.slug}`);
      if (!u || !box) return u;
      const cores = u.cores, on = u.running;
      box.replaceChildren(
        usageRow('CPU', !on ? 'Off' : u.cpu_percent == null ? '…' : `${coresText(u.cpu_percent / 100)}${cores ? ` of ${coresText(cores)}` : ''} cores`, on && cores ? u.cpu_percent / 100 / cores : 0),
        usageRow('Memory', !on ? 'Off' : u.memory_limit ? `${(u.memory_used / 1073741824).toFixed(1)} of ${+(u.memory_limit / 1073741824).toFixed(1)} GB` : fmtBytes(u.memory_used), on && u.memory_limit ? u.memory_used / u.memory_limit : 0),
        usageRow('Players', on ? `${u.players.online || 0}${u.players.max ? ` of ${u.players.max}` : ''}` : 'Off'),
        ...(App.can('server') ? [usageRow('Disk', u.server_size ? fmtBytes(u.server_size) : 'Measuring…')] : []));
      return u;
    }));
    if (!App.can('server')) return;      // the machine's totals are for admins and owners
    const live = all.filter(Boolean), sum = (f) => live.reduce((n, u) => n + (f(u) || 0), 0), host = live.find((u) => u.host_cpus) || {};
    $('servers-total').textContent = live.length ? `All servers together: ${coresText(sum((u) => u.running && u.cpu_percent / 100))}${host.host_cpus ? ` of ${host.host_cpus}` : ''} CPU cores, ${fmtBytes(sum((u) => u.running && u.memory_used))}${host.host_memory ? ` of ${fmtBytes(host.host_memory)}` : ''} memory, ${fmtBytes(sum((u) => u.server_size))} disk.` : '';
  }
  App.on('tick8', () => { if (App.current === 'servers' && !document.hidden) refreshUsage(); });

  function slider(label, { min, max, step, value, text }, note) {
    const row = el('label', 'field res-row'), out = el('output'), head = el('span', '', `${label} `), input = el('input');
    Object.assign(input, { type: 'range', min, max, step }); input.value = value;
    const paint = () => { out.textContent = text(Number(input.value)); };
    input.addEventListener('input', paint); paint();
    head.append(out); row.append(head, input);
    if (note) row.append(el('small', 'muted-note', note));
    return { row, get: () => Number(input.value), start: Number(input.value), input };
  }
  async function editResources(s, button) {
    const headers = { 'X-Blockwarden-Server': s.slug };
    let r;
    try { await withLoading(button, async () => { r = await api('server/resources', { headers }); }); } catch (e) { tell(e.message, true); return; }
    const gb = (mb) => `${+(mb / 1024).toFixed(1)} GB`, form = el('div', 'res-form'), hostMb = Math.floor(r.host_memory / 1048576);
    const cores = slider('CPU cores', { min: 0.5, max: r.cores_max, step: 0.5, value: r.cpu_limit_cores || r.cores_max,
      text: (n) => (n >= r.cores_max ? `all ${n}` : `${n} of ${r.cores_max}`) }, r.pinned ? `Pinned to ${r.cores_max} cores on the Docker side, so it can't use more than those.` : '');
    form.append(cores.row);
    let heap = null, limit = null;
    if (r.heap_max_mb) {
      heap = slider('Memory for Minecraft', { min: 1024, max: r.heap_max_mb, step: 512, value: r.heap_mb || 4096, text: gb },
        r.running ? 'Changing this restarts the server. Its world and files stay as they are.' : 'Used the next time it starts.');
      form.append(heap.row);
    } else {
      const least = Math.ceil(Math.max(512, r.heap_mb ? r.heap_mb + 512 : 0, (r.memory_used || 0) / 1048576 * 1.1) / 512) * 512, most = Math.floor(hostMb / 512) * 512;
      limit = slider('Memory limit of the container', { min: least, max: most, step: 512, value: r.memory_limit_config ? r.memory_limit_config / 1048576 : most,
        text: (n) => (n >= most ? 'no limit' : gb(n)) }, `Minecraft itself is set to ${r.heap_mb ? gb(r.heap_mb) : 'an amount Blockwarden can’t read'}. To change that, use the MEMORY setting where you made this container (Unraid: Docker tab, Edit).`);
      form.append(limit.row);
    }
    const prio = el('label', 'field res-row'), sel = el('select', 'input select');
    [['low', 'Low: others go first'], ['normal', 'Normal'], ['high', 'High: goes first']].forEach(([v, t]) => sel.append(new Option(t, v)));
    sel.value = r.priority; prio.append(el('span', '', 'Priority when the CPU is busy'), sel);
    const auto = el('label', 'check-line'), cb = el('input'); cb.type = 'checkbox'; cb.checked = r.autostart;
    auto.append(cb, el('span', '', 'Start again by itself after a crash or a reboot'));
    form.append(prio, auto);
    if (limit) form.append(el('p', 'muted-note', 'Pressing Apply on this container’s Edit page in Unraid sets these back to what that page says.'));
    const ok = await confirmAction({ title: `Resources for ${s.name}`, confirmLabel: 'Save', extra: form,
      message: r.online ? `${r.online} player${r.online === 1 ? ' is' : 's are'} online. They get a 10-second warning if this needs a restart.` : '' });
    if (!ok) return;
    const body = {};
    if (cores.get() !== cores.start) body.cores = cores.get();
    if (heap && heap.get() !== heap.start) body.heap_mb = heap.get();
    if (limit && limit.get() !== limit.start) body.memory_mb = Number(limit.input.max) === limit.get() ? hostMb : limit.get();
    if (sel.value !== r.priority) body.priority = sel.value;
    if (cb.checked !== r.autostart) body.autostart = cb.checked;
    if (!Object.keys(body).length) return;
    await withLoading(button, async () => {
      try {
        const d = await api('server/resources', { method: 'PUT', body, headers });
        tell(d.restarted ? 'Saved. The server is starting again with its new memory.' : 'Saved.', false, { title: s.name, icon: 'sliders' });
      } catch (e) { tell(e.message, true); }
    });
    setTimeout(renderServers, 4500);   // the list keeps a server's state for 4 seconds
  }

  function serverCard(s, canManage) {
    const card = el('article', `card server-card${s.slug === serverSlug() ? ' is-current' : ''}`);
    const st = stateLine(s);
    const head = el('header', 'card-head');
    const t = el('div');
    t.append(el('h2', '', s.name), el('p', '', [s.loader_label ? `${s.loader_label} ${s.mc_version || ''}`.trim() : 'Minecraft', s.port && `port ${s.port}`, CONTROL_NAMES[s.control]].filter(Boolean).join(' · ')));
    head.append(serverPic(s), t);
    const badge = el('span', 'badge'); badge.dataset.tone = st.tone; badge.append(el('span', 'dot'), el('span', '', st.text));
    head.append(badge);
    card.append(head);
    const pad = el('div', 'pad server-card-body');
    if (s.status === 'creating' || s.status === 'failed') {
      if (s.job?.error) pad.append(el('p', 'field-error', s.job.error));
      if (s.job) pad.append(btn(s.status === 'creating' ? 'Show progress' : 'Show what happened', 'btn btn-secondary btn-sm', () => showJob(s.job.id, s.slug), 'history'));
    }
    if (s.status === 'ready') { const u = el('div', 'usage'); u.id = `usage-${s.slug}`; pad.append(u); }
    const actions = el('div', 'server-card-actions');
    if (s.status === 'ready') {
      if (s.slug === serverSlug()) actions.append(btn('Open', 'btn btn-primary btn-sm', () => { location.hash = '#overview'; }, 'overview'));
      else actions.append(btn('Switch to it', 'btn btn-primary btn-sm', () => switchServer(s.slug), 'overview'));
    }
    if (s.status === 'ready' && !s.error && App.can('server')) {
      const power = (label, action, ic, style = 'btn-secondary') => {
        const b = btn(label, `btn ${style} btn-sm`, async () => { await serverAction(action, s, b); setTimeout(renderServers, 4500); }, ic);
        actions.append(b);
      };
      if (s.running) { power('Restart', 'restart', 'refresh'); power('Stop', 'stop', 'stop', 'btn-ghost'); } else power('Start', 'start', 'play');
    }
    if (s.status === 'ready' && App.can('settings')) actions.append(btn('Change picture', 'btn btn-ghost btn-sm', () => changePicture(s), 'image'));
    if (canManage) {
      if (s.status === 'ready' && !s.error && s.control === 'docker') { const b = btn('Resources', 'btn btn-secondary btn-sm', () => editResources(s, b), 'sliders'); actions.append(b); }
      actions.append(btn('Rename', 'btn btn-ghost btn-sm', () => renameServer(s), 'edit'));
      if (s.status !== 'creating') actions.append(btn(s.legacy ? 'Remove from list' : 'Remove', 'btn btn-ghost btn-sm btn-danger', () => removeServer(s), 'trash'));
    }
    pad.append(actions);
    card.append(pad);
    return card;
  }

  async function renameServer(s) {
    const r = await confirmAction({ title: `Rename ${s.name}`, confirmLabel: 'Rename', input: { label: 'New name', value: s.name, required: true } });
    if (!r || !r.value) return;
    try { await api(`servers/${s.slug}`, { method: 'PATCH', body: { name: r.value } }); tell(`Renamed to ${r.value}.`); renderServers(); }
    catch (e) { tell(e.message, true); }
  }

  async function removeServer(s) {
    const extra = el('label', 'check-line');
    const cb = el('input'); cb.type = 'checkbox';
    extra.append(cb, el('span', '', 'Also delete its files, world and settings (can’t be undone)'));
    const r = await confirmAction({
      title: s.legacy ? `Remove ${s.name} from the list?` : `Remove ${s.name}?`, danger: true, confirmLabel: 'Remove',
      message: s.legacy ? 'Blockwarden stops showing it. The server itself, its container and its files are left alone.'
        : 'The server is stopped and its container or service removed. Its files and backups are kept unless you tick the box.',
      input: { label: `Type “${s.name}” to confirm`, required: true }, extra: s.legacy ? null : extra,
    });
    if (!r) return;
    try {
      const res = await api(`servers/${s.slug}`, { method: 'DELETE', body: { confirm: r.value, delete_files: !s.legacy && cb.checked } });
      tell(res.files_deleted ? `${s.name} and its files were removed.` : `${s.name} was removed. Its files are still in the servers folder.`);
      if (s.slug === serverSlug()) { rememberServer(''); location.hash = '#servers'; location.reload(); return; }
      renderServers();
    } catch (e) { tell(e.message, true); }
  }

  async function saveCfKey(e) {
    e.preventDefault();
    await withLoading($('cf-key-save'), async () => {
      try {
        const r = await api('servers/settings/curseforge', { method: 'PUT', body: { key: $('cf-key').value.trim() } });
        $('cf-key').value = '';
        $('cf-key-state').textContent = r.set ? 'A key is saved.' : 'No key saved.';
        tell(r.set ? 'CurseForge key saved.' : 'CurseForge key removed.');
      } catch (err) { tell(err.message, true); }
    });
  }

  /* ---------------- progress of a creation job ---------------- */
  let jobTimer = null;
  function showJob(jobId, slug) {
    location.hash = '#new-server';
    setTimeout(() => followJob(jobId, slug), 0);
  }

  function followJob(jobId, slug) {
    $('ns-form').hidden = true;
    $('ns-progress').hidden = false;
    $('ns-open').hidden = true;
    const steps = $('ns-prog-steps');
    steps.replaceChildren();
    const names = Object.fromEntries(STEP_NAMES);
    let order = null;
    clearTimeout(jobTimer);
    const tick = async () => {
      let j;
      try { j = await api(`servers/jobs/${jobId}`); } catch (e) { $('ns-prog-step').textContent = e.message; jobTimer = setTimeout(tick, 5000); return; }
      if (!order) {
        order = j.control === 'docker' ? ['versions', 'world', 'container', 'starting', 'done']
          : ['versions', 'download', 'modpack', 'java', 'install', 'world', 'starters', 'settings', 'starting', 'done'];
        steps.replaceChildren(...order.map((k) => { const li = el('li', '', names[k]); li.dataset.step = k; return li; }));
      }
      const ci = order.indexOf(j.step === 'failed' ? lastStep : j.step);
      if (j.step && j.step !== 'failed') lastStep = j.step;
      $$('li', steps).forEach((li, i) => {
        li.className = j.status === 'done' || i < ci ? 'done' : i === ci ? (j.status === 'failed' ? 'failed' : 'now') : '';
      });
      $('ns-prog-title').textContent = j.status === 'done' ? 'Your server is ready' : j.status === 'failed' ? 'Setting up stopped' : 'Setting up your server';
      $('ns-prog-step').textContent = j.status === 'failed' ? (j.error || 'Something went wrong.') : j.status === 'done' ? 'Minecraft is running.' : (j.log.trim().split('\n').pop() || '').replace(/^\[[\d:]+\] /, '');
      const log = $('ns-prog-log');
      const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 8;
      log.textContent = j.log;
      if (atEnd) log.scrollTop = log.scrollHeight;
      if (j.status === 'running') { jobTimer = setTimeout(tick, 2000); return; }
      if (j.status === 'done') {
        const open = $('ns-open');
        open.hidden = false;
        open.onclick = () => switchServer(slug);
        tell('Your new server is ready.', false, { title: 'Server created', icon: 'play' });
      }
    };
    let lastStep = null;
    tick();
  }

  /* ---------------- the wizard ---------------- */
  const W = { info: null, src: 'type', loader: 'paper', world: 'new', mrPack: null, cfPack: null, upload: null, worldUpload: null, starters: [] };

  function segmented(attr, value) { $$(`[${attr}]`, $('ns-form')).forEach((b) => b.setAttribute('aria-checked', String(b.getAttribute(attr) === value))); }

  function setSource(src) {
    W.src = src;
    segmented('data-src', src);
    $$('[data-pane]').forEach((p) => { p.hidden = p.dataset.pane !== src; });
    if (src === 'modrinth' && !$('ns-mr-list').children.length) searchModrinth();
    if (src === 'ftb') {
      $('ns-ftb-nodocker').hidden = W.info?.control === 'docker';
      if (!$('ns-ftb-list').children.length) searchFtb();
    }
    if (src === 'curseforge') {
      const has = W.info?.curseforge_key;
      $('ns-cf-nokey').hidden = !!has; $('ns-cf-search').hidden = !has;
      if (has && !$('ns-cf-list').children.length) searchCurseforge();
    }
    const folder = src === 'folder';
    $('ns-world-card').hidden = folder;
    $$('.ns-fresh').forEach((e) => { e.hidden = folder; });
    if (folder) loadFolders();
    loadStarters();
    summary();
  }

  async function loadFolders() {
    try { W.info = await api('servers/new/info'); } catch (e) { $('ns-error').textContent = e.message; return; }
    const names = W.info.folders || [];
    $('ns-folder').replaceChildren(...(names.length ? names : ['']).map((n) => { const o = el('option', '', n || 'No server folders found'); o.value = n; return o; }));
    summary();
  }

  function renderLoaders() {
    const box = $('ns-loaders');
    box.replaceChildren();
    for (const l of W.info.loaders) {
      const b = el('button', 'loader-card');
      b.type = 'button'; b.setAttribute('role', 'radio'); b.dataset.loader = l.key;
      b.setAttribute('aria-checked', String(l.key === W.loader));
      b.append(el('strong', '', l.label), el('span', 'loader-kind', l.kind === 'plugins' ? 'Plugins' : l.kind === 'mods' ? 'Mods' : 'No add-ons'), el('small', '', l.about));
      b.addEventListener('click', () => { W.loader = l.key; $$('.loader-card', box).forEach((x) => x.setAttribute('aria-checked', String(x === b))); loadVersions(); loadStarters(); });
      box.append(b);
    }
  }

  async function loadVersions() {
    const sel = $('ns-mc');
    sel.replaceChildren(el('option', '', 'Loading…')); sel.disabled = true;
    try {
      const r = await api(`servers/new/versions?loader=${W.loader}`);
      sel.replaceChildren(...r.versions.map((v) => { const o = el('option', '', v); o.value = v; return o; }));
      sel.disabled = false;
    } catch (e) { sel.replaceChildren(el('option', '', 'Couldn’t load versions')); $('ns-java').textContent = e.message; return; }
    await loadLoaderVersions();
  }

  async function loadLoaderVersions() {
    const mc = $('ns-mc').value, field = $('ns-lv-field'), sel = $('ns-lv');
    const has = ['fabric', 'quilt', 'forge', 'neoforge'].includes(W.loader);
    field.hidden = !has;
    $('ns-lv-label').textContent = `${W.info.loaders.find((l) => l.key === W.loader)?.label || ''} version`;
    $('ns-java').textContent = '';
    if (!mc) return;
    try {
      const r = await api(`servers/new/loader-versions?loader=${W.loader}&mc=${encodeURIComponent(mc)}`);
      if (has) sel.replaceChildren(...r.versions.map((v, i) => { const o = el('option', '', i === 0 ? `${v} (recommended)` : v); o.value = v; return o; }));
      const docker = W.info.control === 'docker';
      $('ns-java').textContent = `Minecraft ${mc} runs on Java ${r.java}. ${docker ? 'The container comes with it.' : 'Blockwarden downloads it if this computer doesn’t have it.'}`;
    } catch (e) { $('ns-java').textContent = e.message; }
    summary();
  }

  function packItem(p, onPick, current) {
    const li = el('li');
    const b = el('button', `pack${current ? ' picked' : ''}`); b.type = 'button';
    if (p.icon) { const img = el('img'); img.src = p.icon; img.alt = ''; img.loading = 'lazy'; img.referrerPolicy = 'no-referrer'; b.append(img); } else b.append(el('span', 'pack-noicon'));
    const t = el('span', 'pack-text');
    t.append(el('strong', '', p.title), el('small', '', p.description || ''), el('span', 'pack-meta', [p.versions?.length && `Minecraft ${p.versions.join(', ')}`, p.downloads && `${Number(p.downloads).toLocaleString()} downloads`, p.manual && 'Download it yourself, then upload it'].filter(Boolean).join(' · ')));
    b.append(t);
    b.addEventListener('click', () => onPick(p, b));
    li.append(b);
    return li;
  }

  async function searchPacks(id, path, onPick) {
    const list = $(`ns-${id}-list`);
    list.replaceChildren(el('li', 'empty', 'Searching…'));
    try {
      const r = await api(`servers/new/${path}?q=${encodeURIComponent($(`ns-${id}-q`).value.trim())}`);
      list.replaceChildren(...(r.results.length ? r.results.map((p) => packItem(p, onPick)) : [el('li', 'empty', 'Nothing found.')]));
    } catch (e) { list.replaceChildren(el('li', 'empty', e.message)); }
  }
  const searchModrinth = () => searchPacks('mr', 'modrinth', pickModrinth);
  const searchCurseforge = () => searchPacks('cf', 'curseforge', pickCurseforge);
  const searchFtb = () => searchPacks('ftb', 'ftb', pickFtb);

  async function pickModrinth(p, b) {
    W.mrPack = p; $$('.pack', $('ns-mr-list')).forEach((x) => x.classList.toggle('picked', x === b));
    const sel = $('ns-mr-ver'); $('ns-mr-ver-field').hidden = false;
    sel.replaceChildren(el('option', '', 'Loading…'));
    try {
      const r = await api(`servers/new/modrinth/${encodeURIComponent(p.slug)}`);
      sel.replaceChildren(...r.versions.map((v) => { const o = el('option', '', `${v.name} · Minecraft ${v.game_versions.join(', ')} · ${v.loaders.join(', ')}`); o.value = v.id; return o; }));
    } catch (e) { sel.replaceChildren(el('option', '', e.message)); }
    summary();
  }

  async function pickFtb(p, b) {
    W.ftbPack = p; W.ftbVersions = []; $$('.pack', $('ns-ftb-list')).forEach((x) => x.classList.toggle('picked', x === b));
    const sel = $('ns-ftb-ver'); $('ns-ftb-ver-field').hidden = false;
    sel.replaceChildren(new Option('Loading…', ''));
    try {
      const r = await api(`servers/new/ftb/${p.id}`);
      if (W.ftbPack !== p) return;      // another pack was picked while this was loading
      W.ftbVersions = r.versions;
      sel.replaceChildren(...r.versions.map((v) => new Option([v.name + (v.type && v.type !== 'release' ? ` (${v.type})` : ''), v.mc && `Minecraft ${v.mc}`, v.loader && cap(v.loader)].filter(Boolean).join(' · '), v.id)));
      const steady = r.versions.find((v) => v.type === 'release'); if (steady) sel.value = steady.id;
      if (!$('ns-name').value.trim()) $('ns-name').value = p.title.slice(0, 48);
      ftbMemory();
    } catch (e) { sel.replaceChildren(new Option(e.message, '')); }
    summary();
  }
  function ftbMemory() {
    const v = (W.ftbVersions || []).find((x) => String(x.id) === $('ns-ftb-ver').value);
    if (v?.memory_mb) { $('ns-mem').value = v.memory_mb; memOut(); }
  }

  async function pickCurseforge(p, b) {
    W.cfPack = p; $$('.pack', $('ns-cf-list')).forEach((x) => x.classList.toggle('picked', x === b));
    const sel = $('ns-cf-ver'); $('ns-cf-ver-field').hidden = false;
    sel.replaceChildren(el('option', '', 'Loading…'));
    try {
      const r = await api(`servers/new/curseforge/${p.id}`);
      W.cfFiles = r.files;
      sel.replaceChildren(...r.files.map((f) => { const o = el('option', '', `${f.name}${f.mc ? ` · Minecraft ${f.mc}` : ''}${!f.server_pack && W.info.control !== 'docker' ? ' (no server pack)' : ''}`); o.value = f.id; return o; }));
      cfNote();
    } catch (e) { sel.replaceChildren(el('option', '', e.message)); }
    summary();
  }

  function cfNote() {
    const f = (W.cfFiles || []).find((x) => String(x.id) === $('ns-cf-ver').value);
    const p = W.cfPack;
    $('ns-cf-note').textContent = p?.manual
      ? `${p.title}’s authors don’t let other apps download it, so it can’t be installed from here. Download the pack’s zip from ${p.page || 'its CurseForge page'} (the Download button, not the server pack), then choose “Upload a pack or files” and pick that zip.`
      : f && !f.server_pack && W.info.control !== 'docker'
        ? 'This version has no server pack, so it can’t be installed automatically here. Pick another version, or download the server files and use “Upload a pack or files”.' : '';
  }

  async function uploadFile(file, stateEl, dropEl) {
    if (!file) return null;
    stateEl.textContent = `Uploading ${file.name}…`;
    dropEl.classList.add('disabled');
    try {
      const r = await fetch(`/api/servers/uploads?name=${encodeURIComponent(file.name)}`, { method: 'POST', body: file, credentials: 'same-origin', headers: { 'X-Blockwarden': '1', 'Content-Type': 'application/octet-stream' } });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw Error(data.detail || `Upload failed (${r.status})`);
      return data;
    } catch (e) { stateEl.textContent = e.message; return null; }
    finally { dropEl.classList.remove('disabled'); }
  }

  function wireDrop(dropId, inputId, stateId, onDone) {
    const drop = $(dropId), inp = $(inputId), stateEl = $(stateId);
    const go = async (file) => { const r = await uploadFile(file, stateEl, drop); if (r) onDone(r, stateEl); };
    inp.addEventListener('change', () => go(inp.files[0]));
    drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('drag'); });
    drop.addEventListener('dragleave', () => drop.classList.remove('drag'));
    drop.addEventListener('drop', (e) => { e.preventDefault(); drop.classList.remove('drag'); go(e.dataTransfer.files[0]); });
  }

  async function loadStarters() {
    const card = $('ns-starters-card');
    const loader = W.src === 'type' ? W.loader : null;
    W.starters = [];
    if (!loader) { card.hidden = true; $('ns-starters').replaceChildren(); renumber(); return; }
    try {
      const r = await api(`servers/new/starters?loader=${loader}`);
      if (W.src !== 'type' || W.loader !== loader) return;     // switched while this was loading
      card.hidden = !r.starters.length;
      $('ns-starters-about').textContent = `Popular basics from Modrinth, put in the ${r.folder} folder. Untick anything you don't want.`;
      $('ns-starters').replaceChildren(...r.starters.map((s) => {
        const l = el('label', 'switch-row');
        const t = el('span'); t.append(el('strong', '', s.name), el('small', '', s.about));
        const cb = el('input'); cb.type = 'checkbox'; cb.className = 'switch'; cb.checked = s.default; cb.dataset.slug = s.slug;
        l.append(t, cb);
        return l;
      }));
    } catch { card.hidden = true; }
    renumber();
  }

  function renumber() {
    const extra = $('ns-starters-card').hidden ? 0 : 1;
    const world = $('ns-world-card').hidden ? 0 : 1;
    $('ns-num-settings').textContent = String(2 + world + extra);
    $('ns-num-final').textContent = String(3 + world + extra);
  }

  function memOut() {
    const v = Number($('ns-mem').value);
    $('ns-mem-out').textContent = `${(v / 1024).toFixed(v % 1024 ? 1 : 0)} GB`;
  }

  function summary() {
    let what = '';
    if (W.src === 'type') {
      const l = W.info?.loaders.find((x) => x.key === W.loader);
      what = `${l?.label || ''} ${$('ns-mc').value || ''}${!$('ns-lv-field').hidden && $('ns-lv').value ? ` (${$('ns-lv').value})` : ''}`;
    } else if (W.src === 'modrinth') what = W.mrPack ? `${W.mrPack.title} from Modrinth` : 'a Modrinth pack (pick one)';
    else if (W.src === 'curseforge') what = W.cfPack ? `${W.cfPack.title} from CurseForge` : 'a CurseForge pack (pick one)';
    else if (W.src === 'ftb') what = W.ftbPack ? `${W.ftbPack.title} from Feed The Beast` : 'a Feed The Beast pack (pick one)';
    else if (W.src === 'folder') what = $('ns-folder').value ? `the folder ${$('ns-folder').value}` : 'an existing folder (pick one)';
    else what = W.upload ? W.upload.name : 'your files (upload them)';
    const name = $('ns-name').value.trim() || 'Your server';
    $('ns-summary').textContent = `${name}: ${what.trim()}, ${W.src === 'folder' ? 'its own world' : W.world === 'upload' ? (W.worldUpload ? `world from ${W.worldUpload.name}` : 'your world (upload it)') : 'a new world'}, port ${$('ns-port').value || '?'}, ${$('ns-mem-out').textContent} of memory.`;
  }

  function collect() {
    const src = { kind: W.src };
    if (W.src === 'type') Object.assign(src, { loader: W.loader, mc: $('ns-mc').value, loader_version: $('ns-lv-field').hidden ? null : $('ns-lv').value || null });
    if (W.src === 'modrinth') src.version_id = $('ns-mr-ver').value;
    if (W.src === 'curseforge') Object.assign(src, { mod_id: W.cfPack?.id, file_id: $('ns-cf-ver').value });
    if (W.src === 'ftb') Object.assign(src, { pack_id: W.ftbPack?.id, version_id: $('ns-ftb-ver').value });
    if (W.src === 'upload') src.upload_id = W.upload?.id;
    if (W.src === 'folder') src.folder = $('ns-folder').value;
    return {
      name: $('ns-name').value.trim(), eula: $('ns-eula').checked, source: src,
      world_upload: W.src !== 'folder' && W.world === 'upload' ? W.worldUpload?.id : null,
      starters: $$('#ns-starters input:checked').map((c) => c.dataset.slug),
      public_address: $('ns-addr').value.trim(),
      settings: {
        port: Number($('ns-port').value), memory_mb: Number($('ns-mem').value), gamemode: $('ns-mode').value, difficulty: $('ns-diff').value,
        max_players: Number($('ns-max').value), motd: $('ns-motd').value.trim(), seed: $('ns-seed').value.trim(),
        whitelist: $('ns-wl').checked, pvp: $('ns-pvp').checked, online_mode: $('ns-online').checked, hardcore: $('ns-hard').checked,
      },
    };
  }

  async function submit(e) {
    e.preventDefault();
    $('ns-error').textContent = '';
    const req = collect();
    if (!req.name) { $('ns-error').textContent = 'Give the server a name.'; $('ns-name').focus(); return; }
    if (W.src === 'modrinth' && !req.source.version_id) { $('ns-error').textContent = 'Pick a Modrinth pack and version.'; return; }
    if (W.src === 'curseforge' && !(req.source.mod_id && req.source.file_id)) { $('ns-error').textContent = 'Pick a CurseForge pack and version.'; return; }
    if (W.src === 'ftb' && !(req.source.pack_id && req.source.version_id)) { $('ns-error').textContent = 'Pick a Feed The Beast pack and version.'; return; }
    if (W.src === 'curseforge' && W.cfPack?.manual) { $('ns-error').textContent = $('ns-cf-note').textContent; return; }
    if (W.src === 'upload' && !req.source.upload_id) { $('ns-error').textContent = 'Upload the server files first.'; return; }
    if (W.src === 'folder' && !req.source.folder) { $('ns-error').textContent = 'Pick a server folder.'; return; }
    if (W.src !== 'folder' && W.world === 'upload' && !req.world_upload) { $('ns-error').textContent = 'Upload the world first, or pick “New world”.'; return; }
    if (!req.eula) { $('ns-error').textContent = 'Tick the box to agree to the Minecraft EULA.'; return; }
    await withLoading($('ns-create'), async () => {
      try {
        const r = await api('servers', { method: 'POST', body: req });
        followJob(r.job, r.slug);
        window.scrollTo({ top: 0 });
      } catch (err) { $('ns-error').textContent = err.message; }
    });
  }

  async function showWizard() {
    $('ns-form').hidden = false;
    $('ns-progress').hidden = true;
    clearTimeout(jobTimer);
    try { W.info = await api('servers/new/info'); } catch (e) { $('ns-blocked').hidden = false; $('ns-blocked').textContent = e.message; return; }
    const h = W.info.helper || {};
    const blocked = !h.can_create;
    $('ns-blocked').hidden = !blocked;
    $('ns-blocked').textContent = blocked ? (h.why_not || h.error || 'This Blockwarden can’t create servers yet.') : '';
    $('ns-create').disabled = blocked;
    if (!$('ns-loaders').children.length) {
      renderLoaders();
      const maxMem = Math.min(h.max_memory_mb || 16384, W.info.host_memory_mb ? Math.max(2048, Math.floor(W.info.host_memory_mb * 0.75 / 512) * 512) : 16384);
      $('ns-mem').max = String(maxMem);
      $('ns-mem').value = String(Math.min(4096, maxMem));
      memOut();
      await loadVersions();
      loadStarters();
    }
    if (W.info.suggested_port && !$('ns-port').value) $('ns-port').value = W.info.suggested_port;
    if (h.port_range) { $('ns-port').min = h.port_range[0]; $('ns-port').max = h.port_range[1]; }
    summary();
  }

  App.pages.servers = {
    init() {
      $('server-switch').addEventListener('click', openSwitcher);
      $('cf-key-form').addEventListener('submit', saveCfKey);
    },
    show() {
      renderServers();
      if (App.can('servers')) api('servers/new/info').then((i) => { $('cf-key-state').textContent = i.curseforge_key ? 'A key is saved.' : 'No key saved yet.'; }).catch(() => {});
    },
    hide() { clearTimeout(listTimer); },
  };

  App.pages['new-server'] = {
    init() {
      $$('[data-src]').forEach((b) => b.addEventListener('click', () => setSource(b.dataset.src)));
      $$('[data-world]').forEach((b) => b.addEventListener('click', () => {
        W.world = b.dataset.world; segmented('data-world', W.world);
        $$('[data-wpane]').forEach((p) => { p.hidden = p.dataset.wpane !== W.world; }); summary();
      }));
      $('ns-mc').addEventListener('change', () => { loadLoaderVersions(); });
      $('ns-lv').addEventListener('change', summary);
      $('ns-folder').addEventListener('change', summary);
      $('ns-mr-go').addEventListener('click', searchModrinth);
      $('ns-mr-q').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); searchModrinth(); } });
      $('ns-ftb-go').addEventListener('click', searchFtb);
      $('ns-ftb-q').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); searchFtb(); } });
      $('ns-ftb-ver').addEventListener('change', () => { ftbMemory(); summary(); });
      $('ns-cf-go').addEventListener('click', searchCurseforge);
      $('ns-cf-q').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); searchCurseforge(); } });
      $('ns-cf-ver').addEventListener('change', () => { cfNote(); summary(); });
      $('ns-mem').addEventListener('input', () => { memOut(); summary(); });
      ['ns-name', 'ns-port'].forEach((id) => $(id).addEventListener('input', summary));
      wireDrop('ns-up-drop', 'ns-up-file', 'ns-up-state', (r, s) => {
        W.upload = r;
        s.textContent = `${r.name} (${fmtBytes(r.size)}): ${r.kind === 'mrpack' ? 'a Modrinth modpack' : r.kind === 'curseforge' ? `${r.pack.name}, a CurseForge pack for Minecraft ${r.pack.mc} (${r.pack.loader}, ${r.pack.mods} mods)` : r.kind === 'server' ? 'server files' : 'looks like just a world. Use “Bring a world” for that'}`;
        if (r.pack) {
          if (!$('ns-name').value.trim()) $('ns-name').value = r.pack.name;
          $('ns-mem').value = r.pack.memory_mb; memOut();
        }
        summary();
      });
      wireDrop('ns-world-drop', 'ns-world-file', 'ns-world-state', (r, s) => {
        W.worldUpload = r;
        s.textContent = r.worlds.length ? `${r.name}: found ${r.worlds.length === 1 ? 'a world' : `${r.worlds.length} worlds`}` : `${r.name}: no world found in it (no level.dat)`;
        summary();
      });
      $('ns-form').addEventListener('submit', submit);
    },
    show(first) { if (first) showWizard(); },
    hide() { clearTimeout(jobTimer); },
  };

  // The phone header's server name opens the switcher too
  document.addEventListener('click', (e) => { if (e.target.closest('.sb-name')) openSwitcher(); });
})();
