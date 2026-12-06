'use strict';
/* World: live map (terrain tiles, players, waypoints, teleport, area restore) and item search */
(() => {
  const TILE = 512;
  const DIM_LABEL = { overworld: 'Overworld', the_nether: 'Nether', the_end: 'The End', 'twilightforest:twilight_forest': 'Twilight Forest' };   // modded worlds are added from the server's list
  const V = { dim: 'overworld', x: 0, z: 0, scale: 1, regions: new Set(), info: null, players: [], styles: {},
    showOffline: false, areas: false, follow: null, sel: null, hover: null, ready: false, heatOn: false, heat: [], grief: null };
  const tiles = new Map();
  let canvas, ctx, dpr = 1, raf = 0, playerTimer = 0;

  /* ---------- helpers ---------- */
  const W2S = (x, z) => [(x - V.x) * V.scale + canvas.clientWidth / 2, (z - V.z) * V.scale + canvas.clientHeight / 2];
  const S2W = (sx, sy) => [(sx - canvas.clientWidth / 2) / V.scale + V.x, (sy - canvas.clientHeight / 2) / V.scale + V.z];
  const fmt = (n) => Math.round(n).toLocaleString();
  function request() { if (!raf) raf = requestAnimationFrame(draw); }
  const heads = new Map();
  function headImg(name) {
    if (heads.has(name)) return heads.get(name);
    const img = new Image(); img.decoding = 'async';
    let i = 0; const srcs = [`/api/head/${encodeURIComponent(name)}.png`, `https://mc-heads.net/avatar/${encodeURIComponent(name)}/32`];
    img.onload = request; img.onerror = () => { i += 1; if (i < srcs.length) img.src = srcs[i]; else img.failed = true; };
    img.src = srcs[0]; heads.set(name, img); return img;
  }
  function tileImg(rx, rz) {
    const key = `${V.dim}:${rx}:${rz}`;
    if (tiles.has(key)) return tiles.get(key);
    const img = new Image(); img.decoding = 'async';
    img.onload = request; img.onerror = () => { img.failed = true; request(); };
    img.src = `/api/map/tile/${encodeURIComponent(V.dim)}/${rx}/${rz}.png?t=${Math.floor(Date.now() / 60000)}`;
    tiles.set(key, img); return img;
  }

  /* ---------- drawing ---------- */
  function resize() {
    if (!canvas) return;
    dpr = window.devicePixelRatio || 1;
    const r = canvas.getBoundingClientRect();
    canvas.width = Math.max(1, Math.round(r.width * dpr)); canvas.height = Math.max(1, Math.round(r.height * dpr));
    request();
  }
  function draw() {
    raf = 0;
    if (!canvas || !canvas.clientWidth) return;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.imageSmoothingEnabled = V.scale < 1;
    ctx.fillStyle = V.dim === 'the_nether' ? '#1c0a0a' : V.dim === 'the_end' ? '#0e0c16' : V.dim.startsWith('twilightforest:') ? '#0c1610' : '#0f1418';
    ctx.fillRect(0, 0, w, h);
    const [x0, z0] = S2W(0, 0), [x1, z1] = S2W(w, h);
    const rx0 = Math.floor(x0 / TILE), rx1 = Math.floor(x1 / TILE), rz0 = Math.floor(z0 / TILE), rz1 = Math.floor(z1 / TILE);
    let loading = 0;
    for (let rx = rx0; rx <= rx1; rx++) {
      for (let rz = rz0; rz <= rz1; rz++) {
        if (!V.regions.has(`${rx},${rz}`)) continue;
        const img = tileImg(rx, rz);
        const [sx, sy] = W2S(rx * TILE, rz * TILE);
        const size = TILE * V.scale;
        if (img.complete && img.naturalWidth) ctx.drawImage(img, Math.round(sx), Math.round(sy), Math.ceil(size), Math.ceil(size));
        else if (!img.failed) { loading++; ctx.fillStyle = 'rgba(255,255,255,.04)'; ctx.fillRect(sx, sy, size, size); }
      }
    }
    // chunk grid when zoomed right in
    if (V.scale >= 4) {
      ctx.strokeStyle = 'rgba(0,0,0,.18)'; ctx.lineWidth = 1; ctx.beginPath();
      for (let x = Math.floor(x0 / 16) * 16; x <= x1; x += 16) { const sx = Math.round(W2S(x, 0)[0]) + .5; ctx.moveTo(sx, 0); ctx.lineTo(sx, h); }
      for (let z = Math.floor(z0 / 16) * 16; z <= z1; z += 16) { const sy = Math.round(W2S(0, z)[1]) + .5; ctx.moveTo(0, sy); ctx.lineTo(w, sy); }
      ctx.stroke();
    }
    // lag heat map: busy chunks from the last lag scan
    if (V.heatOn && V.heat.length) {
      const max = Math.max(...V.heat.map((c) => c[2]));
      const cs = 16 * V.scale;
      for (const [cx, cz, score] of V.heat) {
        const [sx, sy] = W2S(cx * 16, cz * 16);
        if (sx < -cs || sy < -cs || sx > w || sy > h) continue;
        const t = Math.min(1, Math.log(1 + score) / Math.log(1 + max));
        ctx.fillStyle = `hsla(${Math.round(55 - 55 * t)}, 100%, 50%, ${0.25 + 0.5 * t})`;
        const pad = cs < 3 ? (3 - cs) / 2 : 0;
        ctx.fillRect(sx - pad, sy - pad, Math.max(cs, 3), Math.max(cs, 3));
      }
    }
    // grief check: the searched circle and the paths of people who were there
    if (V.grief && V.grief.dim === V.dim) {
      const g = V.grief; const [cx, cy] = W2S(g.x, g.z);
      ctx.strokeStyle = '#ff5555'; ctx.lineWidth = 2; ctx.setLineDash([6, 4]);
      ctx.beginPath(); ctx.arc(cx, cy, Math.max(4, g.radius * V.scale), 0, Math.PI * 2); ctx.stroke(); ctx.setLineDash([]);
      for (const p of g.paths || []) {
        if (!p.points.length) continue;
        ctx.strokeStyle = `hsl(${hue(p.player)}, 85%, 60%)`; ctx.lineWidth = 2; ctx.beginPath();
        p.points.forEach((pt, i) => { const [sx, sy] = W2S(pt.x, pt.z); if (i) ctx.lineTo(sx, sy); else ctx.moveTo(sx, sy); });
        ctx.stroke();
        const last = p.points[p.points.length - 1]; const [lx, ly] = W2S(last.x, last.z);
        label(p.player, lx, ly - 8, `hsl(${hue(p.player)}, 85%, 70%)`);
      }
    }
    // areas (regions) overlay
    if (V.areas) {
      ctx.lineWidth = 2; ctx.font = '600 12px Inter, system-ui, sans-serif';
      for (let rx = rx0; rx <= rx1; rx++) {
        for (let rz = rz0; rz <= rz1; rz++) {
          const [sx, sy] = W2S(rx * TILE, rz * TILE); const size = TILE * V.scale;
          const selected = V.sel?.type === 'area' && V.sel.rx === rx && V.sel.rz === rz;
          if (selected) { ctx.fillStyle = 'rgba(255,159,10,.22)'; ctx.fillRect(sx, sy, size, size); }
          ctx.strokeStyle = selected ? '#ff9f0a' : 'rgba(255,255,255,.55)'; ctx.strokeRect(Math.round(sx) + 1, Math.round(sy) + 1, size - 2, size - 2);
          if (size > 90) { ctx.fillStyle = '#fff'; ctx.shadowColor = '#000'; ctx.shadowBlur = 3; ctx.fillText(`Area ${rx}, ${rz}`, sx + 8, sy + 18); ctx.shadowBlur = 0; }
        }
      }
    }
    // spawn
    if (V.info?.spawn && V.dim === 'overworld') marker(V.info.spawn.x, V.info.spawn.z, 'spawn', 'Spawn', '#ffd83d');
    // waypoints
    for (const wp of V.info?.waypoints || []) if (wp.dim === V.dim) marker(wp.x, wp.z, 'pin', wp.name, wp.color || '#ff9f0a', V.sel?.type === 'wp' && V.sel.id === wp.id);
    // item search pins
    for (const it of V.itemPins || []) if (it.dim === V.dim) marker(it.pos[0], it.pos[2], 'chest', it.label, '#55ffff');
    // players
    for (const p of V.players) {
      if (p.dim !== V.dim || (!p.online && !V.showOffline)) continue;
      const [sx, sy] = W2S(p.x, p.z);
      if (sx < -40 || sy < -40 || sx > w + 40 || sy > h + 40) continue;
      const st = V.styles[p.name.toLowerCase()] || {};
      const size = 24, img = headImg(p.name);
      ctx.globalAlpha = p.online ? 1 : .55;
      ctx.fillStyle = '#000'; ctx.fillRect(Math.round(sx - size / 2 - 2), Math.round(sy - size / 2 - 2), size + 4, size + 4);
      ctx.fillStyle = st.hex || (p.online ? '#fff' : '#888'); ctx.fillRect(Math.round(sx - size / 2 - 1), Math.round(sy - size / 2 - 1), size + 2, size + 2);
      if (img.complete && img.naturalWidth) { ctx.imageSmoothingEnabled = false; ctx.drawImage(img, Math.round(sx - size / 2), Math.round(sy - size / 2), size, size); }
      else { ctx.fillStyle = '#555'; ctx.fillRect(sx - size / 2, sy - size / 2, size, size); }
      label(`${st.title ? st.title + ' ' : ''}${p.name}`, sx, sy + size / 2 + 14, st.hex || '#fff');
      if (V.sel?.type === 'player' && V.sel.name === p.name) { ctx.strokeStyle = '#ff9f0a'; ctx.lineWidth = 2; ctx.strokeRect(sx - size / 2 - 5, sy - size / 2 - 5, size + 10, size + 10); }
      ctx.globalAlpha = 1;
    }
    $('map-loading').hidden = !loading;
    if (!V.regions.size) { ctx.fillStyle = '#aaa'; ctx.font = '14px Inter, system-ui, sans-serif'; ctx.textAlign = 'center'; ctx.fillText(`Nothing explored in the ${DIM_LABEL[V.dim]} yet`, w / 2, h / 2); ctx.textAlign = 'left'; }
    $('map-scale').textContent = V.scale >= 1 ? `${V.scale}× zoom` : `1 pixel = ${Math.round(1 / V.scale)} blocks`;
  }
  function label(text, sx, sy, color) {
    ctx.font = '400 16px Tiny5, monospace'; ctx.textAlign = 'center';
    ctx.fillStyle = 'rgba(0,0,0,.7)'; const tw = ctx.measureText(text).width;
    ctx.fillRect(Math.round(sx - tw / 2 - 4), Math.round(sy - 13), Math.round(tw + 8), 18);
    ctx.fillStyle = color; ctx.fillText(text, Math.round(sx), Math.round(sy)); ctx.textAlign = 'left';
  }
  function marker(x, z, kind, text, color, selected) {
    const [sx, sy] = W2S(x, z);
    if (sx < -60 || sy < -60 || sx > canvas.clientWidth + 60 || sy > canvas.clientHeight + 60) return;
    ctx.fillStyle = '#000';
    if (kind === 'pin') { ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(sx - 8, sy - 12); ctx.lineTo(sx, sy - 22); ctx.lineTo(sx + 8, sy - 12); ctx.closePath(); ctx.fill(); ctx.fillStyle = color; ctx.beginPath(); ctx.moveTo(sx, sy - 3); ctx.lineTo(sx - 5, sy - 12); ctx.lineTo(sx, sy - 19); ctx.lineTo(sx + 5, sy - 12); ctx.closePath(); ctx.fill(); label(text, sx, sy - 28, '#fff'); }
    else if (kind === 'spawn') { ctx.fillRect(sx - 7, sy - 7, 14, 14); ctx.fillStyle = color; ctx.fillRect(sx - 5, sy - 5, 10, 10); label(text, sx, sy - 12, color); }
    else { ctx.fillRect(sx - 6, sy - 6, 12, 12); ctx.fillStyle = color; ctx.fillRect(sx - 4, sy - 4, 8, 8); label(text, sx, sy - 12, color); }
    if (selected) { ctx.strokeStyle = '#ff9f0a'; ctx.lineWidth = 2; ctx.strokeRect(sx - 12, sy - 26, 24, 30); }
  }

  /* ---------- data ---------- */
  async function loadInfo() {
    try {
      V.info = await api(`map/info?dim=${encodeURIComponent(V.dim)}`);
      syncDims(V.info.dims || []);
      V.regions = new Set(V.info.regions.map((r) => `${r.x},${r.z}`));
      if (!V.ready) {
        V.ready = true;
        const sp = V.info.spawn || { x: 0, z: 0 };
        V.x = sp.x; V.z = sp.z;
        const saved = (() => { try { return JSON.parse(load('bw-map') || 'null'); } catch { return null; } })();
        if (saved && saved.dim === V.dim) { V.x = saved.x; V.z = saved.z; V.scale = saved.scale; }
      }
      renderLists(); request();
    } catch (err) { tell(err.message, true); }
  }
  async function loadPlayers() {
    try {
      const d = await api(`map/players?offline=${V.showOffline ? 1 : 0}`);
      V.players = d.players; V.styles = d.styles || {};
      if (V.follow) { const p = V.players.find((q) => q.name === V.follow); if (p) { if (p.dim !== V.dim) setDim(p.dim); V.x = p.x; V.z = p.z; } }
      renderLists(); request();
    } catch {}
  }
  // the dimension picker lists every world the server has, e.g. the Twilight Forest
  function syncDims(dims) {
    const sel = $('map-dim');
    dims.forEach((d) => { DIM_LABEL[d.id] = d.label; });
    const want = dims.map((d) => d.id).join('|');
    if (sel.dataset.dims === want) return;
    sel.dataset.dims = want;
    sel.replaceChildren(...dims.map((d) => { const o = document.createElement('option'); o.value = d.id; o.textContent = d.label; return o; }));
    sel.value = V.dim;
  }
  function saveView() { store('bw-map', JSON.stringify({ dim: V.dim, x: Math.round(V.x), z: Math.round(V.z), scale: V.scale })); }
  function setDim(d) {
    if (d === V.dim) return;
    V.dim = d; V.sel = null; $('map-dim').value = d; hidePanel();
    const sp = d === 'overworld' ? V.info?.spawn : { x: 0, z: 0 };
    if (sp) { V.x = sp.x; V.z = sp.z; }
    loadInfo();
  }

  /* ---------- side lists ---------- */
  function renderLists() {
    const pl = $('map-player-list'); pl.replaceChildren();
    const shown = V.players.filter((p) => p.online || V.showOffline);
    if (!shown.length) pl.append(empty(V.showOffline ? 'No saved positions yet.' : 'Nobody online.'));
    for (const p of shown) {
      const st = V.styles[p.name.toLowerCase()] || {};
      const li = el('li', `map-row${p.online ? '' : ' off'}`);
      const b = el('button', 'map-row-btn'); b.type = 'button';
      const nm = el('span', 'map-row-name', p.name); if (st.hex) nm.style.color = st.hex;
      b.append(playerHead(p.name, 'sm'), nm, el('small', '', `${DIM_LABEL[p.dim] || p.dim} · ${fmt(p.x)}, ${fmt(p.y)}, ${fmt(p.z)}`));
      b.addEventListener('click', () => { if (p.dim !== V.dim) setDim(p.dim); V.x = p.x; V.z = p.z; V.scale = Math.max(V.scale, 2); selectPlayer(p); request(); });
      li.append(b); pl.append(li);
    }
    const wl = $('map-wp-list'); wl.replaceChildren();
    const wps = V.info?.waypoints || [];
    if (!wps.length) wl.append(empty(App.can('teleport') ? 'Click the map, then “Save spot” to add places like bases and farms.' : 'No saved spots yet.'));
    for (const wp of wps) {
      const li = el('li', 'map-row'); const b = el('button', 'map-row-btn'); b.type = 'button';
      const sw = el('span', 'wp-swatch'); sw.style.background = wp.color || '#ff9f0a';
      b.append(sw, el('span', 'map-row-name', wp.name), el('small', '', `${DIM_LABEL[wp.dim]} · ${fmt(wp.x)}, ${fmt(wp.y)}, ${fmt(wp.z)}`));
      b.addEventListener('click', () => { if (wp.dim !== V.dim) setDim(wp.dim); V.x = wp.x; V.z = wp.z; V.scale = Math.max(V.scale, 2); selectWaypoint(wp); request(); });
      li.append(b); wl.append(li);
    }
    const fs = $('map-follow'); const cur = fs.value; fs.replaceChildren(el('option', '', 'Follow nobody'));
    fs.firstChild.value = '';
    V.players.filter((p) => p.online).forEach((p) => { const o = el('option', '', `Follow ${p.name}`); o.value = p.name; fs.append(o); });
    fs.value = V.players.some((p) => p.name === cur) ? cur : '';
  }

  /* ---------- selection panel ---------- */
  function hidePanel() { $('map-panel').hidden = true; V.sel = null; request(); }
  function panel(title, sub, actions) {
    const p = $('map-panel'); p.replaceChildren();
    const head = el('div', 'map-panel-head'); head.append(el('strong', '', title));
    const x = el('button', 'map-panel-x', '×'); x.type = 'button'; x.setAttribute('aria-label', 'Close'); x.addEventListener('click', hidePanel); head.append(x);
    p.append(head);
    if (sub) p.append(el('p', 'muted-note', sub));
    const row = el('div', 'map-panel-actions'); actions.filter(Boolean).forEach((a) => row.append(a)); p.append(row);
    p.hidden = false;
  }
  function onlineSelect(exclude) {
    const s = el('select', 'input select input-sm');
    const on = V.players.filter((p) => p.online && p.name !== exclude);
    if (!on.length) { const o = el('option', '', 'Nobody online'); o.value = ''; s.append(o); s.disabled = true; }
    on.forEach((p) => { const o = el('option', '', p.name); o.value = p.name; s.append(o); });
    return s;
  }
  async function teleport(body, label) {
    try { await api('map/teleport', { method: 'POST', body }); haptic(12); tell(`${body.player} teleported to ${label}.`, false, { title: 'Teleport', head: body.player }); setTimeout(loadPlayers, 600); }
    catch (err) { tell(err.message, true); }
  }
  function tpRow(labelText, makeBody, labelFor) {
    if (!App.can('teleport')) return null;
    const wrap = el('div', 'map-tp'); const sel = onlineSelect();
    const go = btn(labelText, 'btn btn-primary btn-sm', () => { if (sel.value) teleport({ player: sel.value, ...makeBody() }, labelFor); }, 'play');
    go.disabled = sel.disabled; wrap.append(sel, go); return wrap;
  }
  function selectSpot(x, z) {
    V.sel = { type: 'spot', x, z };
    const bx = Math.floor(x), bz = Math.floor(z);
    const copy = btn('Copy', 'btn btn-secondary btn-sm', async () => { tell((await copyText(`${bx} ~ ${bz}`)) ? `Copied ${bx} ~ ${bz}` : `${bx} ~ ${bz}`, false, { title: 'Coordinates', icon: 'copy' }); }, 'copy');
    const save = App.can('teleport') ? btn('Save spot', 'btn btn-secondary btn-sm', () => addWaypoint(bx, bz), 'plus') : null;
    const grief = App.can('grief') ? btn('Who was here?', 'btn btn-secondary btn-sm', () => { hidePanel(); App.emit('grief-at', { dim: V.dim, x: bx, z: bz }); }, 'search') : null;
    panel(`${bx}, ${bz}`, `${DIM_LABEL[V.dim]} · block ${bx}, ${bz}${V.areas ? ` · area ${Math.floor(bx / TILE)}, ${Math.floor(bz / TILE)}` : ''}`,
      [copy, save, grief, tpRow('Teleport here', () => ({ dim: V.dim, x: bx, z: bz }), `${bx}, ${bz}`)]);
    request();
  }
  function selectPlayer(p) {
    V.sel = { type: 'player', name: p.name };
    const acts = [];
    if (App.can('tab_players')) acts.push(btn('Profile', 'btn btn-secondary btn-sm', () => { location.hash = '#players'; setTimeout(() => App.openProfile?.(p.name), 300); }, 'users'));
    acts.push(btn(V.follow === p.name ? 'Stop following' : 'Follow', 'btn btn-secondary btn-sm', () => { V.follow = V.follow === p.name ? null : p.name; $('map-follow').value = V.follow || ''; selectPlayer(p); }, 'external'));
    if (App.can('teleport') && p.online) {
      const wrap = el('div', 'map-tp');
      const s = el('select', 'input select input-sm');
      const add = (v, t) => { const o = el('option', '', t); o.value = v; s.append(o); };
      if (V.info?.spawn) add('spawn', 'Spawn');
      (V.info?.waypoints || []).forEach((w) => add(`wp:${w.id}`, w.name));
      V.players.filter((q) => q.online && q.name !== p.name).forEach((q) => add(`pl:${q.name}`, q.name));
      const go = btn('Teleport', 'btn btn-primary btn-sm', () => {
        const v = s.value;
        if (v === 'spawn') teleport({ player: p.name, dim: 'overworld', x: V.info.spawn.x, y: V.info.spawn.y, z: V.info.spawn.z }, 'spawn');
        else if (v.startsWith('wp:')) { const w = V.info.waypoints.find((q) => `wp:${q.id}` === v); teleport({ player: p.name, dim: w.dim, x: w.x, y: w.y, z: w.z }, w.name); }
        else if (v.startsWith('pl:')) teleport({ player: p.name, to_player: v.slice(3) }, v.slice(3));
      }, 'play');
      go.disabled = !s.options.length; wrap.append(el('span', 'map-tp-label', 'Send to'), s, go); acts.push(wrap);
    }
    panel(p.name, `${p.online ? 'Online' : `Last seen here${p.saved ? ' ' + ago(p.saved) : ''}`} · ${DIM_LABEL[p.dim] || p.dim} · ${fmt(p.x)}, ${fmt(p.y)}, ${fmt(p.z)}`, acts);
    request();
  }
  function selectWaypoint(wp) {
    V.sel = { type: 'wp', id: wp.id };
    const del = App.can('teleport') ? btn('Remove', 'btn btn-danger btn-sm', async () => {
      if (!(await confirmAction({ title: `Remove “${wp.name}”?`, confirmLabel: 'Remove', danger: true }))) return;
      try { const d = await api(`map/waypoints/${wp.id}`, { method: 'DELETE' }); V.info.waypoints = d.waypoints; hidePanel(); renderLists(); } catch (err) { tell(err.message, true); }
    }, 'trash') : null;
    panel(wp.name, `${DIM_LABEL[wp.dim]} · ${fmt(wp.x)}, ${fmt(wp.y)}, ${fmt(wp.z)}${wp.by ? ` · added by ${wp.by}` : ''}`,
      [tpRow('Teleport here', () => ({ dim: wp.dim, x: wp.x, y: wp.y, z: wp.z }), wp.name), del]);
    request();
  }
  async function selectArea(rx, rz) {
    V.sel = { type: 'area', rx, rz };
    const x0 = rx * TILE, z0 = rz * TILE;
    const acts = [];
    if (App.can('restore')) acts.push(btn('Restore this area…', 'btn btn-danger btn-sm', () => restoreArea(rx, rz), 'history'));
    panel(`Area ${rx}, ${rz}`, `${DIM_LABEL[V.dim]} · blocks ${fmt(x0)}…${fmt(x0 + 511)}, ${fmt(z0)}…${fmt(z0 + 511)}${V.regions.has(`${rx},${rz}`) ? '' : ' · not explored'}`, acts);
    request();
  }
  async function addWaypoint(x, z) {
    const res = await confirmAction({ title: 'Save this spot', message: `${DIM_LABEL[V.dim]} at ${x}, ${z}. Everyone who can see the map will see it.`, confirmLabel: 'Save', input: { label: 'Name', placeholder: 'e.g. Main base', required: true } });
    if (!res || !res.value) return;
    let y = null; try { y = (await api(`map/height?dim=${encodeURIComponent(V.dim)}&x=${x}&z=${z}`)).y; } catch {}
    try { const d = await api('map/waypoints', { method: 'POST', body: { name: res.value, dim: V.dim, x, y: y ?? 64, z } }); V.info.waypoints = d.waypoints; renderLists(); hidePanel(); tell(`Saved “${res.value}”.`, false, { title: 'Map', icon: 'plus' }); }
    catch (err) { tell(err.message, true); }
  }

  /* ---------- area restore ---------- */
  async function restoreArea(rx, rz) {
    let backups;
    try { backups = (await api('backups')).backups; } catch (err) { tell(err.message, true); return; }
    if (!backups.length) { tell('There are no backups yet. Make one on the Automation page first.', true); return; }
    const box = el('div', 'restore-box');
    box.append(el('p', '', `Puts blocks ${fmt(rx * TILE)}…${fmt(rx * TILE + 511)}, ${fmt(rz * TILE)}…${fmt(rz * TILE + 511)} in the ${DIM_LABEL[V.dim]} back the way they were in a backup. Everything else in the world is left alone.`));
    box.append(el('p', 'muted-note', 'The server warns players, stops for about a minute, swaps the area and starts again. The current version of the area is kept on the server in case you change your mind.'));
    const sel = el('select', 'input select'); backups.forEach((b) => { const o = el('option', '', `${fmtTime(b.created)} · ${b.file}`); o.value = b.file; sel.append(o); });
    const note = el('p', 'muted-note restore-check', '');
    const check = async () => {
      note.textContent = 'Checking the backup…';
      try { const d = await api(`restore/regions?file=${encodeURIComponent(sel.value)}&dim=${encodeURIComponent(V.dim)}`); const has = d.regions.some(([x, z]) => x === rx && z === rz); note.textContent = has ? '✓ This backup has this area.' : '✗ This backup doesn\'t include this area (it hadn\'t been explored yet).'; go.disabled = !has; }
      catch (err) { note.textContent = err.message; go.disabled = true; }
    };
    sel.addEventListener('change', check);
    const warn = el('label', 'check-line'); const cb = el('input'); cb.type = 'checkbox'; cb.checked = true; warn.append(cb, el('span', '', 'Warn players with a 1-minute countdown first'));
    const go = btn('Restore area', 'btn btn-danger btn-sm', async () => {
      if (!(await confirmAction({ title: `Restore area ${rx}, ${rz}?`, message: 'The server will stop briefly. Anything built in this area since that backup will be undone.', confirmLabel: 'Restore', danger: true }))) return;
      try { await api('restore/region', { method: 'POST', body: { file: sel.value, dim: V.dim, x: rx, z: rz, warn: cb.checked } }); closeSheet(); App.emit('restore-started'); tell('Restore started. Progress shows at the top of the map.', false, { title: 'Restore', icon: 'history' }); pollRestore(); }
      catch (err) { tell(err.message, true); }
    }, 'history');
    const lab = el('label', 'field'); lab.append(el('span', '', 'Backup to restore from'), sel);
    box.append(lab, note, warn, el('div', 'btn-row', null)); box.lastChild.append(go);
    openSheet(`Restore area ${rx}, ${rz}`, box); check();
  }
  let restoreTimer = 0;
  async function pollRestore() {
    clearTimeout(restoreTimer);
    let s; try { s = await api('restore/status'); } catch { return; }
    const bar = $('map-restore');
    if (s.running) { bar.hidden = false; bar.dataset.tone = 'warn'; bar.textContent = `Restoring… ${s.step}`; restoreTimer = setTimeout(pollRestore, 2000); return; }
    if (s.finished && Date.now() / 1000 - s.finished < 600 && Number(load('bw-restore-seen') || 0) < s.finished) {
      bar.hidden = false; bar.dataset.tone = s.ok ? 'ok' : 'bad'; bar.textContent = s.message;
      if (s.ok && s.kind === 'region') { tiles.clear(); request(); }
    } else bar.hidden = true;
  }

  /* ---------- input ---------- */
  function hit(sx, sy) {
    for (const p of [...V.players].reverse()) {
      if (p.dim !== V.dim || (!p.online && !V.showOffline)) continue;
      const [px, py] = W2S(p.x, p.z); if (Math.abs(px - sx) < 16 && Math.abs(py - sy) < 16) return { type: 'player', p };
    }
    for (const wp of V.info?.waypoints || []) {
      if (wp.dim !== V.dim) continue; const [px, py] = W2S(wp.x, wp.z); if (Math.abs(px - sx) < 12 && sy < py + 4 && sy > py - 26) return { type: 'wp', wp };
    }
    return null;
  }
  function zoomAt(f, sx, sy) {
    const [wx, wz] = S2W(sx, sy);
    const scales = [0.125, 0.25, 0.5, 1, 2, 4, 8];
    let i = scales.indexOf(V.scale); if (i < 0) i = 3;
    i = Math.max(0, Math.min(scales.length - 1, i + f));
    V.scale = scales[i];
    const [nx, nz] = S2W(sx, sy); V.x += wx - nx; V.z += wz - nz; saveView(); request();
  }
  function wireInput() {
    const pts = new Map(); let moved = false, start = null, pinch = null;
    canvas.addEventListener('pointerdown', (e) => { canvas.setPointerCapture(e.pointerId); pts.set(e.pointerId, [e.offsetX, e.offsetY]); moved = false; start = [e.offsetX, e.offsetY, V.x, V.z];
      if (pts.size === 2) { const [a, b] = [...pts.values()]; pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), s: V.scale }; } });
    canvas.addEventListener('pointermove', (e) => {
      const [wx, wz] = S2W(e.offsetX, e.offsetY); $('map-coords').textContent = `X ${fmt(wx)} · Z ${fmt(wz)}`;
      if (!pts.has(e.pointerId)) return;
      pts.set(e.pointerId, [e.offsetX, e.offsetY]);
      if (pts.size === 2 && pinch) {
        const [a, b] = [...pts.values()]; const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
        const ratio = d / pinch.d; if (ratio > 1.6 || ratio < 0.62) { zoomAt(ratio > 1 ? 1 : -1, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2); pinch.d = d; }
        moved = true; return;
      }
      const dx = e.offsetX - start[0], dy = e.offsetY - start[1];
      if (Math.abs(dx) + Math.abs(dy) > 4) moved = true;
      if (moved) { V.x = start[2] - dx / V.scale; V.z = start[3] - dy / V.scale; V.follow = null; $('map-follow').value = ''; request(); }
    });
    const end = (e) => {
      if (!pts.has(e.pointerId)) return;
      pts.delete(e.pointerId); if (pts.size < 2) pinch = null;
      if (!moved && pts.size === 0) {
        const h = hit(e.offsetX, e.offsetY);
        if (h?.type === 'player') selectPlayer(h.p);
        else if (h?.type === 'wp') selectWaypoint(h.wp);
        else { const [wx, wz] = S2W(e.offsetX, e.offsetY); if (V.areas) selectArea(Math.floor(wx / TILE), Math.floor(wz / TILE)); else selectSpot(wx, wz); }
      } else saveView();
    };
    canvas.addEventListener('pointerup', end); canvas.addEventListener('pointercancel', (e) => pts.delete(e.pointerId));
    canvas.addEventListener('wheel', (e) => { e.preventDefault(); zoomAt(e.deltaY < 0 ? 1 : -1, e.offsetX, e.offsetY); }, { passive: false });
    canvas.addEventListener('pointerleave', () => { $('map-coords').textContent = ''; });
  }

  /* ---------- item search ---------- */
  let itemTimer = 0;
  function itemIcon(id) {
    const [ns, nm] = id.includes(':') ? id.split(':') : ['minecraft', id];
    const img = new Image(); img.className = 'find-icon'; img.alt = ''; img.loading = 'lazy';
    img.onerror = () => { img.replaceWith(el('span', 'find-icon find-icon-empty')); };
    img.src = `/api/item-icon/${ns}/${nm}.png`; return img;
  }
  async function searchItems() {
    const q = $('find-q').value.trim();
    const ul = $('find-results');
    if (q.length < 2) { ul.replaceChildren(empty('Type at least 2 letters: a name like “diamond”, “soul cutlass” or a mod item id.')); $('find-totals').replaceChildren(); V.itemPins = []; request(); return; }
    let d; try { d = await api(`items/search?q=${encodeURIComponent(q)}`); } catch (err) { ul.replaceChildren(empty(err.message)); return; }
    if ($('find-q').value.trim() !== q) return;
    showIndex(d.index);
    const tot = $('find-totals'); tot.replaceChildren();
    Object.entries(d.totals || {}).sort((a, b) => b[1] - a[1]).slice(0, 8).forEach(([id, n]) => { const c = el('span', 'find-total'); c.append(itemIcon(id), el('span', '', `${id.split(':').pop().replace(/_/g, ' ')} × ${n.toLocaleString()}`)); tot.append(c); });
    ul.replaceChildren();
    if (!d.results.length) { ul.append(empty('Not found anywhere. Items only appear after the world has been saved (every few minutes), or press “Update now”.')); V.itemPins = []; request(); return; }
    V.itemPins = d.results.filter((r) => r.where === 'container' || r.where === 'entity');
    for (const r of d.results) {
      const li = el('li', 'find-row');
      const where = r.player ? `${r.player} · ${r.where}` : `${(r.container || '').split(':').pop().replace(/_/g, ' ')} at ${r.pos?.join(', ')}`;
      const txt = el('div', 'find-text');
      txt.append(el('strong', '', r.label), el('small', '', `${where}${r.inside ? ` · inside a ${r.inside}` : ''} · ${DIM_LABEL[r.dim] || r.dim || ''}`));
      li.append(itemIcon(r.item), txt, el('span', 'find-count', `× ${r.count.toLocaleString()}`));
      const acts = el('div', 'find-acts');
      if (r.pos) acts.append(btn('', 'btn btn-secondary btn-sm btn-icon', () => { showTab('map'); if (r.dim && r.dim !== V.dim) setDim(r.dim); V.x = r.pos[0]; V.z = r.pos[2]; V.scale = 4; saveView(); if (r.player) { const p = V.players.find((q) => q.name === r.player); if (p) selectPlayer(p); } else selectSpot(r.pos[0], r.pos[2]); request(); }, 'search'));
      if (r.player && App.can('tab_players')) acts.append(btn('', 'btn btn-secondary btn-sm btn-icon', () => { location.hash = '#players'; setTimeout(() => App.openProfile?.(r.player), 300); }, 'users'));
      acts.lastChild && (acts.firstChild.title = 'Show on the map');
      li.append(acts); ul.append(li);
    }
    if (d.total > d.results.length) ul.append(empty(`Showing the first ${d.results.length} of ${d.total} places.`));
  }
  function showIndex(s) {
    if (!s) return;
    $('find-index').textContent = s.running ? `Reading the world… ${s.progress}/${s.total}` : s.built ? `Last updated ${ago(s.built)} · ${s.entries.toLocaleString()} item stacks` : 'Reading the world for the first time…';
    if (s.running) setTimeout(async () => { try { showIndex(await api('items/status')); } catch {} }, 2000);
  }

  /* ---------- tabs & wiring ---------- */
  function showTab(t) {
    $$('[data-world-tab]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.worldTab === t)));
    $$('[data-world-pane]').forEach((p) => { p.hidden = p.dataset.worldPane !== t; });
    if (t === 'map') setTimeout(resize, 20);
    if (t === 'find') { $('find-q').focus(); api('items/status').then(showIndex).catch(() => {}); }
  }
  function wire() {
    canvas = $('map-canvas'); ctx = canvas.getContext('2d');
    wireInput();
    new ResizeObserver(resize).observe(canvas);
    $$('[data-world-tab]').forEach((b) => b.addEventListener('click', () => showTab(b.dataset.worldTab)));
    $('map-dim').addEventListener('change', (e) => { setDim(e.target.value); V.heat = []; loadHeat(); });
    $('map-heat').addEventListener('change', (e) => App.map.heat(e.target.checked));
    $('map-zoom-in').addEventListener('click', () => zoomAt(1, canvas.clientWidth / 2, canvas.clientHeight / 2));
    $('map-zoom-out').addEventListener('click', () => zoomAt(-1, canvas.clientWidth / 2, canvas.clientHeight / 2));
    $('map-home').addEventListener('click', () => { const sp = V.dim === 'overworld' ? V.info?.spawn : { x: 0, z: 0 }; V.x = sp?.x || 0; V.z = sp?.z || 0; V.follow = null; saveView(); request(); });
    $('map-offline').addEventListener('change', (e) => { V.showOffline = e.target.checked; loadPlayers(); });
    $('map-areas').addEventListener('change', (e) => { V.areas = e.target.checked; hidePanel(); if (V.areas && V.scale > 1) V.scale = 0.5; request(); });
    $('map-follow').addEventListener('change', (e) => { V.follow = e.target.value || null; loadPlayers(); });
    $('find-q').addEventListener('input', () => { clearTimeout(itemTimer); itemTimer = setTimeout(searchItems, 250); });
    $('find-rebuild').addEventListener('click', (e) => withLoading(e.currentTarget, async () => { try { showIndex(await api('items/rebuild', { method: 'POST' })); tell('Reading the world again. Results update in a moment.', false, { title: 'Item search', icon: 'search' }); setTimeout(searchItems, 4000); } catch (err) { tell(err.message, true); } }));
    $('map-areas-wrap').hidden = !App.can('restore');
    $('map-restore').addEventListener('click', () => { if ($('map-restore').dataset.tone !== 'warn') { $('map-restore').hidden = true; store('bw-restore-seen', String(Date.now() / 1000)); } });
  }
  async function loadHeat() {
    if (!V.heatOn) return;
    try { const d = await api(`lag/heat?dim=${encodeURIComponent(V.dim)}`); V.heat = d.chunks;
      if (!d.chunks.length) tell(d.status.has_results ? 'Nothing busy saved in this dimension.' : 'No lag scan yet. Run one from the Performance page.', false, { title: 'Lag heat map', icon: 'chart' });
    } catch (err) { tell(err.message, true); }
    request();
  }
  App.map = {
    show(dim, x, z, scale) { showTab('map'); if (dim && dim !== V.dim) { $('map-dim').value = dim; setDim(dim); V.heat = []; loadHeat(); } V.x = x; V.z = z; if (scale) V.scale = scale; saveView(); request(); },
    setGrief(g) { V.grief = g; request(); },
    heat(on) { V.heatOn = on; $('map-heat').checked = on; if (on) loadHeat(); else request(); },
    dims() { return { ...DIM_LABEL }; },
    dim() { return V.dim; },
    showTab,
  };
  App.pages.world = {
    init: wire,
    show(first) {
      $('map-areas-wrap').hidden = !App.can('restore');
      if (first) { loadInfo(); pollRestore(); }
      loadPlayers(); clearInterval(playerTimer); playerTimer = setInterval(() => { if (App.current === 'world' && !document.hidden) loadPlayers(); }, 5000);
      setTimeout(resize, 30);
    },
    hide() { clearInterval(playerTimer); },
  };
  App.on('restore-started', () => { if (App.current === 'world') pollRestore(); });
})();
