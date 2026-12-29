(() => {
"use strict";
const $=id=>document.getElementById(id);
const n=v=>{if(v===null||v===undefined||v==="")return null;const x=Number(v);return Number.isFinite(x)?x:null};
const f=(v,d=1)=>n(v)===null?"—":Number(v).toLocaleString("fa-IR",{maximumFractionDigits:d});
const e=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let rows=[],mode="combined",min=0,q="";
function build(data){
 const sm=new Map((data.screener||[]).map(x=>[String(x.InstrumentIsin||""),x]));
 return (data.market||[]).map(m=>{
  const id=String(m.instrumentIsin||""),s=sm.get(id)||{},sec=String(s.SectorCode||"");
  const det=(data.detailStats||{})[id]||{},t=(data.technicalStats||{})[id]||{};
  const vol=n(m.tradeQuantity??s.TradeQuantity),avgVol=n(det.volumeAvg30Days),val=n(m.tradeCapital??s.TradeCapital),avgVal=n(det.capitalAvg30Days);
  const x={id,symbol:m.symbol||s.Symbol||id,company:s.CompanyName||"",industry:(data.sectorNames||{})[sec]||("گروه "+sec),
   pe:n(s.PToE),eps:n(s.Eps),roe:n(s.Roe),industryPe:n((data.sectorAveragePe||{})[sec]),
   flow:n(m.maximumCashFlow??s.MaximumCashFlow),power:n(m.customerPowerByFormula??s.CustomerPowerByFormula),
   relVol:avgVol&&vol!==null?vol/avgVol:n(m.suspiciousValue??s.SuspiciousValue),
   valRatio:avgVal&&val!==null?val/avgVal:null,days:n((data.confirmationDays||{})[id])||0,
   tech:n(t.score),techOk:t.available===true,tradable:(m.status||{}).isOkToTrade!==false};
  let fs=0;
  if(x.eps!==null&&x.eps>0)fs+=25;
  if(x.pe!==null&&x.pe>0&&x.industryPe!==null&&x.industryPe>0){if(x.pe<12&&x.pe<x.industryPe)fs+=35;else if(x.pe<x.industryPe)fs+=28;else if(x.pe<=x.industryPe*1.1)fs+=15;}
  if(x.roe!==null){if(x.roe>=25)fs+=25;else if(x.roe>=15)fs+=20;else if(x.roe>0)fs+=12;}
  if(x.flow!==null&&x.flow>0)fs+=15;
  x.fund=fs;
  let ms=0;if(x.flow!==null&&x.flow>0)ms+=30;if(x.power!==null&&x.power>=1.5)ms+=25;if(x.relVol!==null&&x.relVol>=2)ms+=20;if(x.valRatio!==null&&x.valRatio>1)ms+=15;if(x.days>=2)ms+=10;
  x.money=ms;
  const total=(fs*.35)+(ms*.35)+(x.techOk&&x.tech!==null?x.tech*.30:0);
  x.combined=Math.round(total/(x.techOk&&x.tech!==null?1:.70));
  return x;
 }).filter(x=>x.symbol);
}
function render(){
 const list=rows.filter(x=>x.tradable&&x.score>=min&&(!q||(x.symbol+" "+x.company+" "+x.industry).toLowerCase().includes(q.toLowerCase()))).sort((a,b)=>b.score-a.score||(b.flow||0)-(a.flow||0));
 $("count").textContent=f(list.length,0);$("marketCount").textContent=f(rows.length,0);
 $("avgScore").textContent=list.length?f(list.reduce((a,x)=>a+x.score,0)/list.length):"—";
 $("tableBody").innerHTML=list.slice(0,50).map((x,i)=>{
  const details=mode==="fund"?"EPS "+(x.eps>0?"مثبت":"غیرمثبت/ناموجود")+" · P/E صنعت "+(x.pe!==null&&x.industryPe!==null?(x.pe<x.industryPe?"کمتر":"بالاتر/برابر"):"نامشخص")+" · ROE "+f(x.roe)+"٪":mode==="money"?"پول "+(x.flow>0?"مثبت":"غیرمثبت")+" · قدرت "+f(x.power,2)+" · حجم "+f(x.relVol,2)+"× · ارزش "+f(x.valRatio,2)+"× · تداوم "+f(x.days,0)+"/۳":"بنیادی "+f(x.fund,0)+" · پول "+f(x.money,0)+" · تکنیکال "+(x.techOk?f(x.tech,0):"بدون داده");
  return "<tr><td>"+f(i+1,0)+"</td><td><b>"+e(x.symbol)+"</b><small>"+e(x.company)+"</small></td><td>"+e(x.industry)+"</td><td>"+f(x.score,0)+"</td><td>"+f(x.pe)+"</td><td>"+f(x.industryPe)+"</td><td>"+f(x.eps,0)+"</td><td>"+f(x.roe)+"٪</td><td>"+f(x.flow,0)+"</td><td>"+f(x.power,2)+"×</td><td>"+f(x.relVol,2)+"×</td><td>"+f(x.days,0)+"/۳</td><td>"+e(details)+"</td></tr>";
 }).join("")||'<tr><td colspan="13">با این فیلتر نمادی پیدا نشد.</td></tr>';
 $("tableNote").textContent=list.length>50?"نمایش ۵۰ نتیجه اول از "+f(list.length,0)+" نماد.":"امتیازها ابزار غربالگری‌اند، نه سیگنال قطعی خرید.";
}
function setMode(m){mode=m;document.querySelectorAll("[data-mode]").forEach(b=>b.classList.toggle("active",b.dataset.mode===mode));$("scoreLabel").textContent=mode==="fund"?"امتیاز بنیادی":mode==="money"?"امتیاز جریان پول":"امتیاز ترکیبی";rows.forEach(x=>x.score=mode==="fund"?x.fund:mode==="money"?x.money:x.combined);render();}
async function load(){
 $("status").textContent="در حال دریافت snapshot عمومی بازار…";
 try{const r=await fetch("./data/market.json?ts="+Date.now(),{cache:"no-store"});if(!r.ok)throw Error("HTTP "+r.status);const d=await r.json();if(!Array.isArray(d.market)||!Array.isArray(d.screener))throw Error("ساختار داده بازار ناقص است");rows=build(d);$("marketDate").textContent=d.marketDate||"نامشخص";$("fetchedAt").textContent=d.fetchedAtUtc||"نامشخص";$("status").textContent="داده دریافت شد؛ "+f(rows.length,0)+" نماد قابل ارزیابی.";setMode(mode);}
 catch(err){$("status").textContent="دریافت داده ناموفق بود: "+err.message+" · ابتدا از صفحه اصلی برنامه داده بازار را بازخوانی کن.";$("tableBody").innerHTML='<tr><td colspan="13">داده‌ای در دسترس نیست.</td></tr>';}
}
document.querySelectorAll("[data-mode]").forEach(b=>b.addEventListener("click",()=>setMode(b.dataset.mode)));
$("minScore").addEventListener("change",ev=>{min=Number(ev.target.value)||0;render();});
$("search").addEventListener("input",ev=>{q=ev.target.value.trim();render();});
$("reload").addEventListener("click",load);
load();
})();