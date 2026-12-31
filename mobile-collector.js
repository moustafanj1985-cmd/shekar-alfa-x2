(function(){
 'use strict';
 const WORKER='https://shekar-tsetmc-proxy.moustafa-nj1985.workers.dev';
 const $=id=>document.getElementById(id);
 let running=false,controller=null;
 function mount(){
  const host=document.querySelector('[data-x2-view="refresh"]');
  if(!host||$('phoneCollectorCard'))return;
  const card=document.createElement('div');
  card.id='phoneCollectorCard';
  card.className='notice';
  card.style.marginTop='12px';
  card.innerHTML='<h3 style="margin:0 0 8px">دریافت مستقیم تاریخچه از گوشی به حافظه مرکزی</h3>'+
   '<p class="muted">دریافت از اتصال اینترنت همین گوشی و بدون ذخیره تاریخچه روی گوشی. فعلاً مرحله آزمایشی تک‌نماد است؛ کلید فقط تا پایان همین صفحه در حافظه موقت می‌ماند.</p>'+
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
  if(running)return;
  refreshSymbols();
  const isin=$('phoneCollectorSymbol')?.value;
  const symbol=window.__x2InstrumentCatalog?.find(x=>String(x.id)===String(isin));
  const token=$('phoneCollectorToken')?.value?.trim();
  if(!symbol||!isin){say('ابتدا یک نماد انتخاب کن.','bad');return;}
  if(!token){say('کلید امن Collector را وارد کن؛ آن را در چت نفرست.','bad');return;}
  running=true;controller=new AbortController();
  $('phoneCollectorStart').disabled=true;$('phoneCollectorStop').disabled=false;
  const signal=controller.signal;
  try{
   say('۱/۴ — بررسی آخرین نقطه ذخیره‌شده برای '+symbol.symbol+'…');
   const status=await fetchJson(WORKER+'/central/status',signal);
   let checkpoint=null;
   if(status?.lastUpload?.isin===isin)checkpoint=String(status.lastUpload.marketDate||'')||null;
   say(checkpoint?'۲/۴ — آخرین تاریخ ذخیره‌شده '+checkpoint+'؛ دریافت فقط داده‌های پس از آن…':'۲/۴ — اولین دریافت این نماد؛ دریافت تاریخچه اولیه…');
   const insCode=await window.resolveTsetmcInsCode({name:symbol.symbol,id:isin});
   let top=checkpoint?30:0;
   let payload=await fetchJson('https://cdn.tsetmc.com/api/ClosingPrice/GetClosingPriceDailyList/'+encodeURIComponent(insCode)+'/'+top,signal);
   let bars=decodeBars(payload,isin);
   if(checkpoint&&bars.length&&bars[0].time>checkpoint){
    say('شکاف احتمالی در تاریخچه تشخیص داده شد؛ دریافت یک‌باره برای تکمیل شکاف…');
    payload=await fetchJson('https://cdn.tsetmc.com/api/ClosingPrice/GetClosingPriceDailyList/'+encodeURIComponent(insCode)+'/0',signal);
    bars=decodeBars(payload,isin);
   }
   const newBars=checkpoint?bars.filter(b=>b.time>checkpoint):bars;
   if(!bars.length)throw new Error('پاسخ TSETMC کندل روزانه معتبر نداشت.');
   if(!newBars.length){say('تاریخچه '+symbol.symbol+' از قبل به‌روز است؛ هیچ داده‌ای ارسال نشد. آخرین کندل: '+bars[bars.length-1].time,'ok');stop();return;}
   say('۳/۴ — '+newBars.length+' کندل جدید؛ ارسال امن به Cloudflare…');
   const latest=newBars[newBars.length-1].time;
   const upload=await fetch(WORKER+'/collector/upload/'+encodeURIComponent(isin),{
    method:'POST',signal,
    headers:{'Content-Type':'application/json','Authorization':'Bearer '+token},
    body:JSON.stringify({isin,symbol:symbol.symbol,marketDate:latest,source:'TSETMC GetClosingPriceDailyList',candles:newBars})
   });
   const result=await upload.json().catch(()=>({}));
   if(!upload.ok||!result.ok)throw new Error('ذخیره مرکزی ناموفق: '+(result.error||upload.status));
   say('۴/۴ — موفق: '+symbol.symbol+'؛ '+newBars.length+' کندل تازه ذخیره شد. آخرین تاریخ '+result.latestDate+'؛ کل تاریخچه مرکزی '+result.candleCount+' کندل.','ok');
   stop();
  }catch(error){
   if(error?.name==='AbortError'){stop('دریافت متوقف شد.');return;}
   say('خطا: '+String(error?.message||error),'bad');stop();
  }
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',mount,{once:true});else mount();
})();