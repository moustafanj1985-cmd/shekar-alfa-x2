(function(){
 'use strict';
 const $=id=>document.getElementById(id);
 const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const fmt=v=>v===null||v===undefined||v===''||!Number.isFinite(Number(v))?'—':Number(v).toLocaleString('fa-IR',{maximumFractionDigits:2});
 const pct=v=>v===null||v===undefined||!Number.isFinite(Number(v))?'—':(Number(v)>0?'+':'')+fmt(v)+'٪';
 const norm=s=>String(s||'').trim().replace(/ي/g,'ی').replace(/ك/g,'ک').replace(/\s+/g,'').toLocaleLowerCase('fa');
 let host=null,selectedId=null;
 function symbols(){
  if(window.__x2WatchlistSymbols instanceof Set)return [...window.__x2WatchlistSymbols];
  try{return JSON.parse(localStorage.getItem('shekar-alpha-x2-watchlist-v1')||'[]')}catch(e){return []}
 }
 function getStatus(x){
  const t=x.technical||{};
  if(t.finalPass===true)return ['تأیید نهایی ورود X2','ok'];
  if(t.pullbackReadyPass===true)return ['پولبک آماده بررسی','ok'];
  if(t.pullbackStatus==='watch')return ['پولبک زیر نظر','warn'];
  if(t.pullbackStatus==='invalid')return ['شکست کف ساختاری پولبک','bad'];
  if(t.pullbackStatus==='ready')return ['پولبک آماده بررسی','ok'];
  if(t.technicalScreenPass===true)return ['تأیید تکنیکال؛ منتظر شروط نهایی','warn'];
  if(typeof window.isX2Candidate==='function'&&window.isX2Candidate(x))return ['پیش‌نامزد بنیادی X2','warn'];
  if(typeof window.isTechnicalDiscovery==='function'&&window.isTechnicalDiscovery(x))return ['فرصت تکنیکال در حال بررسی','warn'];
  if(t.available===false)return ['داده تکنیکال ناکافی','warn'];
  return [x.status&&x.status!=='—'?x.status:'هنوز سیگنال تأییدشده ندارد','muted'];
 }
 function stat(label,value,cls){
  return '<div class="stat"><span class="muted">'+esc(label)+'</span><b class="'+(cls||'')+'">'+value+'</b></div>';
 }
 function levelText(items){
  return Array.isArray(items)&&items.length?items.slice(0,2).map(v=>fmt(v.price)).join(' / '):'—';
 }
 function render(){
  const list=$('watchlistItems');if(!list)return;
  if(!host){
   host=document.createElement('div');host.id='watchlistDetails';host.style.marginTop='10px';
   list.insertAdjacentElement('afterend',host);
  }
  const names=symbols();
  if(!names.length){selectedId=null;host.innerHTML='<div class="notice">برای نمایش اطلاعات، ابتدا یک نماد به دیده‌بان اضافه کن.</div>';return;}
  if(typeof instruments==='undefined'||!Array.isArray(instruments)||!instruments.length){
   host.innerHTML='<div class="notice warn">نمادها در دیده‌بان ذخیره شده‌اند؛ برای نمایش مشخصات، ابتدا «بازخوانی آخرین داده منتشرشده» را بزن.</div>';return;
  }
  const rows=names.map(name=>instruments.find(x=>norm(x.name)===norm(name)||norm(x.id)===norm(name))).filter(Boolean);
  const missing=names.filter(name=>!instruments.some(x=>norm(x.name)===norm(name)||norm(x.id)===norm(name)));
  if(selectedId===null||!rows.some(x=>String(x.id)===String(selectedId)))selectedId=rows[0]?String(rows[0].id):null;
  const x=rows.find(v=>String(v.id)===String(selectedId));
  let panel='<div class="notice">برای این نماد هنوز داده‌ای در فایل بازار وجود ندارد.</div>';
  if(x){
   const t=x.technical||{},sr=x.supportResistance||{},plan=typeof window.entryPlan==='function'?window.entryPlan(x):null;
   const [status,statusClass]=getStatus(x),frames=x.intraday?.timeframes||{};
   const frame=key=>!frames[key]||!frames[key].available?'داده ندارد':frames[key].pass?'تأیید':'رد';
   const note=t.reason||t.pullbackReason||plan?.reason||'';
   panel='<div class="card" style="margin:7px 0 0;padding:11px;background:#101c2c;border-color:#40536d">'+
    '<div class="row" style="justify-content:space-between;align-items:center"><div><b style="font-size:18px">'+esc(x.name)+'</b><div class="muted">'+esc(x.company||'نام شرکت در داده موجود نیست')+' · '+esc(x.industry||'صنعت نامشخص')+'</div></div><b class="'+statusClass+'">'+esc(status)+'</b></div>'+
    '<div class="row" style="margin-top:9px">'+
    stat('آخرین معامله',fmt(x.price)+' ریال')+stat('قیمت پایانی',fmt(x.close)+' ریال')+stat('درصد تغییر',pct(x.pct),Number(x.pct)>=0?'ok':'bad')+
    stat('حجم معاملات',fmt(x.volume))+stat('ارزش معاملات',fmt(x.value)+' ریال')+stat('تعداد معاملات',fmt(x.trades))+
    stat('P/E سهم',fmt(x.pe))+stat('میانگین P/E صنعت',fmt(x.industryAveragePe))+
    stat('خالص پول حقیقی',fmt(x.netFlow)+' ریال',Number(x.netFlow)>0?'ok':Number(x.netFlow)<0?'bad':'')+
    stat('قدرت خریدار',fmt(x.buyerPower)+'×',Number(x.buyerPower)>=1.5?'ok':Number(x.buyerPower)>0?'warn':'')+
    stat('تأیید ۳روزه',fmt(x.confirmDays)+' از ۳')+stat('امتیاز تکنیکال',fmt(t.score)+'/۱۰۰')+
    stat('RSI(14)',fmt(t.rsi14))+stat('MACD',t.macdState?esc(t.macdState):fmt(t.macd))+
    stat('روند هفتگی',t.weeklyTrendPass===true?'صعودی':t.weeklyTrendPass===false?'تأییدنشده':'داده ندارد')+
    stat('هیکن‌آشی ماهانه',t.monthlyHeikinAshi?.available?(t.monthlyHeikinAshi.trendPass?'صعودی':'تأییدنشده'):'داده ندارد')+
    stat('تازگی کندل تعدیل‌شده',t.adjustedCandleFresh===true?'به‌روز':t.adjustedCandleFresh===false?'قدیمی/ناموجود':'نامشخص')+
    stat('وضعیت PRZ',t.prz?.confluence?(t.prz.nearZone?'نزدیک ناحیه':'ناحیه دور از قیمت'):'هم‌پوشانی تأیید نشد')+
    stat('مرکز PRZ',t.prz?.center?fmt(t.prz.center)+' ریال':'—')+
    stat('حجم نسبی ۳۰روزه',fmt(t.relativeVolume30)+'×')+
    stat('حمایت‌های نزدیک',levelText(sr.supports)+' ریال')+stat('مقاومت‌های نزدیک',levelText(sr.resistances)+' ریال')+
    stat('محدوده ورود محاسباتی',plan?.low?fmt(plan.low)+' تا '+fmt(plan.high)+' ریال':'—')+
    stat('حد ضرر محاسباتی',plan?.stop?fmt(plan.stop)+' ریال':'—')+
    stat('تأیید ۴۵ دقیقه',frame('45m'))+stat('تأیید ۱۵ دقیقه',frame('15m'))+stat('تأیید ۵ دقیقه',frame('5m'))+
    '</div>'+(note?'<p class="muted" style="margin:8px 0 0">'+esc(note)+'</p>':'')+
    '<p class="muted" style="margin:5px 0 0">این تنها پنل مشخصات دیده‌بان است؛ با انتخاب نماد دیگر، همین پنل به‌روزرسانی می‌شود.</p></div>';
  }
  host.innerHTML='<h4>📊 اطلاعات و وضعیت نمادهای دیده‌بان</h4>'+
   '<div class="x2-watch-strip" role="group" aria-label="انتخاب نماد دیده‌بان">'+
    rows.map(v=>'<button type="button" class="x2-watch-tab '+(String(selectedId)===String(v.id)?'active':'')+'" data-watch-select="'+esc(v.id)+'" aria-pressed="'+(String(selectedId)===String(v.id)?'true':'false')+'">'+esc(v.name)+'</button>').join('')+
   '</div>'+
   (missing.length?'<div class="notice warn">برای این نمادها داده‌ای در فایل بازار فعلی پیدا نشد: '+missing.map(esc).join('، ')+'</div>':'')+panel;
 }
 const style=document.createElement('style');
 style.textContent='#watchlistDetails .x2-watch-strip{display:flex;flex-wrap:nowrap;gap:7px;overflow-x:auto;overflow-y:hidden;padding:5px 1px 10px;margin:4px 0 8px;white-space:nowrap;scroll-snap-type:x mandatory;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain;scrollbar-width:thin}#watchlistDetails .x2-watch-tab{flex:0 0 auto;min-width:76px;width:auto;min-height:42px;padding:7px 15px;border:1px solid #52647a;border-radius:22px;background:#26374b;color:#edf3fb;scroll-snap-align:center}#watchlistDetails .x2-watch-tab.active{background:#2677b9;border-color:#8bc9ff;box-shadow:inset 0 -3px 0 #b5ddff}#watchlistDetails .stat{flex:1 1 145px;min-width:125px}';
 document.head.appendChild(style);
 document.addEventListener('click',e=>{
  const tab=e.target.closest('[data-watch-select]');if(!tab)return;
  selectedId=String(tab.getAttribute('data-watch-select'));render();
 });
 if(typeof window.render==='function'&&!window.__x2WatchRenderWrapped){
  const original=window.render;window.render=function(){const result=original.apply(this,arguments);render();return result;};window.__x2WatchRenderWrapped=true;
 }
 const items=$('watchlistItems');
 if(items&&typeof MutationObserver!=='undefined')new MutationObserver(render).observe(items,{childList:true,subtree:true});
 render();
})();