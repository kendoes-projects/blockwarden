'use strict';
/* Phone layout: bottom tab bar, "More" sheet, swipe-to-close sheets, tap feedback */
(() => {
  const phone = window.matchMedia('(max-width: 760px)');
  const more = $('more-sheet');

  function openMore() { if (!more.open) { more.showModal(); haptic(); } }
  function closeMore() { if (!more.open) return; more.classList.add('closing'); setTimeout(() => { more.classList.remove('closing'); more.close(); }, 160); }

  // Swipe a bottom sheet down to close it
  function swipeToClose(dlg, handle, close) {
    let y0 = null, dy = 0;
    handle.addEventListener('touchstart', (e) => { if (!phone.matches) return; y0 = e.touches[0].clientY; dy = 0; dlg.style.transition = 'none'; }, { passive: true });
    handle.addEventListener('touchmove', (e) => {
      if (y0 == null) return;
      dy = Math.max(0, e.touches[0].clientY - y0);
      dlg.style.transform = `translateY(${Math.round(dy)}px)`;
    }, { passive: true });
    handle.addEventListener('touchend', () => {
      if (y0 == null) return;
      dlg.style.transition = ''; dlg.style.transform = '';
      if (dy > 80) close();
      y0 = null;
    });
  }

  function syncBadges() {
    const n = App.status?.unseen_crashes || 0;
    $('more-crash-badge').hidden = !n; $('more-crash-badge').textContent = String(n);
    $('tabbar-dot').hidden = !n || !App.can('tab_crashes');
  }
  function syncMoreActive() {
    const inMore = ['performance', 'automation', 'world', 'configs', 'crashes', 'settings'].includes(App.current);
    $('tabbar-more').classList.toggle('active', inMore);
  }

  function wire() {
    $('tabbar-more').addEventListener('click', openMore);
    more.addEventListener('click', (e) => { if (e.target === more) closeMore(); });
    $$('.more-link[href]', more).forEach((a) => a.addEventListener('click', () => closeMore()));
    $('more-theme').addEventListener('click', () => $('theme-toggle').click());
    $('more-style').addEventListener('click', () => { setStylePref(LOOKS[(LOOKS.indexOf(lookPref) + 1) % LOOKS.length]); tell(`Theme: ${LOOK_NAMES[lookPref]}`, false, { title: 'Theme', icon: 'star' }); });
    $('more-logout').addEventListener('click', () => { closeMore(); $('logout').click(); });
    swipeToClose(more, more, closeMore);
    const sheet = $('sheet');
    const head = sheet.querySelector('.sheet-head');
    if (head) swipeToClose(sheet, head, closeSheet);
    $$('.tabbar-link[href]').forEach((a) => a.addEventListener('click', () => haptic()));
    window.addEventListener('hashchange', () => { syncMoreActive(); });
    App.on('status', (s) => { const st = describeState(s); $('top-status').dataset.tone = st.tone; $('top-status-text').textContent = App.online.length && s.running ? `${st.label} · ${App.online.length}` : st.label; syncBadges(); syncMoreActive(); $('more-me').textContent = App.me ? `Signed in as ${App.me.username}` : ''; });
    App.on('theme', () => { const t = $('theme-toggle').title.replace('Appearance: ', ''); const s = $('more-theme').querySelector('span'); if (s) s.textContent = `Appearance: ${t}`; });

    // Hide the tab bar while the on-screen keyboard is up
    document.addEventListener('focusin', (e) => { if (phone.matches && e.target.matches('input:not([type=checkbox]):not([type=radio]), textarea, select')) document.body.classList.add('kb-open'); });
    document.addEventListener('focusout', () => setTimeout(() => { if (!document.activeElement?.matches?.('input, textarea, select')) document.body.classList.remove('kb-open'); }, 50));

    // Tap feedback for buttons on touch screens
    document.addEventListener('click', (e) => { const b = e.target.closest?.('.btn-primary, .btn-danger, .btn-danger-solid, .qa'); if (b) haptic(); }, { passive: true });
  }
  App.pages.mobile = { init: wire };
})();
