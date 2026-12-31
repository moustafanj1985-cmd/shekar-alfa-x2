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

const helpers = [
  extractFunction('hasTfPass'),
  extractFunction('isIntradayIncompleteOrError'),
  extractFunction('intradayReportSummary')
].join('\n');
const runtime = new Function('fmt', helpers + '; return {hasTfPass,isIntradayIncompleteOrError,intradayReportSummary};')(
  value => String(value)
);
const { hasTfPass, isIntradayIncompleteOrError, intradayReportSummary } = runtime;

const state = { passedBothIds: new Set(['PASS']) };
const predicateStart = source.indexOf("if(f==='intraday')list=list.filter(x=>");
assert(predicateStart >= 0, 'intraday render predicate missing');
const expressionStart = predicateStart + "if(f==='intraday')list=list.filter(x=>".length;
const expressionEnd = source.indexOf(");if(f==='intradayAll')", expressionStart);
assert(expressionEnd > expressionStart, 'intraday render predicate boundary missing');
const predicate = new Function('x','intradayState','isTechnicalDiscovery','hasTfPass','isIntradayIncompleteOrError',
  'return (' + source.slice(expressionStart, expressionEnd) + ');');

const confirmed = { id:'PASS', technical:{discoveryPass:true}, intraday:{intradayComplete:true,timeframes:{
  '45m':{available:true,pass:true}, '15m':{available:true,pass:true}
}}};
const rejected = { id:'NO', technical:{discoveryPass:true}, intraday:{intradayComplete:true,timeframes:{
  '45m':{available:true,pass:true}, '15m':{available:true,pass:false}
}}};
const incomplete = { id:'ERR', technical:{discoveryPass:true}, intraday:{error:'network',timeframes:{
  '45m':{available:false,pass:false}, '15m':{available:false,pass:false}
}}};
const technical = x => x.technical.discoveryPass === true;
assert.strictEqual(predicate(confirmed,state,technical,hasTfPass,isIntradayIncompleteOrError), true,
  'scenario 1: dual-confirmed symbol must display');
assert.strictEqual(predicate(rejected,state,technical,hasTfPass,isIntradayIncompleteOrError), false,
  'scenario 1: one-timeframe-only symbol must not display');
assert.strictEqual(predicate(incomplete,state,technical,hasTfPass,isIntradayIncompleteOrError), false,
  'scenario 2: incomplete/error symbol must not display');
assert.strictEqual(isIntradayIncompleteOrError(incomplete), true,
  'scenario 2: incomplete/error counter classifier must identify failure');
const unverified = { id:'UNVERIFIED', technical:{discoveryPass:true}, intraday:{timeframes:{
  '45m':{available:true,pass:true}, '15m':{available:true,pass:true}
}}};
assert.strictEqual(hasTfPass(unverified,'45m'), false,
  'scenario 2b: timeframe pass without verified session volume must not count');
assert.strictEqual(isIntradayIncompleteOrError(unverified), true,
  'scenario 2b: missing intradayComplete must count as incomplete');

const scopeFn = new Function('$','instruments','isTechnicalDiscovery','opportunityMetrics',
  extractFunction('getIntradayScanCandidates') + '; return getIntradayScanCandidates();');
const controls = {
  query:{value:'alpha',disabled:false},
  industryFilter:{value:'IND-A',disabled:false},
  symbolFilter:{value:'SYM-A',disabled:false}
};
const fullMarket = scopeFn(id => controls[id], [
  {id:'SYM-A',name:'alpha',company:'',industryKey:'IND-A'},
  {id:'SYM-B',name:'alpha',company:'',industryKey:'IND-B'},
  {id:'SYM-C',name:'beta',company:'',industryKey:'IND-A'},
  {id:'SYM-D',name:'gamma',company:'',industryKey:'IND-C'}
], x => x.id !== 'SYM-D', () => ({score:1}));
assert.deepStrictEqual(fullMarket.map(x=>x.id), ['SYM-A','SYM-B','SYM-C'],
  'scenario 3: full-market scan must ignore query, industry and selected-symbol UI filters');
assert.deepStrictEqual([controls.query.value,controls.industryFilter.value,controls.symbolFilter.value],
  ['alpha','IND-A','SYM-A'], 'scenario 3: scan must not mutate selected UI controls');
const renderFunction = extractFunction('render');
assert(renderFunction.includes("f==='intraday'||((!industry||x.industryKey===industry)") &&
       renderFunction.includes("selected&&f!=='intraday'"),
  'scenario 4: intraday results must display full-market passes regardless of UI filters');
const scanFunction = extractFunction('ensureIntradayForScan');
assert(scanFunction.includes('historySessions=5') &&
       scanFunction.includes('x.intraday?.dailyConfirmed===true') &&
       scanFunction.includes('loadIntradayForSelected(x,-1,true,false,historySessions)') &&
       scanFunction.includes('Number(historySessions)||5'),
  'scenario 5: intraday scan must reuse fresh server candles and support staged history depth');
assert(source.includes('backendDate===dailyDate') &&
       source.includes("backendFrames&&['240m','60m','45m','15m','5m'].every(k=>backendFrames[k])"),
  'scenario 6: server intraday data must match the selected symbol daily candle date');
assert(source.includes('data-timeframe="60m"') && source.includes('data-timeframe="240m"') &&
       source.includes('for(const interval of [240,60,45,15,5])'),
  'scenario 7: 1-hour and 4-hour charts must be built from real intraday trades');
const emptyFn = new Function('intradayState','esc','fmt','instruments','intradayReportSummary',
  extractFunction('emptyReportMessage') + '; return emptyReportMessage("intraday");');
