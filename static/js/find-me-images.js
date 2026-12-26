(() => {
  const input = document.getElementById('fmiProducts');
  const searchBtn = document.getElementById('fmiSearch');
  const status = document.getElementById('fmiStatus');
  const results = document.getElementById('fmiResults');
  const bulkBar = document.getElementById('fmiBulkBar');
  const bulkCount = document.getElementById('fmiBulkCount');
  const downloadAllBtn = document.getElementById('fmiDownloadAll');
  if (!input || !searchBtn || !status || !results || !bulkBar || !downloadAllBtn) return;

  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || document.querySelector('input[name="csrf_token"]')?.value || '';
  const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const safeImageUrl = value => /^https?:\/\//i.test(String(value || '')) ? String(value) : '';
  const productNames = () => {
    const seen = new Set();
    return input.value.split(/\r?\n/).map(value => value.trim()).filter(value => {
      if (!value) return false;
      const key = value.replace(/\s+/g, ' ').toLocaleLowerCase();
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  };
  const selectedItems = () => {
    const data = results._data || [];
    const output = [];
    data.forEach((item, index) => {
      const card = results.querySelector(`[data-card="${index}"]`);
      const include = card?.querySelector('.fmi-include');
      if (!include?.checked) return;
      const choice = Number(card.querySelector('.fmi-download')?.dataset.choice || 0);
      const match = item.matches?.[choice];
      if (match?.image_url) output.push({product_name: item.product_name, url: match.image_url});
    });
    return output;
  };
  const updateBulkBar = () => {
    const ready = (results._data || []).filter(item => item.matches?.length).length;
    const selected = selectedItems().length;
    bulkBar.hidden = !ready;
    bulkCount.textContent = `${selected} of ${ready} available image${ready === 1 ? '' : 's'} selected`;
    downloadAllBtn.disabled = selected < 1;
    downloadAllBtn.textContent = selected ? `Download ${selected} image${selected === 1 ? '' : 's'} as one ZIP` : 'Select at least one image';
  };
  const renderResults = data => {
    results._data = data;
    results.innerHTML = data.map((item, index) => {
      const best = item.matches?.[0];
      const options = (item.matches || []).map((match, choiceIndex) => {
        const thumb = safeImageUrl(match.thumbnail || match.image_url);
        return `<button type="button" class="fmi-choice ${choiceIndex === 0 ? 'selected' : ''}" data-index="${index}" data-choice="${choiceIndex}" title="Use ${escapeHtml(match.title || `candidate ${choiceIndex + 1}`)}"><img src="${escapeHtml(thumb)}" alt="Candidate ${choiceIndex + 1}" loading="lazy"></button>`;
      }).join('');
      const preview = best ? `
        <div class="fmi-preview">
          <img class="fmi-large" src="${escapeHtml(safeImageUrl(best.thumbnail || best.image_url))}" alt="${escapeHtml(item.product_name)} image candidate" loading="lazy">
          <div class="fmi-preview-details">
            <strong>Top ranked image candidate</strong>
            <small>${item.matched ? `Catalogue match · ${escapeHtml(item.barcode || item.sku || item.product_id || '')}` : 'No catalogue match · searched using your exact words'}</small>
            <small>Source: ${escapeHtml(best.source || 'Image search')}</small>
            <small class="fmi-result-title">${best.title ? `Result title: ${escapeHtml(best.title)}` : 'Result title not supplied by the search source'}</small>
            <small>Match relevance: ${Math.round(Number(best.relevance || 0) * 100)}% based on available result text. This is not an image-identity guarantee.</small>
            <label class="fmi-include-row"><input class="fmi-include" type="checkbox" checked> Include in bulk ZIP</label>
            <button class="admin-action primary-action fmi-download" type="button" data-index="${index}" data-choice="0">Download this image</button>
          </div>
        </div>
        ${item.matches.length > 1 ? `<details class="fmi-alternates"><summary>Compare other image candidates (${item.matches.length - 1})</summary><div class="fmi-choice-row">${options}</div></details>` : ''}` : `<div class="fmi-empty">${escapeHtml(item.error || 'No image candidates found. You can retry this product in a new search.')}</div>`;
      return `<article class="fmi-card" data-card="${index}">
        <div class="fmi-card-top"><div><h3>${escapeHtml(item.product_name)}</h3><p>${escapeHtml(item.requested || '')}</p></div><span class="fmi-number">${index + 1}/${data.length}</span></div>
        ${preview}<div class="fmi-error" aria-live="polite"></div>
      </article>`;
    }).join('');
    updateBulkBar();
  };

  searchBtn.addEventListener('click', async () => {
    const names = productNames();
    if (!names.length) { status.textContent = 'Enter product names first.'; return; }
    if (names.length > 100) { status.textContent = 'Maximum 100 unique product names per batch.'; return; }
    searchBtn.disabled = true;
    searchBtn.textContent = 'Searching…';
    downloadAllBtn.disabled = true;
    bulkBar.hidden = true;
    results._data = [];
    results.innerHTML = '';
    const found = [];
    const chunkSize = 10;
    let errors = 0;
    try {
      for (let start = 0; start < names.length; start += chunkSize) {
        const chunk = names.slice(start, start + chunkSize);
        status.textContent = `Searching products ${start + 1}–${start + chunk.length} of ${names.length}…`;
        const response = await fetch('/control/api/find-me-images/search', {
          method: 'POST', credentials: 'same-origin',
          headers: {'Content-Type':'application/json', 'X-CSRFToken':csrf},
          body: JSON.stringify({products: chunk.join('\n')})
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !data.ok) throw new Error(data.error || `Search batch ${Math.floor(start / chunkSize) + 1} failed.`);
        found.push(...(data.results || []));
        errors += (data.results || []).filter(item => !item.matches?.length).length;
        // Show completed results immediately; no need to wait for all 100 searches.
        renderResults(found.slice());
      }
      const withImages = found.filter(item => item.matches?.length).length;
      status.textContent = `Search complete: ${withImages} of ${found.length} products have image candidates${errors ? `; ${errors} need a retry or a different search phrase` : ''}.`;
    } catch (error) {
      status.textContent = `${error.message} ${found.length} of ${names.length} products were searched; retry the remaining names if needed.`;
      if (found.length) renderResults(found.slice());
    } finally {
      searchBtn.disabled = false;
      searchBtn.textContent = 'Find product images';
      updateBulkBar();
    }
  });

  results.addEventListener('change', event => {
    if (event.target.matches('.fmi-include')) updateBulkBar();
  });

  results.addEventListener('click', async event => {
    const choice = event.target.closest('.fmi-choice');
    if (choice) {
      const card = choice.closest('.fmi-card');
      const index = Number(choice.dataset.index);
      const pick = Number(choice.dataset.choice);
      const item = results._data?.[index];
      const match = item?.matches?.[pick];
      if (!match) return;
      card.querySelectorAll('.fmi-choice').forEach(el => el.classList.toggle('selected', el === choice));
      const preview = card.querySelector('.fmi-large');
      if (preview) preview.src = safeImageUrl(match.thumbnail || match.image_url);
      const dl = card.querySelector('.fmi-download');
      if (dl) dl.dataset.choice = String(pick);
      const source = card.querySelector('.fmi-preview-details');
      if (source) {
        const title = source.querySelector('.fmi-result-title');
        if (title) title.textContent = match.title ? `Result title: ${match.title}` : 'Result title not supplied by the search source';
        const sourceLabel = source.querySelector('small:nth-of-type(2)');
        if (sourceLabel) sourceLabel.textContent = `Source: ${match.source || 'Image search'}`;
      }
      updateBulkBar();
      return;
    }

    const button = event.target.closest('.fmi-download');
    if (!button) return;
    const index = Number(button.dataset.index);
    const pick = Number(button.dataset.choice || 0);
    const item = results._data?.[index];
    const match = item?.matches?.[pick];
    if (!match) return;
    const card = button.closest('.fmi-card');
    const error = card.querySelector('.fmi-error');
    button.disabled = true;
    button.textContent = 'Preparing image…';
    error.textContent = '';
    try {
      const response = await fetch('/control/api/find-me-images/download', {
        method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type':'application/json', 'X-CSRFToken':csrf},
        body: JSON.stringify({url:match.image_url, product_name:item.product_name})
      });
      if (!response.ok) {
        const problem = await response.json().catch(() => ({}));
        throw new Error(problem.error || 'Download failed.');
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = item.product_name.replace(/[^A-Za-z0-9._ -]+/g, '').trim().replace(/\s+/g, '-').slice(0, 100) + '.webp';
      document.body.appendChild(anchor); anchor.click(); anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      button.textContent = 'Downloaded';
    } catch (error) {
      error.textContent = error.message;
      button.textContent = 'Try download again';
    } finally {
      button.disabled = false;
    }
  });

  downloadAllBtn.addEventListener('click', async () => {
    const items = selectedItems();
    if (!items.length) return;
    downloadAllBtn.disabled = true;
    downloadAllBtn.textContent = `Preparing ${items.length} images…`;
    status.textContent = `Validating and packaging up to ${items.length} images. Some unavailable or unsafe sources may be skipped.`;
    try {
      const response = await fetch('/control/api/find-me-images/download-batch', {
        method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type':'application/json', 'X-CSRFToken':csrf},
        body: JSON.stringify({items})
      });
      if (!response.ok) {
        const problem = await response.json().catch(() => ({}));
        throw new Error(problem.error || 'The bulk download could not be prepared.');
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url; anchor.download = 'denmart-product-images.zip';
      document.body.appendChild(anchor); anchor.click(); anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      status.textContent = `ZIP downloaded. Open sources.csv inside it to see which product each image belongs to and where it came from.`;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      updateBulkBar();
    }
  });
})();
