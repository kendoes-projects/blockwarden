'use strict';
/* Start-up: sign-in, wiring shared controls, timers */
(() => {
  const ROLE_NAMES = { viewer: 'Viewer', moderator: 'Moderator', admin: 'Admin', owner: 'Owner' };

  async function enter(known) {
    const me = known || await api('me');
    App.me = me;
    if (me.current && me.current !== load(SERVER_KEY)) rememberServer(me.current);
    document.body.classList.toggle('no-server', !me.server);
    document.body.classList.toggle('many-servers', (me.servers || []).length > 1);
    if (me.panel_unavailable) tell("This server's panel is still starting. Give it a few seconds, then refresh.", true);
    showApp();
    $$('.server-name').forEach((n) => { n.textContent = me.server_name; });
    const srv = me.server || {};
    $('meta-version').textContent = `${srv.loader_label || 'Minecraft'} ${srv.loader_version || ''} · Minecraft ${srv.mc_version || '?'}`.replace('  ', ' ');
    $('meta-port').textContent = me.public_address || (me.game_port ? `Port ${me.game_port}` : 'Address');
    const addons = cap(addonNoun());
    PAGE_TITLES.mods = addons;
    $$('.addon-label').forEach((n) => { n.textContent = addons; });
    $('mods-installed-title').textContent = `Installed ${addonNoun()}`;
    const navMods = document.querySelector('[data-nav="mods"]'); if (navMods && !srv.addons) navMods.hidden = true;
    $('footer-app').textContent = `Blockwarden ${me.app?.version || ''}`.trim();
    $('me-avatar').querySelector('.head')?.remove(); $('me-avatar').prepend(playerHead(me.username));   // their Minecraft face if the name matches a player
    $('me-name').textContent = me.username; $('me-role').textContent = ROLE_NAMES[me.role] || me.role;
    $('footer-role').textContent = `${me.username} · ${ROLE_NAMES[me.role] || me.role}`;
    applyPerms();
    route();                       // show the page straight away; live status fills in a moment later
    refreshStatus();
  }

  function wire() {
    applyTheme();
    loadLogo();
    applyStyle();
    $('look-pick').addEventListener('change', (e) => setStylePref(e.target.value));
    $('theme-toggle').addEventListener('click', () => { setThemePref(THEME_PREFS[(THEME_PREFS.indexOf(themePref) + 1) % 3]); tell(`Day or night: ${THEME_NAMES[themePref]}`, false, { title: 'Theme', icon: THEME_ICONS[themePref] }); });
    $('login-form').addEventListener('submit', async (e) => {
      e.preventDefault(); $('login-error').textContent = '';
      await withLoading($('login-submit'), async () => {
        try { await api('login', { method: 'POST', body: { username: $('login-user').value.trim(), password: $('password').value } }); $('password').value = ''; await enter(); }
        catch (err) { $('login-error').textContent = err.message; }
      });
    });
    $('setup-form').addEventListener('submit', async (e) => {
      e.preventDefault(); $('setup-error').textContent = '';
      if ($('setup-pass').value !== $('setup-pass2').value) { $('setup-error').textContent = "The two passwords don't match."; return; }
      await withLoading($('setup-submit'), async () => {
        try {
          await api('setup', { method: 'POST', body: { code: $('setup-code').value.trim(), username: $('setup-user').value.trim(), password: $('setup-pass').value } });
          $('setup-pass').value = $('setup-pass2').value = '';
          await enter();
        } catch (err) {
          $('setup-error').textContent = err.message;
          if (/already exists/.test(err.message)) showLogin();
        }
      });
    });
    $('logout').addEventListener('click', async () => { try { await api('logout', { method: 'POST' }); } catch {} location.hash = ''; showLogin(); });
    ['start', 'stop', 'restart'].forEach((a) => $(`${a}-btn`).addEventListener('click', () => serverAction(a)));
    $('refresh-all').addEventListener('click', async (e) => { await withLoading(e.currentTarget, refreshStatus); App.pages[App.current]?.show?.(false); });
    $('copy-address').addEventListener('click', async () => {
      const addr = `${location.hostname}:${App.me?.game_port || ''}`;
      tell((await copyText(addr)) ? `Copied ${addr}. Paste it into Minecraft's Add Server screen.` : `Server address: ${addr}`, false, { title: 'Server address', icon: 'copy' });
    });
    $$('[data-goto]').forEach((b) => b.addEventListener('click', () => { location.hash = `#${b.dataset.goto}`; }));
    $('sheet').addEventListener('click', (e) => { if (e.target === $('sheet')) closeSheet(); });
    Object.values(App.pages).forEach((p) => p.init?.());
  }

  // Shared timers (pages subscribe to the ones they need)
  let n = 0;
  setInterval(() => {
    if (!App.me) return;
    n += 1;
    App.emit('tick5'); updateSync();
    if (n % 2 === 0) refreshStatus();                 // 10s
    if (n % 6 === 0) App.emit('tick30');
    if (n % 9 === 0) App.emit('tick45');
    if (n % 120 === 0) App.emit('tick600');
  }, 5000);
  setInterval(() => { if (App.me) App.emit('tick8'); }, 8000);

  wire();
  api('auth').then((a) => (a.authenticated ? enter(a.me) : showLogin(!!a.setup))).catch(() => showLogin());
})();
