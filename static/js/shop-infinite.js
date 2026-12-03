(function () {
  'use strict';

  const grid = document.getElementById('liveShopGrid') || document.getElementById('homeProductGrid');
  if (!grid) return;

  const form = document.getElementById('shopLiveSearch') || document.getElementById('homeLiveSearch');
  const params = new URLSearchParams(location.search);
  const storeCode = (form && form.dataset.storeCode) || grid.dataset.storeCode || params.get('store') || '';
  const query = (form && form.querySelector('[name="q"]')?.value) || params.get('q') || '';
  const category = (form && form.querySelector('[name="category"]')?.value) || params.get('category') || '';
  const initialCards = [...grid.querySelectorAll('.product-card')];
  const seen = new Set(initialCards.map(card => String(card.dataset.productId || '')).filter(Boolean));
  let page = initialCards.length ? 1 : 0;
  let loading = false;
  let ended = false;
  let loaded = initialCards.length;
  let observer = null;
  let consecutiveEmptyPages = 0;

  const sentinel = document.getElementById('homeShopLoadMore') || document.getElementById('shopLoadMoreButton') || document.createElement('button');
  sentinel.id = 'shopLoadMore';
  sentinel.className = 'shop-load-more';
  sentinel.type = 'button';
  sentinel.setAttribute('aria-live', 'polite');
  sentinel.setAttribute('aria-controls', grid.id);
  sentinel.textContent = 'Load more products';
  if (!sentinel.isConnected) grid.insertAdjacentElement('afterend', sentinel);

  const money = value => {
    const amount = Number(value);
    return Number.isFinite(amount) && amount > 0
      ? new Intl.NumberFormat('en-KE', { maximumFractionDigits: 2 }).format(amount)
      : '';
  };

  function makeCard(item) {
    const priceValue = Number(item.price);
    const hasPrice = Number.isFinite(priceValue) && priceValue > 0;
    const hasStock = item.in_stock === true || item.can_purchase === true;
    const canAdd = hasPrice && hasStock;
    const name = String(item.name || 'Product');
    const id = String(item.id || '');
    const imageUrl = String(item.image || item.image_url || '');
    const href = String(item.url || item.product_url || (item.slug ? '/product/' + encodeURIComponent(item.slug) : '/shop'));

    const card = document.createElement('article');
    card.className = 'product-card' + (imageUrl ? '' : ' no-product-photo');
    card.dataset.productId = id;
    card.dataset.productName = name;
    card.dataset.productPrice = String(hasPrice ? priceValue : 0);
    card.dataset.productSlug = String(item.slug || '');
    card.dataset.productBrand = String(item.brand || '');
    card.dataset.productCategory = String(item.category_id || '');
    card.dataset.productImage = imageUrl;
    card.dataset.productInStock = canAdd ? 'true' : 'false';
    card.dataset.categoryId = String(item.category_id || '');

    const imageLink = document.createElement('a');
    imageLink.className = 'product-image product-image-clean';
    imageLink.href = href;
    const imageLabel = document.createElement('span');
    imageLabel.className = 'image-unavailable-label';
    imageLabel.textContent = 'Photo being added';
    if (imageUrl) {
      const img = document.createElement('img');
      img.loading = loaded < 8 ? 'eager' : 'lazy';
      img.decoding = 'async';
      img.width = 720;
      img.height = 720;
      img.fetchPriority = loaded < 4 ? 'high' : 'auto';
      img.src = imageUrl;
      img.alt = name;
      img.referrerPolicy = 'no-referrer';
      img.addEventListener('error', () => {
        imageLink.classList.add('image-unavailable');
        img.remove();
      }, { once: true });
      imageLink.append(img, imageLabel);
    } else {
      imageLink.appendChild(imageLabel);
    }

    const info = document.createElement('div');
    info.className = 'product-info';
    const brand = document.createElement('span');
    brand.className = 'product-brand';
    brand.textContent = item.brand || 'Household';
    const title = document.createElement('a');
    title.className = 'product-title';
    title.href = href;
    title.textContent = name;
    info.append(brand, title);

    if (!canAdd) {
      const status = document.createElement('span');
      status.className = 'product-stock-status';
      if (hasPrice) { status.textContent = 'Out of stock'; status.setAttribute('aria-label', status.textContent); info.appendChild(status); }
    }

    const bottom = document.createElement('div');
    bottom.className = 'product-bottom';
    const price = document.createElement('strong');
    price.textContent = hasPrice ? 'KES ' + money(priceValue) : 'Ask for price';
    if (!hasPrice) price.className = 'product-price-on-request';
    let action;
    if (canAdd) {
      action = document.createElement('button'); action.type = 'button'; action.textContent = 'Add';
      action.setAttribute('aria-label', 'Add to basket');
      action.addEventListener('click', () => { if (typeof window.addToCart === 'function') window.addToCart(id, name, priceValue); });
    } else if (!hasPrice) {
      action = document.createElement('a'); action.className = 'product-enquire-button'; action.href = href; action.textContent = 'View';
      action.setAttribute('aria-label', 'View ' + name + ' and ask about its price');
    } else {
      action = document.createElement('button'); action.type = 'button'; action.textContent = 'Unavailable'; action.disabled = true;
      action.setAttribute('aria-label', 'Out of stock'); action.title = 'Currently out of stock';
    }
    bottom.append(price, action);

    const share = document.createElement('details');
    share.className = 'product-share-menu';
    const summary = document.createElement('summary');
    summary.textContent = 'Share';
    summary.setAttribute('aria-label', 'Share ' + name);
    const options = document.createElement('div');
    options.className = 'product-share-options';
    const shareUrl = new URL(href, location.origin).href;
    const copy = document.createElement('button');
    copy.type = 'button';
    copy.textContent = 'Copy link';
    copy.dataset.copyProductLink = shareUrl;
    const makeLink = (label, destination) => {
      const link = document.createElement('a');
      link.textContent = label;
      link.href = destination;
      link.target = '_blank';
      link.rel = 'noopener';
      return link;
    };
    options.append(
      copy,
      makeLink('WhatsApp', 'https://wa.me/?text=' + encodeURIComponent(name + ' ' + shareUrl)),
      makeLink('Facebook', 'https://www.facebook.com/sharer/sharer.php?u=' + encodeURIComponent(shareUrl)),
      makeLink('Telegram', 'https://t.me/share/url?url=' + encodeURIComponent(shareUrl) + '&text=' + encodeURIComponent(name))
    );
    share.append(summary, options);
    bottom.appendChild(share);
    info.appendChild(bottom);
    card.append(imageLink, info);
    return card;
  }

  function stopWatching() {
    if (observer) observer.disconnect();
    window.removeEventListener('scroll', checkNearEnd);
    window.removeEventListener('resize', checkNearEnd);
  }

  function checkNearEnd() {
    if (loading || ended || grid.dataset.liveSearchActive === 'true') return;
    const rect = sentinel.getBoundingClientRect();
    if (rect.top <= window.innerHeight + 900) loadMore();
  }

  async function loadMore() {
    if (loading || ended || grid.dataset.liveSearchActive === 'true') return;
    loading = true;
    sentinel.classList.remove('load-error');
    sentinel.classList.add('loading');
    sentinel.textContent = 'Loading products…';
    sentinel.disabled = true;
    sentinel.setAttribute('aria-busy', 'true');

    try {
      const url = new URL('/shop/api/products', location.origin);
      url.searchParams.set('page', String(page + 1));
      url.searchParams.set('page_size', '60');
      if (query) url.searchParams.set('q', query);
      if (category) url.searchParams.set('category', category);
      if (storeCode) url.searchParams.set('store', storeCode);
      const response = await fetch(url.toString(), {
        credentials: 'same-origin',
        cache: 'no-store',
        headers: { Accept: 'application/json' }
      });
      if (!response.ok) throw new Error('Products could not be loaded. Tap to retry.');
      const data = await response.json();
      if (!data || data.ok === false || !Array.isArray(data.items)) {
        throw new Error((data && data.message) || 'The catalogue response was incomplete. Tap to retry.');
      }
      const items = data.items;
      let added = 0;

      for (const item of items) {
        const id = String(item && item.id || '');
        if (!id || seen.has(id)) continue;
        try {
          const card = makeCard(item);
          const firstTextOnly = grid.querySelector('.product-card.no-product-photo');
          if ((item.image || item.image_url) && firstTextOnly) grid.insertBefore(card, firstTextOnly);
          else grid.appendChild(card);
          seen.add(id);
          added += 1;
          loaded += 1;
        } catch (cardError) {
          console.error('Denmart could not render one catalogue item:', cardError);
        }
      }

      page += 1;
      consecutiveEmptyPages = added ? 0 : consecutiveEmptyPages + 1;
      const total = Number(data.total || 0);
      ended = !data.has_more || items.length === 0 || (total > 0 && loaded >= total);
      if (ended) {
        sentinel.textContent = loaded ? 'You have reached the end of the catalogue.' : 'No products are available for this selection.';
        sentinel.disabled = true;
        stopWatching();
      } else if (!added && consecutiveEmptyPages < 3) {
        sentinel.textContent = 'Checking the next catalogue batch…';
        queueMicrotask(() => { if (!loading && !ended) loadMore(); });
      } else if (!added) {
        sentinel.textContent = 'Catalogue paging paused. Tap to continue.';
        sentinel.disabled = false;
      } else {
        sentinel.textContent = 'Load more products';
        sentinel.disabled = false;
      }

      const count = document.getElementById('homeProductCount');
      if (count && !category && !query) count.textContent = (total > 0 ? loaded.toLocaleString('en-KE') + ' of ' + total.toLocaleString('en-KE') + ' products loaded' : loaded.toLocaleString('en-KE') + ' products loaded');
    } catch (error) {
      sentinel.textContent = error.message || 'Could not load products. Tap to retry.';
      sentinel.disabled = false;
      sentinel.classList.add('load-error');
    } finally {
      loading = false;
      sentinel.classList.remove('loading');
      sentinel.removeAttribute('aria-busy');
      if (!ended) sentinel.disabled = false;
      if (!ended && !observer) checkNearEnd();
    }
  }

  // Keep the server's stable catalogue order. Avoid periodic card shuffling and
  // layout shifts while shoppers scroll through long catalogues.

  if ('IntersectionObserver' in window) {
    observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) loadMore();
    }, { rootMargin: '900px 0px', threshold: 0 });
    observer.observe(sentinel);
  } else {
    window.addEventListener('scroll', checkNearEnd, { passive: true });
    window.addEventListener('resize', checkNearEnd);
  }

  sentinel.addEventListener('click', () => {
    if (!loading && !ended) loadMore();
  });

  // The live-search widget can replace the grid temporarily. When its query is
  // cleared, restart pagination from the first server-rendered batch.
  window.DenmartCatalogueReset = () => {
    seen.clear();
    const currentCards = [...grid.querySelectorAll('.product-card')];
    currentCards.forEach(card => {
      const id = String(card.dataset.productId || '');
      if (id) seen.add(id);
    });
    page = currentCards.length ? 1 : 0;
    loaded = currentCards.length;
    ended = false;
    sentinel.classList.remove('load-error');
    sentinel.textContent = 'Load more products';
        sentinel.disabled = false;
    if (observer) observer.observe(sentinel);
    else checkNearEnd();
  };

    if (!initialCards.length) loadMore();
})();
