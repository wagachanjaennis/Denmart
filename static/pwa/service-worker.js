const CACHE='real-mart-public-v5-ad-media';
self.addEventListener('install',event=>self.skipWaiting());
self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));
self.addEventListener('fetch',event=>{
  const request=event.request;
  const url=new URL(request.url);
  if(request.method!=='GET'||url.origin!==location.origin)return;
  if(url.pathname.startsWith('/otcOmc')||url.pathname.startsWith('/fr%2')||url.pathname.startsWith('/admin')||url.pathname.startsWith('/api'))return;
  const isImmutableAdvertMedia=url.pathname.startsWith('/advertisement/media/')||url.pathname.startsWith('/static/advertising/gifs/');
  if(isImmutableAdvertMedia){
    event.respondWith((async()=>{
      const cache=await caches.open(CACHE);
      const cached=await cache.match(request);
      if(cached)return cached;
      const response=await fetch(request);
      if(response&&response.ok&&response.type==='basic')await cache.put(request,response.clone());
      return response;
    })().catch(()=>caches.match(request).then(hit=>hit||new Response('Advertisement media is not available offline',{status:503}))));
    return;
  }
  event.respondWith(fetch(request).catch(()=>new Response('Shopping site unavailable offline',{status:503})));
});
