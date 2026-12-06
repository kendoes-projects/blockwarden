'use strict';
/* Performance: TPS/MSPT, history charts, dimensions, entities, ping, spark profiler, disk */
(() => {
  let range = load('bw-range') || '6h', samples = [], profileTimer;

  function bars(ul, items, total, fmt) {
    ul.replaceChildren();
    if (!items.length) { ul.append(empty('Nothing to show.')); return; }
    const max = Math.max(1, ...items.map((i) => i.value));
    items.forEach((i) => {
      const li = el('li', 'bar-row');
      const lbl = el('span', 'bar-label', i.label);
      const track = el('span', 'bar-track'); const fill = el('i'); fill.style.width = `${Math.max(1, i.value / (total || max) * 100)}%`; if (i.tone) fill.className = i.tone; track.append(fill);
      li.append(lbl, track, el('span', 'bar-val', fmt(i.value)));
      ul.append(li);
    });
  }

  function drawAll() {
    const gap = { '1h': 120, '6h': 300, '24h': 900, '7d': 3600 }[range] || 600;
    const P = (k, f = (v) => v) => samples.map((s) => ({ x: s.ts, y: s[k] == null ? NaN : f(s[k], s) }));
    const cores = App.status?.cores || 0;
    const last = (k) => { for (let i = samples.length - 1; i >= 0; i--) if (samples[i][k] != null) return samples[i][k]; return null; };
    drawChart($('ch-tps'), P('tps'), { min: 0, max: 20.5, threshold: 15, gap, format: (v) => v.toFixed(0), color: '#6cc349' });
    drawChart($('ch-mspt'), P('mspt'), { min: 0, threshold: 50, gap, format: (v) => v.toFixed(0), color: '#ffaa00' });
    drawChart($('ch-mem'), P('mem_used', (v) => v / 1073741824), { min: 0, gap, format: (v) => `${v.toFixed(0)}G`, color: '#5ab8ff' });
    drawChart($('ch-cpu'), P('cpu', (v) => cores ? v / cores : v), { min: 0, gap, format: (v) => `${v.toFixed(0)}%`, color: '#ff9f0a' });
    drawChart($('ch-players'), P('players'), { min: 0, gap, format: (v) => v.toFixed(0), color: '#b47cff' });
    drawChart($('ch-disk'), P('disk_used', (v) => v / 1073741824), { gap: 7200, format: (v) => `${v.toFixed(0)}G`, color: '#9a9b9e' });
    const t = last('tps'), m = last('mspt'), mem = last('mem_used'), cpu = last('cpu'), pl = last('players'), du = last('disk_used');
    $('ch-tps-now').textContent = t != null ? `· ${t.toFixed(1)}` : '';
    $('ch-mspt-now').textContent = m != null ? `· ${m.toFixed(1)} ms` : '';
    $('ch-mem-now').textContent = mem != null ? `· ${fmtBytes(mem)}` : '';
    $('ch-cpu-now').textContent = cpu != null ? `· ${(cores ? cpu / cores : cpu).toFixed(0)}%` : '';
    $('ch-players-now').textContent = pl != null ? `· ${pl}` : '';
    $('ch-disk-now').textContent = du != null ? `· ${fmtBytes(du)}` : '';
  }
  async function loadHistory() {
    try { samples = (await api(`perf/history?range=${range}`)).samples; drawAll(); } catch {}
  }

  async function loadLive() {
    let d;
    try { d = await api('perf/live'); } catch { return; }
    if (!d.running) {
      $('pf-tps').textContent = '—'; $('pf-mspt').textContent = '—';
      $('dim-list').replaceChildren(empty('Server offline.'));
      $('spark-text').textContent = 'Start the server to use the profiler.'; $('spark-actions').hidden = true;
      return;
    }
    const o = d.overall || {};
    $('pf-tps').textContent = o.tps != null ? o.tps.toFixed(1) : '—';
    $('pf-tps-sub').textContent = o.tps == null ? 'Waiting for the first reading' : o.tps >= 19.5 ? 'Running smoothly' : o.tps >= 15 ? 'A little behind' : 'Lagging';
    $('pf-mspt').textContent = o.mspt != null ? `${o.mspt.toFixed(1)}` : '—';
    const ul = $('dim-list'); ul.replaceChildren();
    (d.dimensions || []).sort((a, b) => b.mspt - a.mspt).forEach((x) => {
      const li = el('li', 'log-row');
      li.append(el('span', 'log-target', x.dimension), el('span', `pill ${x.mspt > 50 ? 'pill-bad' : x.mspt > 30 ? 'pill-warn' : 'pill-ok'}`, `${x.mspt.toFixed(1)} ms`), el('span', 'log-reason', `${x.tps.toFixed(1)} TPS`));
      ul.append(li);
    });
    if (!ul.childElementCount) ul.append(empty('No readings yet.'));
    if (d.spark && d.console?.available === false) {
      $('spark-text').replaceChildren(consoleHint(true));
      $('spark-actions').hidden = !App.can('profile');
    } else if (d.spark) {
      const st = d.spark_tps || {};
      $('spark-text').textContent = st.tps ? `spark is installed. TPS 1m ${st.tps['1m'] ?? '—'} · 5m ${st.tps['5m'] ?? '—'} · 15m ${st.tps['15m'] ?? '—'}. Run a profile to see exactly which mods and machines use the most tick time.` :
        'spark is installed. Run a profile to see exactly which mods and machines use the most tick time.';
      $('spark-actions').hidden = !App.can('profile');
    } else {
      $('spark-text').textContent = 'Install the free spark mod (Mods → Browse → "spark") to get per-mod lag reports and player ping.';
      $('spark-actions').hidden = true;
    }
    showProfile(d.profile);
  }
  function showProfile(p) {
    const box = $('profile-state');
    if (!p || p.state === 'idle') { box.hidden = true; return; }
    box.hidden = false; box.replaceChildren();
    if (p.state === 'running') {
      const left = Math.max(0, Math.round(p.started + p.seconds - Date.now() / 1000));
      box.append(el('span', 'pill pill-warn', 'Profiling…'), el('span', '', left ? ` ${left}s left. Keep playing normally so the report captures real lag.` : ' Uploading the report…'));
      clearTimeout(profileTimer); profileTimer = setTimeout(pollProfile, 4000);
    } else if (p.state === 'done' && p.url) {
      const a = el('a', 'btn btn-primary btn-sm', 'Open lag report'); a.href = p.url; a.target = '_blank'; a.rel = 'noopener noreferrer'; a.prepend(icon('external'));
      box.append(el('span', 'pill pill-ok', 'Report ready'), a);
    } else if (p.state === 'timeout') box.append(el('span', 'pill pill-bad', 'No report link appeared. Check the console for spark messages.'));
  }
  async function pollProfile() { try { showProfile(await api('perf/profile')); } catch {} }

  // spark replies a moment after a command finishes, which RCON can't catch. Blockwarden reads its replies
  // from the server log instead, which needs the itzg container's console pipe turned on once.
  function consoleHint(short) {
    const box = el('div', 'console-hint');
    box.append(el('strong', '', 'spark is installed. One setting left:'),
      el('span', '', 'On the Minecraft container (itzg image), add the environment variable '),
      el('code', '', 'CREATE_CONSOLE_IN_PIPE=true'),
      el('span', '', short ? ' and recreate it. Then this panel shows spark\'s TPS too.' : ' and recreate it. Ping shows up once the server is back.'),
      el('span', '', ' Other setups can still use the profiler; its link appears in the console.'));
    return box;
  }
  async function loadEntities(b) {
    await withLoading(b, async () => {
      try {
        const d = await api('perf/entities');
        if (!d.running) { $('entity-bars').replaceChildren(empty('Server offline.')); $('pf-entities').textContent = '—'; return; }
        $('pf-entities').textContent = d.total.toLocaleString();
        $('pf-entities-sub').textContent = d.region_files ? `${d.region_files} region files in the world` : 'Mobs, items and machines loaded';
        bars($('entity-bars'), d.types.slice(0, 12).map((t) => ({ label: t.type, value: t.count, tone: t.type === 'item' && t.count > 300 ? 'warn' : '' })), 0, (v) => v.toLocaleString());
      } catch (err) { $('entity-bars').replaceChildren(empty(err.message)); }
    });
  }
  async function loadPing(b) {
    await withLoading(b, async () => {
      try {
        const d = await api(b ? 'perf/ping?fresh=1' : 'perf/ping');
        const ul = $('ping-list'); ul.replaceChildren();
        $('ping-sub').textContent = d.spark ? (d.summary ? `From spark · min/median/95%/max ${d.summary}` : 'From spark') : 'Needs the spark mod';
        if (!d.spark) { ul.append(empty('Install spark to see ping.')); return; }
        if (d.console?.available === false) { ul.append(consoleHint()); return; }
        if (d.no_reply && d.players.length) $('ping-sub').textContent = 'spark didn\'t answer in time. Press refresh to try again.';
        if (!d.players.length) ul.append(empty('Nobody online.'));
        d.players.forEach((p) => {
          const li = el('li', 'log-row'); li.append(playerHead(p.name, 'sm'), el('span', 'log-target', p.name),
            el('span', `pill ${p.ms == null ? 'pill-dim' : p.ms > 250 ? 'pill-bad' : p.ms > 120 ? 'pill-warn' : 'pill-ok'}`, p.ms == null ? '?' : `${p.ms} ms`));
          ul.append(li);
        });
      } catch (err) { tell(err.message, true); }
    });
  }
  async function loadDisk() {
    try {
      const d = await api('disk');
      if (d.fs_total) {
        $('pf-disk').textContent = fmtBytes(d.fs_free);
        $('pf-disk-sub').textContent = `${((d.fs_used / d.fs_total) * 100).toFixed(0)}% of ${fmtBytes(d.fs_total)} used`;
      }
      const s = d.sizes || {};
      $('disk-sub').textContent = s.server_folder ? `Server folder ${fmtBytes(s.server_folder)} · measured ${ago(d.at)}` : 'Measuring…';
      bars($('disk-bars'), [['World', s.world], ['Backups', s.backups], ['Mods', s.mods], ['Logs', s.logs], ['Crash reports', s.crash_reports],
        ['Everything else', Math.max(0, (s.server_folder || 0) - (s.world || 0) - (s.mods || 0) - (s.logs || 0) - (s.crash_reports || 0))]]
        .filter(([, v]) => v != null).map(([label, value]) => ({ label, value })), 0, fmtBytes);
    } catch {}
  }

  function wire() {
    $$('#range-seg [data-range]').forEach((b) => {
      b.setAttribute('aria-checked', String(b.dataset.range === range));
      b.addEventListener('click', () => { range = b.dataset.range; store('bw-range', range); $$('#range-seg [data-range]').forEach((x) => x.setAttribute('aria-checked', String(x === b))); loadHistory(); });
    });
    $$('[data-profile]').forEach((b) => b.addEventListener('click', async () => {
      await withLoading(b, async () => {
        try { showProfile(await api('perf/profile', { method: 'POST', body: { seconds: Number(b.dataset.profile) } })); tell('spark is recording. The report link appears here when it\'s done.', false, { title: 'Profiler started', icon: 'chart' }); }
        catch (err) { tell(err.message, true); }
      });
    }));
    $('ent-refresh').addEventListener('click', (e) => loadEntities(e.currentTarget));
    $('ping-refresh').addEventListener('click', (e) => loadPing(e.currentTarget));
    window.addEventListener('resize', () => { if (App.current === 'performance') drawAll(); });
  }

  App.pages.performance = {
    init: wire,
    show() { loadHistory(); loadLive(); loadEntities(); loadPing(); loadDisk(); },
  };
  App.on('theme', () => { if (App.current === 'performance') drawAll(); });
  App.on('tick30', () => { if (App.current === 'performance') { loadHistory(); loadLive(); } });
})();
