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

const scopeFn = new Function('$','instruments','isTechnicalDiscovery','opportunityMetrics',
  extractFunction('getIntradayScanCandidates') + '; return getIntradayScanCandidates();');
const controls = {
  query:{value:'alpha',disabled:false},
  industryFilter:{value:'IND-A',disabled:false},
  symbolFilter:{value:'SYM-A',disabled:false}
};
const scoped = scopeFn(id => controls[id], [
  {id:'SYM-A',name:'alpha',company:'',industryKey:'IND-A'},
  {id:'SYM-B',name:'alpha',company:'',industryKey:'IND-B'},
  {id:'SYM-C',name:'beta',company:'',industryKey:'IND-A'}
], () => true, () => ({score:1}));
assert.deepStrictEqual(scoped.map(x=>x.id), ['SYM-A'],
  'scenario 3: industry, symbol and search scope must all be preserved');
assert.deepStrictEqual([controls.query.value,controls.industryFilter.value,controls.symbolFilter.value],
  ['alpha','IND-A','SYM-A'], 'scenario 3: selected controls must remain unchanged');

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

process.stdout.write('PASS: 3 intraday screening scenarios and all 7 report metrics\n');
