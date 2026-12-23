'use strict';
/* Settings: account, users, Discord, limits, activity log */
(() => {
  const EVENT_LABELS = { crash: 'Crashes & unexpected stops', start: 'Server started', stop: 'Server stopped', restart: 'Restarts', join: 'Player joins', leave: 'Player leaves',
                         ram: 'High memory', tps: 'Lag (low TPS)', backup_ok: 'Backup finished', backup_fail: 'Backup failed', schedule: 'Scheduled task failed',
                         storage: 'Storage getting full / read-only', watchdog: 'Portal or helper stopped', join_request: 'New join request', mod_updates: 'Mod updates available' };
  const ACTION_LABELS = { 'auth.password_changed': 'changed their password', 'server.start': 'started the server', 'server.stop': 'stopped the server', 'server.restart': 'restarted the server', 'server.resources': 'changed resources',
    'server.started': 'server came online', 'server.stopped': 'server went offline', 'server.crashed': 'server crashed', 'console.command': 'ran', 'mods.install': 'installed', 'mods.remove': 'removed mod',
    'mods.upload': 'uploaded', 'mods.restore': 'restored mod', 'backup.ok': 'backup made', 'backup.failed': 'backup failed', 'backup.deleted': 'deleted backup', 'schedule.created': 'scheduled',
    'schedule.updated': 'edited task', 'schedule.deleted': 'deleted task', 'schedule.run_now': 'ran task', 'user.created': 'added user', 'user.updated': 'updated user', 'user.deleted': 'deleted user',
    'settings.discord': 'changed Discord settings', broadcast: 'broadcast', 'perf.profile': 'ran a spark profile' };

  async function loadUsers() {
    if (!App.can('users')) return;
    let d; try { d = await api('users'); } catch { return; }
    const ul = $('user-list'); ul.replaceChildren();
    const nr = $('nu-role'); const keep = nr.value; nr.replaceChildren();
    d.assignable_roles.forEach((r) => { const o = el('option', '', r[0].toUpperCase() + r.slice(1)); o.value = r; nr.append(o); });
    nr.value = d.assignable_roles.includes(keep) ? keep : d.assignable_roles[0];
    d.users.forEach((u) => {
      const li = el('li', `log-row user-row${u.disabled ? ' off' : ''}`);
      const info = el('div', 'user-info'); info.append(el('strong', '', u.username + (u.username === App.me.username ? ' (you)' : '')), el('small', '', u.last_login ? `Last sign-in ${ago(u.last_login)}` : 'Never signed in'));
      const role = el('select', 'input input-sm select');
      const roleList = u.manageable ? d.assignable_roles : [u.role];
      roleList.forEach((r) => { const o = el('option', '', r[0].toUpperCase() + r.slice(1)); o.value = r; role.append(o); }); role.value = u.role;
      role.disabled = !u.manageable;
      if (u.custom_access) info.append(el('span', 'pill pill-warn access-pill', 'Custom access'));
      role.addEventListener('change', async () => { try { await api(`users/${u.id}`, { method: 'PATCH', body: { role: role.value } }); tell(`${u.username} is now ${role.value}.`, false, { title: 'Users', icon: 'users' }); } catch (err) { tell(err.message, true); role.value = u.role; } });
      const acts = el('div', 'job-actions');
      const accessBtn = btn('Access', 'btn btn-secondary btn-sm user-access-btn', () => editUserAccess(u), 'shield'); accessBtn.title = `Choose what ${u.username} can use`;
      accessBtn.hidden = !App.can('access');
      if (u.role === 'owner' || !u.manageable) { accessBtn.classList.add('slot-hold'); accessBtn.tabIndex = -1; accessBtn.setAttribute('aria-hidden', 'true'); }   // keeps rows lined up
      acts.append(role, accessBtn,
        btn(u.disabled ? 'Enable' : 'Disable', 'btn btn-secondary btn-sm user-toggle', async () => { try { await api(`users/${u.id}`, { method: 'PATCH', body: { disabled: !u.disabled } }); loadUsers(); } catch (err) { tell(err.message, true); } }),
        btn('', 'btn btn-secondary btn-sm btn-icon', async () => {
          const r = await confirmAction({ title: `New password for ${u.username}`, message: 'They will be signed out everywhere.', confirmLabel: 'Set password', input: { label: 'New password (10+ characters)', required: true } });
          if (!r) return; try { await api(`users/${u.id}`, { method: 'PATCH', body: { password: r.value } }); tell('Password changed.', false, { title: 'Users', icon: 'lock' }); } catch (err) { tell(err.message, true); }
        }, 'lock'));
      if (u.username !== App.me.username) {
        const del = el('button', 'icon-danger'); del.type = 'button'; del.setAttribute('aria-label', `Delete ${u.username}`); del.append(icon('trash'));
        del.addEventListener('click', async () => { if (await confirmAction({ title: `Delete ${u.username}?`, confirmLabel: 'Delete', danger: true })) { try { await api(`users/${u.id}`, { method: 'DELETE' }); loadUsers(); } catch (err) { tell(err.message, true); } } });
        acts.append(del);
      } else acts.append(el('span', 'icon-spacer'));   // keeps every row's buttons lined up
      acts.dataset.n = String([...acts.children].filter((x) => !x.hidden).length);
      li.append(playerHead(u.username, 'sm'), info, acts);
      ul.append(li);
    });
  }

  async function loadDiscord() {
    if (!App.can('settings')) return;
    let d; try { d = await api('settings/discord'); } catch { return; }
    $('dc-url').value = d.webhook_url || ''; $('dc-url').placeholder = d.webhook_set ? 'Saved (type a new URL to replace it)' : 'https://discord.com/api/webhooks/…';
    $('dc-ram').value = d.ram_threshold_pct; $('dc-tps').value = d.tps_threshold;
    const box = $('dc-events'); box.replaceChildren();
    Object.entries(EVENT_LABELS).forEach(([k, label]) => {
      const l = el('label', 'check-line'); const c = el('input'); c.type = 'checkbox'; c.dataset.ev = k; c.checked = !!d.events[k];
      l.append(c, el('span', '', label)); box.append(l);
    });
  }
  function showLogoState() {
    $('logo-status').textContent = logoVersion ? 'Using your own picture.' : 'Using the built-in logo.';
    $('logo-reset').hidden = !logoVersion;
  }
  async function logoAction(fn, btn, done) {
    btn.disabled = true;
    try { const d = await fn(); applyLogo(d.version); showLogoState(); tell(done, false, { title: 'Portal logo', icon: 'star' }); }
    catch (e) { tell(e.message, true); }
    finally { btn.disabled = false; }
  }
  function wireLogo() {
    if (!App.can('settings') || $('logo-upload').dataset.wired) return;
    $('logo-upload').dataset.wired = '1';
    $('logo-upload').addEventListener('click', () => $('logo-file').click());
    $('logo-file').addEventListener('change', () => {
      const f = $('logo-file').files[0]; $('logo-file').value = '';
      if (!f) return;
      if (f.size > 4 * 1024 * 1024) { tell('Pictures can be up to 4 MB.', true); return; }
      const fd = new FormData(); fd.append('file', f);
      logoAction(() => api('logo', { method: 'POST', body: fd }), $('logo-upload'), 'New logo saved.');
    });
    $('logo-server').addEventListener('click', () => logoAction(() => api('logo/server-icon', { method: 'POST' }), $('logo-server'), "Now using the server's icon."));
    $('logo-reset').addEventListener('click', () => logoAction(() => api('logo', { method: 'DELETE' }), $('logo-reset'), 'Back to the built-in logo.'));
  }
  async function loadIcons() {
    if (!App.can('settings')) return;
    try {
      const d = await api('icons/status');
      $('icons-status').textContent = d.busy ? 'Downloading Minecraft textures…'
        : d.installed ? `Minecraft ${d.version || ''} item pictures are installed (${fmtBytes(d.size)}).` : 'Vanilla item pictures are not installed yet. Modded items already show their pictures.';
      $('icons-download').textContent = d.installed ? 'Download again' : 'Download Minecraft item pictures';
      $('icons-remove').hidden = !d.installed;
      $('icons-eula-row').hidden = d.installed;
    } catch {}
  }
  async function loadLimits() {
    if (!App.can('settings')) return;
    try {
      const d = await api('settings/limits');
      $('limit-cores').value = d.cores || ''; $('limit-mem').value = d.memory_gb || '';
      const parts = [];
      if (d.container_cores) parts.push(`${d.container_cores} cores`);
      if (d.container_memory) parts.push(`${fmtBytes(d.container_memory)} memory`);
      $('limits-note').textContent = parts.length ? `The Minecraft container is limited to ${parts.join(' and ')}. Leave empty to use that.`
        : "The Minecraft container has no limits, so Docker reports the whole host machine. Enter what you've given Minecraft (its MEMORY setting + ~2 GB).";
    } catch {}
  }
  async function loadAudit() {
    try {
      const { entries } = await api('modlog?limit=150');
      const ul = $('audit-log'); ul.replaceChildren();
      if (!entries.length) ul.append(empty('Nothing yet.'));
      entries.forEach((e) => {
        const li = el('li', 'log-row');
        const what = ACTION_LABELS[e.action] || e.action.replace(/[._]/g, ' ');
        li.append(el('span', 'log-time', fmtTime(e.ts)), el('span', 'log-actor', e.actor), el('span', 'log-what', what));
        if (e.target) li.append(el('span', 'log-target', e.target));
        if (e.reason) li.append(el('span', 'log-reason', e.reason));
        ul.append(li);
      });
    } catch {}
  }

  /* ---------- Access: what each role and user can use ---------- */
  let access = null, accessDraft = null;
  const ROLE_LABEL = { viewer: 'Viewer', moderator: 'Moderator', admin: 'Admin', owner: 'Owner' };
  function withDeps(set, key, on) {
    // Pages switch their buttons with them; a button needs its page.
    if (on) { const f = access.features.find((x) => x.key === key); if (f?.needs) set.add(f.needs); set.add(key); }
    else { set.delete(key); access.features.filter((x) => x.needs === key).forEach((x) => set.delete(x.key)); }
  }
  async function loadAccess() {
    if (!App.can('access')) return;
    try { access = await api('access'); } catch (err) { $('access-table').replaceChildren(el('tbody')); tell(err.message, true); return; }
    accessDraft = Object.fromEntries(Object.entries(access.roles).map(([r, p]) => [r, new Set(p)]));
    renderAccess();
  }
  function accessDirty() { return access.editable_roles.some((r) => JSON.stringify([...accessDraft[r]].sort()) !== JSON.stringify([...access.roles[r]].sort())); }
  function renderAccess() {
    const t = $('access-table'); t.replaceChildren();
    const roles = ['viewer', 'moderator', 'admin', 'owner'];
    const thead = el('thead'); const hr = el('tr'); hr.append(el('th', 'access-feature', 'Feature'));
    roles.forEach((r) => {
      const th = el('th', `access-role${r === 'owner' ? ' owner' : ''}`);
      th.append(el('span', '', ROLE_LABEL[r]));
      if (access.editable_roles.includes(r) && access.customized.includes(r)) {
        const reset = el('button', 'link-btn', 'Reset'); reset.type = 'button'; reset.title = `Put ${ROLE_LABEL[r]} back to the built-in defaults`;
        reset.addEventListener('click', async () => {
          if (!(await confirmAction({ title: `Reset ${ROLE_LABEL[r]}?`, message: 'This role goes back to the built-in defaults.', confirmLabel: 'Reset' }))) return;
          try { await api(`access/roles/${r}`, { method: 'PUT', body: { reset: true } }); tell(`${ROLE_LABEL[r]} reset to defaults.`, false, { title: 'Access', icon: 'shield' }); loadAccess(); } catch (err) { tell(err.message, true); }
        });
        th.append(reset);
      }
      hr.append(th);
    });
    thead.append(hr); t.append(thead);
    const tb = el('tbody'); let group = '';
    for (const f of access.features) {
      if (f.group !== group) { group = f.group; const gr = el('tr', 'access-group'); const td = el('td', '', group); td.colSpan = 5; gr.append(td); tb.append(gr); }
      const tr = el('tr', f.needs ? 'access-sub' : '');
      const name = el('td', 'access-feature'); name.append(el('strong', '', f.label), el('small', '', f.help)); tr.append(name);
      roles.forEach((r) => {
        const td = el('td', `access-cell${r === 'owner' ? ' owner' : ''}`);
        const cb = el('input', 'access-check'); cb.type = 'checkbox';
        cb.setAttribute('aria-label', `${ROLE_LABEL[r]}: ${f.label}`);
        cb.checked = accessDraft[r].has(f.key);
        const editable = access.editable_roles.includes(r) && access.grantable.includes(f.key);
        const blocked = f.needs && !accessDraft[r].has(f.needs);
        cb.disabled = !editable || (blocked && !cb.checked);
        if (blocked && editable) td.title = 'Turn on its page first';
        if (!editable && r !== 'owner') td.title = r === 'owner' ? '' : 'You can only change features your own account has, for roles below yours';
        cb.addEventListener('change', () => { withDeps(accessDraft[r], f.key, cb.checked); renderAccess(); });
        td.append(cb); tr.append(td);
      });
      tb.append(tr);
    }
    t.append(tb);
    $('access-save').hidden = !accessDirty();
  }
  async function saveAccess(b) {
    await withLoading(b, async () => {
      try {
        for (const r of access.editable_roles) {
          if (JSON.stringify([...accessDraft[r]].sort()) === JSON.stringify([...access.roles[r]].sort())) continue;
          await api(`access/roles/${r}`, { method: 'PUT', body: { perms: [...accessDraft[r]] } });
        }
        haptic(12); tell('Access saved. It applies the next time each person loads Blockwarden.', false, { title: 'Access', icon: 'shield' });
        loadAccess();
      } catch (err) { tell(err.message, true); }
    });
  }
  async function editUserAccess(u) {
    let d; try { d = await api(`users/${u.id}/access`); } catch (err) { tell(err.message, true); return; }
    let feats = access?.features; if (!feats) { try { access = await api('access'); feats = access.features; } catch (err) { tell(err.message, true); return; } }
    const draft = new Set(d.perms);
    const box = el('div', 'user-access');
    const modes = el('div', 'segmented access-mode'); modes.setAttribute('role', 'radiogroup');
    const mk = (val, label) => { const b = el('button', '', label); b.type = 'button'; b.setAttribute('role', 'radio'); b.dataset.mode = val; b.addEventListener('click', () => { mode = val; if (val === 'role') { draft.clear(); d.role_perms.forEach((p) => draft.add(p)); } paint(); }); return b; };
    let mode = d.mode;
    modes.append(mk('role', `Same as ${ROLE_LABEL[d.user.role]}`), mk('custom', 'Custom'));
    const list = el('div', 'access-list');
    const foot = el('div', 'btn-row access-foot');
    const save = btn('Save', 'btn btn-primary btn-sm', async () => {
      await withLoading(save, async () => {
        try { await api(`users/${u.id}/access`, { method: 'PUT', body: mode === 'role' ? { mode: 'role' } : { mode: 'custom', perms: [...draft] } }); closeSheet(); tell(`${u.username}'s access saved.`, false, { title: 'Access', icon: 'shield' }); loadUsers(); }
        catch (err) { tell(err.message, true); }
      });
    }, 'save');
    foot.append(save);
    function paint() {
      $$('button', modes).forEach((b) => b.setAttribute('aria-checked', String(b.dataset.mode === mode)));
      list.replaceChildren();
      let group = '';
      for (const f of feats) {
        if (f.group !== group) { group = f.group; list.append(el('h6', 'access-list-group', group)); }
        const row = el('label', `access-item${f.needs ? ' sub' : ''}`);
        const cb = el('input', 'switch'); cb.type = 'checkbox'; cb.checked = draft.has(f.key);
        const blocked = f.needs && !draft.has(f.needs);
        cb.disabled = mode === 'role' || !d.editable || !d.grantable.includes(f.key) || (blocked && !cb.checked);
        cb.addEventListener('change', () => { withDeps(draft, f.key, cb.checked); paint(); });
        const txt = el('span', 'access-item-text'); txt.append(el('strong', '', f.label), el('small', '', f.help));
        row.append(txt, cb); list.append(row);
      }
      save.disabled = !d.editable;
    }
    box.append(el('p', 'muted-note', d.editable ? `Choose what ${u.username} can see and do. “Same as ${ROLE_LABEL[d.user.role]}” follows the role's settings, so it changes when the role does.` : 'You can\'t change this account\'s access.'), modes, list, foot);
    paint();
    openSheet(`Access · ${u.username}`, box);
  }

  function wire() {
    $('access-save').addEventListener('click', (e) => saveAccess(e.currentTarget));
    $('pw-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      await withLoading(e.submitter, async () => {
        try { await api('me/password', { method: 'POST', body: { current: $('pw-current').value, new: $('pw-new').value } }); $('pw-form').reset(); tell('Password changed. Other devices were signed out.', false, { title: 'Account', icon: 'lock' }); }
        catch (err) { tell(err.message, true); }
      });
    });
    $('user-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      await withLoading(e.submitter, async () => {
        try { await api('users', { method: 'POST', body: { username: $('nu-name').value.trim(), password: $('nu-pass').value, role: $('nu-role').value } }); tell(`Added ${$('nu-name').value.trim()}. Send them the portal address and their password.`, false, { title: 'Users', icon: 'users' }); $('user-form').reset(); loadUsers(); }
        catch (err) { tell(err.message, true); }
      });
    });
    $('discord-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const events = {}; $$('#dc-events [data-ev]').forEach((c) => { events[c.dataset.ev] = c.checked; });
      const body = { events, ram_threshold_pct: Number($('dc-ram').value), tps_threshold: Number($('dc-tps').value) };
      const url = $('dc-url').value.trim(); if (url && !url.endsWith('…')) body.webhook_url = url; if ($('dc-url').dataset.clear) body.webhook_url = '';
      await withLoading(e.submitter, async () => {
        try { await api('settings/discord', { method: 'PUT', body }); tell('Discord settings saved.', false, { title: 'Discord', icon: 'bell' }); loadDiscord(); }
        catch (err) { tell(err.message, true); }
      });
    });
    $('dc-test').addEventListener('click', async (e) => {
      await withLoading(e.currentTarget, async () => { try { await api('settings/discord/test', { method: 'POST' }); tell('Check your Discord channel.', false, { title: 'Test sent', icon: 'bell' }); } catch (err) { tell(err.message, true); } });
    });
    $('icons-download').addEventListener('click', async (e) => {
      const installed = !$('icons-remove').hidden;
      if (!installed && !$('icons-eula').checked) { tell('Tick the box to agree to the Minecraft EULA first.', true); return; }
      $('icons-status').textContent = 'Downloading Minecraft textures from Mojang… this can take a minute.';
      await withLoading(e.currentTarget, async () => {
        try { await api('icons/vanilla', { method: 'POST', body: { accept_eula: true } }); tell('Item pictures installed. Open a player profile to see them.', false, { title: 'Item pictures', icon: 'download' }); }
        catch (err) { tell(err.message, true); }
      });
      loadIcons();
    });
    $('icons-remove').addEventListener('click', async () => {
      try { await api('icons/vanilla', { method: 'DELETE' }); tell('Vanilla item pictures removed.', false, { title: 'Item pictures', icon: 'trash' }); } catch (err) { tell(err.message, true); }
      loadIcons();
    });
    $('limits-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      try { await api('settings/limits', { method: 'PUT', body: { cores: Number($('limit-cores').value) || 0, memory_gb: Number($('limit-mem').value) || 0 } }); tell('Limits saved.', false, { title: 'Resources', icon: 'gear' }); refreshStatus(); }
      catch (err) { tell(err.message, true); }
    });
  }

  App.pages.settings = {
    init: wire,
    show() { $('acct-sub').textContent = `Signed in as ${App.me.username} (${App.me.role})`; loadAccess(); loadUsers(); loadDiscord(); loadLimits(); loadIcons(); loadAudit(); wireLogo(); showLogoState(); },
  };
})();
