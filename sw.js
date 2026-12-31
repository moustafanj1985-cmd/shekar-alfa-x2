'use strict';
const CACHE_NAME='x2-shell-v1';
const SHELL=['./','./index.html','./mobile-collector.js','./watchlist-details.js'];
self.addEventListener('install',event=>{
 event.waitUntil((async()=>{
  const cache=await caches.open(CACHE_NAME);
  await Promise.all(SHELL.map(async path=>{try{const response=await fetch(path,{cache:'reload'});if(response.ok)await cache.put(path,response);}catch(_){}}));
  await self.skipWaiting();
 })());
});
self.addEventListener('activate',event=>{
 event.waitUntil((async()=>{const keys=await caches.keys();await Promise.all(keys.filter(k=>k.startsWith('x2-shell-')&&k!==CACHE_NAME).map(k=>caches.delete(k)));await self.clients.claim();})());
});
self.addEventListener('fetch',event=>{
 const request=event.request,url=new URL(request.url);
 if(request.method!=='GET'||url.origin!==self.location.origin)return;
 const path=url.pathname;
 if(path.endsWith('/data/market.json')){
  event.respondWith((async()=>{
   const cache=await caches.open(CACHE_NAME),key=new Request(new URL('./data/market.json',self.location.origin));
   const cached=await cache.match(key);
   const update=fetch(request).then(response=>{if(response.ok)cache.put(key,response.clone());return response;});
   if(cached){event.waitUntil(update.catch(()=>{}));return cached;}
   try{return await update;}catch(_){return new Response('Offline: no cached market snapshot',{status:503,headers:{'content-type':'text/plain; charset=utf-8'}});}
  })());
  return;
 }
 if(path.includes('/data/candles/')&&path.endsWith('.json')){
  event.respondWith((async()=>{
   const cache=await caches.open(CACHE_NAME),cached=await cache.match(request,{ignoreSearch:true});
   try{const response=await fetch(request);if(response.ok)await cache.put(request,response.clone());return response;}catch(_){return cached||new Response('Offline: candle history not cached',{status:503});}
  })());
  return;
 }
 if(path==='/'||path.endsWith('/index.html')||path.endsWith('.js')||path.endsWith('.css')){
  event.respondWith((async()=>{
   const cache=await caches.open(CACHE_NAME),cached=await cache.match(request,{ignoreSearch:true});
   if(cached)return cached;
   try{const response=await fetch(request);if(response.ok)await cache.put(request,response.clone());return response;}catch(_){return new Response('Offline: app asset unavailable',{status:503});}
  })());
 }
});
