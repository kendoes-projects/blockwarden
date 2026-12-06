'use strict';
/* Automation: scheduled restarts/backups/announcements/commands/whitelist, and world backups */
(() => {
  const KIND_LABEL = { restart: 'Restart', stop: 'Stop', start: 'Start', backup: 'Backup', announce: 'Announcement', command: 'Command', whitelist: 'Whitelist change' };
  const KIND_ICON = { restart: 'refresh', stop: 'stop', start: 'play', backup: 'save', announce: 'megaphone', command: 'console', whitelist: 'shield' };
  const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const CD = [[900, '15 min'], [600, '10 min'], [300, '5 min'], [60, '1 min'], [30, '30 s'], [10, '10 s']];

  function describe(j) {
    const s = j.schedule;
    if (s.type === 'interval') return s.minutes % 60 === 0 ? `Every ${s.minutes / 60} hour${s.minutes === 60 ? '' : 's'}` : `Every ${s.minutes} minutes`;
    if (s.type === 'once') return `Once, ${fmtTime(s.at)}`;
    const days = (s.days && s.days.length < 7) ? s.days.map((d) => DAYS[d]).join(', ') : 'Every day';
    return `${days} at ${s.time}`;
  }
  function payloadText(j) {
    const p = j.payload || {};
    if (j.kind === 'restart' || j.kind === 'stop') return (p.countdown?.length ? `Warns players ${fmtDuration(Math.max(...p.countdown))} ahead` : 'No warning') + (p.message ? ` · “${p.message}”` : '');
    if (j.kind === 'announce') return `“${p.message}”`;
    if (j.kind === 'command') return `/${p.command}`;
    if (j.kind === 'whitelist') return p.action === 'on' || p.action === 'off' ? `Turn whitelist ${p.action}` : `${p.action} ${p.player}`;
    if (j.kind === 'backup') return 'Zip the world, keep the newest copies';
    return '';
  }

  async function loadJobs() {
    let d;
    try { d = await api('jobs'); } catch (err) { $('job-list').replaceChildren(empty(err.message)); return; }
    $('jobs-sub').textContent = `Restarts, backups, announcements and commands that run by themselves · server time zone ${d.tz}`;
    const ul = $('job-list'); ul.replaceChildren();
    if (!d.jobs.length) ul.append(empty('No scheduled tasks yet. Try the “Nightly restart” or “Daily backup” buttons.'));
    for (const j of d.jobs) {
      const li = el('li', `job${j.enabled ? '' : ' off'}`);
      const ic = el('span', 'job-icon'); ic.append(icon(KIND_ICON[j.kind] || 'clock'));
      const main = el('div', 'job-main');
      main.append(el('strong', '', j.name), el('span', '', `${KIND_LABEL[j.kind]} · ${describe(j)}`), el('small', '', payloadText(j)));
      const when = el('div', 'job-when');
      when.append(el('span', '', j.running ? 'Running now…' : j.enabled && j.next_run ? `Next: ${fmtTime(j.next_run)}` : 'Paused'));
      if (j.last_run) when.append(el('small', j.last_result?.ok === false ? 'bad' : '', `Last: ${ago(j.last_run)}${j.last_result ? ' · ' + j.last_result.text.slice(0, 60) : ''}`));
      li.append(ic, main, when);
      if (App.can('schedule')) {
        const acts = el('div', 'job-actions');
        const sw = el('input', 'switch'); sw.type = 'checkbox'; sw.checked = !!j.enabled; sw.title = j.enabled ? 'Pause' : 'Enable'; sw.setAttribute('aria-label', `Enable ${j.name}`);
        sw.addEventListener('change', async () => { try { await api(`jobs/${j.id}`, { method: 'PATCH', body: { enabled: sw.checked } }); loadJobs(); } catch (err) { tell(err.message, true); sw.checked = !sw.checked; } });
        acts.append(sw,
          btn('', 'btn btn-secondary btn-sm btn-icon', async () => {
            if (!(await confirmAction({ title: `Run “${j.name}” now?`, message: j.kind === 'restart' ? 'The countdown starts straight away.' : '', confirmLabel: 'Run now' }))) return;
            try { await api(`jobs/${j.id}/run`, { method: 'POST' }); tell('Started.', false, { title: j.name, icon: KIND_ICON[j.kind] }); setTimeout(loadJobs, 1500); } catch (err) { tell(err.message, true); }
          }, 'play'),
          btn('', 'btn btn-secondary btn-sm btn-icon', () => editJob(j), 'edit'),
          (() => { const b = el('button', 'icon-danger'); b.type = 'button'; b.setAttribute('aria-label', `Delete ${j.name}`); b.append(icon('trash'));
            b.addEventListener('click', async () => { if (await confirmAction({ title: `Delete “${j.name}”?`, confirmLabel: 'Delete', danger: true })) { await api(`jobs/${j.id}`, { method: 'DELETE' }); loadJobs(); } }); return b; })());
        li.append(acts);
      }
      ul.append(li);
    }
  }

  /* ---- editor ---- */
  function field(label, input, hint) { const l = el('label', 'field'); l.append(el('span', '', label), input); if (hint) l.append(el('small', 'muted-note', hint)); return l; }
  function inp(type, value, attrs = {}) { const i = el('input', 'input'); i.type = type; if (value != null) i.value = value; Object.assign(i, attrs); return i; }
  function sel(options, value) { const s = el('select', 'input select'); options.forEach(([v, t]) => { const o = el('option', '', t); o.value = v; s.append(o); }); if (value != null) s.value = value; return s; }

  function editJob(job) {
    const j = job || { name: '', kind: 'restart', schedule: { type: 'daily', time: '04:00', days: [0, 1, 2, 3, 4, 5, 6] }, payload: { countdown: [600, 300, 60, 30, 10] } };
    const form = el('form', 'form job-form');
    const name = inp('text', j.name, { maxLength: 60, placeholder: 'e.g. Nightly restart', required: true });
    const kind = sel(Object.entries(KIND_LABEL), j.kind);
    const stype = sel([['daily', 'At a time of day'], ['interval', 'Every so often'], ['once', 'Once']], j.schedule.type);
    const time = inp('time', j.schedule.time || '04:00');
    const days = el('div', 'day-picks');
    DAYS.forEach((d, i) => { const l = el('label', 'day'); const c = el('input'); c.type = 'checkbox'; c.value = i; c.checked = (j.schedule.days || [0, 1, 2, 3, 4, 5, 6]).includes(i); l.append(c, el('span', '', d)); days.append(l); });
    const every = sel([[30, '30 minutes'], [60, '1 hour'], [120, '2 hours'], [180, '3 hours'], [360, '6 hours'], [720, '12 hours'], [1440, '24 hours']], j.schedule.minutes || 120);
    const onceAt = inp('datetime-local', j.schedule.at ? new Date(j.schedule.at * 1000 - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16) : '');
    const cdBox = el('div', 'day-picks');
    CD.forEach(([s, t]) => { const l = el('label', 'day'); const c = el('input'); c.type = 'checkbox'; c.value = s; c.checked = (j.payload.countdown || []).includes(s); l.append(c, el('span', '', t)); cdBox.append(l); });
    const message = inp('text', j.payload.message || '', { maxLength: 250, placeholder: '' });
    const command = inp('text', j.payload.command || '', { maxLength: 400, placeholder: 'e.g. kill @e[type=item]' });
    const wlAction = sel([['on', 'Turn whitelist on'], ['off', 'Turn whitelist off'], ['add', 'Add a player'], ['remove', 'Remove a player']], j.payload.action || 'on');
    const wlPlayer = inp('text', j.payload.player || '', { maxLength: 16, placeholder: 'Player name' });

    const fDaily = el('div', 'form-2'); fDaily.append(field('Time', time), field('Days', days));
    const fInterval = field('Repeat every', every);
    const fOnce = field('Date and time', onceAt);
    const fCountdown = field('Warn players before', cdBox, 'Players see a chat message and on-screen countdown.');
    const fMessage = field('Message', message);
    const fCommand = field('Command (without /)', command);
    const fWl = el('div', 'form-2'); fWl.append(field('Action', wlAction), field('Player', wlPlayer));
    form.append(el('div', 'form-2'), field('Name', name));
    form.firstChild.append(field('What to do', kind), field('When', stype));
    form.append(fDaily, fInterval, fOnce, fCountdown, fMessage, fCommand, fWl);

    const sync = () => {
      const k = kind.value, t = stype.value;
      fDaily.hidden = t !== 'daily'; fInterval.hidden = t !== 'interval'; fOnce.hidden = t !== 'once';
      fCountdown.hidden = !['restart', 'stop'].includes(k);
      fMessage.hidden = !['restart', 'stop', 'announce'].includes(k);
      fMessage.querySelector('span').textContent = k === 'announce' ? 'Announcement (shown in chat)' : 'Reason shown with the countdown (optional)';
      fCommand.hidden = k !== 'command'; fWl.hidden = k !== 'whitelist';
      wlPlayer.disabled = !['add', 'remove'].includes(wlAction.value);
      if (!name.value || name.dataset.auto) { name.value = `${t === 'daily' ? 'Daily' : t === 'interval' ? 'Regular' : 'One-time'} ${KIND_LABEL[k].toLowerCase()}`; name.dataset.auto = '1'; }
    };
    name.addEventListener('input', () => delete name.dataset.auto);
    [kind, stype, wlAction].forEach((x) => x.addEventListener('change', sync));
    if (!job) name.dataset.auto = '1';
    sync();

    const err = el('p', 'field-error');
    const save = el('button', 'btn btn-primary', job ? 'Save changes' : 'Create task'); save.type = 'submit';
    const row = el('div', 'btn-row'); row.append(save);
    form.append(err, row);
    form.addEventListener('submit', async (e) => {
      e.preventDefault(); err.textContent = '';
      const schedule = { type: stype.value };
      if (schedule.type === 'daily') { schedule.time = time.value; schedule.days = $$('input:checked', days).map((c) => Number(c.value)); if (!schedule.days.length) { err.textContent = 'Pick at least one day.'; return; } }
      if (schedule.type === 'interval') schedule.minutes = Number(every.value);
      if (schedule.type === 'once') { const t = Date.parse(onceAt.value); if (!t || t < Date.now()) { err.textContent = 'Pick a time in the future.'; return; } schedule.at = t / 1000; }
      const payload = {};
      if (['restart', 'stop'].includes(kind.value)) { payload.countdown = $$('input:checked', cdBox).map((c) => Number(c.value)); if (message.value.trim()) payload.message = message.value.trim(); }
      if (kind.value === 'announce') payload.message = message.value.trim();
      if (kind.value === 'command') payload.command = command.value.trim().replace(/^\//, '');
      if (kind.value === 'whitelist') { payload.action = wlAction.value; if (['add', 'remove'].includes(wlAction.value)) payload.player = wlPlayer.value.trim(); }
      const body = { name: name.value.trim(), kind: kind.value, schedule, payload };
      await withLoading(save, async () => {
        try { await api(job ? `jobs/${job.id}` : 'jobs', { method: job ? 'PATCH' : 'POST', body }); closeSheet(); loadJobs(); tell(job ? 'Task updated.' : 'Task scheduled.', false, { title: body.name, icon: 'calendar' }); }
        catch (e2) { err.textContent = e2.message; }
      });
    });
    openSheet(job ? `Edit “${job.name}”` : 'New scheduled task', form);
    name.focus();
  }

  async function preset(kind) {
    const body = kind === 'restart'
      ? { name: 'Nightly restart', kind: 'restart', schedule: { type: 'daily', time: '05:00', days: [0, 1, 2, 3, 4, 5, 6] }, payload: { countdown: [600, 300, 60, 30, 10], message: 'nightly maintenance' } }
      : { name: 'Daily backup', kind: 'backup', schedule: { type: 'daily', time: '04:30', days: [0, 1, 2, 3, 4, 5, 6] }, payload: { announce: true } };
    try { await api('jobs', { method: 'POST', body }); tell(`${body.name} added. You can change the time with the edit button.`, false, { title: 'Scheduled', icon: 'calendar' }); loadJobs(); }
    catch (err) { tell(err.message, true); }
  }

  /* ---- backups ---- */
  async function loadBackups() {
    let d;
    try { d = await api('backups'); } catch (err) { $('backup-list').replaceChildren(empty(err.message)); return; }
    $('backup-daily').value = d.settings.daily; $('backup-weekly').value = d.settings.weekly;
    $('backup-sub').textContent = `Saved to ${d.folder} · each one is opened and checked after it's made${d.running ? ' · backup running now…' : ''}`;
    const warn = $('backup-pool-warn');
    const notes = [];
    if (d.same_pool) notes.push('Backups are on the same drive pool as the world, so a pool failure would take both. Move them to the storage pool: run update.sh with --backups (see the README).');
    if (!d.scheduled) notes.push('No backup is scheduled. Use “Daily backup” above to add one.');
    warn.hidden = !notes.length; warn.textContent = notes.join(' ');
    $('backup-now').disabled = d.running;
    const ul = $('backup-list'); ul.replaceChildren();
    if (!d.backups.length) ul.append(empty('No backups yet.'));
    d.backups.forEach((b) => {
      const li = el('li', 'log-row');
      li.append(el('span', 'log-time', fmtTime(b.created)), el('span', 'log-target', b.file), el('span', 'log-reason', fmtBytes(b.bytes)));
      if (b.check) {
        const c = el('span', `pill ${b.check.ok ? 'pill-ok' : 'pill-bad'}`, b.check.ok ? 'Checked' : 'Failed check');
        c.title = `${b.check.message} (${fmtTime(b.check.at)})`; li.append(c);
      } else li.append(el('span', 'pill pill-dim', 'Not checked'));
      if (App.can('backup')) {
        const a = el('a', 'btn btn-secondary btn-sm btn-icon'); a.href = `/api/backups/${encodeURIComponent(b.file)}/download`; a.setAttribute('aria-label', `Download ${b.file}`); a.append(icon('download')); a.setAttribute('download', '');
        const del = el('button', 'icon-danger'); del.type = 'button'; del.setAttribute('aria-label', `Delete ${b.file}`); del.append(icon('trash'));
        del.addEventListener('click', async () => { if (await confirmAction({ title: 'Delete this backup?', message: b.file, confirmLabel: 'Delete', danger: true })) { await api(`backups/${encodeURIComponent(b.file)}`, { method: 'DELETE' }); loadBackups(); } });
        const v = btn('', 'btn btn-secondary btn-sm btn-icon', async (e) => {
          await withLoading(e.currentTarget, async () => {
            try { const r = await api(`backups/${encodeURIComponent(b.file)}/verify`, { method: 'POST' }); tell(r.message, !r.ok, { title: r.ok ? 'Backup checked' : 'Backup failed its check', icon: 'shield' }); loadBackups(); }
            catch (err) { tell(err.message, true); }
          });
        }, 'shield');
        v.setAttribute('aria-label', `Check ${b.file} opens`); v.title = 'Open it and check every file';
        li.append(v, a, del);
      }
      if (App.can('restore')) li.append(btn('Restore', 'btn btn-secondary btn-sm', () => restoreWorld(b), 'history'));
      ul.append(li);
    });
    if (d.running) setTimeout(loadBackups, 4000);
  }

  /* ---- daily message of the day ---- */
  const MC = { 0: '#000000', 1: '#0000AA', 2: '#00AA00', 3: '#00AAAA', 4: '#AA0000', 5: '#AA00AA', 6: '#FFAA00', 7: '#AAAAAA',
    8: '#555555', 9: '#5555FF', a: '#55FF55', b: '#55FFFF', c: '#FF5555', d: '#FF55FF', e: '#FFFF55', f: '#FFFFFF' };
  const CODE_NAMES = { 0: 'Black', 1: 'Dark blue', 2: 'Dark green', 3: 'Dark aqua', 4: 'Dark red', 5: 'Purple', 6: 'Gold', 7: 'Grey',
    8: 'Dark grey', 9: 'Blue', a: 'Green', b: 'Aqua', c: 'Red', d: 'Pink', e: 'Yellow', f: 'White', l: 'Bold', o: 'Italic', n: 'Underline', m: 'Strikethrough', r: 'Reset' };
  const SAMPLES = [
    '&dWhy did the creeper cross the road? &7To get to the other ssssside!',
    '&aWhat do you call a sheep in lava? &6Well-done wool.',
    '&bWhy are skeletons bad liars? &7You can see right through them.',
    '&eWhat\'s a zombie\'s favourite snack? &cBrain-wiches.',
    '&6Why did Steve bring a ladder to school? &7To reach the high scores.',
    '&5Endermen hate this one trick: &dlooking at them.',
    '&aHow does a pig get to the hospital? &cIn a ham-bulance.',
    '&bWhy was the slime so good at sports? &aIt always bounced back.',
    '&eWhat did the chicken say to the egg? &7See you on the flip side.',
    '&dWhat do witches put on their hair? &5Scare-spray.',
    '&6Why don\'t villagers ever get lost? &7They always follow the trade route.',
    '&cWhat\'s a ghast\'s favourite game? &fHide and shriek.',
    '&aWhat do you call a cow with no legs? &6Ground beef.',
    '&bWhy did the dolphin cross the ocean? &3To get to the other tide.',
    '&eWhat\'s the best way to talk to a creeper? &cFrom very far away.',
    '&5Why did the Enderman break up? &dThey needed some space.',
    '&6Why did Alex plant a light bulb? &eShe wanted a power plant.',
    '&aWhy did the bee get married? &eShe found her honey.',
    '&7What do skeletons say before eating? &fBone appétit!',
    '&cWhy was the blaze so popular? &6It was always on fire.',
    '&bWhat do you call a wolf that\'s lost? &7A where-wolf.',
    '&dWhy did the axolotl win the talent show? &5It had all the right lotls.',
    '&eWhat\'s Steve\'s favourite subject? &aMine-eralogy.',
    '&6Why can\'t you trust a piglin? &eThey\'re always bartering the truth.',
    '&aWhat did one block of dirt say to another? &7Let\'s stick together.',
    '&bWhy do drowned never get colds? &3They\'re already sea-sick.',
    '&5Why doesn\'t the Ender Dragon finish books? &dIt always starts at The End.',
    '&eWhy did the zombie go to school? &7To improve its dead-ucation.',
    '&cWhat do you get when you cross TNT and a cake? &6A party that ends with a bang.',
    '&aWhy are pandas bad at hide and seek? &fThey always bamboo-zle themselves.',
  ];

  function mcText(target, text) {
    target.replaceChildren();
    let style = { color: MC[7], bold: false, italic: false, underline: false, strike: false };
    const parts = String(text || '').replace(/\\n/g, '\n').split(/([§&][0-9a-fk-orA-FK-OR]|\n)/);
    for (const part of parts) {
      if (!part) continue;
      if (part === '\n') { target.append(el('br')); continue; }
      if (/^[§&][0-9a-fk-or]$/i.test(part)) {
        const c = part[1].toLowerCase();
        if (MC[c]) style = { color: MC[c], bold: false, italic: false, underline: false, strike: false };
        else if (c === 'l') style.bold = true; else if (c === 'o') style.italic = true;
        else if (c === 'n') style.underline = true; else if (c === 'm') style.strike = true;
        else if (c === 'r') style = { color: MC[7], bold: false, italic: false, underline: false, strike: false };
        continue;
      }
      const s = el('span', '', part);
      s.style.color = style.color;
      if (style.bold) s.style.fontWeight = '700';
      if (style.italic) s.style.fontStyle = 'italic';
      const deco = [style.underline && 'underline', style.strike && 'line-through'].filter(Boolean).join(' ');
      if (deco) s.style.textDecoration = deco;
      target.append(s);
    }
  }

  const plain = (t) => String(t || '').replace(/[§&][0-9a-fk-or]/gi, '').replace(/\\n/g, '\n').replace(/\s+/g, ' ').trim();
  let motdState = null;
  function motdLines() { return $('motd-messages').value.split('\n').map((l) => l.trim()).filter(Boolean); }
  function lineAtCursor() {
    const ta = $('motd-messages'), v = ta.value, pos = ta.selectionStart || 0;
    return v.slice(v.lastIndexOf('\n', pos - 1) + 1, (v.indexOf('\n', pos) + 1 || v.length + 1) - 1).trim();
  }
  function previewEditing() {
    const line = lineAtCursor();
    if (line) { mcText($('motd-preview-line'), line); $('motd-caption').textContent = 'Preview of the line you\'re editing'; }
    const n = motdLines().length;
    $('motd-count').textContent = `${n} message${n === 1 ? '' : 's'}${n ? ` · about ${n} day${n === 1 ? '' : 's'} before one repeats` : ''}. Colour codes start with & (or §). Type \\n for a second line.`;
  }
  function showMotd(d) {
    motdState = d;
    $('motd-name').textContent = App.me?.server_name || 'My server';
    $('motd-enabled').checked = d.enabled;
    $('motd-enabled-label').textContent = d.enabled ? 'On' : 'Off';
    $('motd-order').value = d.order;
    if (document.activeElement !== $('motd-messages')) {
      $('motd-messages').value = (d.messages.length ? d.messages.join('\n') : (d.file || '')).replace(/§([0-9a-fk-or])/gi, '&$1');
    }
    const shown = d.enabled ? d.today : (d.live ?? d.file);
    mcText($('motd-preview-line'), shown || '');
    $('motd-caption').textContent = d.enabled ? `Today's message · tomorrow: ${String(d.tomorrow || '').replace(/[§&][0-9a-fk-or]/gi, '').replace(/\\n/g, ' / ')}`
      : 'What players see now. Turn on the switch to change it every day.';
    const st = $('motd-status'); st.replaceChildren();
    const live = el('p', 'muted-note');
    if (d.live == null) live.textContent = 'The server is offline or starting, so the live message can\'t be checked right now.';
    else if (d.enabled && plain(d.live) !== plain(d.today)) {
      live.append('Players still see yesterday\'s message: ');
      const s = el('span', 'motd-inline'); mcText(s, d.live); live.append(s, '. Minecraft only reads the message when the server starts.');
    } else if (d.enabled) live.textContent = 'Players are seeing today\'s message.';
    if (live.childNodes.length) st.append(live);
    if (d.enabled) {
      const r = el('p', 'muted-note');
      if (d.restart) r.textContent = `New messages appear after each restart. Your “${d.restart.name}” task ${d.restart.when ? `runs daily at ${d.restart.when}` : 'handles that'}${d.restart.next_run ? ` (next: ${fmtTime(d.restart.next_run)})` : ''}.`;
      else {
        r.append('Minecraft only reads the message when the server starts, so add a daily restart to show a new one each day. ');
        if (App.can('schedule')) r.append(btn('+ Nightly restart at 5:00 AM', 'btn btn-secondary btn-sm', async () => { await preset('restart'); loadMotd(); }, 'refresh'));
      }
      st.append(r);
      if (d.overwritten) st.append(el('p', 'muted-note', 'Your Minecraft container puts its own MOTD setting back each time it starts. Blockwarden swaps today\'s message in straight away, before Forge reads it, so you don\'t need to change anything.'));
    }
  }
  async function loadMotd() {
    try { showMotd(await api('motd')); } catch (err) { $('motd-caption').textContent = err.message; }
  }
  async function saveMotd(enabled) {
    const messages = motdLines();
    if (enabled && !messages.length) { tell('Add at least one message first.', true); $('motd-enabled').checked = false; return; }
    try {
      const d = await api('motd', { method: 'PUT', body: { enabled, messages, order: $('motd-order').value } });
      $('motd-messages').blur(); showMotd(d);
      tell(enabled ? `Saved ${d.messages.length} messages. Today's goes live at the next server restart.` : 'Saved. The daily change is off.', false, { title: 'Message of the day', icon: 'megaphone' });
    } catch (err) { tell(err.message, true); }
  }
  function wireMotd() {
    const codes = $('motd-codes');
    for (const c of [...'0123456789abcdef', 'l', 'o', 'n', 'm', 'r']) {
      const b = el('button', `motd-code${MC[c] ? '' : ' motd-style'}`); b.type = 'button'; b.title = `${CODE_NAMES[c]} (&${c})`; b.setAttribute('aria-label', CODE_NAMES[c]);
      if (MC[c]) b.style.background = MC[c]; else b.textContent = { l: 'B', o: 'I', n: 'U', m: 'S', r: '↺' }[c];
      b.addEventListener('mousedown', (e) => e.preventDefault());
      b.addEventListener('click', () => {
        const ta = $('motd-messages'); const a = ta.selectionStart, z = ta.selectionEnd;
        ta.setRangeText(`&${c}`, a, z, 'end'); ta.focus(); previewEditing();
      });
      codes.append(b);
    }
    ['input', 'click', 'keyup'].forEach((ev) => $('motd-messages').addEventListener(ev, previewEditing));
    $('motd-messages').addEventListener('blur', () => { if (motdState) setTimeout(() => { if (document.activeElement !== $('motd-messages')) showMotd(motdState); }, 150); });
    $('motd-enabled').addEventListener('change', (e) => saveMotd(e.target.checked));
    $('motd-save').addEventListener('click', (e) => withLoading(e.currentTarget, () => saveMotd($('motd-enabled').checked || motdLines().length > 0)));
    $('motd-samples').addEventListener('click', () => {
      const have = new Set(motdLines());
      const add = SAMPLES.filter((s) => !have.has(s));
      const ta = $('motd-messages'); ta.value = [...motdLines(), ...add].join('\n');
      ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); previewEditing();
      tell(`Added ${add.length} messages. Edit them however you like, then press Save.`, false, { title: 'Message of the day', icon: 'megaphone' });
    });
  }

  /* ---- restore a whole backup ---- */
  async function restoreWorld(b) {
    const res = await confirmAction({
      title: 'Restore the whole world?',
      message: `The world goes back to ${fmtTime(b.created)}. Players get a 1-minute warning, the server stops, a safety backup of the current world is made first, then the backup is unpacked and the server starts again. Anything built since then is lost (unless you restore the safety backup). Type RESTORE to confirm.`,
      confirmLabel: 'Restore world', danger: true, input: { label: 'Type RESTORE', placeholder: 'RESTORE', required: true },
    });
    if (!res) return;
    if (res.value !== 'RESTORE') { tell('Type RESTORE in capitals to confirm.', true); return; }
    try { await api('restore/world', { method: 'POST', body: { file: b.file, confirm: 'RESTORE', warn: true } }); tell('Restore started. Progress shows above the backup list.', false, { title: 'Restore', icon: 'history' }); pollRestore(); }
    catch (err) { tell(err.message, true); }
  }
  let restoreTimer = 0;
  async function pollRestore() {
    clearTimeout(restoreTimer);
    let s; try { s = await api('restore/status'); } catch { return; }
    let bar = $('restore-banner');
    if (!bar) { bar = el('div', 'notice restore-banner'); bar.id = 'restore-banner'; $('backup-list').before(bar); }
    if (s.running) { bar.hidden = false; bar.className = 'notice notice-warn restore-banner'; bar.textContent = `Restoring ${s.kind === 'region' ? 'an area' : 'the world'}… ${s.step}`; restoreTimer = setTimeout(pollRestore, 2000); return; }
    if (s.finished && Date.now() / 1000 - s.finished < 900) { bar.hidden = false; bar.className = `notice ${s.ok ? 'notice-ok' : 'notice-warn'} restore-banner`; bar.textContent = s.message; loadBackups(); }
    else bar.hidden = true;
  }

  function wire() {
    wireMotd();
    $('job-new').addEventListener('click', () => editJob(null));
    $('preset-nightly').addEventListener('click', () => preset('restart'));
    $('preset-backup').addEventListener('click', () => preset('backup'));
    $('backup-now').addEventListener('click', async (e) => {
      await withLoading(e.currentTarget, async () => {
        try { await api('backups', { method: 'POST' }); tell('Backup started. Players get a short message in chat.', false, { title: 'Backup', icon: 'save' }); setTimeout(loadBackups, 1200); }
        catch (err) { tell(err.message, true); }
      });
    });
    const saveRetention = async () => {
      const daily = Number($('backup-daily').value), weekly = Number($('backup-weekly').value);
      try {
        const r = await api('settings/backups', { method: 'PUT', body: { daily, weekly } });
        tell(`Keeping one backup a day for ${r.daily} days and one a week for ${r.weekly} weeks.${r.removed?.length ? ` Removed ${r.removed.length} older backup${r.removed.length === 1 ? '' : 's'}.` : ''}`, false, { title: 'Backups', icon: 'save' });
        loadBackups();
      } catch (err) { tell(err.message, true); }
    };
    $('backup-daily').addEventListener('change', saveRetention);
    $('backup-weekly').addEventListener('change', saveRetention);
  }

  App.pages.automation = { init: wire, show() { loadJobs(); loadBackups(); loadMotd(); if (App.can('tab_automation')) pollRestore(); } };
  App.on('tick30', () => { if (App.current === 'automation') loadJobs(); });
})();
