(() => {
  const input = document.getElementById('fmiProducts');
  const searchBtn = document.getElementById('fmiSearch');
  const status = document.getElementById('fmiStatus');
  const results = document.getElementById('fmiResults');
  if (!input || !searchBtn || !results) return;
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || document.querySelector('input[name="csrf_token"]')?.value || '';
  const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  searchBtn.addEventListener('click', async () => {
    const names = input.value.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
    if (!names.length) { status.textContent = 'Enter product names first.'; return; }
    if (names.length > 100) { status.textContent = 'Maximum 100 product names per batch.'; return; }
    searchBtn.disabled = true; status.textContent = `Searching ${names.length} product(s)…`; results.innerHTML = '';
    try {
      const response = await fetch('/control/api/find-me-images/search', {method:'POST', headers:{'Content-Type':'application/json','X-CSRFToken':csrf}, body:JSON.stringify({products:names.join('\n')})});
      const data = await response.json(); if (!response.ok || !data.ok) throw new Error(data.error || 'Search failed.');
      results.innerHTML = data.results.map((item, index) => {
        const best = item.matches?.[0];
        const options = (item.matches || []).map((m, i) => `<button type="button" class="fmi-choice ${i===0?'selected':''}" data-index="${index}" data-choice="${i}" title="Use this image"><img src="${escapeHtml(m.thumbnail || m.image_url)}" alt="Candidate ${i+1}" loading="lazy"></button>`).join('');
        return `<article class="fmi-card" data-card="${index}"><div class="fmi-card-top"><div><h3>${escapeHtml(item.product_name)}</h3><p>${item.matched ? `Catalogue match · ${escapeHtml(item.barcode || item.sku || item.product_id)}` : 'No exact catalogue match · filename uses your entered name'}</p></div><span class="fmi-number">${index+1}/${data.count}</span></div>${best ? `<div class="fmi-preview"><img class="fmi-large" src="${escapeHtml(best.thumbnail || best.image_url)}" alt="${escapeHtml(item.product_name)} image candidate" loading="lazy"><div><strong>Best available match</strong><small>Source: ${escapeHtml(best.source)}</small><small>Verify brand, size and package before download.</small><button class="admin-action primary-action fmi-download" type="button" data-index="${index}" data-choice="0">Download ${escapeHtml(item.product_name)}</button></div></div>${item.matches.length>1?`<details class="fmi-alternates"><summary>Other image candidates (${item.matches.length-1})</summary><div class="fmi-choice-row">${options}</div></details>`:''}` : `<div class="fmi-empty">${escapeHtml(item.error || 'No image candidates found.')}</div>`}<div class="fmi-error" aria-live="polite"></div></article>`;
      }).join('');
      results._data = data.results;
      status.textContent = `Finished: ${data.results.filter(x=>x.matches?.length).length} of ${data.count} products have image candidates.`;
    } catch (error) { status.textContent = error.message; }
    finally { searchBtn.disabled = false; }
  });
  results.addEventListener('click', async event => {
    const choice = event.target.closest('.fmi-choice');
    if (choice) {
      const card = choice.closest('.fmi-card'); const index = Number(choice.dataset.index); const pick = Number(choice.dataset.choice); const item = results._data?.[index]; const match = item?.matches?.[pick];
      if (!match) return;
      card.querySelectorAll('.fmi-choice').forEach(el=>el.classList.toggle('selected',el===choice));
      const preview = card.querySelector('.fmi-large'); if (preview) preview.src = match.thumbnail || match.image_url;
      const dl = card.querySelector('.fmi-download'); if (dl) dl.dataset.choice = String(pick);
      return;
    }
    const button = event.target.closest('.fmi-download'); if (!button) return;
    const index = Number(button.dataset.index), pick = Number(button.dataset.choice || 0); const item = results._data?.[index], match = item?.matches?.[pick];
    if (!match) return;
    const card = button.closest('.fmi-card'), error = card.querySelector('.fmi-error');
    button.disabled = true; button.textContent = 'Downloading…'; error.textContent = '';
    try {
      const response = await fetch('/control/api/find-me-images/download', {method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify({url:match.image_url,product_name:item.product_name})});
      if (!response.ok) { const problem = await response.json().catch(()=>({})); throw new Error(problem.error || 'Download failed.'); }
      const blob = await response.blob(), url = URL.createObjectURL(blob), a = document.createElement('a');
      a.href = url; a.download = item.product_name.replace(/[^A-Za-z0-9._ -]+/g,'').trim().replace(/\s+/g,'-').slice(0,100)+'.jpg'; document.body.appendChild(a); a.click(); a.remove(); setTimeout(()=>URL.revokeObjectURL(url),30000);
      button.textContent = 'Downloaded';
    } catch (err) { error.textContent = err.message; button.textContent = 'Try download again'; }
    finally { button.disabled = false; }
  });
})();
