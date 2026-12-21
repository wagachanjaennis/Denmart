(function(){
  'use strict';
  const $=id=>document.getElementById(id);
  const canvas=$('adCanvas');
  if(!canvas)return;
  const safeParse=id=>{try{return JSON.parse($(id)?.textContent||'{}');}catch(_){return {};}};
  const clone=x=>JSON.parse(JSON.stringify(x));
  const initial=safeParse('initialAdCampaign');
  const published=safeParse('initialAdPublished');
  const advertZone = String(safeParse('advertZone') || 'main');
  const withZone = (path) => path + (path.includes('?') ? '&' : '?') + 'zone=' + encodeURIComponent(advertZone);
  async function warmPublishedAdvert() {
    if (!('serviceWorker' in navigator)) return false;
    try {
      const registration = await navigator.serviceWorker.ready;
      const worker = registration.active || navigator.serviceWorker.controller;
      if (!worker) return false;
      return await new Promise((resolve) => {
        const channel = new MessageChannel();
        const timeout = setTimeout(() => resolve(false), 10000);
        channel.port1.onmessage = (event) => { clearTimeout(timeout); resolve(!!(event.data && event.data.ok)); };
        worker.postMessage({ type: 'DENMART_CACHE_ADVERT', zone: advertZone }, [channel.port2]);
      });
    } catch (_) { return false; }
  }
  let scheduledIds=new Set();try{scheduledIds=new Set(JSON.parse($('initialAdScheduled')?.textContent||'[]').map(String));}catch(_){}
  let liveCampaign=clone(published);
  const templates={
    welcome:{name:'Welcome to Denmart Online',theme:'sunrise',ticker:'WELCOME TO DENMART • EVERYDAY ESSENTIALS • SHOP ONLINE • DENMART.CO.KE',website:'denmart.co.ke',show_qr:true,slides:[
      {headline:'WELCOME TO DENMART ONLINE',body:'Everyday essentials. A simpler way to shop.',cta:'VISIT DENMART.CO.KE',image_url:'',show_qr:true,duration:6},
      {headline:'THE THINGS YOUR HOME NEEDS',body:'Discover groceries, laundry care, bathing essentials and everyday favourites in one convenient place.',cta:'YOUR EVERYDAY STORE, ONLINE',image_url:'',show_qr:false,duration:6},
      {headline:"DISCOVER DENMART ONLINE",body:'Discover everyday essentials and shop with Denmart online.',cta:'SHOP DENMART ONLINE',image_url:'',show_qr:true,duration:7}]},
    school:{name:'Back to School with Denmart',theme:'sunrise',ticker:'BACK TO SCHOOL • MAKE THE NEXT SCHOOL DAY EASIER • DENMART.CO.KE',website:'denmart.co.ke',show_qr:true,slides:[
      {headline:'READY FOR THE NEXT SCHOOL DAY?',body:'Make the school routine easier with everyday family essentials.',cta:'GET SCHOOL-READY WITH DENMART',image_url:'',show_qr:true,duration:6},
      {headline:'THE LITTLE THINGS MATTER',body:'From lunchbox favourites to the household basics families reach for all week.',cta:'EXPLORE EVERYDAY ESSENTIALS',image_url:'',show_qr:true,duration:6},
      {headline:'LESS LAST-MINUTE RUSH',body:'Plan ahead, make your list and shop with Denmart online.',cta:'SCAN TO VISIT DENMART.CO.KE',image_url:'',show_qr:true,duration:6}]},
    laundry:{name:'Fresh Home, Fresh Start',theme:'sunrise',ticker:'HOME CARE • LAUNDRY • BATHING ESSENTIALS • DENMART.CO.KE',website:'denmart.co.ke',show_qr:true,slides:[
      {headline:'MAKE LAUNDRY A LITTLE LIGHTER',body:'Bring home the everyday care your household reaches for.',cta:'SHOP HOME & LAUNDRY ESSENTIALS',image_url:'',show_qr:true,duration:6},
      {headline:'A FRESH FEELING STARTS AT HOME',body:'Explore cleaning, washing and bathing essentials in one convenient shop.',cta:'YOUR HOME-CARE LIST STARTS HERE',image_url:'',show_qr:false,duration:6},
      {headline:'YOUR ROUTINE. YOUR DENMART.',body:'Find the essentials that help keep every day moving.',cta:'VISIT DENMART.CO.KE',image_url:'',show_qr:true,duration:6}]},
    christmas:{name:'Festive Season with Denmart',theme:'sunrise',ticker:'THE FESTIVE SEASON • LITTLE MOMENTS, BIG MEMORIES • DENMART.CO.KE',website:'denmart.co.ke',show_qr:true,slides:[
      {headline:'MAKE EVERY MOMENT FEEL LIKE HOME',body:'Get ready for the season with everyday essentials for the people you love.',cta:'YOUR FESTIVE SHOPPING STARTS HERE',image_url:'',show_qr:true,duration:6},
      {headline:'A LITTLE MORE JOY IN EVERY DAY',body:'Prepare the pantry, freshen the home and get your gathering list ready.',cta:'PLAN YOUR FESTIVE ESSENTIALS',image_url:'',show_qr:false,duration:6},
      {headline:'CELEBRATE THE DENMART WAY',body:'Good moments begin with the things that bring us together.',cta:'SCAN TO VISIT DENMART.CO.KE',image_url:'',show_qr:true,duration:6}]},
    essentials:{name:'Everyday Essentials, Made Easier',theme:'sunrise',ticker:'GROCERIES • HOME CARE • PERSONAL CARE • DENMART.CO.KE',website:'denmart.co.ke',show_qr:true,slides:[
      {headline:'EVERYDAY ESSENTIALS. MADE EASIER.',body:'One convenient place for the things that keep home and family moving.',cta:'DISCOVER DENMART ONLINE',image_url:'',show_qr:true,duration:6},
      {headline:'FROM PANTRY TO PERSONAL CARE',body:'Build your list around the products your household uses every day.',cta:'MAKE YOUR NEXT SHOPPING LIST',image_url:'',show_qr:false,duration:6},
      {headline:'YOUR EVERYDAY STORE IS HERE',body:'Simple browsing. Clear choices. Denmart online.',cta:'VISIT DENMART.CO.KE',image_url:'',show_qr:true,duration:6}]},
    promotion:{name:'Featured Offer from Denmart',theme:'sunrise',ticker:'FEATURED OFFER • VERIFY PRICE AND DATES BEFORE PUBLISHING • DENMART.CO.KE',website:'denmart.co.ke',show_qr:true,slides:[
      {headline:'A LITTLE SOMETHING FOR YOUR SHOPPING LIST',body:'Add your verified product or offer details here. Keep the price, dates and conditions accurate.',cta:'SEE DETAILS AT DENMART.CO.KE',image_url:'',show_qr:true,duration:6},
      {headline:'YOUR FAVOURITES, FRONT AND CENTRE',body:'Upload the real product photo and make the benefit clear in one simple sentence.',cta:'EXPLORE DENMART ONLINE',image_url:'',show_qr:true,duration:6}]}
  };
  let state=clone(initial&&initial.slides?initial:templates.welcome);
  let currentId=state.id||'denmart-welcome-2026';
  const status=$('studioStatus');
  const token=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const themeSet=['sunrise'];
  let exportAudioContext=null, exportMediaElementSource=null, exportAudioDestination=null;
  async function attachOriginalVideoAudio(stream){
    const video=$('adUploadedVideo');
    if(!stream||!video||!state.media_asset_id)return;
    try{
      const AudioContextClass=window.AudioContext||window.webkitAudioContext;
      if(!AudioContextClass)return;
      if(!exportAudioContext){
        exportAudioContext=new AudioContextClass();
        exportMediaElementSource=exportAudioContext.createMediaElementSource(video);
        exportAudioDestination=exportAudioContext.createMediaStreamDestination();
        // Do not connect this path to the speakers: it feeds only the recorded ad.
        exportMediaElementSource.connect(exportAudioDestination);
      }
      video.muted=false;
      await exportAudioContext.resume();
      exportAudioDestination.stream.getAudioTracks().forEach(track=>{
        try{stream.addTrack(track.clone());}catch(_){}
      });
    }catch(err){console.debug("Could not include source video audio in this export.",err);}
  }
  function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
  function notify(message,kind){if(status){status.textContent=message;status.className='studio-status '+(kind||'');}}
  function freshId(){try{return 'ad-'+crypto.randomUUID();}catch(_){return 'ad-'+Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,10);}}
  function applyObjectToControls(){
    $('campaignName').value=state.name||'';$('campaignTheme').value='sunrise';$('campaignWebsite').value=state.website||'denmart.co.ke';$('campaignTicker').value=state.ticker||'';$('campaignQr').checked=state.show_qr!==false;$('campaignSchedule').checked=!!state.schedule_enabled;$('campaignStart').value=state.start_date||'';$('campaignEnd').value=state.end_date||'';
    $('campaignDailyStart').value=state.daily_start_time||'';$('campaignDailyEnd').value=state.daily_end_time||'';$('campaignPriority').value=Number(state.priority||0);$('campaignDarken').checked=!!state.darken_screen;$('campaignOpacity').value=Math.round(Math.max(.15,Math.min(.85,Number(state.overlay_opacity||.52)))*100);$('campaignFlowEnabled').checked=!!state.flow_text_enabled;$('campaignFlowText').value=state.flow_text||'';
    document.querySelectorAll('[data-schedule-day]').forEach(el=>{el.checked=(state.schedule_days||['mon','tue','wed','thu','fri','sat','sun']).includes(el.dataset.scheduleDay);});
    const mediaName=$('adUploadedVideoName');const mediaState=$('adUploadedVideoState');const download=$('downloadOriginalVideo');
    if(state.media_asset_id){mediaState.hidden=false;mediaName.textContent=state.media_name||'Uploaded MP4';download.href='/advertisement/media/'+encodeURIComponent(state.media_asset_id)+'?download=1';download.hidden=false;}else{mediaState.hidden=true;download.hidden=true;download.href='#';}
    renderScenes();updatePreview();updateScheduleButton();
    window.dispatchEvent(new CustomEvent('denmart:statechange'));
  }
  function readControls(){
    state.name=$('campaignName').value.trim().slice(0,120)||'Denmart advert';state.theme=$('campaignTheme').value;$('campaignWebsite').value=$('campaignWebsite').value.trim();state.website=$('campaignWebsite').value||'denmart.co.ke';state.ticker=$('campaignTicker').value.trim();state.show_qr=$('campaignQr').checked;state.schedule_enabled=$('campaignSchedule').checked;state.start_date=$('campaignStart').value;state.end_date=$('campaignEnd').value;
    state.daily_start_time=$('campaignDailyStart').value;state.daily_end_time=$('campaignDailyEnd').value;state.priority=Number($('campaignPriority').value||0);state.schedule_days=[...document.querySelectorAll('[data-schedule-day]:checked')].map(el=>el.dataset.scheduleDay);state.darken_screen=$('campaignDarken').checked;state.overlay_opacity=Math.max(.15,Math.min(.85,Number($('campaignOpacity').value||52)/100));state.flow_text_enabled=$('campaignFlowEnabled').checked;state.flow_text=$('campaignFlowText').value.trim().slice(0,220);
    const cards=[...document.querySelectorAll('.scene-editor-card')];
    state.slides=cards.map((card,i)=>{const prior=state.slides[i]||{};const imageUrls=Array.isArray(prior.image_urls)?prior.image_urls.slice(0,8):[];const image=prior.image_url||imageUrls[0]||'';if(image&&!imageUrls.includes(image))imageUrls.unshift(image);return {headline:card.querySelector('[data-field="headline"]').value,body:card.querySelector('[data-field="body"]').value,cta:card.querySelector('[data-field="cta"]').value,image_url:imageUrls[0]||image,image_urls:imageUrls.slice(0,8),product_id:prior.product_id||'',product_name:prior.product_name||'',media_asset_id:prior.media_asset_id||'',media_name:prior.media_name||'',media_mime:prior.media_mime||'',design:prior.design||{enabled:false,elements:[]},show_qr:card.querySelector('[data-field="show_qr"]').checked,duration:Number(card.querySelector('[data-field="duration"]').value)||6};});
    return state;
  }
  function renderScenes(){
    const host=$('sceneEditorList');
    host.innerHTML=state.slides.map((slide,i)=>{const images=Array.isArray(slide.image_urls)?slide.image_urls:[];const preview=images[0]||slide.image_url||'';const label=slide.product_name?`<small>${esc(slide.product_name)} · ${images.length||1} image(s)</small>`:'';return `<article class="scene-editor-card" data-scene-index="${i}"><header class="scene-card-header"><span class="scene-number">SCENE ${String(i+1).padStart(2,'0')}</span><button class="admin-action danger-action scene-remove" type="button" data-action="remove" data-index="${i}" ${state.slides.length<=1?'disabled':''}>Remove</button></header><label>Headline<input class="admin-input wide" maxlength="120" data-field="headline" value="${esc(slide.headline||'')}" placeholder="One bold message"></label><label>Supporting message<textarea class="admin-input wide" maxlength="280" rows="2" data-field="body" placeholder="One short, useful explanation">${esc(slide.body||'')}</textarea></label><div class="scene-three-fields"><label>Call to action<input class="admin-input wide" maxlength="100" data-field="cta" value="${esc(slide.cta||'SHOP ONLINE')}"></label><label>Seconds<select class="admin-input wide" data-field="duration">${[3,4,5,6,7,8,9,10,12,15].map(n=>`<option value="${n}" ${Number(slide.duration||6)===n?'selected':''}>${n} sec</option>`).join('')}</select></label></div><div class="scene-media-row"><div class="scene-image-preview">${preview?`<img src="${esc(preview)}" alt="Scene product photo">`:'<span>Brand motion<br>No product photo selected</span>'}</div><div class="scene-image-tools"><strong>${slide.product_name?esc(slide.product_name):'Product / campaign image'}</strong>${label}<p class="muted">Select authentic catalogue photos or upload an approved product image.</p><label class="admin-file">Choose image<input type="file" data-field="image" accept="image/png,image/jpeg,image/webp,image/avif,image/gif,.gif"></label><button type="button" class="admin-action secondary-action" data-action="clear-image" data-index="${i}" ${preview?'':'disabled'}>Remove image(s)</button></div><label class="checkline scene-qr-check"><input type="checkbox" data-field="show_qr" ${slide.show_qr?'checked':''}> QR on this scene</label></div></article>`;}).join('');
    $('previewSceneCount').textContent=`${state.slides.length} scene${state.slides.length===1?'':'s'}`;
    const target=$('adTargetScene');if(target){const old=target.value;target.innerHTML=state.slides.map((slide,i)=>`<option value="${i}">Scene ${i+1} — ${esc(slide.headline||'Untitled')}</option>`).join('');if(old!=='')target.value=String(Math.min(state.slides.length-1,Number(old)||0));}
  }
  function updatePreview(){
    const c=readControls();
    if(window.DenmartAdPlayer)window.DenmartAdPlayer.setCampaign(c);
    $('previewSceneCount').textContent=`${c.slides.length} scene${c.slides.length===1?'':'s'}`;
  }
  function updateScheduleButton(){const button=$('cancelSchedule');if(button)button.disabled=!scheduledIds.has(String(currentId));}
  function useTemplate(key,forceNew){
    const t=clone(templates[key]||templates.welcome);const oldId=currentId;
    state={...t,id:forceNew?freshId():oldId,show_qr:true,schedule_enabled:false,start_date:'',end_date:'',duration:6,updated_at:new Date().toISOString()};
    currentId=state.id;applyObjectToControls();notify('Template loaded. Replace example text and upload any real product photos before publishing.');
  }
  $('applyTemplate').addEventListener('click',()=>useTemplate($('templateChoice').value,false));
  $('newCampaignButton').addEventListener('click',()=>{currentId=freshId();useTemplate($('templateChoice').value,true);$('loadCampaign').value='';notify('New draft created. Save it to add it to your campaign library.');});
  $('loadCampaign').addEventListener('change',async e=>{const id=e.target.value;if(!id)return;notify('Loading saved campaign…');try{const r=await fetch(withZone('/advertcontrol/api/campaign/'+encodeURIComponent(id)),{credentials:'same-origin',cache:'no-store'});const d=await r.json();if(!r.ok||!d.ok)throw new Error(d.error||'Could not load campaign.');state=clone(d.campaign);currentId=state.id;applyObjectToControls();notify('Campaign loaded. Changes stay a draft until you publish.');}catch(err){notify(err.message||'Could not load campaign.','error');}});
  document.addEventListener('input',e=>{if(e.target.closest('#sceneEditorList')||e.target.closest('.ad-schedule-days')||e.target.closest('.ad-overlay-settings')||['campaignName','campaignTheme','campaignWebsite','campaignTicker','campaignQr','campaignSchedule','campaignStart','campaignEnd','campaignDailyStart','campaignDailyEnd','campaignPriority','campaignDarken','campaignOpacity','campaignFlowEnabled','campaignFlowText'].includes(e.target.id))updatePreview();});document.addEventListener('change',e=>{if(e.target.closest('.ad-schedule-days')||e.target.closest('.ad-overlay-settings')||['campaignSchedule','campaignQr','campaignDarken','campaignFlowEnabled'].includes(e.target.id))updatePreview();});
  document.addEventListener('change',async e=>{
    const fileInput=e.target.closest('input[data-field="image"]');
    if(!fileInput||!fileInput.files||!fileInput.files[0]){if(e.target.closest('#sceneEditorList'))updatePreview();return;}
    const file=fileInput.files[0];const card=fileInput.closest('.scene-editor-card');const i=Number(card.dataset.sceneIndex);
    if(!file.type.startsWith('image/')){notify('Choose a JPG, PNG, WebP or other browser-readable image.','error');return;}
    if(file.size>12*1024*1024){notify('This image is over 12 MB. Choose a smaller photo.','error');fileInput.value='';return;}
    try{
      let data = '';
      if(file.type === 'image/gif' || /\.gif$/i.test(file.name)) {
        if(file.size > 8*1024*1024) throw new Error('Keep each animated GIF at 8 MB or smaller.');
        const form = new FormData(); form.append('file', file, file.name);
        const response = await fetch('/advertcontrol/api/upload-image', {method:'POST',headers:{'X-CSRFToken':token},body:form,credentials:'same-origin',cache:'no-store'});
        const result = await response.json().catch(()=>({}));
        if(response.status===401 && result.login_url){location.href=result.login_url;return;}
        if(!response.ok || !result.ok) throw new Error(result.error || 'Animated GIF upload failed.');
        data = result.media_url;
      } else {
        notify('Optimising image for reliable storage…');
        data = await compressImage(file);
      }
      state.slides[i].image_url=data;state.slides[i].image_urls=[data];state.slides[i].product_id='';state.slides[i].product_name='';
      const preview=card.querySelector('.scene-image-preview');preview.innerHTML=`<img src="${data}" alt="Scene image preview">`;card.querySelector('[data-action="clear-image"]').disabled=false;updatePreview();
      notify(file.type==='image/gif' || /\.gif$/i.test(file.name) ? 'Animated GIF uploaded unchanged; every frame is preserved.' : 'Image added and optimised for this scene.');
    } catch(err){notify(err.message||'Image could not be processed.','error');}
  });
  document.addEventListener('click',e=>{
    const button=e.target.closest('[data-action]');if(!button)return;const i=Number(button.dataset.index);const action=button.dataset.action;
    if(action==='remove'){if(state.slides.length<=1)return;readControls();state.slides.splice(i,1);renderScenes();updatePreview();notify('Scene removed. Save to keep the change.');}
    if(action==='clear-image'){readControls();state.slides[i].image_url='';state.slides[i].image_urls=[];state.slides[i].product_id='';state.slides[i].product_name='';renderScenes();updatePreview();notify('Scene product photos removed.');}
  });
  $('addScene').addEventListener('click',()=>{readControls();if(state.slides.length>=8){notify('A campaign can contain up to 8 scenes.','error');return;}state.slides.push({headline:'YOUR NEXT BIG MESSAGE',body:'Keep this line short, useful and easy to remember.',cta:'VISIT DENMART.CO.KE',image_url:'',image_urls:[],product_id:'',product_name:'',show_qr:true,duration:6});renderScenes();updatePreview();notify('New scene added.');});
  function compressImage(file){return new Promise((resolve,reject)=>{const url=URL.createObjectURL(file);const image=new Image();image.onload=()=>{try{let w=image.naturalWidth,h=image.naturalHeight;const maxW=1280,maxH=720;const scale=Math.min(1,maxW/w,maxH/h);w=Math.round(w*scale);h=Math.round(h*scale);const c=document.createElement('canvas');c.width=w;c.height=h;c.getContext('2d').drawImage(image,0,0,w,h);let q=.82;let data=c.toDataURL('image/webp',q);while(data.length>590000&&q>.38){q-=.08;data=c.toDataURL('image/webp',q);}if(data.length>590000){const c2=document.createElement('canvas');c2.width=Math.round(w*.75);c2.height=Math.round(h*.75);c2.getContext('2d').drawImage(c,0,0,c2.width,c2.height);data=c2.toDataURL('image/webp',.45);}if(data.length>600000)throw new Error('Image still too large after compression. Crop it or choose a smaller photo.');URL.revokeObjectURL(url);resolve(data);}catch(err){URL.revokeObjectURL(url);reject(err);}};image.onerror=()=>{URL.revokeObjectURL(url);reject(new Error('This image could not be opened by the browser.'));};image.src=url;});}
  let selectedProduct=null;
  async function searchAdProducts(){const q=$('adProductSearch').value.trim();if(q.length<2){notify('Enter at least two letters or digits to search the saved Denmart catalogue.','error');return;}const host=$('adProductResults');host.innerHTML='<p class="muted">Searching saved catalogue…</p>';try{const r=await fetch('/advertcontrol/api/products?q='+encodeURIComponent(q),{credentials:'same-origin',cache:'no-store'});const d=await r.json();if(r.status===401&&d.login_url){location.href=d.login_url;return;}if(!r.ok||!d.ok)throw new Error(d.error||'Catalogue search failed.');if(!d.items.length){host.innerHTML='<p class="muted">No matching product records were found. Product data is not invented.</p>';return;}host.innerHTML=d.items.map(item=>`<article class="ad-product-result"><img src="${esc(item.image_url||'')}" alt="${esc(item.name)}" ${item.image_url?'':'hidden'}><div><strong>${esc(item.name)}</strong><small>${esc([item.brand,item.barcode?'Barcode '+item.barcode:'',item.sku?'SKU '+item.sku:''].filter(Boolean).join(' · '))}</small><small>${item.image_count?`${item.image_count} real photo source(s) found`:'No saved photo found yet'}</small></div><button type="button" class="admin-action secondary-action" data-ad-product="${esc(item.id)}">Choose</button></article>`).join('');host.querySelectorAll('img').forEach(img=>img.addEventListener('error',()=>{img.hidden=true;const note=img.parentElement.querySelector('small:last-child');if(note)note.textContent='Photo source unavailable now; product record remains available.'},{once:true}));host.querySelectorAll('[data-ad-product]').forEach(btn=>btn.addEventListener('click',()=>chooseAdProduct(d.items.find(x=>String(x.id)===btn.dataset.adProduct))));notify(`${d.items.length} real catalogue product record(s) found.`);}catch(err){host.innerHTML=`<p class="muted">${esc(err.message||'Unable to search catalogue.')}</p>`;notify(err.message||'Product search failed.','error');}}
  async function chooseAdProduct(item){if(!item)return;selectedProduct=item;readControls();$('adSelectedProductTitle').textContent=item.name||'Selected product';const gallery=$('adProductGallery');const host=$('adProductGalleryItems');gallery.hidden=false;if(!Array.isArray(item.image_urls)||!item.image_urls.length){host.innerHTML='<p class="muted">This product has no saved/verified image source yet. It will remain in the catalogue; upload a genuine product photo using the scene image control.</p>';notify('Product selected, but no image source is available for this record.','error');return;}host.innerHTML=item.image_urls.map((url,i)=>`<div class="ad-product-photo-option"><img src="${esc(url)}" alt="${esc(item.name)} photo ${i+1}" data-photo-image="${i}"><label><input type="checkbox" data-pick-photo="${i}" checked> Use photo ${i+1}</label></div>`).join('');host.querySelectorAll('img').forEach(img=>img.addEventListener('error',()=>{img.hidden=true;const check=host.querySelector(`[data-pick-photo="${img.dataset.photoImage}"]`);if(check){check.checked=false;check.disabled=true;}const label=img.parentElement.querySelector('label');if(label)label.textContent='Photo source unavailable'},{once:true}));notify(`Choose which authentic ${item.name} image(s) to animate. Unavailable photos will be excluded.`);}
  $('searchAdProducts').addEventListener('click',searchAdProducts);$('adProductSearch').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();searchAdProducts();}});
  $('useProductImages').addEventListener('click',()=>{if(!selectedProduct){notify('Search and choose a real product first.','error');return;}const host=$('adProductGalleryItems');const urls=[...host.querySelectorAll('[data-pick-photo]:checked:not(:disabled)')].map(el=>selectedProduct.image_urls[Number(el.dataset.pickPhoto)]).filter(Boolean).slice(0,8);if(!urls.length){notify('Select at least one photo that loads successfully.','error');return;}readControls();const idx=Math.max(0,Math.min(state.slides.length-1,Number($('adTargetScene').value)||0));state.slides[idx].image_urls=urls;state.slides[idx].image_url=urls[0];state.slides[idx].product_id=String(selectedProduct.id);state.slides[idx].product_name=String(selectedProduct.name||'');renderScenes();updatePreview();notify(`${urls.length} product photo(s) attached to scene ${idx+1}; images rotate during playback. Save the campaign to keep changes.`,'success');});
  $('adVideoUpload').addEventListener('change',async e=>{const file=e.target.files&&e.target.files[0];if(!file)return;if(!/\.mp4$/i.test(file.name)||!(file.type==='video/mp4'||file.name.toLowerCase().endsWith('.mp4'))){notify('Choose an MP4 file.','error');e.target.value='';return;}if(file.size>20*1024*1024){notify('Keep the MP4 at 20 MB or smaller.','error');e.target.value='';return;}const form=new FormData();form.append('file',file,file.name);const button=e.target;button.disabled=true;notify('Uploading original MP4 to persistent campaign storage…');try{const r=await fetch('/advertcontrol/api/upload-video',{method:'POST',headers:{'X-CSRFToken':token},body:form});const d=await r.json();if(r.status===401&&d.login_url){location.href=d.login_url;return;}if(!r.ok||!d.ok)throw new Error(d.error||'MP4 upload failed.');readControls();state.media_asset_id=d.asset_id;state.media_name=d.media_name||file.name;state.media_mime='video/mp4';applyObjectToControls();notify('MP4 uploaded unchanged. Save or publish this campaign to play it on the public screen.','success');}catch(err){notify(err.message||'MP4 upload failed.','error');}finally{button.disabled=false;e.target.value='';}});
  $('removeUploadedVideo').addEventListener('click',()=>{readControls();state.media_asset_id='';state.media_name='';state.media_mime='';applyObjectToControls();notify('Uploaded MP4 removed from this campaign draft. The stored media object is retained until separately cleaned up.');});
  function collectionPrompt(){const c=readControls();const idea=$('adIdea').value.trim()||`Create a premium ${c.name} advert for Denmart online.`;const scenes=c.slides.map((s,i)=>`Scene ${i+1}: headline “${s.headline}”; supporting copy “${s.body}”; call to action “${s.cta}”.`).join('\n');return `Create a polished, original retail advertisement for Denmart, a Kenyan everyday-essentials online shop at ${c.website||'denmart.co.ke'}.\nGOAL: ${idea}\nFORMAT: 16:9 landscape, 1920x1080, suitable for a full-screen website / TV display. Aim for 18–30 seconds unless the brief requires otherwise.\nVISUAL DIRECTION: ${c.theme} palette, premium supermarket campaign, clean typography, elegant camera movement, subtle parallax, cinematic but friendly lighting, realistic product photography, smooth transitions, attractive motion graphics and high-contrast readable text. Use genuine provided product images as references; do not invent brand logos, product claims, discounted prices or legal promises.\nSTORYBOARD:\n${scenes}\nON-SCREEN DETAILS: Keep ${c.website||'denmart.co.ke'} clearly readable. A real QR code will be supplied by the Denmart screen, so leave a quiet, uncluttered square in the lower-right when practical. Keep all key words away from the edges.\nAUDIO: Optional warm, trustworthy voice-over in clear Kenyan English, light upbeat instrumental bed, music lower than speech.\nFINISH: Brand-consistent final card with the website and one call to action. Spelling must be exact. Do not add offers or opening dates not present in the brief.`;}
  $('makePrompt').addEventListener('click',()=>{$('aiPromptOutput').value=collectionPrompt();notify('Your ready-to-copy AI creative brief has been built.');});
  $('copyPrompt').addEventListener('click',async()=>{const text=$('aiPromptOutput').value||collectionPrompt();$('aiPromptOutput').value=text;try{await navigator.clipboard.writeText(text);notify('AI prompt copied. Paste it into Canva, CapCut or Adobe Express.');}catch(_){$('aiPromptOutput').focus();$('aiPromptOutput').select();notify('Prompt selected. Press Ctrl+C to copy it.');}});
  $('speakScript').addEventListener('click',()=>{if(!('speechSynthesis'in window)||!window.SpeechSynthesisUtterance){notify('Voice preview is not supported by this browser. Try Chrome or Edge.','error');return;}const c=readControls();const text=[c.name,...c.slides.flatMap(s=>[s.headline,s.body,s.cta])].filter(Boolean).join('. ');speechSynthesis.cancel();const speech=new SpeechSynthesisUtterance(text);speech.lang='en-KE';speech.rate=.94;speech.pitch=1;speechSynthesis.speak(speech);notify('Playing a local voice-over preview. It is not included in the exported video; add audio in a video editor if needed.');});
  async function saveCampaign(publish){const c=readControls();c.id=currentId;c.updated_at=new Date().toISOString();if(c.schedule_enabled&&!c.start_date){notify('Choose a start date before publishing a scheduled advert.','error');return;}if(c.schedule_enabled&&c.start_date&&c.end_date&&c.end_date<c.start_date){notify('The schedule end date cannot be before the start date.','error');return;}if(Boolean(c.daily_start_time)!==Boolean(c.daily_end_time)){notify('Choose both daily start and end times or leave both blank.','error');return;}if(c.schedule_enabled&&!c.schedule_days.length){notify('Choose at least one weekday for the schedule.','error');return;}if(!c.slides.length){notify('Add at least one scene.','error');return;}if(c.slides.some(s=>!String(s.headline||'').trim())){notify('Every scene needs a headline.','error');return;}const saveButtons=[$('saveDraft'),$('publishAd')];saveButtons.forEach(b=>b.disabled=true);notify(publish?'Publishing advert…':'Saving campaign draft…');try{const r=await fetch('/advertcontrol/api/save',{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':token},body:JSON.stringify({campaign:c,publish:!!publish,zone:advertZone})});const result=await r.json();if(r.status===401&&result.login_url){window.location.href=result.login_url;return;}if(!r.ok||!result.ok)throw new Error(result.error||'The campaign could not be saved.');state=clone(result.campaign);currentId=state.id;if(publish&&result.scheduled)scheduledIds.add(String(currentId));else if(publish){scheduledIds.delete(String(currentId));liveCampaign=clone(state);}addCampaignOption(state,publish);applyObjectToControls();$('loadCampaign').value=currentId;if(publish&&!result.scheduled){const warmed=await warmPublishedAdvert();notify((result.message||'Advert published.')+(warmed?' Latest advert, media and screen files are cached on this device for offline playback.':' Open the display screen online once to save its new advert and media for offline playback.'),'success');}else{notify(result.message,publish?'success':'');}}catch(err){notify(err.message||'Could not save campaign.','error');}finally{saveButtons.forEach(b=>b.disabled=false);}}
  function addCampaignOption(c,publish){let option=[...$('loadCampaign').options].find(o=>o.value===c.id);if(!option){option=new Option(c.name,c.id);$('loadCampaign').add(option);}let tag=' · draft';if(scheduledIds.has(String(c.id)))tag=' · scheduled';else if(liveCampaign.id===c.id&&liveCampaign.updated_at===c.updated_at)tag=' · live';else if(publish&&!c.schedule_enabled)tag=' · live';option.textContent=c.name+tag;option.value=c.id;}
  $('saveDraft').addEventListener('click',()=>saveCampaign(false));$('publishAd').addEventListener('click',()=>saveCampaign(true));
  $('cancelSchedule').addEventListener('click',async()=>{if(!scheduledIds.has(String(currentId)))return;if(!confirm('Cancel this campaign schedule? The live screen will fall back to the current published advert if this schedule is active.'))return;try{const r=await fetch('/advertcontrol/api/schedule/cancel',{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':token},body:JSON.stringify({id:currentId,zone:advertZone})});const d=await r.json();if(r.status===401&&d.login_url){window.location.href=d.login_url;return;}if(!r.ok||!d.ok)throw new Error(d.error||'Could not cancel the schedule.');scheduledIds=new Set((d.scheduled_ids||[]).map(String));$('campaignSchedule').checked=false;$('campaignStart').value='';$('campaignEnd').value='';state.schedule_enabled=false;state.start_date='';state.end_date='';updatePreview();updateScheduleButton();addCampaignOption(state,false);notify('Campaign schedule cancelled. The public player will update automatically.','success');}catch(err){notify(err.message||'Could not cancel schedule.','error');}});
  document.querySelectorAll('[data-preview-size]').forEach(button=>button.addEventListener('click',()=>{const holder=$('advertPreviewFrame');if(!holder)return;holder.classList.remove('is-compact','is-large');const size=button.dataset.previewSize;if(size==='compact')holder.classList.add('is-compact');else if(size==='large')holder.classList.add('is-large');document.querySelectorAll('[data-preview-size]').forEach(b=>{b.classList.toggle('active',b===button);b.setAttribute('aria-pressed',b===button?'true':'false');});notify(size==='compact'?'Mini preview selected. The published display keeps its original layout.':size==='large'?'Maximum preview selected. The published display keeps its original layout.':'Medium preview selected. The published display keeps its original layout.');}));
  $('fullscreenPreview').addEventListener('click',()=>{const holder=document.querySelector('.advert-preview-frame');if(holder?.requestFullscreen)holder.requestFullscreen().catch(()=>{});});
  $('exportVideo').addEventListener('click',async()=>{
    const c=clone(readControls());c.id=currentId;const button=$('exportVideo');const progress=$('exportProgress');const bar=$('exportProgressBar');const link=$('exportDownload');link.hidden=true;
    const safeName=(c.name||'denmart-advert').toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-|-$/g,'')||'denmart-advert';
    if(c.media_asset_id&&!c.slides.some(s=>s.design&&s.design.enabled)){link.href='/advertisement/media/'+encodeURIComponent(c.media_asset_id)+'?download=1';link.download=(c.media_name||safeName+'.mp4').replace(/[^A-Za-z0-9._ -]/g,'')||safeName+'.mp4';link.hidden=false;link.textContent='Download original uploaded MP4 (unchanged)';link.click();notify('The exact uploaded MP4 is available; Denmart does not re-encode uploaded advertisements.','success');return;}
    if(!window.MediaRecorder||!canvas.captureStream){notify('This browser cannot record the animated canvas. Open this studio in current Chrome or Edge, or upload an existing MP4.','error');return;}
    let stream,recorder;try{if(window.DenmartAdPlayer)window.DenmartAdPlayer.setCampaign(c);stream=canvas.captureStream(30);await attachOriginalVideoAudio(stream);const mime=['video/webm;codecs=vp9','video/webm;codecs=vp8','video/webm'].find(x=>MediaRecorder.isTypeSupported(x));recorder=new MediaRecorder(stream,mime?{mimeType:mime}:undefined);}catch(err){notify('The browser could not record this preview. Use same-origin product images or upload an MP4.','error');return;}
    const seconds=Math.min(120,c.slides.reduce((n,s)=>n+Math.max(3,Math.min(15,Number(s.duration||6))),0));const chunks=[];button.disabled=true;progress.hidden=false;bar.style.width='0%';notify(`Recording ${seconds} seconds of your animated campaign… keep this tab open.`);
    recorder.ondataavailable=e=>{if(e.data&&e.data.size)chunks.push(e.data);};
    recorder.onerror=()=>{stream.getTracks().forEach(t=>t.stop());button.disabled=false;progress.hidden=true;notify('Browser recording failed. Try lighter images or upload an MP4.','error');};
    recorder.onstop=async()=>{stream.getTracks().forEach(t=>t.stop());progress.hidden=false;bar.style.width='100%';const webm=new Blob(chunks,{type:recorder.mimeType||'video/webm'});try{notify('Converting the animated recording to a genuine H.264 MP4…');const form=new FormData();form.append('file',webm,'denmart-recording.webm');const r=await fetch('/advertcontrol/api/export-mp4',{method:'POST',headers:{'X-CSRFToken':token},body:form});if(!r.ok){let msg='Server MP4 export failed.';try{const d=await r.clone().json();msg=d.error||msg;}catch(_){}throw new Error(msg);}const blob=await r.blob();if(!blob.size||(!blob.type.includes('video/mp4')&&blob.type!=='application/octet-stream'))throw new Error('The export service did not return an MP4 file.');const url=URL.createObjectURL(blob);link.href=url;link.download=safeName+'.mp4';link.hidden=false;link.textContent=`Download MP4 (${(blob.size/1024/1024).toFixed(1)} MB)`;link.click();notify('Your animated campaign was converted to MP4. Download it below; uploaded originals are never re-encoded.','success');}catch(err){notify(err.message||'MP4 export could not finish. Upload an already exported MP4 as an alternative.','error');}finally{button.disabled=false;setTimeout(()=>{progress.hidden=true;},500);if(window.DenmartAdPlayer)window.DenmartAdPlayer.setCampaign(readControls());}};
    const started=performance.now();recorder.start(500);const trackProgress=()=>{if(recorder.state!=='recording')return;const elapsed=(performance.now()-started)/1000;bar.style.width=Math.min(100,elapsed/seconds*100)+'%';if(elapsed>=seconds)recorder.stop();else requestAnimationFrame(trackProgress);};requestAnimationFrame(trackProgress);
  });
  // Public bridge for the visual canvas editor; campaign state remains in this
  // existing module so the visual layers save with the current campaign record.
  window.DenmartStudioAPI={
    getState(){return state;},
    getCurrentId(){return currentId;},
    getCsrf(){return token;},
    refresh(){renderScenes();updatePreview();window.dispatchEvent(new CustomEvent('denmart:statechange'));},
    setDesign(index,design){if(!state.slides[index])return;state.slides[index].design=design;updatePreview();window.dispatchEvent(new CustomEvent('denmart:statechange'));},
    ensureDesign(index){if(!state.slides[index])return null;const slide=state.slides[index];if(!slide.design||!Array.isArray(slide.design.elements)||slide.design.elements.length===0){const headline=slide.headline||'Your headline';const body=slide.body||'Your supporting message';const cta=slide.cta||'SHOP ONLINE';const design={enabled:true,background:'#10243a',background2:'#45264f',gradient:true,video_tint:'#45264f',video_tint_opacity:0,elements:[
      {id:freshId(),type:'text',text:headline,x:100,y:245,w:880,h:220,font_size:78,weight:900,color:'#ffffff',fill:'#e63854',stroke:'#70400d',align:'left',opacity:1,effect:'fade',motion_duration:1.2,delay:0,shadow:false},
      {id:freshId(),type:'text',text:body,x:108,y:500,w:780,h:160,font_size:32,weight:500,color:'#e9f3ff',fill:'#e63854',stroke:'#70400d',align:'left',opacity:1,effect:'rise',motion_duration:1.1,delay:.2,shadow:false},
      {id:freshId(),type:'rect',text:'',x:100,y:720,w:440,h:84,font_size:24,weight:800,color:'#10243a',fill:'#c6f36b',stroke:'#ffffff',stroke_width:0,radius:42,align:'center',opacity:1,effect:'melt',motion_duration:1.1,delay:.3,shadow:false},
      {id:freshId(),type:'text',text:cta,x:132,y:738,w:600,h:50,font_size:23,weight:900,color:'#10243a',fill:'#c6f36b',stroke:'#70400d',align:'left',opacity:1,effect:'fade',motion_duration:.7,delay:.5,shadow:false}
      ]};if(slide.image_url||slide.image_urls?.length)design.elements.push({id:freshId(),type:'image',text:'',image_url:slide.image_url||slide.image_urls[0],x:1120,y:200,w:520,h:520,font_size:48,weight:700,color:'#ffffff',fill:'#ffffff',stroke:'#ffffff',fit:'contain',opacity:1,effect:'zoom',motion_duration:1.2,delay:.2,shadow:true});slide.design=design;}else slide.design.enabled=true;updatePreview();return slide.design;},
    updateDesign(index,design){this.setDesign(index,design);},
    notify(message,kind){notify(message,kind);},
    save(publish){return saveCampaign(!!publish);},
    chooseTemplate(key){useTemplate(key||$('templateChoice').value,false);},
    addScene(){ $('addScene').click(); setTimeout(()=>window.dispatchEvent(new CustomEvent('denmart:statechange')),0); },
    selectScene(index){if(window.DenmartAdPlayer)window.DenmartAdPlayer.setEditorScene(index,true);}
  };
  applyObjectToControls();
})();
