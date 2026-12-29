(() => {
"use strict";
const $=id=>document.getElementById(id);
const n=v=>{if(v===null||v===undefined||v==="")return null;const x=Number(v);return Number.isFinite(x)?x:null};
const f=(v,d=1)=>n(v)===null?"—":Number(v).toLocaleString("fa-IR",{maximumFractionDigits:d});
const e=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const KEYS={forecast:"x2-fibo-eps-forecast-v1",nav:"x2-fibo-nav-records-v1",track:"x2-fibo-signal-tracking-v1"};
let rows=[],mode="combined",min=0,q="",marketDate="",marketData=null;
let forecasts={},navRecords=[],tracking={version:1,snapshots:[],signals:[]};
function read(key,fallback){try{const x=JSON.parse(localStorage.getItem(key)||"null");return x??fallback;}catch(_){return fallback;}}
function write(key,value){try{localStorage.setItem(key,JSON.stringify(value));return true;}catch(_){return false;}}
forecasts=read(KEYS.forecast,{});
navRecords=read(KEYS.nav,[]);
tracking=read(KEYS.track,{version:1,snapshots:[],signals:[]});
if(!tracking||!Array.isArray(tracking.snapshots)||!Array.isArray(tracking.signals))tracking={version:1,snapshots:[],signals:[]};
function build(data){
 const sm=new Map((data.screener||[]).map(x=>[String(x.InstrumentIsin||""),x]));
 const historyDates=(data.confirmationHistory?.windowDates||[]);
 const fullConfirmationWindow=historyDates.length>=3;
 return (data.market||[]).map(m=>{
  const id=String(m.instrumentIsin||""),s=sm.get(id)||{},sec=String(s.SectorCode||"");
  const t=(data.technicalStats||{})[id]||{};
  const x={id,symbol:m.symbol||s.Symbol||id,company:s.CompanyName||"",industry:(data.sectorNames||{})[sec]||s.IndustryCode||("گروه "+sec),
   price:n(m.closingPriceToday??s.ClosingPriceToday??m.lastPrice),pe:n(s.PToE),eps:n(s.Eps),roe:n(s.Roe),
   industryPe:n((data.sectorAveragePe||{})[sec]),flow:n(m.maximumCashFlow??s.MaximumCashFlow),
   power:n(m.customerPowerByFormula??s.CustomerPowerByFormula),
   relVol:n(t.relativeVolume30),days:n((data.confirmationDays||{})[id])||0,
   confirmationComplete:fullConfirmationWindow,tech:n(t.score),
   techFresh:t.available===true&&t.candleFresh===true&&n(t.candleAgeDays)!==null&&n(t.candleAgeDays)<=2,
   techAvailable:t.available===true,tradable:(m.status||{}).isOkToTrade!==false,
   closeDate:data.marketDate||"",marketName:m.marketName||s.MarketName||""};
  let fs=0;
  if(x.eps!==null&&x.eps>0)fs+=25;
  if(x.pe!==null&&x.pe>0&&x.industryPe!==null&&x.industryPe>0){
   if(x.pe<12&&x.pe<x.industryPe)fs+=35;
   else if(x.pe<x.industryPe)fs+=28;
   else if(x.pe<=x.industryPe*1.1)fs+=15;
  }
  if(x.roe!==null){if(x.roe>=25)fs+=25;else if(x.roe>=15)fs+=20;else if(x.roe>0)fs+=12;}
  if(x.flow!==null&&x.flow>0)fs+=15;
  x.fund=fs;
  let ms=0;
  if(x.flow!==null&&x.flow>0)ms+=35;
  if(x.power!==null&&x.power>=1.5)ms+=30;
  if(x.relVol!==null&&x.relVol>=2)ms+=25;
  if(x.confirmationComplete&&x.days>=2)ms+=10;
  x.money=ms;
  const hasFreshTech=x.techFresh&&x.tech!==null;
  x.combined=Math.round((fs*.35+ms*.35+(hasFreshTech?x.tech*.30:0))/(hasFreshTech?1:.70));
  x.score=mode==="fund"?x.fund:mode==="money"?x.money:x.combined;
  return x;
 }).filter(x=>x.symbol);
}
function currentList(){
 return rows.filter(x=>x.tradable&&x.score>=min&&(!q||(x.symbol+" "+x.company+" "+x.industry).toLowerCase().includes(q.toLowerCase())))
 .sort((a,b)=>b.score-a.score||(b.flow||0)-(a.flow||0));
}
function render(){
 const list=currentList();
 $("count").textContent=f(list.length,0);$("marketCount").textContent=f(rows.length,0);
 $("avgScore").textContent=list.length?f(list.reduce((a,x)=>a+x.score,0)/list.length):"—";
 $("tableBody").innerHTML=list.slice(0,50).map((x,i)=>{
  const details=mode==="fund"?"EPS "+(x.eps>0?"مثبت":"غیرمثبت/ناموجود")+" · P/E صنعت "+(x.pe!==null&&x.industryPe!==null?(x.pe<x.industryPe?"کمتر":"بالاتر/برابر"):"نامشخص")+" · ROE "+f(x.roe)+"٪":
   mode==="money"?"پول "+(x.flow>0?"مثبت":"غیرمثبت")+" · قدرت "+f(x.power,2)+" · حجم ۳۰روزه "+f(x.relVol,2)+"× · تداوم "+(x.confirmationComplete?f(x.days,0)+"/۳":"داده سه‌روزه ناقص"):
   "بنیادی "+f(x.fund,0)+" · پول "+f(x.money,0)+" · تکنیکال "+(x.techFresh?f(x.tech,0):"نامعتبر/قدیمی");
  return "<tr><td>"+f(i+1,0)+"</td><td><b>"+e(x.symbol)+"</b><small>"+e(x.company)+"</small></td><td>"+e(x.industry)+"</td><td>"+f(x.score,0)+"</td><td>"+f(x.pe)+"</td><td>"+f(x.industryPe)+"</td><td>"+f(x.eps,0)+"</td><td>"+f(x.roe)+"٪</td><td>"+f(x.flow,0)+"</td><td>"+f(x.power,2)+"×</td><td>"+f(x.relVol,2)+"×</td><td>"+(x.confirmationComplete?f(x.days,0)+"/۳":"—")+"</td><td>"+e(details)+"</td></tr>";
 }).join("")||'<tr><td colspan="13">با این فیلتر نمادی پیدا نشد.</td></tr>';
 $("tableNote").textContent=list.length>50?"نمایش ۵۰ نتیجه اول از "+f(list.length,0)+" نماد.":"امتیازها ابزار غربالگری‌اند، نه سیگنال قطعی خرید.";
}
function setMode(m){
 mode=m;document.querySelectorAll("[data-mode]").forEach(b=>b.classList.toggle("active",b.dataset.mode===mode));
 $("scoreLabel").textContent=mode==="fund"?"امتیاز بنیادی":mode==="money"?"امتیاز جریان پول":"امتیاز ترکیبی";
 rows.forEach(x=>x.score=mode==="fund"?x.fund:mode==="money"?x.money:x.combined);render();
}
function recordDailySnapshot(data){
 if(!marketDate)return;
 const prices={};
 for(const m of (data.market||[])){const p=n(m.closingPriceToday??m.lastPrice);if(m.instrumentIsin&&p!==null&&p>0)prices[String(m.instrumentIsin)]=p;}
 const existing=tracking.snapshots.find(s=>s.date===marketDate);
 if(existing){existing.prices=prices;}
 else{
  const candidates=rows.filter(x=>x.tradable&&x.combined>=60).sort((a,b)=>b.combined-a.combined).slice(0,100);
  tracking.snapshots.push({date:marketDate,prices});
  for(let i=0;i<candidates.length;i++){
   const x=candidates[i];
   if(x.price===null||x.price<=0)continue;
   tracking.signals.push({date:marketDate,isin:x.id,symbol:x.symbol,entry:x.price,score:x.combined,rank:i+1});
  }
 }
 tracking.snapshots.sort((a,b)=>a.date.localeCompare(b.date));
 tracking.snapshots=tracking.snapshots.slice(-45);
 const retained=new Set(tracking.snapshots.map(s=>s.date));
 tracking.signals=tracking.signals.filter(s=>retained.has(s.date));
 if(!write(KEYS.track,tracking))$("trackingStatus").textContent="ذخیره خودکار در حافظه مرورگر ناموفق بود؛ فضای ذخیره‌سازی را بررسی کن.";
 renderTracking();
}
function renderTracking(){
 const snaps=tracking.snapshots||[],signals=tracking.signals||[];
 $("trackingStatus").textContent="ثبت محلی در همین مرورگر · "+f(snaps.length,0)+" روز بازار · "+f(signals.length,0)+" مشاهده سیگنال. برای جمع‌آوری سابقه، صفحه را در روزهای معاملاتی باز کن.";
 const horizons=[1,5,20];
 $("trackingBody").innerHTML=horizons.map(h=>{
  const returns=[];
  for(const s of signals){
   const idx=snaps.findIndex(x=>x.date===s.date);
   if(idx<0||idx+h>=snaps.length)continue;
   const future=snaps[idx+h],p=future.prices?.[s.isin];
   if(n(p)!==null&&s.entry>0)returns.push((p/s.entry-1)*100);
  }
  if(!returns.length)return "<tr><td>"+h+" روز معاملاتی</td><td>—</td><td>—</td><td>هنوز سابقه کافی نیست</td></tr>";
  const wins=returns.filter(x=>x>0).length;
  return "<tr><td>"+h+" روز معاملاتی</td><td>"+f(returns.length,0)+"</td><td>"+f(wins/returns.length*100,1)+"٪</td><td>"+f(returns.reduce((a,b)=>a+b,0)/returns.length,2)+"٪</td></tr>";
 }).join("");
}
function renderForecasts(){
 const arr=Object.entries(forecasts||{}).map(([symbol,x])=>({symbol,...x})).sort((a,b)=>(b.updated||"").localeCompare(a.updated||""));
 $("forecastBody").innerHTML=arr.map(x=>"<tr><td>"+e(x.symbol)+"</td><td>"+f(x.eps,0)+"</td><td>"+f(x.forwardPE,2)+"</td><td>"+f(x.growth,1)+"٪</td><td>"+e(x.updated||"")+"</td></tr>").join("")||'<tr><td colspan="5">هنوز برآوردی ذخیره نشده است.</td></tr>';
}
function calculateForecast(){
 const symbol=$("forecastSymbol").value.trim();
 const revenue=n($("forecastRevenue").value),margin=n($("forecastMargin").value),shares=n($("forecastShares").value),growth=n($("forecastGrowth").value),delta=n($("forecastMarginDelta").value)||0;
 if(!symbol||revenue===null||revenue<=0||margin===null||margin<=0||margin>100||shares===null||shares<=0||growth===null||growth<=-100){$("forecastResult").textContent="نماد، فروش، حاشیه سود، تعداد سهام و رشد فروش را با مقادیر معتبر وارد کن.";return;}
 const projectedRevenue=revenue*(1+growth/100),projectedMargin=margin+delta;
 if(projectedMargin<=0||projectedMargin>100){$("forecastResult").textContent="حاشیه سود پیش‌بینی‌شده باید بین صفر و ۱۰۰ درصد باشد.";return;}
 const eps=projectedRevenue*1000*(projectedMargin/100)/shares;
 const found=rows.find(x=>x.symbol===symbol);
 const price=found?.price??null,forwardPE=price&&eps>0?price/eps:null;
 const rec={eps,forwardPE,growth,projectedRevenue,projectedMargin,updated:marketDate||new Date().toISOString().slice(0,10),assumption:"manual"};
 forecasts[symbol]=rec;
 if(!write(KEYS.forecast,forecasts)){$("forecastResult").textContent="ذخیره مرورگر ناموفق بود.";return;}
 $("forecastResult").textContent="EPS برآوردی: "+f(eps,0)+" ریال · P/E فوروارد: "+f(forwardPE,2)+" · فروش پیش‌بینی‌شده: "+f(projectedRevenue,1)+" میلیارد ریال. این خروجی سناریوی فرضی است، نه پیش‌بینی رسمی شرکت.";
 renderForecasts();
}
function saveNav(){
 const name=$("navName").value.trim(),nav=n($("navValue").value),price=n($("navPrice").value),date=$("navDate").value||marketDate;
 if(!name||nav===null||nav<=0||price===null||price<=0){$("navResult").textContent="نام صندوق، NAV هر واحد و قیمت بازار را وارد کن.";return;}
 const premium=(price/nav-1)*100;
 const rec={name,nav,price,premium,date,updatedAt:new Date().toISOString()};
 navRecords=navRecords.filter(x=>!(x.name===name&&x.date===date));navRecords.push(rec);navRecords=navRecords.slice(-200);
 if(!write(KEYS.nav,navRecords)){$("navResult").textContent="ذخیره مرورگر ناموفق بود.";return;}
 $("navResult").textContent=(premium>0?"حباب مثبت ":premium<0?"تخفیف ":"برابری با NAV ")+f(Math.abs(premium),2)+"٪ · تاریخ داده: "+date+" · اعداد باید از منبع رسمی صندوق وارد شوند.";
 renderNav();
}
function renderNav(){
 $("navBody").innerHTML=[...navRecords].sort((a,b)=>(b.date||"").localeCompare(a.date||"")).slice(-50).reverse().map(x=>"<tr><td>"+e(x.name)+"</td><td>"+e(x.date)+"</td><td>"+f(x.nav,0)+"</td><td>"+f(x.price,0)+"</td><td>"+(x.premium>0?"+":"")+f(x.premium,2)+"٪</td></tr>").join("")||'<tr><td colspan="5">هنوز اطلاعات NAV ثبت نشده است.</td></tr>';
}
function exportTracking(){
 const blob=new Blob([JSON.stringify({tracking,forecasts,navRecords},null,2)],{type:"application/json"});
 const url=URL.createObjectURL(blob),a=document.createElement("a");a.href=url;a.download="shekar-alpha-analysis-history.json";a.click();URL.revokeObjectURL(url);
}
async function load(){
 $("status").textContent="در حال دریافت snapshot عمومی بازار…";
 try{
  const r=await fetch("./data/market.json?ts="+Date.now(),{cache:"no-store"});if(!r.ok)throw Error("HTTP "+r.status);
  const d=await r.json();if(!Array.isArray(d.market)||!Array.isArray(d.screener))throw Error("ساختار داده بازار ناقص است");
  marketData=d;marketDate=d.marketDate||"";rows=build(d);
  $("marketDate").textContent=marketDate||"نامشخص";$("fetchedAt").textContent=d.fetchedAtUtc||"نامشخص";
  $("status").textContent="داده دریافت شد؛ "+f(rows.length,0)+" نماد قابل ارزیابی. منبع: "+(d.marketSource||d.source||"نامشخص");
  setMode(mode);recordDailySnapshot(d);renderForecasts();renderNav();
 }catch(err){$("status").textContent="دریافت داده ناموفق بود: "+err.message+" · ابتدا از صفحه اصلی برنامه داده بازار را بازخوانی کن.";$("tableBody").innerHTML='<tr><td colspan="13">داده‌ای در دسترس نیست.</td></tr>';}
}
document.querySelectorAll("[data-mode]").forEach(b=>b.addEventListener("click",()=>setMode(b.dataset.mode)));
$("minScore").addEventListener("change",ev=>{min=Number(ev.target.value)||0;render();});
$("search").addEventListener("input",ev=>{q=ev.target.value.trim();render();});
$("reload").addEventListener("click",load);
$("forecastSave").addEventListener("click",calculateForecast);
$("navSave").addEventListener("click",saveNav);
$("trackingExport").addEventListener("click",exportTracking);
$("forecastSymbol").addEventListener("change",()=>{const x=rows.find(r=>r.symbol===$("forecastSymbol").value.trim());if(x&&x.eps!==null)$("forecastCurrentEps").textContent="EPS گزارش‌شده در snapshot: "+f(x.eps,0)+" ریال · قیمت پایانی: "+f(x.price,0)+" ریال";else $("forecastCurrentEps").textContent="نماد در snapshot فعلی پیدا نشد یا EPS ندارد.";});
renderTracking();renderForecasts();renderNav();load();
})();