(() => {
  'use strict';
  const root = document.querySelector('[data-history-endpoint]');
  if (!root) return;
  const endpoint = root.dataset.historyEndpoint;
  const $ = (selector) => root.querySelector(selector);
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const date = (value) => {
    if (!value) return 'Time not recorded';
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? 'Time not recorded' : new Intl.DateTimeFormat('en-KE', {dateStyle:'medium',timeStyle:'short',timeZone:'Africa/Nairobi'}).format(parsed);
  };
  const money = (value) => 'KES ' + Number(value || 0).toLocaleString('en-KE', {minimumFractionDigits:2,maximumFractionDigits:2});
  const qty = (value) => Number(value || 0).toLocaleString('en-KE', {maximumFractionDigits:3});
  const stateOf = (record) => {
    const status = String(record.status || '').toUpperCase();
    const payment = String(record.payment_status || '').toUpperCase();
    if (['REJECTED','EXPIRED','CANCELLED','VOIDED'].includes(status) || ['REJECTED','EXPIRED','CANCELLED','VOIDED'].includes(payment)) return 'rejected';
    if (status === 'COMPLETED' || payment === 'PAID') return 'completed';
    return 'pending';
  };
  let offset = 0, hasMore = false, busy = false, reloadQueued = false, debounce = null;
  const records = [];
  function render() {
    const list = $('#salesHistoryList');
    const count = $('#historyCount');
    if (!list) return;
    if (!records.length) {
      list.innerHTML = '<div class="history-empty">No transactions match these filters. Try another period or search term.</div>';
    } else {
      list.innerHTML = records.map(record => {
        const state = stateOf(record);
        const status = record.kind === 'ONLINE' ? `${record.payment_status || record.status} · ${record.fulfillment_status || '—'}` : (record.status || '—');
        const buyer = record.buyer_name ? esc(record.buyer_name) : 'Customer not recorded';
        const phone = record.buyer_phone ? esc(record.buyer_phone) : 'Contact not recorded';
        const items = (record.items || []).map(item => `<div class="history-item"><div><strong>${esc(item.name)}</strong><small>${qty(item.quantity)} × ${money(item.unit_price)} each</small></div><b>${money(item.line_total)}</b></div>`).join('') || '<div class="history-empty">No item lines were recorded for this transaction.</div>';
        const payerDifferent = (record.paid_by_name && record.paid_by_name !== record.buyer_name) || (record.paid_by_phone && record.paid_by_phone !== record.buyer_phone);
        const payer = payerDifferent ? `<span>Paid by: ${esc(record.paid_by_name || 'Name not recorded')}${record.paid_by_phone ? ' · ' + esc(record.paid_by_phone) : ''}</span>` : '';
        const facts = [
          record.store_name ? `<span>Store: ${esc(record.store_name)}</span>` : '',
          record.cashier_name ? `<span>Till operator: ${esc(record.cashier_name)}</span>` : '',
          record.payment_method ? `<span>Payment: ${esc(String(record.payment_method).replaceAll('_',' '))}</span>` : '',
          Number(record.delivery_fee || 0) > 0 ? `<span>Delivery: ${money(record.delivery_fee)}</span>` : '',
          Number(record.paid_amount || 0) > 0 ? `<span>Amount paid: ${money(record.paid_amount)}</span>` : '',
          payer,
          record.transaction_code ? `<span>Payment reference: ${esc(record.transaction_code)}</span>` : '',
          record.paid_at ? `<span>Paid at: ${esc(date(record.paid_at))}</span>` : ''
        ].filter(Boolean).join('');
        const receiptLink = record.kind === 'POS' && record.status === 'COMPLETED' ? `<a class="history-receipt-link" href="/control2/receipt/${encodeURIComponent(record.reference)}" target="_blank" rel="noopener">Open receipt</a>` : '';
        return `<article class="history-record"><div class="history-record-head"><div><span class="history-channel">${esc(record.channel || record.kind)}</span><h3>${buyer}</h3><div class="history-meta">${phone}</div></div><span class="history-status ${state}">${esc(String(status).replaceAll('_',' '))}</span></div><div class="history-reference"><b>${esc(record.reference || 'No reference')}</b><span>${esc(date(record.created_at))} · East Africa time</span></div><div class="history-items">${items}</div><div class="history-record-foot"><div class="history-foot-meta">${facts}</div><div class="history-total"><small>Transaction total</small><strong>${money(record.total)}</strong></div></div>${receiptLink}</article>`;
      }).join('');
    }
    if (count) count.textContent = `${records.length} transaction record${records.length === 1 ? '' : 's'} loaded · all stores in this business`;
    const more = $('#loadOlderSales');
    if (more) { more.hidden = !hasMore; more.disabled = busy; more.textContent = busy ? 'Loading…' : 'Load older records'; }
  }
  async function load(reset = false) {
    if (busy) { if (reset) reloadQueued = true; return; }
    if (!navigator.onLine) {
      $('#salesHistoryList').innerHTML = '<div class="history-empty">Sales history needs an internet connection. Reconnect and refresh to search the full business records.</div>';
      return;
    }
    if (reset) { records.length = 0; offset = 0; hasMore = false; }
    busy = true;
    const more = $('#loadOlderSales');
    if (more) { more.hidden = false; more.disabled = true; more.textContent = 'Loading…'; }
    try {
      const params = new URLSearchParams({limit:'50',offset:String(offset),q:($('#historySearch').value || '').trim(),period:$('#historyPeriod').value || '30',status:$('#historyStatus').value || 'all'});
      const response = await fetch(`${endpoint}?${params}`, {credentials:'same-origin',headers:{'Accept':'application/json'}});
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || `Could not load history (${response.status})`);
      records.push(...(data.records || []));
      offset += (data.records || []).length;
      hasMore = Boolean(data.has_more);
      render();
    } catch (error) {
      if (!records.length) $('#salesHistoryList').innerHTML = `<div class="history-empty">${esc(error.message || 'Could not load sales history. Refresh and try again.')}</div>`;
      const count = $('#historyCount');
      if (count) count.textContent = 'History could not be refreshed.';
    } finally {
      busy = false;
      render();
      if (reloadQueued) { reloadQueued = false; load(true); }
    }
  }
  $('#historyRefresh')?.addEventListener('click', () => load(true));
  $('#loadOlderSales')?.addEventListener('click', () => load(false));
  $('#historySearch')?.addEventListener('input', () => { clearTimeout(debounce); debounce = setTimeout(() => load(true), 300); });
  $('#historyPeriod')?.addEventListener('change', () => load(true));
  $('#historyStatus')?.addEventListener('change', () => load(true));
  window.addEventListener('online', () => load(true));
  load(true);
})();
