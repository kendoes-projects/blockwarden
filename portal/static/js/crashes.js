'use strict';
/* Crash analyser: list of detected problems with a plain-English diagnosis */
(() => {
  let selected = null;
  const SRC = { report: 'Crash report', stop: 'Unexpected stop', log: 'Found in log', manual: 'Manual check' };

  async function loadList() {
    let d;
    try { d = await api('crashes'); } catch (err) { $('crash-list').replaceChildren(empty(err.message)); return; }
    const ul = $('crash-list'); ul.replaceChildren();
    if (!d.crashes.length) ul.append(empty('No crashes detected. Nice.'));
    d.crashes.forEach((c) => {
      const li = el('li', `crash-item${c.seen ? '' : ' unseen'}${selected === c.id ? ' active' : ''}`); li.tabIndex = 0;
      li.append(el('strong', '', c.title || 'Problem'), el('span', '', `${SRC[c.source] || c.source} · ${fmtTime(c.ts)}`));
      if (c.suspects?.length) li.append(el('small', '', `Suspects: ${c.suspects.join(', ')}`));
      const open = () => openCrash(c.id);
      li.addEventListener('click', open); li.addEventListener('keydown', (e) => { if (e.key === 'Enter') open(); });
      ul.append(li);
    });
    if (!selected && d.crashes.length) openCrash(d.crashes[0].id);
  }

  async function openCrash(id) {
    selected = id;
    $$('.crash-item').forEach((n, i) => n.classList.toggle('active', false));
    const box = $('crash-detail');
    box.replaceChildren(el('div', 'empty', 'Loading diagnosis…'));
    let c;
    try { c = await api(`crashes/${id}`); } catch (err) { box.replaceChildren(el('div', 'empty', err.message)); return; }
    api(`crashes/${id}/seen`, { method: 'POST' }).then(() => { refreshStatus(); loadListQuiet(); }).catch(() => {});
    const head = el('header', 'card-head');
    const h = el('div'); h.append(el('h2', '', c.title), el('p', '', `${SRC[c.source] || c.source} · ${fmtDate(c.ts, true)}${c.file && c.source === 'report' ? ' · ' + c.file : ''}`));
    head.append(h);
    const body = el('div', 'pad crash-body');
    if (c.description) body.append(el('p', 'crash-desc', c.description));
    const hints = el('ul', 'hints'); (c.hints || []).forEach((t) => { const li = el('li'); li.append(icon('info'), el('span', '', t)); hints.append(li); });
    body.append(el('h5', '', 'What to do'), hints);
    if (c.suspected_mods?.length) {
      body.append(el('h5', '', 'Suspected mods'));
      const ul = el('ul', 'plan-list');
      c.suspected_mods.forEach((m) => {
        const li = el('li');
        li.append(el('strong', '', m.name), el('span', `pill ${m.confidence === 'high' ? 'pill-bad' : m.confidence === 'medium' ? 'pill-warn' : 'pill-dim'}`, `${m.confidence} confidence`));
        if (m.file) li.append(el('small', 'muted-note', m.file));
        ul.append(li);
      });
      body.append(ul);
    }
    if (c.missing_deps?.length) {
      body.append(el('h5', '', 'Missing dependencies'));
      const ul = el('ul', 'plan-list');
      c.missing_deps.forEach((d) => { const li = el('li'); li.append(el('strong', '', d.needs), el('span', '', ` needed by ${d.requested_by}${d.range ? ' · version ' + d.range : ''}`));
        const b = btn('Find on Modrinth', 'btn btn-secondary btn-sm', () => { location.hash = '#mods'; setTimeout(() => { $$('[data-tab="browse"]')[0]?.click(); $('mr-query').value = d.needs; $('mr-query').dispatchEvent(new Event('input')); }, 100); });
        li.append(b); ul.append(li); });
      body.append(ul);
    }
    for (const [key, label] of [['duplicates', 'Duplicate mods'], ['mixin_failures', 'Mixin failures']]) {
      if (c[key]?.length) { body.append(el('h5', '', label)); const ul = el('ul', 'plan-list'); c[key].forEach((x) => ul.append(el('li', '', Object.values(x).filter(Boolean).join(' · ')))); body.append(ul); }
    }
    if (c.client_only?.length) body.append(el('p', 'field-error', `Client-only mods on the server: ${c.client_only.join(', ')}`));
    if (c.memory) body.append(el('p', 'field-error', c.memory));
    if (c.java) body.append(el('p', 'field-error', c.java));
    if (c.exception) { body.append(el('h5', '', 'Error')); body.append(el('code', 'crash-exc', c.exception)); }
    if (c.excerpt) {
      body.append(el('h5', '', 'Relevant log lines'));
      const pre = el('pre', 'terminal crash-pre', c.excerpt); body.append(pre);
      body.append(btn('Copy for a bug report', 'btn btn-secondary btn-sm', async () => tell((await copyText(`${c.title}\n${c.exception || ''}\n\n${c.excerpt}`)) ? 'Copied.' : 'Copy failed.', false, { title: 'Crash', icon: 'copy' }), 'copy'));
    }
    box.replaceChildren(head, body);
    $$('.crash-item').forEach((n) => n.classList.remove('active'));
  }
  async function loadListQuiet() { const s = selected; await loadList(); selected = s; }

  function wire() {
    $('analyze-now').addEventListener('click', async (e) => {
      await withLoading(e.currentTarget, async () => {
        try { const a = await api('crashes/analyze', { method: 'POST' }); await loadList(); if (a.id) openCrash(a.id); }
        catch (err) { tell(err.message, true); }
      });
    });
  }
  App.pages.crashes = { init: wire, show() { selected = null; loadList(); $('crash-banner').hidden = true; } };
})();