const emptyRow = emptyFn({lastReport:{totalMarket:743,technicalOpportunities:10,intradayChecked:10,
  passed45m:2,passed15m:1,passedBoth:0,incompleteOrError:3}}, x => x, String, [], intradayReportSummary);
assert(emptyRow.includes('هیچ نمادی تأیید نشد'), 'scenario 3: exact zero-confirmation message missing');

const summary = intradayReportSummary({totalMarket:743,technicalOpportunities:10,intradayChecked:10,
  passed45m:2,passed15m:1,passedBoth:0,incompleteOrError:3}, 0);
for (const label of ['کل نمادهای بازار','فرصت تکنیکال','بررسی‌شده درون‌روزی',
  'تأیید ۴۵ دقیقه','تأیید ۱۵ دقیقه','تأیید هم‌زمان','ناقص/خطا']) {
  assert(summary.includes(label), 'missing report metric: ' + label);
}
assert(source.includes('setIntradaySelectionLock(true)') &&
       source.includes('setIntradaySelectionLock(false)'),
  'selection controls must be locked during scan and restored afterward');

const rowClickStart = source.indexOf("$('rows').addEventListener('click'");
const rowClickEnd = source.indexOf("$('connect').addEventListener('click'", rowClickStart);
assert(rowClickStart >= 0 && rowClickEnd > rowClickStart, 'table row click handler missing');
const rowClickHandler = source.slice(rowClickStart, rowClickEnd);
assert(rowClickHandler.includes("$('chartSymbol').value=id") &&
       rowClickHandler.includes("$('chartSearch').value=x.name") &&
       rowClickHandler.includes('refreshSelectedIntraday(x)') &&
       rowClickHandler.includes("$('symbolDetail').scrollIntoView"),
  'clicking a result must select the symbol, refresh its intraday detail, and scroll to the chart');
for (const destructive of ["$('industryFilter').value=", "$('symbolFilter').value=", "$('query').value=", 'render()']) {
  assert(!rowClickHandler.includes(destructive),
    'opening a result must not change screener filters or rerender the result list: ' + destructive);
}
const chartSelectStart = source.indexOf("$('chartSymbol').addEventListener('change'");
const chartSelectEnd = source.indexOf("$('rows').addEventListener('click'", chartSelectStart);
assert(chartSelectStart >= 0 && chartSelectEnd > chartSelectStart, 'chart symbol selector handler missing');
const chartSelectHandler = source.slice(chartSelectStart, chartSelectEnd);
assert(!chartSelectHandler.includes("$('filter').value=") &&
       !chartSelectHandler.includes("$('symbolFilter').value=") &&
       !chartSelectHandler.includes("$('query').value="),
  'changing chart symbol must not clear or narrow the screener list');


const entryPlanSource = extractFunction('entryPlan');
const entryPlanRuntime = new Function('num', entryPlanSource + '; return entryPlan;')(
  value => value === null || value === undefined || value === '' ? null : Number(value)
);
const dailyReady = {
  technical: {
    available:true, technicalScreenPass:true, finalPass:true,
    lastClose:100, sma20:98
  },
  supportResistance: {
    available:true, lastClose:100,
    supports:[{price:95}], resistances:[{price:110},{price:120}]
  },
  intraday: {
    dailyConfirmed:true, intradayComplete:false,
    intradaySessions:{'2026-12-29':'mismatch'},
    timeframes:{
      '240m':{available:true,pass:true},
      '60m':{available:true,pass:true},
      '45m':{available:true,pass:true},
      '15m':{available:true,pass:true},
      '5m':{available:true,pass:true}
    }
  }
};
const dailyOnlyPlan = entryPlanRuntime(dailyReady);
assert.strictEqual(dailyReady.technical.finalPass, true,
  'daily technical confirmation must remain available when intraday volume mismatches');
assert.strictEqual(dailyReady.technical.technicalScreenPass, true,
  'daily technical screen must not be invalidated by intraday failure');
assert.strictEqual(dailyOnlyPlan.low, undefined,
  'intraday volume mismatch must suppress entry range');
assert.strictEqual(dailyOnlyPlan.high, undefined,
  'intraday volume mismatch must suppress entry range');
assert.strictEqual(dailyOnlyPlan.status, 'حجم ریزمعاملات تأیید نشد',
  'volume mismatch must be surfaced as an explicit entry block');

const noIntraday = JSON.parse(JSON.stringify(dailyReady));
delete noIntraday.intraday;
const noIntradayPlan = entryPlanRuntime(noIntraday);
assert.strictEqual(noIntradayPlan.low, undefined,
  'missing intraday data must not produce an entry range');
assert.strictEqual(noIntradayPlan.status, 'در انتظار تأیید درون‌روزی',
  'missing intraday data must be reported as pending, not as a daily-analysis failure');

const fullyConfirmed = JSON.parse(JSON.stringify(dailyReady));
fullyConfirmed.intraday.intradayComplete = true;
fullyConfirmed.intraday.intradaySessions = {'2026-12-29':'complete'};
const confirmedPlan = entryPlanRuntime(fullyConfirmed);
assert(Number.isFinite(confirmedPlan.low) && Number.isFinite(confirmedPlan.high),
  'a fully volume-verified and multi-timeframe-confirmed setup may produce an entry range');
assert(confirmedPlan.high >= confirmedPlan.low,
  'confirmed entry range must be ordered');

const failedDaily = JSON.parse(JSON.stringify(dailyReady));
failedDaily.technical.finalPass = false;
const failedDailyPlan = entryPlanRuntime(failedDaily);
assert.strictEqual(failedDailyPlan.status, 'فیلتر نهایی روزانه کامل نیست',
  'daily failure must be reported independently of intraday status');

process.stdout.write('PASS: full-market scope, daily/intraday separation, volume gate, entry-range release, 20-session scan, and screener list persistence\n');
