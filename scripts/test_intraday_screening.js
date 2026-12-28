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

const confirmed = { id:'PASS', technical:{discoveryPass:true}, intraday:{timeframes:{
  '45m':{available:true,pass:true}, '15m':{available:true,pass:true}
}}};
const rejected = { id:'NO', technical:{discoveryPass:true}, intraday:{timeframes:{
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

const scopeFn = new Function('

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
       rowClickHandler.includes('drawSelectedChart()'),
  'clicking a result must open that symbol in the detail chart');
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

process.stdout.write('PASS: full-market scope, 20-session intraday scan, dual-timeframe checks, 7 report metrics, and screener list persistence\n');
,'instruments','isTechnicalDiscovery','opportunityMetrics',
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
  'scenario 5: intraday results must display full-market passes regardless of UI filters');
const scanFunction = extractFunction('ensureIntradayForScan');
assert(scanFunction.includes('const historySessions=20') &&
       scanFunction.includes('loadIntradayForSelected(x,-1,true,true,historySessions)'),
  'scenario 4: intraday scan must use 20 sessions for 45m/15m confirmation');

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
       rowClickHandler.includes('drawSelectedChart()'),
  'clicking a result must open that symbol in the detail chart');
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

process.stdout.write('PASS: 3 intraday scenarios, 7 report metrics, and screener list persistence on symbol selection\n');
