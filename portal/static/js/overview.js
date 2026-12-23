'use strict';
/* Overview: live stats, world controls, recent activity */
(() => {
  const cpuSeries = [];
  const world = { ticks: null, at: 0, cycle: null, weatherCycle: null, tried: 0, drag: false };
  let knownOnline = null;

  function renderStats(s) {
    const cores = s.cores || 0;
    const cpu = Number(s.cpu_percent);
    if (s.running && Number.isFinite(cpu)) {
      $('cpu-value').textContent = `${(cores ? cpu / cores : cpu).toFixed(1)}%`;
      $('cpu-sub').textContent = cores ? `of ${cores} core${cores === 1 ? '' : 's'} · last 10 min` : (cpu > 100 ? `~${(cpu / 100).toFixed(1)} cores busy (100% = 1 core)` : '100% = one core');
      cpuSeries.push(cores ? cpu / cores : cpu); if (cpuSeries.length > 60) cpuSeries.shift();
    } else { $('cpu-value').textContent = '—'; $('cpu-sub').textContent = 'Server offline'; cpuSeries.length = 0; }
    drawChart($('cpu-chart'), cpuSeries.map((y, x) => ({ x, y })), { compact: true, min: 0 });

    const used = Number(s.memory_used), limit = Number(s.memory_limit), fill = $('memory-fill');
    if (s.running && Number.isFinite(used)) {
      $('ram-value').textContent = fmtBytes(used);
      const pct = limit ? used / limit * 100 : 0;
      $('ram-limit').textContent = limit ? `${pct.toFixed(0)}% of ${fmtBytes(limit)}${s.memory_limit_source === 'host' ? ' (whole server)' : ''}` : 'No limit set';
      fill.style.width = `${Math.min(100, pct)}%`;
      fill.className = s.memory_limit_source === 'minecraft' ? '' : pct >= 92 ? 'critical' : pct >= 80 ? 'high' : '';
    } else { $('ram-value').textContent = '—'; $('ram-limit').textContent = 'Server offline'; fill.style.width = '0%'; }

    const names = s.players?.names || [];
    const pv = $('players-value'); pv.replaceChildren();
    if (s.players?.online == null) pv.textContent = '—';
    else { pv.append(String(s.players.online)); if (s.players.max) pv.append(el('small', '', `/ ${s.players.max}`)); }
    $('players-names').textContent = names.length ? names.join(', ') : (s.running ? 'No players online' : 'Server offline');
    const stack = $('online-heads'); stack.replaceChildren();
    names.slice(0, 4).forEach((n) => { const h = playerHead(n, 'sm'); h.title = n; stack.append(h); });
    if (names.length > 4) stack.append(el('span', 'more', `+${names.length - 4}`));

    const tps = s.tps, mspt = s.mspt;
    $('tps-value').textContent = s.running && tps != null ? tps.toFixed(1) : '—';
    $('tps-sub').textContent = s.running ? (mspt != null ? `${mspt.toFixed(1)} ms per tick${mspt > 50 ? ' · lagging' : ''}` : 'Waiting for the first reading…') : 'Server offline';
    const tf = $('tps-fill');
    tf.style.width = `${tps != null ? Math.min(100, tps / 20 * 100) : 0}%`;
    tf.className = tps == null ? '' : tps < 15 ? 'critical' : tps < 19 ? 'high' : '';

    // Join / leave toasts
    if (knownOnline) {
      for (const n of names) if (!knownOnline.has(n)) tell(`${n} joined the game`, false, { title: 'Player joined!', head: n });
      for (const n of knownOnline) if (!names.includes(n)) tell(`${n} left the game`, false, { title: 'Player left', head: n });
    }
    knownOnline = new Set(names);

    // World controls availability
    const canWorld = s.running && s.ready;
    $$('[data-world], .switch[data-freeze]').forEach((b) => { b.disabled = !canWorld; });
    $('broadcast-input').disabled = !canWorld; $('broadcast-form').querySelector('button').disabled = !canWorld;
    if (!s.running && world.ticks != null) Object.assign(world, { ticks: null, cycle: null, weatherCycle: null });
    if (canWorld && world.ticks == null && Date.now() - world.tried > 45000) refreshWorld();
    renderWorld();
  }

  /* ---- world time ---- */
  const currentTicks = () => world.ticks == null ? null : (world.cycle === false ? world.ticks : (world.ticks + (Date.now() - world.at) / 50) % 24000);
  const phaseOf = (t) => t >= 23000 || t < 450 ? { key: 'sunrise', label: 'Sunrise' } : t < 12000 ? { key: 'day', label: t >= 5000 && t < 7000 ? 'Midday' : 'Daytime' } : t < 13000 ? { key: 'sunset', label: 'Sunset' } : { key: 'night', label: t >= 17000 && t < 19000 ? 'Midnight' : 'Night' };
  const clockOf = (t) => { const tm = Math.floor(((t / 1000 + 6) % 24) * 60), h = Math.floor(tm / 60), m = tm % 60; return `${((h + 11) % 12) + 1}:${String(m).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`; };

  function renderWorld() {
    const sky = $('sky'), slider = $('time-slider');
    const live = currentTicks();
    const t = world.drag ? Number(slider.value) : live;
    sky.classList.toggle('dragging', world.drag);
    slider.disabled = live == null || !App.can('world');
    $('freeze-time').checked = world.cycle === false; $('freeze-time').classList.toggle('unknown', world.cycle == null);
    $('freeze-weather').checked = world.weatherCycle === false; $('freeze-weather').classList.toggle('unknown', world.weatherCycle == null);
    if (t == null) {
      sky.dataset.phase = 'unknown';
      $('sky-label').textContent = 'World time'; $('sky-clock').textContent = '—';
      $('sky-sub').textContent = App.status?.running ? 'Waiting for the world to finish loading…' : 'Start the server to see in-game time';
      $('sky-icon').replaceChildren(icon('sun')); return;
    }
    const ph = phaseOf(t);
    sky.dataset.phase = ph.key;
    $('sky-label').textContent = ph.label; $('sky-clock').textContent = clockOf(t);
    $('sky-sub').textContent = world.drag ? 'Let go to set this time' : world.cycle === false ? 'Time is frozen' : (App.can('world') ? 'Live · drag the slider to change' : 'In-game time · live');
    $('sky-icon').replaceChildren(icon(ph.key === 'night' ? 'moon' : ph.key === 'day' ? 'sun' : 'sunset'));
    if (!world.drag) slider.value = String(Math.round(t));
  }
  async function refreshWorld() {
    world.tried = Date.now();
    try {
      const w = await api('world');
      if (w.running && w.ticks != null) Object.assign(world, { ticks: w.ticks, at: Date.now(), cycle: w.daylight_cycle, weatherCycle: w.weather_cycle });
    } catch {}
    renderWorld();
  }
  async function worldAction(action, value, b) {
    return withLoading(b, async () => {
      try { await api('world', { method: 'POST', body: { action, value } }); return true; }
      catch (err) { tell(err.message, true); return false; }
    });
  }

  /* ---- activity ---- */
  async function refreshActivity() {
    try {
      const { events } = await api('activity?limit=60');
      const ul = $('activity-list'); ul.replaceChildren();
      if (!events.length) ul.append(empty('No joins or departures recorded yet.'));
      for (const e of events) {
        const row = el('li', 'activity-row');
        const main = el('div', 'activity-main');
        main.append(el('strong', '', e.player), el('span', e.action === 'joined' ? '' : 'left', e.action === 'joined' ? 'Joined' : 'Left'));
        const time = el('time'); time.append(el('b', '', e.time.slice(0, 5)), e.date);
        row.append(playerHead(e.player), main, time);
        row.addEventListener('click', () => App.pages.players?.openProfile?.(e.player));
        row.classList.add('clickable');
        ul.append(row);
      }
    } catch {}
  }

  /* ---- wiring ---- */
  function wire() {
    $$('[data-world]').forEach((b) => b.addEventListener('click', async () => {
      if (await worldAction(b.dataset.world, b.dataset.value, b)) {
        if (b.dataset.ticks) Object.assign(world, { ticks: Number(b.dataset.ticks), at: Date.now() });
        b.classList.add('done'); setTimeout(() => b.classList.remove('done'), 1000);
        renderWorld();
      }
    }));
    $$('.switch[data-freeze]').forEach((s) => s.addEventListener('change', async () => {
      const on = s.checked; s.disabled = true;
      const ok = await worldAction(s.dataset.freeze, on, null);
      if (!ok) s.checked = !on;
      else if (s.dataset.freeze === 'freeze_time') { const t = currentTicks(); if (t != null) Object.assign(world, { ticks: t, at: Date.now() }); world.cycle = !on; }
      else world.weatherCycle = !on;
      s.disabled = false; renderWorld();
    }));
    const slider = $('time-slider');
    slider.addEventListener('input', () => { world.drag = true; renderWorld(); });
    slider.addEventListener('change', async () => {
      const t = Number(slider.value); world.drag = false;
      Object.assign(world, { ticks: t, at: Date.now() }); renderWorld();
      if (await worldAction('time', String(t), null)) tell(`World time set to ${clockOf(t)}`, false, { title: 'Time changed', icon: phaseOf(t).key === 'night' ? 'moon' : 'sun' });
      else refreshWorld();
    });
    ['pointerup', 'blur'].forEach((ev) => slider.addEventListener(ev, () => setTimeout(() => { if (world.drag) { world.drag = false; renderWorld(); } }, 60)));
    $('refresh-world').addEventListener('click', (e) => withLoading(e.currentTarget, refreshWorld));
    $('broadcast-form').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const inp = $('broadcast-input'), msg = inp.value.trim(); if (!msg) return;
      await withLoading(ev.submitter, async () => {
        try { await api('broadcast', { method: 'POST', body: { message: msg } }); inp.value = ''; tell('Sent to everyone in game.', false, { title: 'Broadcast', icon: 'megaphone' }); }
        catch (err) { tell(err.message, true); }
      });
    });
  }

  App.pages.overview = {
    init: wire,
    show() { refreshActivity(); },
  };
  App.on('status', renderStats);
  App.on('theme', () => drawChart($('cpu-chart'), cpuSeries.map((y, x) => ({ x, y })), { compact: true, min: 0 }));
  App.on('tick5', () => { renderWorld(); });
  App.on('tick45', () => { if (App.current === 'overview') refreshActivity(); });
  App.on('tick600', () => { if (App.status?.running) refreshWorld(); });
  App.overview = { refreshWorld, refreshActivity };
})();
