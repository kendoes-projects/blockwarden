'use strict';
/* Players: list, filters, profiles with stats & inventory, moderation actions and log */
(() => {
  let rows = [], filter = 'all', styles = {};
  const MC_HEX = { black: '#000000', dark_blue: '#0000AA', dark_green: '#00AA00', dark_aqua: '#00AAAA', dark_red: '#AA0000', dark_purple: '#AA00AA', gold: '#FFAA00', gray: '#AAAAAA', dark_gray: '#555555', blue: '#5555FF', green: '#55FF55', aqua: '#55FFFF', red: '#FF5555', light_purple: '#FF55FF', yellow: '#FFFF55', white: '#FFFFFF' };
  const COLOR_NAMES = { black: 'Black', dark_blue: 'Dark blue', dark_green: 'Dark green', dark_aqua: 'Dark aqua', dark_red: 'Dark red', dark_purple: 'Purple', gold: 'Gold', gray: 'Grey', dark_gray: 'Dark grey', blue: 'Blue', green: 'Green', aqua: 'Aqua', red: 'Red', light_purple: 'Pink', yellow: 'Yellow', white: 'White' };
  function styledName(name, tagName = 'strong') {
    const st = styles[name.toLowerCase()] || {};
    const n = el(tagName, st.hex ? 'styled-name' : '');
    if (st.title) { const t = el('span', 'pt-name-title', st.title); if (st.title_hex) t.style.color = st.title_hex; if (st.title_bold) t.style.fontWeight = '700'; n.append(t); }
    const nm = el('span', '', name); if (st.hex) nm.style.color = st.hex; n.append(nm);
    return n;
  }

  const itemName = (id) => String(id || '?').split(':').pop().replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
  const ns = (id) => (String(id).includes(':') && !String(id).startsWith('minecraft:')) ? String(id).split(':')[0] : '';

  function badges(p) {
    const wrap = el('span', 'badges');
    if (p.online) wrap.append(el('span', 'pill pill-ok', 'Online'));
    if (p.op) wrap.append(el('span', 'pill pill-op', `OP${p.op_level ? ' ' + p.op_level : ''}`));
    if (p.whitelisted) wrap.append(el('span', 'pill', 'Whitelisted'));
    if (p.banned) { const b = el('span', 'pill pill-bad', 'Banned'); if (p.ban_reason) b.title = p.ban_reason; wrap.append(b); }
    return wrap;
  }

  function renderTable() {
    const q = $('player-search').value.trim().toLowerCase();
    const list = rows.filter((p) => (!q || p.name.toLowerCase().includes(q)) && (filter === 'all' || p[filter]));
    const box = $('player-rows'); box.replaceChildren();
    if (!list.length) box.append(el('div', 'empty', rows.length ? 'No players match.' : 'Nobody has joined yet.'));
    for (const p of list) {
      const r = el('div', 'pt-row clickable'); r.setAttribute('role', 'row'); r.tabIndex = 0;
      const who = el('div', 'lb-player');
      const wrap = el('span', 'head-wrap'); wrap.append(playerHead(p.name, 'lg')); if (p.online) wrap.append(el('span', 'online-dot'));
      const info = el('div'); info.append(styledName(p.name), badges(p));
      who.append(wrap, info);
      r.append(who, el('span', 'lb-num strong', p.play_seconds != null ? fmtDuration(p.play_seconds, false) : '—'), el('span', 'lb-num', String(p.joins ?? '—')),
        el('span', 'lb-seen', p.first_seen ? fmtDate(p.first_seen) : '—'), el('span', 'lb-seen', p.online ? 'Now' : ago(p.last_seen)),
        el('span', 'lb-num', p.deaths ?? '—'), btn('', 'btn btn-secondary btn-sm btn-icon', null, 'external'));
      const open = () => openProfile(p.name);
      r.addEventListener('click', open); r.addEventListener('keydown', (e) => { if (e.key === 'Enter') open(); });
      box.append(r);
    }
    $('player-count').textContent = String(rows.length);
  }

  async function refresh() {
    try {
      const d = await api('players');
      rows = d.players; styles = d.styles || {};
      $('wl-state').textContent = d.whitelist_enabled ? 'Whitelist is ON' : 'Whitelist is OFF';
      $('wl-state').className = `wl-state ${d.whitelist_enabled ? 'on' : ''}`;
      renderTable();
    } catch (err) { $('player-rows').replaceChildren(el('div', 'empty', err.message)); }
    refreshModlog();
  }

  async function refreshModlog() {
    try {
      const { entries } = await api('modlog?kind=moderation&limit=100');
      const ul = $('modlog'); ul.replaceChildren();
      if (!entries.length) ul.append(empty('No moderation actions yet.'));
      for (const e of entries) ul.append(logRow(e));
    } catch {}
  }

  function logRow(e) {
    const li = el('li', 'log-row');
    const what = e.action.replace(/^player\./, '').replace(/^whitelist\./, 'whitelist ').replace('-', ' ');
    li.append(el('span', 'log-time', fmtTime(e.ts)), el('span', 'log-actor', e.actor), el('span', 'log-what', what));
    if (e.target) li.append(el('span', 'log-target', e.target));
    if (e.reason) li.append(el('span', 'log-reason', `“${e.reason}”`));
    if (e.action === 'broadcast' && e.detail) li.append(el('span', 'log-reason', `“${e.detail}”`));
    return li;
  }

  /* ---- profile sheet ---- */
  function statTile(label, value) { const d = el('div', 'tile'); d.append(el('span', '', label), el('strong', '', value)); return d; }
  let itemIcons = {}, itemNames = {}, itemBlocks = new Set();
  const displayName = (item) => item.name || itemNames[item.id] || itemNames[`minecraft:${item.id}`] || itemName(item.id);
  const modOf = (id) => { const n = ns(id); return n ? n.replace(/_v?\d+$/, '').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()) : 'Minecraft'; };
  function slot(item) {
    const s = el('div', `slot${item ? ' filled' : ''}`);
    if (!item) return s;
    const n = el('span', 'slot-name', displayName(item));
    s.append(n);
    if (ns(item.id)) s.append(el('span', 'slot-ns', ns(item.id)));
    // Real item picture: sent with the profile as tiny inline images, so they appear immediately
    const pic = itemIcons[item.id] || itemIcons[`minecraft:${item.id}`];
    if (pic) {
      const img = new Image();
      img.className = 'slot-img'; img.alt = ''; img.src = pic;
      s.prepend(img); s.classList.add('has-img');
    }
    if (item.count > 1) s.append(el('span', 'slot-count', String(item.count)));
    if (item.enchantments?.length) s.classList.add('enchanted');
    s.setAttribute('aria-label', `${displayName(item)}${item.count > 1 ? ` × ${item.count}` : ''}`);
    s.tabIndex = 0;
    s._item = item;
    return s;
  }

  /* Minecraft-style tooltip: hover on a computer, tap on a phone */
  let tip = null;
  function showTip(slotEl) {
    const item = slotEl._item; if (!item) return;
    if (!tip) { tip = el('div', 'mc-tooltip'); tip.setAttribute('role', 'tooltip'); }
    const host = slotEl.closest('dialog') || document.body;   // a modal panel sits above the page, so the tooltip must live inside it
    if (tip.parentNode !== host) host.append(tip);
    tip.replaceChildren();
    const title = el('div', `tt-name${item.name ? ' renamed' : ''}${item.enchantments?.length ? ' ench' : ''}`, displayName(item));
    tip.append(title);
    (item.enchantments || []).forEach((e) => tip.append(el('div', 'tt-ench', e)));
    if (item.name) tip.append(el('div', 'tt-dim', itemNames[item.id] || itemName(item.id)));
    if (item.count > 1) tip.append(el('div', 'tt-dim', `Count: ${item.count}`));
    if (item.damage) tip.append(el('div', 'tt-dim', `Damage taken: ${item.damage}`));
    tip.append(el('div', 'tt-id', item.id.includes(':') ? item.id : `minecraft:${item.id}`));
    tip.append(el('div', 'tt-mod', modOf(item.id)));
    tip.hidden = false;
    const r = slotEl.getBoundingClientRect(); const tw = tip.offsetWidth, th = tip.offsetHeight;
    let x = r.right + 8, y = r.top - 4;
    if (x + tw > window.innerWidth - 8) x = Math.max(8, r.left - tw - 8);
    if (x < 8) { x = Math.max(8, Math.min(window.innerWidth - tw - 8, r.left + r.width / 2 - tw / 2)); y = r.bottom + 8; }
    if (y + th > window.innerHeight - 8) y = Math.max(8, r.top - th - 8);
    tip.style.left = `${Math.round(x)}px`; tip.style.top = `${Math.round(y)}px`;
    const got = tip.getBoundingClientRect();   // correct for a panel that shifts fixed positioning
    if (Math.abs(got.left - x) > 1 || Math.abs(got.top - y) > 1) { tip.style.left = `${Math.round(2 * x - got.left)}px`; tip.style.top = `${Math.round(2 * y - got.top)}px`; }
    $$('.slot.tip-on').forEach((x2) => x2.classList.remove('tip-on')); slotEl.classList.add('tip-on');
  }
  function hideTip() { if (tip) tip.hidden = true; $$('.slot.tip-on').forEach((x) => x.classList.remove('tip-on')); }
  function wireTips(root) {
    root.addEventListener('pointerover', (e) => { if (e.pointerType === 'mouse') { const s = e.target.closest('.slot.filled'); if (s) showTip(s); } });
    root.addEventListener('pointerout', (e) => { if (e.pointerType === 'mouse' && e.target.closest('.slot.filled') && !e.relatedTarget?.closest?.('.slot.tip-on')) hideTip(); });
    root.addEventListener('click', (e) => { const s = e.target.closest('.slot.filled'); if (!s) return; if (s.classList.contains('tip-on')) hideTip(); else showTip(s); });
    root.addEventListener('focusin', (e) => { const s = e.target.closest('.slot.filled'); if (s) showTip(s); });
    root.addEventListener('focusout', hideTip);
    root.closest('.sheet-body, dialog')?.addEventListener('scroll', hideTip, { passive: true });
    if (!wireTips.once) { wireTips.once = true; $('sheet').addEventListener('close', hideTip); window.addEventListener('resize', hideTip); }
  }

  /* List view: every item with its picture, real name and where it is */
  const SLOT_LABEL = (k) => k === 103 ? 'Helmet' : k === 102 ? 'Chestplate' : k === 101 ? 'Leggings' : k === 100 ? 'Boots' : k === -106 ? 'Off-hand'
    : k >= 0 && k < 9 ? `Hotbar ${k + 1}` : k >= 9 && k < 36 ? `Inventory row ${Math.floor((k - 9) / 9) + 1}` : `Slot ${k}`;
  function itemList(items, where) {
    const ul = el('ul', 'inv-list');
    const order = (k) => (k === 103 || k === 102 || k === 101 || k === 100 || k === -106 ? -200 + (110 - k) : k >= 0 && k < 9 ? -50 + k : k);
    const list = [...(items || [])].sort((a, b) => order(a.slot) - order(b.slot));
    if (!list.length) ul.append(empty('Empty.'));
    for (const it of list) {
      const li = el('li', `inv-row${it.enchantments?.length ? ' ench' : ''}`);
      const pic = itemIcons[it.id] || itemIcons[`minecraft:${it.id}`];
      const box = el('span', 'inv-row-icon');
      if (pic) { const img = new Image(); img.src = pic; img.alt = ''; box.append(img); }
      const txt = el('span', 'inv-row-text');
      txt.append(el('strong', '', displayName(it)), el('small', '', [where === 'ender' ? `Ender chest slot ${it.slot + 1}` : SLOT_LABEL(it.slot), modOf(it.id) !== 'Minecraft' ? modOf(it.id) : null, ...(it.enchantments || []).slice(0, 3)].filter(Boolean).join(' · ')));
      li.append(box, txt, el('span', 'inv-row-count', it.count > 1 ? `× ${it.count}` : ''));
      ul.append(li);
    }
    return ul;
  }
  /* ---- the inventory panel: player figure with armour, grouped item sections and category tabs ---- */
  const GHOST = {   // faint outlines in empty armour / off-hand slots, like the game
    helmet: 'M5 11V8a7 7 0 0 1 14 0v3h-3V9H8v2z',
    chest: 'M6 5h3l1 2h4l1-2h3l3 4-3 2v9H6v-9L3 9z',
    legs: 'M6 4h12v16h-4l-2-9-2 9H6z',
    boots: 'M5 6h4v7h3v5H5zM15 6h4v12h-7v-5h3z',
    shield: 'M12 3l7 3v5c0 5-3 8-7 10-4-2-7-5-7-10V6z',
  };
  function ghostSlot(item, kind, label) {
    const s = slot(item);
    if (!item) {
      s.classList.add('ghost'); s.title = label;
      s.insertAdjacentHTML('beforeend', `<svg class="ghost-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="${GHOST[kind]}"/></svg>`);
    }
    s.dataset.cat = item ? catOf(item) : 'none';
    return s;
  }
  const CATS = [['all', 'All'], ['gear', 'Tools & armour'], ['blocks', 'Blocks'], ['food', 'Food & potions'], ['other', 'Other']];
  const GEAR_RE = /(sword|pickaxe|_axe$|^axe$|shovel|_hoe$|^hoe$|(^|_)bow$|crossbow|trident|shears|flint_and_steel|fishing_rod|shield|mace|spyglass|brush|helmet|chestplate|leggings|boots|elytra|wrench|hammer|compass|clock|arrow|totem|_tool$)/;
  const FOOD_RE = /(apple|bread|beef|porkchop|chicken|mutton|rabbit|cod$|salmon|potato|carrot$|melon_slice|cookie|pie$|stew|soup|berries|cake$|honey_bottle|dried_kelp|beetroot$|chorus_fruit|potion|tropical_fish|pufferfish|_food$|sandwich|cheese|noodle|toast|steak|bottle)/;
  function catOf(item) {
    const n = String(item.id).split(':').pop();
    if (GEAR_RE.test(n)) return 'gear';
    if (FOOD_RE.test(n)) return 'food';
    if (itemBlocks.has(item.id) || itemBlocks.has(`minecraft:${item.id}`)) return 'blocks';
    return 'other';
  }
  function gridOf(items, from, to, by) {
    const g = el('div', 'inv-main inv2-grid');
    for (let i = from; i < to; i++) { const it = by.get(i); const s = slot(it); s.dataset.cat = it ? catOf(it) : 'none'; g.append(s); }
    return g;
  }
  function section(title, grid, note) {
    const sec = el('div', 'inv2-sec');
    const h = el('div', 'inv2-label'); h.append(el('span', '', title)); if (note) h.append(el('small', '', note));
    sec.append(h, grid);
    return sec;
  }
  // A Minecraft player model built from CSS 3D boxes and textured straight from the skin file. Drag (or arrow keys) to turn it.
  // Each part: [base u, v], [outer-layer u, v] (null if none), width, height, depth, centre x, y (skin pixels, y down).
  async function skin3d(name) {
    const r = await fetch(`/api/skin/${encodeURIComponent(name)}.png`, { credentials: 'same-origin' });
    if (!r.ok) throw Error('no skin');
    const slim = r.headers.get('X-Skin-Model') === 'slim';
    const url = URL.createObjectURL(await r.blob());
    const img = new Image(); img.src = url; await img.decode();
    const legacy = img.naturalHeight < img.naturalWidth;          // old 64x32 skins: no outer layers but the hat, left limbs copy the right
    const S = 5, aw = slim ? 3 : 4, ax = 4 + aw / 2;
    const parts = [
      [[0, 0], [32, 0], 8, 8, 8, 0, -12],                                     // head + hat
      [[16, 16], legacy ? null : [16, 32], 8, 12, 4, 0, -2],                  // body
      [[40, 16], legacy ? null : [40, 32], aw, 12, 4, -ax, -2],               // right arm
      [legacy ? [40, 16] : [32, 48], legacy ? null : [48, 48], aw, 12, 4, ax, -2], // left arm
      [[0, 16], legacy ? null : [0, 32], 4, 12, 4, -2, 10],                   // right leg
      [legacy ? [0, 16] : [16, 48], legacy ? null : [0, 48], 4, 12, 4, 2, 10],  // left leg
    ];
    const scene = el('div', 'skin3d'); scene.tabIndex = 0; scene.setAttribute('role', 'img');
    scene.setAttribute('aria-label', `${name}'s skin in 3D. Drag or use the arrow keys to turn it.`);
    const model = el('div', 'skin3d-model'); scene.append(model);
    const box = ([u, v], w, h, d, x, y, grow) => {
      const c = el('div', 'skin3d-box');
      c.style.cssText = `width:${w * S}px;height:${h * S}px;margin:${-h * S / 2}px 0 0 ${-w * S / 2}px;` +
        `transform:translate3d(${x * S}px,${y * S}px,0)${grow ? ` scale3d(${(w + grow) / w},${(h + grow) / h},${(d + grow) / d})` : ''}`;
      // [texture x, y, face width, height, transform] in the order Minecraft lays them out
      [[u + d, v + d, w, h, `translateZ(${d * S / 2}px)`],
        [u + 2 * d + w, v + d, w, h, `rotateY(180deg) translateZ(${d * S / 2}px)`],
        [u, v + d, d, h, `rotateY(-90deg) translateZ(${w * S / 2}px)`],
        [u + d + w, v + d, d, h, `rotateY(90deg) translateZ(${w * S / 2}px)`],
        [u + d, v, w, d, `rotateX(90deg) translateZ(${h * S / 2}px)`],
        [u + d + w, v, w, d, `rotateX(-90deg) translateZ(${h * S / 2}px)`]].forEach(([fx, fy, fw, fh, t]) => {
        const f = el('div', 'skin3d-face');
        f.style.cssText = `width:${fw * S}px;height:${fh * S}px;left:${(w - fw) * S / 2}px;top:${(h - fh) * S / 2}px;transform:${t};` +
          `background-image:url(${url});background-size:${64 * S}px auto;background-position:${-fx * S}px ${-fy * S}px`;
        c.append(f);
      });
      model.append(c);
    };
    parts.forEach(([base, outer, w, h, d, x, y]) => { box(base, w, h, d, x, y, 0); if (outer) box(outer, w, h, d, x, y, y === -12 ? 1 : 0.5); });
    let yaw = -30, pitch = -10;
    const turn = () => { model.style.transform = `rotateX(${pitch}deg) rotateY(${yaw}deg)`; };
    let drag = null;
    scene.addEventListener('pointerdown', (e) => { drag = [e.clientX, e.clientY, yaw, pitch]; scene.setPointerCapture(e.pointerId); });
    scene.addEventListener('pointermove', (e) => {
      if (!drag) return;
      yaw = drag[2] + (e.clientX - drag[0]) * 0.8; pitch = Math.max(-60, Math.min(60, drag[3] - (e.clientY - drag[1]) * 0.5)); turn();
    });
    const stop = () => { drag = null; };
    scene.addEventListener('pointerup', stop); scene.addEventListener('pointercancel', stop);
    scene.addEventListener('dblclick', () => { yaw = -30; pitch = -10; turn(); });
    scene.addEventListener('keydown', (e) => {
      const k = { ArrowLeft: [-15, 0], ArrowRight: [15, 0], ArrowUp: [0, 10], ArrowDown: [0, -10] }[e.key];
      if (!k) return;
      e.preventDefault(); yaw += k[0]; pitch = Math.max(-60, Math.min(60, pitch + k[1])); turn();
    });
    turn();
    return scene;
  }
  function inventoryGrid(inv, p) {
    const by = new Map((inv.inventory || []).map((i) => [i.slot, i]));
    const wrap = el('div', 'inv2');

    // player figure with armour on the left and off-hand + vitals on the right
    const hero = el('div', 'inv2-hero');
    const armor = el('div', 'inv2-armor');
    [[103, 'helmet', 'Helmet'], [102, 'chest', 'Chestplate'], [101, 'legs', 'Leggings'], [100, 'boots', 'Boots']].forEach(([k, g, t]) => armor.append(ghostSlot(by.get(k), g, t)));
    const fig = el('div', 'inv2-figure');
    fig.append(el('span', 'inv2-name', p.name));
    skin3d(p.name).then((view) => fig.prepend(view)).catch(() => { fig.classList.add('no-skin'); fig.prepend(playerHead(p.name, 'xl')); });
    const side = el('div', 'inv2-side');
    const off = el('div', 'inv2-off'); off.append(ghostSlot(by.get(-106), 'shield', 'Off-hand'), el('small', '', 'Off-hand'));
    const facts = el('dl', 'inv2-facts');
    const fact = (k, v, cls) => { const d = el('div', cls || ''); d.append(el('dt', '', k), el('dd', '', v)); facts.append(d); };
    if (inv.health != null) fact('Health', `${Math.round(inv.health * 10) / 10} / 20`, 'f-health');
    if (inv.xp_level != null) fact('XP level', String(inv.xp_level), 'f-xp');
    if (inv.game_mode) fact('Mode', String(inv.game_mode).replace(/^\w/, (c) => c.toUpperCase()));
    if (inv.dimension) fact('World', String(inv.dimension).replace(/^minecraft:/, '').replace(/_/g, ' '));
    side.append(off, facts);
    hero.append(armor, fig, side);

    // category tabs: dim everything that isn't in the chosen group
    const all = [...(inv.inventory || []), ...(inv.ender_chest || [])];
    const counts = { all: all.length }; all.forEach((it) => { const c = catOf(it); counts[c] = (counts[c] || 0) + 1; });
    const tabs = el('div', 'inv2-cats'); tabs.setAttribute('role', 'tablist'); tabs.setAttribute('aria-label', 'Item groups');
    const pick = (c) => {
      wrap.dataset.cat = c;
      $$('button', tabs).forEach((b) => b.setAttribute('aria-selected', String(b.dataset.cat === c)));
      $$('.slot', wrap).forEach((sl) => sl.classList.toggle('dim', c !== 'all' && sl.dataset.cat !== c));
      hideTip();
    };
    CATS.forEach(([c, t]) => {
      if (c !== 'all' && !counts[c]) return;
      const b = el('button', 'inv2-cat'); b.type = 'button'; b.dataset.cat = c; b.setAttribute('role', 'tab');
      b.append(el('span', '', t), el('i', '', String(counts[c] || 0)));
      b.addEventListener('click', () => pick(c));
      tabs.append(b);
    });

    const secs = el('div', 'inv2-secs');
    secs.append(section('Inventory', gridOf(inv.inventory, 9, 36, by)), section('Hotbar', gridOf(inv.inventory, 0, 9, by), 'Slots 1–9'));
    if (inv.ender_chest?.length) {
      const eby = new Map(inv.ender_chest.map((i) => [i.slot, i]));
      secs.append(section('Ender chest', gridOf(inv.ender_chest, 0, 27, eby), `${inv.ender_chest.length} stacks`));
    }
    wrap.append(hero, tabs, secs);
    pick('all');
    return wrap;
  }

  function nameStyleEditor(p) {
    const cur = styles[p.name.toLowerCase()] || {};
    const sec = el('section', 'profile-sec name-style');
    sec.append(el('h5', '', 'Name colour & title'));
    const draft = { color: cur.color || null, title: (cur.title || '').replace(/^\[|\]$/g, ''), title_color: cur.title_color || 'red', title_bold: !!cur.title_bold };
    if (cur.team && !cur.managed) sec.append(el('p', 'muted-note', `Currently on the team “${cur.team}”. Saving moves ${p.name} to their own team made by the portal.`));
    const preview = el('div', 'mc-chat');
    const paint = () => {
      preview.replaceChildren('<');
      if (draft.title) { const t = el('span', 'tag-title', `[${draft.title}] `); t.style.color = MC_HEX[draft.title_color] || '#fff'; if (draft.title_bold) t.style.fontWeight = '700'; preview.append(t); }
      const n = el('span', 'tag-name', p.name); n.style.color = MC_HEX[draft.color] || '#fff'; preview.append(n, '> Hello everyone!');
      $$('.swatch', nameRow).forEach((b) => b.setAttribute('aria-pressed', String((b.dataset.c || null) === draft.color)));
      $$('.swatch', titleRow).forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.c === draft.title_color)));
    };
    const swatchRow = (cls, includeNone, onPick) => {
      const row = el('div', `swatches ${cls}`);
      if (includeNone) { const b = el('button', 'swatch none'); b.type = 'button'; b.title = 'No colour'; b.setAttribute('aria-label', 'No colour'); b.addEventListener('click', () => { onPick(null); paint(); }); row.append(b); }
      Object.entries(MC_HEX).forEach(([c, hex]) => { const b = el('button', 'swatch'); b.type = 'button'; b.dataset.c = c; b.style.background = hex; b.title = COLOR_NAMES[c]; b.setAttribute('aria-label', COLOR_NAMES[c]); b.addEventListener('click', () => { onPick(c); paint(); }); row.append(b); });
      return row;
    };
    const nameRow = swatchRow('', true, (c) => { draft.color = c; });
    const titleIn = el('input', 'input input-sm'); titleIn.maxLength = 22; titleIn.placeholder = 'Title, e.g. Admin (optional)'; titleIn.value = draft.title;
    titleIn.addEventListener('input', () => { draft.title = titleIn.value.replace(/[[\]§]/g, '').trim(); paint(); });
    const bold = el('label', 'check-line'); const bcb = el('input'); bcb.type = 'checkbox'; bcb.checked = draft.title_bold; bcb.addEventListener('change', () => { draft.title_bold = bcb.checked; paint(); }); bold.append(bcb, el('span', '', 'Bold'));
    const titleRow = swatchRow('small', false, (c) => { draft.title_color = c; });
    const save = btn('Save', 'btn btn-primary btn-sm', async () => {
      await withLoading(save, async () => {
        try {
          const r = await api(`names/${encodeURIComponent(p.name)}`, { method: 'PUT', body: draft.color || draft.title ? draft : { color: null, title: '' } });
          styles[p.name.toLowerCase()] = r.style || {}; renderTable();
          tell(draft.color || draft.title ? `${p.name}'s name is updated in game.` : `${p.name}'s colour and title were removed.`, false, { title: 'Name style', head: p.name });
        } catch (err) { tell(err.message, true); }
      });
    }, 'save');
    const clear = btn('Remove', 'btn btn-secondary btn-sm', () => { draft.color = null; draft.title = ''; titleIn.value = ''; paint(); save.click(); });
    const l1 = el('div', 'field'); l1.append(el('span', '', 'Name colour'), nameRow);
    const r2 = el('div', 'name-style-row'); r2.append(titleIn, bold);
    const l2 = el('div', 'field'); l2.append(el('span', '', 'Title colour'), titleRow);
    const acts = el('div', 'btn-row'); acts.append(save); if (cur.color || cur.title) acts.append(clear);
    sec.append(preview, l1, r2, l2, el('p', 'muted-note', 'Shows in chat, the Tab list and above their head. The server must be running to save.'), acts);
    paint();
    return sec;
  }

  async function openProfile(name) {
    if (!Object.keys(styles).length) { try { styles = (await api('names')).styles || {}; } catch {} }
    const body = openSheet(name, el('div', 'empty', 'Loading profile…'));
    let d;
    try { d = await api(`players/${encodeURIComponent(name)}`); }
    catch (err) { body.replaceChildren(el('div', 'empty', err.message)); return; }
    const p = d.player, s = d.stats || {}, inv = d.inventory;
    itemIcons = d.item_icons || {}; itemNames = d.item_names || {}; itemBlocks = new Set(d.item_blocks || []);
    const root = el('div', 'profile');

    const head = el('div', 'profile-head');
    const big = playerHead(p.name, 'xl');
    const info = el('div');
    info.append(styledName(p.name, 'h4'), badges(p), el('p', 'muted-note', p.uuid ? `UUID ${p.uuid}` : 'No UUID recorded yet'));
    head.append(big, info);
    root.append(head);

    const tiles = el('div', 'tiles');
    tiles.append(statTile('Play time', p.play_seconds != null ? fmtDuration(p.play_seconds, false) : '—'), statTile('Joins', String(p.joins ?? '—')),
      statTile('First joined', p.first_seen ? fmtDate(p.first_seen) : 'Unknown'), statTile('Last seen', p.online ? 'Online now' : ago(p.last_seen)),
      statTile('Deaths', String(s.deaths ?? '—')), statTile('Mob kills', String(s.mob_kills ?? '—')),
      statTile('Blocks mined', s.blocks_mined != null ? s.blocks_mined.toLocaleString() : '—'), statTile('Walked', s.walk_cm != null ? `${(s.walk_cm / 100000).toFixed(1)} km` : '—'));
    root.append(tiles);

    // Actions
    const acts = el('div', 'btn-row profile-actions');
    const act = async (action, opts = {}) => {
      let reason = '';
      if (opts.ask) {
        const res = await confirmAction({ title: opts.ask, message: opts.msg || '', confirmLabel: opts.label || 'Confirm', danger: !!opts.danger,
          input: opts.reasonLabel ? { label: opts.reasonLabel, placeholder: 'Optional' } : null });
        if (!res) return; reason = res.value;
      }
      try {
        const r = await api(`players/${encodeURIComponent(p.name)}/action`, { method: 'POST', body: { action, reason } });
        tell(cleanText(r.output || 'Done'), false, { title: 'Player updated', head: p.name });
        await refresh(); openProfile(p.name);
      } catch (err) { tell(err.message, true); }
    };
    if (App.can('moderate')) {
      if (p.online) acts.append(btn('Kick', 'btn btn-secondary btn-sm', () => act('kick', { ask: `Kick ${p.name}?`, reasonLabel: 'Reason shown to the player', label: 'Kick' }), 'logout'));
      acts.append(p.banned ? btn('Unban', 'btn btn-secondary btn-sm', () => act('pardon', { ask: `Unban ${p.name}?`, label: 'Unban' }), 'shield')
        : btn('Ban', 'btn btn-danger btn-sm', () => act('ban', { ask: `Ban ${p.name}?`, msg: 'They will be disconnected and can\'t rejoin until unbanned.', reasonLabel: 'Reason', label: 'Ban', danger: true }), 'ban'));
      acts.append(p.whitelisted ? btn('Remove from whitelist', 'btn btn-secondary btn-sm', () => act('whitelist-remove', { ask: `Remove ${p.name} from the whitelist?`, label: 'Remove' }))
        : btn('Add to whitelist', 'btn btn-secondary btn-sm', () => act('whitelist-add'), 'plus'));
    }
    if (App.can('op')) acts.append(p.op ? btn('Remove operator', 'btn btn-secondary btn-sm', () => act('deop', { ask: `Remove operator from ${p.name}?`, label: 'Remove OP' }))
      : btn('Make operator', 'btn btn-secondary btn-sm', () => act('op', { ask: `Make ${p.name} an operator?`, msg: 'Operators can use every in-game command, including /stop.', label: 'Make OP', danger: true }), 'shield'));
    if (acts.childElementCount) root.append(acts);

    // Name colour & title
    if (App.can('names')) root.append(nameStyleEditor(p));

    // Inventory
    const invCard = el('section', 'profile-sec');
    invCard.append(el('h5', '', 'Inventory'));
    if (inv) {
      invCard.append(el('p', 'muted-note', `${p.online ? 'Last saved by the server' : 'As of last logout'} · ${fmtTime(inv.saved_at)} · at ${inv.position.join(', ')}`));
      // Grid (like the game) or List (every item's name), remembered per browser
      const views = el('div', 'segmented inv-views'); views.setAttribute('role', 'radiogroup'); views.setAttribute('aria-label', 'Inventory view');
      const body = el('div', 'inv-body');
      const render = (v) => {
        store('bw-inv-view', v); hideTip();
        $$('button', views).forEach((b) => b.setAttribute('aria-checked', String(b.dataset.v === v)));
        body.replaceChildren();
        if (v === 'list') {
          body.append(itemList(inv.inventory, 'inv'));
          if (inv.ender_chest?.length) { body.append(el('h6', '', 'Ender chest')); body.append(itemList(inv.ender_chest, 'ender')); }
        } else {
          body.append(inventoryGrid(inv, p));
          body.append(el('p', 'muted-note inv-hint', window.matchMedia('(hover: hover)').matches ? 'Point at an item to see its name.' : 'Tap an item to see its name.'));
        }
      };
      [['grid', 'Grid'], ['list', 'List with names']].forEach(([v, t]) => { const b = el('button', '', t); b.type = 'button'; b.dataset.v = v; b.setAttribute('role', 'radio'); b.addEventListener('click', () => render(v)); views.append(b); });
      invCard.append(views, body);
      wireTips(body);
      render(load('bw-inv-view') === 'list' ? 'list' : 'grid');
    } else invCard.append(el('p', 'muted-note', 'No saved player data yet.'));
    root.append(invCard);

    // Sessions + moderation history
    const two = el('div', 'profile-two');
    const sess = el('section', 'profile-sec'); sess.append(el('h5', '', 'Recent sessions'));
    const sl = el('ul', 'logtable compact');
    if (!d.sessions.length) sl.append(empty('No sessions recorded.'));
    d.sessions.forEach((e) => { const li = el('li', 'log-row'); li.append(el('span', 'log-time', fmtTime(e.ts)), el('span', e.kind === 'joined' ? 'pill pill-ok' : 'pill', e.kind === 'joined' ? 'Joined' : 'Left')); sl.append(li); });
    sess.append(sl);
    const mod = el('section', 'profile-sec'); mod.append(el('h5', '', 'Moderation history'));
    const ml = el('ul', 'logtable compact');
    if (!d.moderation.length) ml.append(empty('Clean record.'));
    d.moderation.forEach((e) => ml.append(logRow(e)));
    mod.append(ml);
    two.append(sess, mod);
    root.append(two);

    if (s.top_kills?.length) {
      const k = el('p', 'muted-note'); k.textContent = `Most killed: ${s.top_kills.map(([n, c]) => `${itemName(n)} ×${c}`).join(', ')}`;
      root.append(k);
    }
    body.replaceChildren(root);
  }

  App.openProfile = (n) => openProfile(n);
  function wire() {
    $('player-search').addEventListener('input', renderTable);
    $$('#player-filters [data-filter]').forEach((b) => b.addEventListener('click', () => {
      filter = b.dataset.filter;
      $$('#player-filters [data-filter]').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      renderTable();
    }));
    $('whitelist-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const name = $('whitelist-name').value.trim();
      if (!/^[A-Za-z0-9_.]{1,16}$/.test(name)) { tell('Enter a valid Minecraft name.', true); return; }
      await withLoading(e.submitter, async () => {
        try { const r = await api(`players/${encodeURIComponent(name)}/action`, { method: 'POST', body: { action: 'whitelist-add' } }); tell(cleanText(r.output || 'Added'), false, { title: 'Whitelist', head: name }); $('whitelist-name').value = ''; refresh(); }
        catch (err) { tell(err.message, true); }
      });
    });
    $('sheet-close').addEventListener('click', closeSheet);
  }

  App.pages.players = { init: wire, show: refresh, openProfile };
  App.on('tick45', () => { if (App.current === 'players') refresh(); });
})();
