(() => {
  'use strict';
  const board = document.querySelector('.photo-ad-board');
  const cakeAd = document.querySelector('.cake-only-ad');
  const share = document.getElementById('photoShare');
  const status = document.getElementById('photoShareStatus');
  const fullscreen = document.getElementById('photoFullscreen');
  const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;

  fullscreen?.addEventListener('click', async () => {
    try {
      if (!document.fullscreenElement && document.documentElement.requestFullscreen) {
        await document.documentElement.requestFullscreen();
      } else if (document.fullscreenElement && document.exitFullscreen) {
        await document.exitFullscreen();
      }
    } catch (_) {
      if (status) status.textContent = 'Use your browser full-screen control.';
    }
  });

  share?.addEventListener('click', async () => {
    const url = `${window.location.origin}/advertisement`;
    const data = { title: 'Denmart · Product Promotions', text: 'Cakes for every occasion, plus everyday favourites.', url };
    try {
      if (navigator.share) await navigator.share(data);
      else if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(url);
        if (status) status.textContent = 'Link copied — ready to share.';
      } else if (status) status.textContent = 'Copy the page link to share these promotions.';
    } catch (error) {
      if (error?.name !== 'AbortError' && status) status.textContent = 'Use your browser share menu to share the page.';
    }
  });

  // Gentle pointer parallax gives the cake artwork a 3D feel on desktop without
  // adding a WebGL dependency or interfering with touch scrolling in the shop.
  if (!reduceMotion && window.matchMedia?.('(hover: hover) and (pointer: fine)')?.matches) {
    const target = board || cakeAd;
    target?.addEventListener('pointermove', event => {
      const rect = target.getBoundingClientRect();
      const x = (event.clientX - rect.left) / Math.max(1, rect.width) - .5;
      const y = (event.clientY - rect.top) / Math.max(1, rect.height) - .5;
      target.style.setProperty('--pointer-x', `${(x * 7).toFixed(2)}deg`);
      target.style.setProperty('--pointer-y', `${(y * -5).toFixed(2)}deg`);
    }, { passive: true });
    target?.addEventListener('pointerleave', () => {
      target.style.setProperty('--pointer-x', '0deg');
      target.style.setProperty('--pointer-y', '0deg');
    }, { passive: true });
  }
})();
