(function(){
 'use strict';
 const WORKER='https://shekar-tsetmc-proxy.moustafa-nj1985.workers.dev';
 const $=id=>document.getElementById(id);
 const DB_NAME='x2-candles-db',DB_VERSION=1,STORE='candles';let dbPromise=null;
 function openDb(){if(!('indexedDB' in window))return Promise.reject(new Error('مرورگر IndexedDB را پشتیبانی نمی‌کند.'));if(dbPromise)return dbPromise;dbPromise=new Promise((resolve,reject)=>{const req=indexedDB.open(DB_NAME,DB_VERSION);req.onupgradeneeded=()=>{const db=req.result;if(!db.objectStoreNames.contains(STORE))db.createObjectStore(STORE,{keyPath:'isin'});};req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error||new Error('IndexedDB unavailable'));});return dbPromise;}
 async function localGet(isin){const db=await openDb();return new Promise((resolve,reject)=>{const tx=db.transaction(STORE,'readonly'),req=tx.objectStore(STORE).get(isin);req.onsuccess=()=>resolve(req.result||null);req.onerror=()=>reject(req.error);});}
 async function localMerge(isin,symbol,bars,source){const db=await openDb();return new Promise((resolve,reject)=>{const tx=db.transaction(STORE,'readwrite'),store=tx.objectStore(STORE),req=store.get(isin);req.onsuccess=()=>{const old=req.result||{isin,symbol,candles:[]},byDate=new Map();for(const b of(old.candles||[]))byDate.set(b.time,b);for(const b of bars)byDate.set(b.time,b);const candles=[...byDate.values()].sort((a,b)=>a.time.localeCompare(b.time)).slice(-1300);store.put({isin,symbol:symbol||old.symbol||isin,candles,candleCount:candles.length,latestDate:candles.at(-1)?.time||null,marketDate:candles.at(-1)?.time||null,updatedAtUtc:new Date().toISOString(),source:source||old.source||'TSETMC',dataVersion:4,interval:'daily',frequencyValidated:true,schemaVersion:1});};tx.oncomplete=()=>resolve(true);tx.onerror=()=>reject(tx.error);tx.onabort=()=>reject(tx.error||new Error('IndexedDB transaction aborted'));});}
 window.X2CandleStore={get:localGet,merge:localMerge};
 let running=false,controller=null;
 function mount(){
  const host=document.querySelector('[data-x2-view="refresh"]');
  if(!host||$('phoneCollectorCard'))return;
  const card=document.createElement('div');
  card.id='phoneCollectorCard';
  card.className='notice';
  card.style.marginTop='12px';
  card.innerHTML='<h3 style="margin:0 0 8px">دریافت مستقیم تاریخچه از گوشی به حافظه مرکزی</h3>'+
   '<p class="muted">دریافت از اینترنت همین گوشی؛ تاریخچه ابتدا در حافظه پایدار گوشی ذخیره و سپس نسخه پشتیبان به Cloudflare ارسال می‌شود. فعلاً آزمایش تک‌نماد است؛ کلید فقط در حافظه موقت همین صفحه می‌ماند.</p>'+
   '<div class="row"><select id="phoneCollectorSymbol" style="flex:1;min-width:160px"><option value="">در انتظار بارگذاری فهرست نمادها…</option></select></div>'+
   '<div class="row" style="margin-top:7px"><input id="phoneCollectorToken" type="password" autocomplete="off" placeholder="کلید امن Collector (در چت ارسال نکن)" style="flex:1;min-width:180px"></div>'+
   '<div class="row" style="margin-top:7px"><button id="phoneCollectorStart" type="button">▶️ شروع دریافت</button><button id="phoneCollectorStop" type="button" class="secondary" disabled>⏹ توقف</button></div>'+
   '<div id="phoneCollectorStatus" class="muted" style="margin-top:8px">آماده؛ پس از بارگذاری نمادها، یک نماد را انتخاب کن.</div>';
  host.appendChild(card);
  $('phoneCollectorStart').addEventListener('click',start);
  $('phoneCollectorStop').addEventListener('click',stop);
  refreshSymbols();
  const timer=setInterval(()=>{refreshSymbols();if(window.__x2InstrumentCatalog?.length)clearInterval(timer);},1000);
  document.addEventListener('visibilitychange',()=>{if(document.hidden&&running)stop('با خروج صفحه از حالت فعال، دریافت متوقف شد.');});
  window.addEventListener('pagehide',()=>{if(running)stop('صفحه بسته شد؛ دریافت متوقف شد.');});
 }
 function refreshSymbols(){
  const select=$('phoneCollectorSymbol'),items=window.__x2InstrumentCatalog;
  if(!select||!Array.isArray(items)||!items.length)return;
  if(select.options.length===items.length+1)return;
  const previous=select.value;
  const sorted=items.slice().sort((a,b)=>String(a.symbol).localeCompare(String(b.symbol),'fa'));
  select.innerHTML='<option value="">انتخاب نماد برای آزمایش</option>'+sorted.map(x=>'<option value="'+esc(x.id)+'">'+esc(x.symbol)+' — '+esc(x.company||'')+'</option>').join('');
  if(previous)select.value=previous;
  else {
   const preferred=sorted.find(x=>x.symbol==='سیسکو')||sorted[0];
   if(preferred)select.value=preferred.id;
  }
 }
 function esc(v){return String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
 function say(message,kind){
  const el=$('phoneCollectorStatus');if(el){el.textContent=message;el.className=kind==='bad'?'bad':kind==='ok'?'ok':'muted';}
 }
 function stop(message){
  if(controller)controller.abort();
  running=false;controller=null;
  if($('phoneCollectorStart'))$('phoneCollectorStart').disabled=false;
  if($('phoneCollectorStop'))$('phoneCollectorStop').disabled=true;
  if(message)say(message);
 }
 async function fetchJson(url,signal){
  const r=await fetch(url,{cache:'no-store',headers:{Accept:'application/json, text/plain, */*'},signal});
  if(!r.ok)throw new Error('HTTP '+r.status+' از منبع داده');
  return r.json();
 }
 function isoDate(v){
  const s=String(v??'').trim();
  if(!/^\d{8}$/.test(s))return null;
  return s.slice(0,4)+'-'+s.slice(4,6)+'-'+s.slice(6,8);
 }
 function decodeBars(payload,isin){
  const rows=Array.isArray(payload?.closingPriceDaily)?payload.closingPriceDaily:[];
  const bars=[];
  for(const r of rows){
   const time=isoDate(r.dEven);
   const open=Number(r.priceFirst),high=Number(r.priceMax),low=Number(r.priceMin),close=Number(r.pClosing);
   if(!time||![open,high,low,close].every(v=>Number.isFinite(v)&&v>0))continue;
   if(low>Math.min(open,close)||high<Math.max(open,close)||low>high)continue;
   bars.push({time,open,high,low,close,volume:Number(r.qTotTran5J)||0,value:Number(r.qTotCap)||0,partial:false});
  }
  const byDate=new Map(bars.map(b=>[b.time,b]));
  return [...byDate.values()].sort((a,b)=>a.time.localeCompare(b.time)).slice(-1300);
 }
 async function start(){
  if(running)return;refreshSymbols();const isin=$('phoneCollectorSymbol')?.value,symbol=window.__x2InstrumentCatalog?.find(x=>String(x.id)===String(isin)),token=$('phoneCollectorToken')?.value?.trim();
  if(!symbol||!isin){say('ابتدا یک نماد انتخاب کن.','bad');return;}if(!token){say('کلید امن Collector را وارد کن؛ آن را در چت نفرست.','bad');return;}
  running=true;controller=new AbortController();$('phoneCollectorStart').disabled=true;$('phoneCollectorStop').disabled=false;const signal=controller.signal;
  try{
   say('۱/۵ — خواندن تاریخ گوشی و Cloudflare…');const local=await localGet(isin).catch(()=>null);let central=null;
   try{central=await fetchJson(WORKER+'/central/history/'+encodeURIComponent(isin),signal);}catch(error){if(!String(error).includes('HTTP 404'))throw error;}
   const localLatest=local?.candles?.at(-1)?.time||null,centralLatest=central?.candles?.at(-1)?.time||null,checkpoint=[localLatest,centralLatest].filter(Boolean).sort().at(-1)||null;
   const insCode=await window.resolveTsetmcInsCode({name:symbol.symbol,id:isin});say(checkpoint?'۲/۵ — آخرین تاریخ '+checkpoint+'؛ دریافت داده جدید و اصلاحات اخیر…':'۲/۵ — دریافت تاریخچه اولیه از TSETMC…');
   let payload=await fetchJson('https://cdn.tsetmc.com/api/ClosingPrice/GetClosingPriceDailyList/'+encodeURIComponent(insCode)+'/'+(checkpoint?'30':'0'),signal);let bars=decodeBars(payload,isin);
   if(checkpoint&&bars.length&&bars[0].time>checkpoint){say('بازه اخیر کافی نبود؛ دریافت کامل تاریخچه…');payload=await fetchJson('https://cdn.tsetmc.com/api/ClosingPrice/GetClosingPriceDailyList/'+encodeURIComponent(insCode)+'/0',signal);bars=decodeBars(payload,isin);}
   if(!bars.length)throw new Error('پاسخ TSETMC کندل روزانه معتبر نداشت.');
   say('۳/۵ — ذخیره '+bars.length+' کندل در حافظه پایدار گوشی…');await localMerge(isin,symbol.symbol,bars,'TSETMC');
   const localAfter=await localGet(isin);const backupBars=centralLatest?bars.filter(b=>b.time>=centralLatest):(localAfter?.candles||bars);
   if(!backupBars.length){say('۵/۵ — گوشی به‌روز شد؛ نسخه مرکزی همگام است. آخرین کندل '+bars.at(-1).time,'ok');stop();return;}
   say('۴/۵ — ارسال '+backupBars.length+' کندل به Cloudflare…');const upload=await fetch(WORKER+'/collector/upload/'+encodeURIComponent(isin),{method:'POST',signal,headers:{'Content-Type':'application/json','Authorization':'Bearer '+token},body:JSON.stringify({isin,symbol:symbol.symbol,marketDate:backupBars.at(-1).time,source:'TSETMC GetClosingPriceDailyList',dataVersion:4,interval:'daily',frequencyValidated:true,candles:backupBars})});const result=await upload.json().catch(()=>({}));
   if(!upload.ok||!result.ok)throw new Error('ذخیره مرکزی ناموفق: '+(result.error||upload.status));say('۵/۵ — موفق؛ '+symbol.symbol+' روی گوشی ذخیره و با Cloudflare همگام شد. آخرین تاریخ '+result.latestDate+'؛ کل '+result.candleCount+' کندل.','ok');stop();
  }catch(error){if(error?.name==='AbortError'){stop('دریافت متوقف شد.');return;}say('خطا: '+String(error?.message||error),'bad');stop();}
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',mount,{once:true});else mount();
})();