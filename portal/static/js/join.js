'use strict';
/* Public "ask to join" page. No sign-in; the server rate-limits and checks the name with Mojang. */
(() => {
  const $ = (id) => document.getElementById(id);
  $('logo').addEventListener('error', () => { $('logo').src = '/static/icon.png'; }, { once: true });
  fetch('/api/join/info').then((r) => r.json()).then((d) => {
    $('server').textContent = d.server || 'the server';
    document.title = `Ask to join ${d.server || ''}`.trim();
    if (!d.enabled) { $('message').textContent = 'Join requests are closed right now. Ask a staff member for an invite.'; return; }
    $('message').textContent = d.message || 'Tell us who you are.';
    $('code-row').hidden = !d.needs_code; $('code').required = !!d.needs_code;
    $('form').hidden = false; $('name').focus();
  }).catch(() => { $('message').textContent = 'Couldn\'t load this page. Try again in a moment.'; });

  $('form').addEventListener('submit', async (e) => {
    e.preventDefault(); $('error').textContent = ''; $('send').disabled = true;
    try {
      const r = await fetch('/api/join', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: $('name').value.trim(), note: $('note').value, contact: $('contact').value, code: $('code').value.trim() }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw Error(typeof d.detail === 'string' ? d.detail : 'Something went wrong. Try again.');
      $('form').hidden = true; $('done').hidden = false; $('done').textContent = d.message;
    } catch (err) { $('error').textContent = err.message; }
    finally { $('send').disabled = false; }
  });
})();
