(function(){
  const KEY='denmart-cart-v14';
  let liveCart=null, cartWriteVersion=0;
  const read=()=>{let items=[];if(Array.isArray(liveCart))items=liveCart.map(x=>({...x}));else{try{items=JSON.parse(localStorage.getItem(KEY)||'[]')}catch(e){items=[]}}return Array.isArray(items)?items.filter(x=>Number(x?.price)>0&&Number(x?.qty)>0):[]};
  const save=c=>{const snapshot=(c||[]).map(x=>({...x}));liveCart=snapshot;cartWriteVersion++;let localSaved=false;try{localStorage.setItem(KEY,JSON.stringify(snapshot));localSaved=true}catch(_e){}let persistPromise=window.DenmartOffline?.set(KEY,snapshot);Promise.resolve(persistPromise).then(ok=>{if(!ok&&!localSaved)window.DenmartOffline?.showNotice('The basket could not be confirmed in device storage. Keep this page open and reconnect before leaving.','warning',9000)}).catch(()=>{if(!localSaved)window.DenmartOffline?.showNotice('The basket could not be confirmed in device storage. Keep this page open and reconnect before leaving.','warning',9000)});};
  async function hydrateCart(){const started=cartWriteVersion;try{const cached=await window.DenmartOffline?.get(KEY);if(cartWriteVersion!==started){await window.DenmartOffline?.set(KEY,read());return;}if(Array.isArray(cached)){liveCart=cached.map(x=>({...x}));try{localStorage.setItem(KEY,JSON.stringify(liveCart))}catch(_e){}}else{liveCart=read();await window.DenmartOffline?.set(KEY,liveCart);}}catch(_e){}updateCounts();renderCartPage();}
  const publicCatalogueKey=(storeId='',storeCode='')=>`public:catalogue:${storeId||storeCode||'default'}`;
  async function cacheRenderedProducts(){if(!window.DenmartOffline)return;try{const form=document.querySelector('.site-search');const key=publicCatalogueKey(form?.dataset.storeId||'',form?.dataset.storeCode||'');const items=[...document.querySelectorAll('.product-card[data-product-id]')].map(card=>({id:card.dataset.productId,name:card.dataset.productName||'',price:Number(card.dataset.productPrice||0),slug:card.dataset.productSlug||'',brand:card.dataset.productBrand||'',category:card.dataset.productCategory||'',image_url:card.dataset.productImage||'',in_stock:card.dataset.productInStock!=='false'}));if(items.length)await window.DenmartOffline.mergeCatalogue(items,key,12000);}catch(_e){}}
  const money=n=>'KES '+Number(n||0).toFixed(2);
  const escapeHtml=s=>String(s).replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[m]));
  window.addToCart=function(id,name,price){const unitPrice=Number(price);if(!Number.isFinite(unitPrice)||unitPrice<=0){toast('This product cannot be added until its price is confirmed.');return;}const c=read();const i=c.find(x=>x.id===id);if(i)i.qty+=1;else c.push({id,name,price:unitPrice,qty:1});save(c);updateCounts();toast(name+' added');};
  window.updateCounts=function(){document.querySelectorAll('[data-cart-count]').forEach(e=>e.textContent=read().reduce((s,x)=>s+x.qty,0));};
  window.toast=function(msg){let t=document.querySelector('.toast');if(!t){t=document.createElement('div');t.className='toast';document.body.appendChild(t)}t.textContent=msg;t.classList.add('show');clearTimeout(window._toast);window._toast=setTimeout(()=>t.classList.remove('show'),1800)};
  window.renderCartPage=function(){const wrap=document.getElementById('cartPage');if(!wrap)return;const c=read();let total=0;if(!c.length){wrap.innerHTML='<div class="empty-shop"><strong>Your basket is empty.</strong><a href="/shop">Find something to buy →</a></div>';const totalEl=document.getElementById('cartGrandTotal');if(totalEl)totalEl.textContent='0.00';return;}wrap.innerHTML=c.map((x,i)=>{const line=x.price*x.qty;total+=line;return `<article class="cart-row"><div class="cart-row-img"></div><div class="cart-row-main"><strong>${escapeHtml(x.name)}</strong><span>${money(x.price)}</span></div><div class="cart-qty"><button onclick="cartQty(${i},-1)">−</button><b>${x.qty}</b><button onclick="cartQty(${i},1)">+</button></div><strong>${money(line)}</strong><button class="remove" onclick="cartRemove(${i})">×</button></article>`}).join('');const totalEl=document.getElementById('cartGrandTotal');if(totalEl)totalEl.textContent=total.toFixed(2);};
  window.cartQty=function(i,d){const c=read();if(!c[i])return;c[i].qty+=d;if(c[i].qty<=0)c.splice(i,1);save(c);renderCartPage();updateCounts();};
  window.cartRemove=function(i){const c=read();c.splice(i,1);save(c);renderCartPage();updateCounts();};
  const reportClientError=(message,source='',line=0,column=0,code='CLIENT_ERROR')=>{try{const body=JSON.stringify({message:String(message||'Browser error').slice(0,900),source:String(source||'').slice(0,280),line,column,code});const url='/api/client-errors';if(navigator.sendBeacon)navigator.sendBeacon(url,new Blob([body],{type:'application/json'}));else fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body,keepalive:true}).catch(()=>{});}catch(_e){}};
  window.addEventListener('error',event=>reportClientError(event.message,event.filename,event.lineno,event.colno,'WINDOW_ERROR'));
  window.addEventListener('unhandledrejection',event=>{const reason=event.reason;const detail=reason?.message||String(reason||'Unhandled promise rejection');const stack=reason?.stack||reason?.sourceURL||'';reportClientError(detail,stack,reason?.lineNumber||0,reason?.columnNumber||0,'UNHANDLED_REJECTION');});
  const displayMode=window.matchMedia?.('(display-mode: standalone)');
  const isStandalone=()=>!!displayMode?.matches||window.navigator.standalone===true; const isIos=/iphone|ipad|ipod/i.test(navigator.userAgent||'');
  const installPrompt=document.getElementById('pwaInstallPrompt'),installButton=document.getElementById('pwaInstallButton'),installLink=document.getElementById('pwaInstallLink'),installDismiss=document.getElementById('pwaInstallDismiss'); let deferredInstallPrompt=null;
  const hideInstallUi=()=>{if(installPrompt)installPrompt.hidden=true;if(installLink)installLink.hidden=true};
  const syncInstallUi=()=>{if(isStandalone()){document.documentElement.classList.add('pwa-standalone');document.body.classList.add('pwa-standalone');hideInstallUi();return;}if(deferredInstallPrompt){if(installPrompt)installPrompt.hidden=false;if(installLink)installLink.hidden=false;}};
  syncInstallUi();displayMode?.addEventListener?.('change',syncInstallUi);
  // Both Denmart branches run daily from 06:00 until 01:00 the following morning.
  // Use Nairobi time so the status matches local trading hours on every device.
  const updateBranchHours=()=>{const parts=new Intl.DateTimeFormat('en-GB',{timeZone:'Africa/Nairobi',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date()).split(':');const minutes=(Number(parts[0])||0)*60+(Number(parts[1])||0);const open=minutes>=360||minutes<60;document.querySelectorAll('[data-branch-open-status]').forEach(el=>{el.textContent=open?'Open now · closes at 1:00 a.m.':'Closed now · opens at 6:00 a.m.';el.classList.toggle('is-open',open);el.classList.toggle('is-closed',!open);});};
  try{updateBranchHours();window.setInterval(updateBranchHours,60000);}catch(_e){document.querySelectorAll('[data-branch-open-status]').forEach(el=>el.textContent='Open daily · 6:00 a.m. – 1:00 a.m.');}
  window.addEventListener('beforeinstallprompt',e=>{e.preventDefault();deferredInstallPrompt=e;syncInstallUi()}); window.addEventListener('appinstalled',()=>{deferredInstallPrompt=null;hideInstallUi();toast('Denmart Supermarket was installed')});
  const startInstall=async()=>{if(deferredInstallPrompt){deferredInstallPrompt.prompt();const choice=await deferredInstallPrompt.userChoice.catch(()=>({outcome:'dismissed'}));if(choice.outcome==='accepted')hideInstallUi();deferredInstallPrompt=null;return;}if(isIos&&!isStandalone()){toast('On iPhone/iPad: tap Share, then Add to Home Screen');return;}toast('Use your browser menu and choose Install app or Add to Home Screen.')};
  installButton?.addEventListener('click',startInstall);installLink?.addEventListener('click',startInstall);installDismiss?.addEventListener('click',()=>{if(installPrompt)installPrompt.hidden=true;sessionStorage.setItem('denmart-install-dismissed','1')});
  if(isIos&&!isStandalone()&&installPrompt&&!sessionStorage.getItem('denmart-install-dismissed'))setTimeout(()=>{if(!isStandalone()){installPrompt.hidden=false;if(installButton)installButton.textContent='How to install'}},4500);
  // Leave vertical movement to the browser so normal page swiping works in installed mode too.
  // overscroll-behavior-y on the document prevents unwanted pull-to-refresh without cancelling touchmove.
  if('serviceWorker' in navigator)navigator.serviceWorker.ready.then(reg=>reg.update?.().catch(()=>{})).catch(()=>{});
  // Product sharing: native mobile share sheet includes installed social apps;
  // copy-link remains available as a reliable fallback.
  document.addEventListener('click',async event=>{
    const button=event.target.closest('[data-copy-product-link]');
    if(!button)return;
    event.preventDefault();
    const url=button.dataset.copyProductLink||location.href;
    try{if(navigator.clipboard?.writeText){await navigator.clipboard.writeText(url);toast('Product link copied');}
      else{const field=document.createElement('textarea');field.value=url;document.body.appendChild(field);field.select();document.execCommand('copy');field.remove();toast('Product link copied');}}
    catch(_){window.prompt('Copy product link',url);}
    const menu=button.closest('details');if(menu)menu.open=false;
  });
  document.addEventListener('click',async event=>{
    const summary=event.target.closest('.product-share-menu > summary');
    if(!summary||!navigator.share)return;
    const detail=summary.parentElement;
    const copy=detail.querySelector('[data-copy-product-link]');
    if(!copy)return;
    event.preventDefault();
    try{await navigator.share({title:detail.closest('.product-card')?.dataset.productName||'Denmart product',url:copy.dataset.copyProductLink});}
    catch(_){detail.open=true;}
  });
  // Live public-catalogue search. Results are returned by the same ranked search
  // endpoint used by the rest of Denmart; relevance is never reordered by photos.
  const searchForms=[...document.querySelectorAll('.live-search-form')];
  const searchEsc=s=>String(s??'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
  const searchMoney=n=>Number(n||0).toLocaleString('en-KE',{minimumFractionDigits:0,maximumFractionDigits:2});
  const addShareMenu=(container,title,url)=>{
    const details=document.createElement('details');details.className='product-share-menu';
    const summary=document.createElement('summary');summary.textContent='Share ↗';summary.setAttribute('aria-label','Share '+(title||'product'));
    const options=document.createElement('div');options.className='product-share-options';
    const copy=document.createElement('button');copy.type='button';copy.textContent='Copy link';copy.dataset.copyProductLink=new URL(url,location.origin).href;
    const link=(label,href)=>{const a=document.createElement('a');a.textContent=label;a.href=href;a.target='_blank';a.rel='noopener';return a;};
    const absolute=new URL(url,location.origin).href;
    options.append(copy,link('WhatsApp','https://wa.me/?text='+encodeURIComponent((title||'Denmart product')+' '+absolute)),link('Facebook','https://www.facebook.com/sharer/sharer.php?u='+encodeURIComponent(absolute)),link('Telegram','https://t.me/share/url?url='+encodeURIComponent(absolute)+'&text='+encodeURIComponent(title||'Denmart product')));
    details.append(summary,options);container.appendChild(details);
  };
  searchForms.forEach(form=>{
    const input=form.querySelector('input[name="q"]'), dropdown=form.querySelector('.live-search-dropdown');
    if(!input||!dropdown)return;
    let timer=null, requestId=0, controller=null;
    const isShopForm=form.id==='shopLiveSearch';
    const isHomeForm=form.id==='homeLiveSearch';
    const grid=isShopForm?document.getElementById('liveShopGrid'):(isHomeForm?document.getElementById('homeProductGrid'):null);
    const feedback=isShopForm?document.getElementById('liveSearchFeedback'):(isHomeForm?document.getElementById('homeSearchFeedback'):null);
    const originalGrid=grid?grid.innerHTML:'';
    const storeId=form.dataset.storeId||'';
    const storeCode=form.dataset.storeCode||'';
    const categoryId=form.dataset.categoryId||'';
    const hide=()=>{dropdown.hidden=true;dropdown.innerHTML='';};
    const productUrl=item=>'/product/'+encodeURIComponent(item.slug||'')+(storeCode?'?store='+encodeURIComponent(storeCode):'');
    const renderSuggestions=items=>{
      dropdown.innerHTML='';
      dropdown.classList.add('live-search-results');
      if(!items.length){const empty=document.createElement('div');empty.className='live-search-empty';empty.textContent='No matching products. Try another name, brand or barcode.';dropdown.appendChild(empty);dropdown.hidden=false;return;}
      items.slice(0,9).forEach(item=>{
        const price=Number(item.price||0), canAdd=Number.isFinite(price)&&price>0&&item.in_stock===true;
        const option=document.createElement('button');option.type='button';option.className='live-search-option';option.setAttribute('role','option');
        const media=document.createElement('span');media.className='live-search-option-image';
        if(item.image_url){const image=document.createElement('img');image.src=item.image_url;image.alt='';image.loading='lazy';image.referrerPolicy='no-referrer';image.addEventListener('error',()=>media.classList.add('is-empty'),{once:true});media.appendChild(image)}else media.classList.add('is-empty');
        const copy=document.createElement('span');copy.className='live-search-option-copy';
        const title=document.createElement('strong');title.className='live-search-option-name';title.textContent=item.name||'Product';
        const subtitle=document.createElement('small');subtitle.className='live-search-option-brand';subtitle.textContent=item.brand||'Everyday essentials';
        copy.append(title,subtitle);
        const meta=document.createElement('span');meta.className='live-search-option-meta';
        const priceText=document.createElement('strong');priceText.textContent=price>0?'KES '+searchMoney(price):'Price pending';
        const stockText=document.createElement('small');stockText.textContent=canAdd?'Available':'Unavailable';stockText.classList.add(canAdd?'is-available':'is-unavailable');
        meta.append(priceText,stockText);
        option.append(media,copy,meta);
        option.addEventListener('click',()=>{window.location.href=productUrl(item)});
        dropdown.appendChild(option);
      });
      dropdown.hidden=false;
    };
    const renderShopGrid=items=>{
      if(!grid)return;
      grid.dataset.liveSearchActive='true';
      grid.innerHTML='';
      if(!items.length){const empty=document.createElement('div');empty.className='empty-state';empty.innerHTML='<strong>No matching products.</strong><span>Try another product name, brand, SKU or barcode.</span>';grid.appendChild(empty);return;}
      const fragment=document.createDocumentFragment();
      items.forEach(item=>{
        const priceValue=Number(item.price||0),hasPrice=Number.isFinite(priceValue)&&priceValue>0;
        const inStock=hasPrice&&(item.in_stock===true||item.can_purchase===true);
        const href=productUrl(item),article=document.createElement('article');article.className='product-card'+(item.image_url?'':' no-product-photo');
        article.dataset.productId=String(item.id||'');article.dataset.productName=item.name||'';article.dataset.productPrice=String(hasPrice?priceValue:0);article.dataset.productSlug=item.slug||'';article.dataset.productBrand=item.brand||'';article.dataset.productCategory=item.category_id||'';article.dataset.productImage=item.image_url||'';article.dataset.productInStock=inStock?'true':'false';
        const link=document.createElement('a');link.className='product-image product-image-clean';link.href=href;
        const label=document.createElement('span');label.className='image-unavailable-label';label.textContent='Photo being added';
        if(item.image_url){const image=document.createElement('img');image.loading='lazy';image.src=item.image_url;image.alt=item.name||'Product';image.referrerPolicy='no-referrer';image.addEventListener('error',()=>{image.remove();link.classList.add('image-unavailable')},{once:true});link.append(image,label)}else{link.classList.add('image-unavailable');link.appendChild(label)}
        const info=document.createElement('div');info.className='product-info';
        const brand=document.createElement('span');brand.className='product-brand';brand.textContent=item.brand||'Everyday';
        const title=document.createElement('a');title.className='product-title';title.href=href;title.textContent=item.name||'Product';
        info.append(brand,title);
        if(!inStock){const stock=document.createElement('span');stock.className='product-stock-status';stock.textContent=hasPrice?'Out of stock':'Price being verified';info.appendChild(stock)}
        const bottom=document.createElement('div');bottom.className='product-bottom';const price=document.createElement('strong');price.textContent=hasPrice?'KES '+searchMoney(priceValue):'Price being verified';
        const add=document.createElement('button');add.type='button';add.textContent=inStock?'Add':'Unavailable';add.disabled=!inStock;add.setAttribute('aria-label',inStock?'Add '+(item.name||'product')+' to basket':(hasPrice?'Out of stock':'Price being verified'));if(inStock)add.addEventListener('click',()=>window.addToCart(String(item.id),item.name||'Product',priceValue));
        bottom.append(price,add);addShareMenu(bottom,item.name||'Denmart product',href);info.append(bottom);article.append(link,info);fragment.appendChild(article);
      });
      grid.appendChild(fragment);
    };
    const search=async()=>{
      const q=input.value.trim();
      if(q.length<2){
        hide();
        if(grid){
          if(isShopForm&&q===''&&new URLSearchParams(location.search).has('q')){
            const cleanUrl=new URL('/shop',location.origin);
            if(storeCode)cleanUrl.searchParams.set('store',storeCode);
            if(categoryId)cleanUrl.searchParams.set('category',categoryId);
            window.location.assign(cleanUrl.toString());
            return;
          }
          grid.innerHTML=originalGrid;
          delete grid.dataset.liveSearchActive;
          window.DenmartCatalogueReset?.();
        }
        if(feedback){
          feedback.hidden=false;
          feedback.textContent=q.length===1?'Keep typing to search by product, brand, SKU or barcode.':(isShopForm?'Showing the catalogue. Start typing to filter products instantly.':'Showing the full catalogue. Start typing to find a product.');
          if(isHomeForm&&q==='')feedback.hidden=true;
        }
        return;
      }
      const id=++requestId;if(controller)controller.abort();controller=new AbortController();
      dropdown.innerHTML='';const searching=document.createElement('div');searching.className='live-search-empty live-search-loading';searching.textContent='Searching the catalogue…';dropdown.appendChild(searching);dropdown.hidden=false;
      if(feedback){feedback.hidden=false;feedback.textContent='Searching products…';}
      const params=new URLSearchParams({q});if(storeId)params.set('store_id',storeId);else if(storeCode)params.set('store',storeCode);if(categoryId)params.set('category_id',categoryId);
      try{
        const response=await fetch('/api/products/search?'+params.toString(),{credentials:'same-origin',signal:controller.signal,headers:{'Accept':'application/json'}});
        if(!response.ok)throw new Error('Search temporarily unavailable');
        const data=await response.json();if(id!==requestId)return;
        const items=Array.isArray(data.items)?data.items:[];
        const catalogueKey=publicCatalogueKey(storeId,storeCode);try{await window.DenmartOffline?.mergeCatalogue(items.map(x=>({...x,price:Number(x.price||0)})),catalogueKey,12000)}catch(_e){}
        renderSuggestions(items);
        if(grid)renderShopGrid(items);
        if(feedback){feedback.hidden=false;feedback.textContent=items.length?`${items.length} matching products for “${q}”. Select a product to view details.`:`No matches for “${q}”. Try another name, brand or barcode.`;}
      }catch(error){if(error.name==='AbortError')return;if(id!==requestId)return;try{const cached=await window.DenmartOffline?.searchCatalogue(q,publicCatalogueKey(storeId,storeCode),80)||[];const filtered=categoryId?cached.filter(x=>String(x.category||'')===String(categoryId)):cached;if(filtered.length){renderSuggestions(filtered);if(grid)renderShopGrid(filtered);if(feedback){feedback.hidden=false;feedback.textContent='Saved matches on this device. Confirm prices and availability when online.';}return;}}catch(_e){}hide();if(feedback){feedback.hidden=false;feedback.textContent='Search could not connect. Please try again.';}}
    };
    input.addEventListener('input',()=>{clearTimeout(timer);requestId++;if(controller)controller.abort();timer=setTimeout(search,160)});
    input.addEventListener('focus',()=>{if(input.value.trim().length>=2){clearTimeout(timer);timer=setTimeout(search,30)}});
    document.addEventListener('click',event=>{if(!form.contains(event.target))hide()});
    input.addEventListener('keydown',event=>{if(event.key==='Escape')hide();if(event.key==='ArrowDown'){const first=dropdown.querySelector('button');if(first){event.preventDefault();first.focus()}}});
    if(input.value.trim().length>=2)search();
  });

  // Keyboard-wedge scanners (USB/Bluetooth, 1D or 2D) type into ordinary inputs.
  // Prevent their common Enter suffix from accidentally submitting the whole form.
  document.querySelectorAll('input[name="barcode"]').forEach(input=>{
    input.setAttribute('autocomplete','off');input.setAttribute('spellcheck','false');
    input.addEventListener('keydown',event=>{
      if(event.key==='Enter'){event.preventDefault();input.classList.add('scanner-captured');input.dispatchEvent(new Event('change',{bubbles:true}));}
    });
    input.addEventListener('input',()=>{input.classList.remove('scanner-captured');input.dataset.lastBarcodeInput=String(Date.now())});
  });
  // A swipe that begins on a product card is a scroll gesture, not a product click.
  const productGesture=new WeakMap();
  document.addEventListener('pointerdown',event=>{
    const link=event.target.closest('.product-card a');
    if(link&&event.pointerType!=='mouse')productGesture.set(link,{x:event.clientX,y:event.clientY,moved:false});
  },true);
  document.addEventListener('pointermove',event=>{
    const link=event.target.closest('.product-card a');
    const start=link&&productGesture.get(link);
    if(start&&Math.hypot(event.clientX-start.x,event.clientY-start.y)>12)start.moved=true;
  },true);
  document.addEventListener('click',event=>{
    const link=event.target.closest('.product-card a');
    const start=link&&productGesture.get(link);
    if(start&&start.moved){event.preventDefault();event.stopPropagation();productGesture.delete(link);}
  },true);

  // Compact mobile department drawer sits immediately below the brand header.
  document.querySelectorAll('[data-mobile-department-menu]').forEach(menu=>{
    const toggle=menu.querySelector('.mobile-department-toggle');
    const panel=menu.querySelector('.mobile-department-panel');
    const close=menu.querySelector('.mobile-department-close');
    const setOpen=open=>{if(!panel||!toggle)return;panel.hidden=!open;toggle.setAttribute('aria-expanded',open?'true':'false');};
    toggle?.addEventListener('click',()=>setOpen(panel.hidden));
    close?.addEventListener('click',()=>setOpen(false));
    document.addEventListener('click',event=>{if(!menu.contains(event.target))setOpen(false);});
    document.addEventListener('keydown',event=>{if(event.key==='Escape')setOpen(false);});
  });

  // A deliberate refresh returns shoppers to the top instead of restoring a
  // confusing mid-card position after a long infinite-scroll session.
  try{
    const navigation=performance.getEntriesByType('navigation')[0];
    if(navigation?.type==='reload'){
      history.scrollRestoration='manual';
      requestAnimationFrame(()=>requestAnimationFrame(()=>window.scrollTo(0,0)));
    }
  }catch(_e){}

  updateCounts();renderCartPage();cacheRenderedProducts();hydrateCart();if(!location.pathname.startsWith('/control')&&!location.pathname.startsWith('/merchant')&&'serviceWorker' in navigator)navigator.serviceWorker.register('/shop/sw.js',{scope:'/'}).catch(()=>{});
})();
function shareDenmartShop(){const data={title:'Denmart Online Shop',text:'Browse Denmart online',url:window.location.origin+'/shop'};if(navigator.share){navigator.share(data).catch(()=>{});return;}if(navigator.clipboard)navigator.clipboard.writeText(data.url).then(()=>alert('Denmart shop link copied.')).catch(()=>{});}
