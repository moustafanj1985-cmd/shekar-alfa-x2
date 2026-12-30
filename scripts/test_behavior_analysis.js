const fs = require('fs');
const assert = require('assert');
const source = fs.readFileSync('index.html', 'utf8');
function extractFunction(name) {
  const marker = 'function ' + name + '(';
  const start = source.indexOf(marker);
  assert(start >= 0, 'missing function: ' + name);
  const brace = source.indexOf('{', start);
  let depth = 0, quote = null, escaped = false;
  for (let i = brace; i < source.length; i++) {
    const c = source[i];
    if (quote) {
      if (escaped) escaped = false;
      else if (c === '\\') escaped = true;
      else if (c === quote) quote = null;
      continue;
    }
    if (c === "'" || c === '"' || c === '`') { quote = c; continue; }
    if (c === '{') depth++;
    if (c === '}' && --depth === 0) return source.slice(start, i + 1);
  }
  throw new Error('unterminated function: ' + name);
}
const analyze = new Function(extractFunction('analyzeCandlePriceAction') + '; return analyzeCandlePriceAction;')();
const flatBars = Array.from({length:24}, (_,i) => ({time:'2026-12-'+String(i+1).padStart(2,'0'),open:97,high:100,low:95,close:98,volume:100}));
const demand = flatBars.slice();
demand[demand.length-1] = {time:'2026-12-24',open:96,high:100,low:90,close:99,volume:250};
const d = analyze(demand, {}, false);
assert.strictEqual(d.available,true);
assert.strictEqual(d.demandAbsorption,true,'lower wick + high volume + strong close should flag possible demand absorption');
assert.strictEqual(d.perCapitaKnown,false,'intraday analysis must not inherit daily investor-flow fields');
const supply = flatBars.slice();
supply[supply.length-1] = {time:'2026-12-24',open:99,high:110,low:95,close:96,volume:250};
assert.strictEqual(analyze(supply,{},false).supplyAbsorption,true,'upper wick + high volume + weak close should flag possible supply');
const daily = analyze(demand,{individualBuyPerCapita:1800,individualSellPerCapita:1200,individualBuyMinusSellPerCapital:600,buyerPower:1.7},true);
assert.strictEqual(daily.perCapitaKnown,true);
assert.strictEqual(daily.perCapitaRatio,1.5);
assert.strictEqual(daily.flowBias,'buy');
assert.strictEqual(daily.power,1.7);
const incomplete = demand.map((b,i)=>({...b,partial:i>18}));
assert.strictEqual(analyze(incomplete,{},false).available,true,'partial bars should be excluded');
assert.strictEqual(analyze(incomplete.slice(-7),{},false).available,false,'fewer than eight complete bars must be unavailable');
assert(source.includes("renderPriceAction(cs,x,'روزانه',true)"),'daily panel must receive daily investor-flow context');
assert(source.includes('renderPriceAction(v?.available?bars:[],x,label,false)'),'intraday panels must not reuse daily flow');
assert(source.includes('individualBuyMinusSellPerCapital:num(o.individualBuyMinusSellPerCapital)'),'per-capita source fields must be normalized');
assert(source.includes('جمع‌بندی هم‌جهتی رفتار چندتایم‌فریمی'),'cross-timeframe consensus must be rendered');
process.stdout.write('PASS: candle structure, absorption heuristics, daily-only investor flow, partial-bar exclusion, and multi-timeframe behavior wiring\\n');
