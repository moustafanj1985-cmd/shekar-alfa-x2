(function(){
 'use strict';
 const style=document.createElement('style');style.textContent="\n#watchlistDetails .x2-watch-strip{display:flex;flex-wrap:nowrap;gap:7px;overflow-x:auto;overflow-y:hidden;padding:5px 1px 10px;margin:4px 0 8px;white-space:nowrap;scroll-snap-type:x mandatory;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain;scrollbar-width:thin}\n#watchlistDetails .x2-watch-tab{flex:0 0 auto;min-width:76px;width:auto;min-height:42px;padding:7px 15px;border:1px solid #52647a;border-radius:22px;background:#26374b;color:#edf3fb;scroll-snap-align:center}\n#watchlistDetails .x2-watch-tab.active{background:#2677b9;border-color:#8bc9ff;box-shadow:inset 0 -3px 0 #b5ddff}\n#watchlistDetails .x2-watch-card{margin-top:7px}\n#watchlistDetails .x2-watch-card [data-watch-toggle]{display:none}\n";document.head.appendChild(style);
 const $=id=>document.getElementById(id);
 const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const fmt=v=>v===null||v===undefined||v===''||!Number.isFinite(Number(v))?'—':Number(v).toLocaleString('fa-IR',{maximumFractionDigits:2});
 const pct=v=>v===null||v===undefined||!Number.isFinite(Number(v))?'—':(Number(v)>0?'+':'')+fmt(v)+'٪';
 const norm=s=>String(s||'').trim().replace(/ي/g,'ی').replace(/ك/g,'ک').replace(/\s+/g,'').toLocaleLowerCase('fa');
 let host=null;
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
 let selectedId=null;
 function card(x){
  const t=x.technical||{},sr=x.supportResistance||{},plan=typeof window.entryPlan==='function'?window.entryPlan(x):null;
  const [status,statusClass]=getStatus(x);
  const frames=x.intraday?.timeframes||{};
  const frame=(key)=>!frames[key]||!frames[key].available?'داده ندارد':frames[key].pass?'تأیید':'رد';
  const pe=x.pe,industryPe=x.industryAveragePe;
  const statusNote=t.reason||t.pullbackReason||plan?.reason||'';
  const expanded=String(selectedId)===String(x.id);
  const detail='<div class="row" style="margin-top:8px">'+
    stat('آخرین معامله',fmt(x.price)+' ریال')+
    stat('قیمت پایانی',fmt(x.close)+' ریال')+
    stat('درصد تغییر',pct(x.pct),Number(x.pct)>=0?'ok':'bad')+
    stat('حجم معاملات',fmt(x.volume))+
    stat('ارزش معاملات',fmt(x.value)+' ریال')+
    stat('تعداد معاملات',fmt(x.trades))+
    stat('P/E سهم',fmt(pe))+
    stat('میانگین P/E صنعت',fmt(industryPe))+
    stat('خالص پول حقیقی',fmt(x.netFlow)+' ریال',Number(x.netFlow)>0?'ok':Number(x.netFlow)<0?'bad':'')+
    stat('قدرت خریدار',fmt(x.buyerPower)+'×',Number(x.buyerPower)>=1.5?'ok':Number(x.buyerPower)>0?'warn':'')+
    stat('تأیید ۳روزه',fmt(x.confirmDays)+' از ۳')+
    stat('امتیاز تکنیکال',fmt(t.score)+'/۱۰۰')+
    stat('RSI(14)',fmt(t.rsi14))+
    stat('MACD',t.macdState?esc(t.macdState):fmt(t.macd))+
    stat('روند هفتگی',t.weeklyTrendPass===true?'صعودی':t.weeklyTrendPass===false?'تأییدنشده':'داده ندارد')+
    stat('حجم نسبی ۳۰روزه',fmt(t.relativeVolume30)+'×')+
    stat('حمایت‌های نزدیک',levelText(sr.supports)+' ریال')+
    stat('مقاومت‌های نزدیک',levelText(sr.resistances)+' ریال')+
    stat('محدوده ورود محاسباتی',plan?.low?fmt(plan.low)+' تا '+fmt(plan.high)+' ریال':'—')+
    stat('حد ضرر محاسباتی',plan?.stop?fmt(plan.stop)+' ریال':'—')+
    stat('تأیید ۴۵ دقیقه',frame('45m'))+
    stat('تأیید ۱۵ دقیقه',frame('15m'))+
    stat('تأیید ۵ دقیقه',frame('5m'))+
   '</div>'+
   (statusNote?'<p class="muted" style="margin:7px 0">'+esc(statusNote)+'</p>':'')+
   '<div class="row"><button type="button" data-watch-open="'+esc(x.id)+'">بازکردن پرونده کامل و نمودار</button><span class="muted">اطلاعات از آخرین فایل بازار بارگذاری‌شده؛ موارد فاقد داده با «—» مشخص‌اند.</span></div>';
  return '<article class="card x2-watch-card" data-watch-card="'+esc(x.id)+'" style="margin:6px 0;padding:9px;background:#101c2c;border-color:#40536d">'+
   '<button type="button" data-watch-toggle="'+esc(x.id)+'" aria-expanded="'+(expanded?'true':'false')+'" style="width:100%;display:flex;align-items:center;justify-content:space-between;gap:8px;text-align:right;background:transparent;color:inherit;border:0;padding:4px;cursor:pointer">'+
    '<span style="display:flex;flex-direction:column;align-items:flex-start;gap:4px"><b style="font-size:16px">'+esc(x.name)+'</b><span class="muted">'+fmt(x.price)+' ریال · '+pct(x.pct)+'</span></span>'+
    '<span style="display:flex;flex-direction:column;align-items:flex-end;gap:4px"><b class="'+statusClass+'">'+esc(status)+'</b><span class="muted">'+(expanded?'▲ بستن جزئیات':'▼ مشاهده اطلاعات')+'</span></span>'+
   '</button>'+
   (expanded?'<div class="muted" style="margin:4px 4px 8px">'+esc(x.company||'نام شرکت در داده موجود نیست')+' · '+esc(x.industry||'صنعت نامشخص')+'</div>'+detail:'')+
  '</article>';
 }
 function render(){
  const list=$('watchlistItems');if(!list)return;
  if(!host){
   host=document.createElement('div');host.id='watchlistDetails';host.style.marginTop='10px';
   list.insertAdjacentElement('afterend',host);
  }
  const names=symbols();
  if(!names.length){host.innerHTML='<div class="notice">برای نمایش اطلاعات، ابتدا یک نماد به دیده‌بان اضافه کن.</div>';return;}
  if(typeof instruments==='undefined'||!Array.isArray(instruments)||!instruments.length){
   host.innerHTML='<div class="notice warn">نمادها ذخیره شده‌اند؛ برای نمایش اطلاعات، ابتدا «بازخوانی آخرین داده منتشرشده» را بزن.</div>';return;
  }
  const rows=names.map(name=>instruments.find(x=>norm(x.name)===norm(name)||norm(x.id)===norm(name))).filter(Boolean);
  const missing=names.filter(name=>!instruments.some(x=>norm(x.name)===norm(name)||norm(x.id)===norm(name)));
  if(selectedId!==null&&!rows.some(x=>String(x.id)===String(selectedId)))selectedId=null;
  host.innerHTML='<h4>📊 دیده‌بان شخصی · برای دیدن اطلاعات، نماد را انتخاب کن</h4>'+
   '<div class="x2-watch-strip" role="group" aria-label="انتخاب نماد دیده‌بان">'+
    rows.map(x=>'<button type="button" class="x2-watch-tab '+(String(selectedId)===String(x.id)?'active':'')+'" data-watch-toggle="'+esc(x.id)+'" aria-pressed="'+(String(selectedId)===String(x.id)?'true':'false')+'">'+esc(x.name)+'</button>').join('')+
   '</div>'+
   (missing.length?'<div class="notice warn">برای این نمادها در فایل بازار فعلی داده پیدا نشد: '+missing.map(esc).join('، ')+'</div>':'')+
   (rows.length?(selectedId!==null?card(rows.find(x=>String(x.id)===String(selectedId))):'<div class="notice">برای مشاهده اطلاعات، یکی از نمادهای نوار بالا را انتخاب کن.</div>'):'<div class="notice">هنوز داده‌ای برای نمادهای دیده‌بان دریافت نشده است.</div>');
 }
 document.addEventListener('click',e=>{
  const toggle=e.target.closest('[data-watch-toggle]');
  if(toggle){selectedId=String(toggle.getAttribute('data-watch-toggle'));render();return;}
  const b=e.target.closest('[data-watch-open]');if(!b)return;
  const id=b.getAttribute('data-watch-open');
  const x=typeof instruments!=='undefined'&&instruments.find(v=>String(v.id)===String(id));
  if(!x)return;
  const sel=$('chartSymbol');if(sel){sel.value=x.id;if(typeof drawSelectedChart==='function')drawSelectedChart();}
  const detail=$('symbolDetail');if(detail){detail.style.display='block';detail.scrollIntoView({behavior:'smooth',block:'start'});}
 });
 const original=window.render;
 if(typeof original==='function'){
  window.render=function(){const result=original.apply(this,arguments);render();return result;};
 }
 const items=$('watchlistItems');
 if(items&&typeof MutationObserver!=='undefined')new MutationObserver(render).observe(items,{childList:true,subtree:true});
 render();
})();