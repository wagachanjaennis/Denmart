(function () {
  'use strict';

  const grid = document.getElementById('liveShopGrid') || document.getElementById('homeProductGrid');
  if (!grid) return;

  const form = document.getElementById('shopLiveSearch');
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

  const sentinel = document.getElementById('homeShopLoadMore') || document.createElement('div');
  sentinel.id = 'shopLoadMore';
  sentinel.className = 'shop-load-more';
  sentinel.setAttribute('role', 'status');
  sentinel.setAttribute('aria-live', 'polite');
  sentinel.textContent = 'Scroll to keep exploring the catalogue.';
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
    const hasStock = item.in_stock === true;
    const canAdd = hasPrice && hasStock;
    const name = String(item.name || 'Product');
    const id = String(item.id || '');
    const imageUrl = String(item.image || '');
    const href = String(item.url || '/shop');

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
      status.textContent = hasPrice ? 'Out of stock' : 'Price being verified';
      status.setAttribute('aria-label', status.textContent);
      info.appendChild(status);
    }

    const bottom = document.createElement('div');
    bottom.className = 'product-bottom';
    const price = document.createElement('strong');
    price.textContent = hasPrice ? 'KES ' + money(priceValue) : 'Price being verified';
    const add = document.createElement('button');
    add.type = 'button';
    add.textContent = canAdd ? 'Add' : 'Unavailable';
    add.disabled = !canAdd;
    add.setAttribute('aria-label', canAdd ? 'Add to basket' : (hasPrice ? 'Out of stock' : 'Price being verified'));
    if (!canAdd) add.title = hasPrice ? 'Currently out of stock' : 'Price is being verified';
    else add.addEventListener('click', () => {
      if (typeof window.addToCart === 'function') window.addToCart(id, name, priceValue);
    });
    bottom.append(price, add);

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
    sentinel.textContent = 'Loading more products…';

    try {
      const url = new URL('/shop/api/products', location.origin);
      url.searchParams.set('page', String(page + 1));
      if (query) url.searchParams.set('q', query);
      if (category) url.searchParams.set('category', category);
      if (storeCode) url.searchParams.set('store', storeCode);
      const response = await fetch(url.toString(), {
        credentials: 'same-origin',
        cache: 'no-store',
        headers: { Accept: 'application/json' }
      });
      if (!response.ok) throw new Error('Products could not be loaded. Tap here to retry.');
      const data = await response.json();
      const items = Array.isArray(data.items) ? data.items : [];
      let added = 0;

      for (const item of items) {
        const id = String(item && item.id || '');
        if (!id || seen.has(id)) continue;
        try {
          const card = makeCard(item);
          const firstTextOnly = grid.querySelector('.product-card.no-product-photo');
          if (item.image && firstTextOnly) grid.insertBefore(card, firstTextOnly);
          else grid.appendChild(card);
          seen.add(id);
          added += 1;
          loaded += 1;
        } catch (cardError) {
          console.error('Denmart could not render one catalogue item:', cardError);
        }
      }

      page += 1;
      const total = Number(data.total || 0);
      ended = !data.has_more || items.length === 0 || (total > 0 && loaded >= total);
      if (ended) {
        sentinel.textContent = loaded ? 'You have reached the end of this catalogue.' : 'No products are available for this selection.';
        stopWatching();
      } else if (!added) {
        sentinel.textContent = 'Finding more products…';
        queueMicrotask(() => { if (!loading && !ended) loadMore(); });
      } else {
        sentinel.textContent = 'Scroll to keep exploring the catalogue.';
      }

      const count = document.getElementById('homeProductCount');
      if (count && !category && !query) count.textContent = (total > 0 ? loaded.toLocaleString('en-KE') + ' of ' + total.toLocaleString('en-KE') + ' products loaded' : loaded.toLocaleString('en-KE') + ' products loaded');
    } catch (error) {
      sentinel.textContent = error.message || 'Could not load more products. Tap here to retry.';
      sentinel.classList.add('load-error');
    } finally {
      loading = false;
      sentinel.classList.remove('loading');
      if (!ended && !observer) checkNearEnd();
    }
  }

  // A quiet photo-only rotation is deliberately disabled when a shopper is
  // searching, using reduced motion, or the list is still small.
  function shufflePhotoCards() {
    if (grid.dataset.liveSearchActive === 'true') return;
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const photoCards = [...grid.querySelectorAll('.product-card:not(.no-product-photo)')]
      .filter(card => card.querySelector('.product-image img'));
    if (photoCards.length < 8) return;
    const before = new Map(photoCards.map(card => [card, card.getBoundingClientRect()]));
    for (let i = photoCards.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [photoCards[i], photoCards[j]] = [photoCards[j], photoCards[i]];
    }
    const fragment = document.createDocumentFragment();
    photoCards.forEach(card => fragment.appendChild(card));
    const firstTextOnly = grid.querySelector('.product-card.no-product-photo');
    if (firstTextOnly) grid.insertBefore(fragment, firstTextOnly);
    else grid.appendChild(fragment);
    photoCards.forEach(card => {
      const oldBox = before.get(card);
      const newBox = card.getBoundingClientRect();
      if (!oldBox || !card.animate) return;
      const dx = oldBox.left - newBox.left;
      const dy = oldBox.top - newBox.top;
      if (Math.abs(dx) + Math.abs(dy) < 2) return;
      card.animate(
        [{ transform: `translate(${dx}px, ${dy}px)` }, { transform: 'translate(0, 0)' }],
        { duration: 760, easing: 'cubic-bezier(.2,.75,.25,1)' }
      );
    });
  }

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
    sentinel.textContent = 'Scroll to keep exploring the catalogue.';
    if (observer) observer.observe(sentinel);
    else checkNearEnd();
  };

  window.setTimeout(shufflePhotoCards, 65000);
  window.setInterval(shufflePhotoCards, 150000);
  if (!initialCards.length) loadMore();
})();
