(() => {
  'use strict';
  if (!location.pathname.startsWith('/control')) return;
  const enableButton = document.getElementById('enableAdminAlerts');
  let audio = null, permissionAsked = false, prior = null, polling = false;
  const values = {payments:0, cash:0};
  const deliveryKey='denmart-admin-delivery-last-seen';
  function setBadges(selector, count) {
    document.querySelectorAll(`[data-notify-count="${selector}"]`).forEach(node => {
      node.textContent = String(count);
      node.hidden = count <= 0;
    });
  }
  function beep() {
    try {
      if (!audio) audio = new (window.AudioContext || window.webkitAudioContext)();
      if (audio.state === 'suspended') audio.resume();
      const oscillator = audio.createOscillator();
      const gain = audio.createGain();
      oscillator.type = 'sine'; oscillator.frequency.value = 880;
      gain.gain.setValueAtTime(0.0001, audio.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.12, audio.currentTime + 0.025);
      gain.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + 0.28);
      oscillator.connect(gain); gain.connect(audio.destination);
      oscillator.start(); oscillator.stop(audio.currentTime + 0.3);
    } catch (_) { /* Sound is optional on unsupported browsers. */ }
  }
  async function poll() {
    if (polling || document.hidden) return;
    polling = true;
    try {
      const response = await fetch('/control/api/notifications', {credentials:'same-origin', cache:'no-store', headers:{'Accept':'application/json'}});
      if (response.ok) {
        const data = await response.json();
        if (data.ok) {
          const p = Number(data.payments || 0), c = Number(data.cash_sales || 0);
          setBadges('payments', p); setBadges('cash', c);
          document.querySelectorAll('[data-notify-dot="operations"]').forEach(node => { node.hidden = p + c <= 0; });
          if (prior !== null && (p > prior.payments || c > prior.cash)) {
            beep();
            if ('Notification' in window && Notification.permission === 'granted') {
              new Notification(`${document.querySelector('meta[name=app-brand-name]')?.content || 'Denmart'} needs your attention`, {body: `${p > prior.payments ? 'Payment approval pending. ' : ''}${c > prior.cash ? 'A POS cash sale awaits approval.' : ''}`.trim(), icon:'/static/pwa/icon.svg', tag:'denmart-admin-approvals'});
            }
          }
          prior = {payments:p, cash:c};
        }
      }

      // The same alert engine watches newly approved online orders from every
      // authorised Control page, not only when the Deliveries page is open.
      {
        let since = localStorage.getItem(deliveryKey);
        if (!since) since = new Date(Date.now() - 24*60*60*1000).toISOString();
        const deliveryResponse = await fetch('/control/deliveries/feed?since='+encodeURIComponent(since),
          {credentials:'same-origin',cache:'no-store',headers:{'Accept':'application/json'}});
        if (deliveryResponse.ok) {
          const deliveryData = await deliveryResponse.json();
          const fresh = Array.isArray(deliveryData.new_orders) ? deliveryData.new_orders : [];
          localStorage.setItem(deliveryKey,new Date().toISOString());
          if (fresh.length) {
            beep();
            const label = `${fresh.length} newly approved online order${fresh.length===1?'':'s'} waiting for delivery.`;
            if ('Notification' in window && Notification.permission === 'granted') {
              new Notification(`${document.querySelector('meta[name=app-brand-name]')?.content || 'Denmart'} · New approved order`, {body:label,icon:'/static/pwa/icon.svg',tag:'denmart-approved-deliveries'});
            }
            if (typeof window.toast === 'function') window.toast(label);
            if (location.pathname.startsWith('/control/deliveries')) {
              window.setTimeout(()=>window.location.reload(),900);
            }
          }
        }
      }
    } catch (_) { /* No noisy failures while temporarily offline. */ }
    finally { polling = false; }
  }
  enableButton?.addEventListener('click', async () => {
    try { if (!audio) audio = new (window.AudioContext || window.webkitAudioContext)(); if (audio.state === 'suspended') await audio.resume(); } catch (_) {}
    if ('Notification' in window && Notification.permission === 'default') {
      try { await Notification.requestPermission(); permissionAsked = true; } catch (_) {}
    }
    beep();
    if (enableButton) { enableButton.textContent = 'Sound alerts enabled'; enableButton.disabled = true; }
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
  poll(); window.setInterval(poll, 20000);
})();
