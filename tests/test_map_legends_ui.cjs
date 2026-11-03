const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const elements = new Map();
function el(id) {
  if (!elements.has(id)) elements.set(id, {value:'', handlers:{}, classList:{add(){},remove(){}},
    addEventListener(event, handler){this.handlers[event]=handler;}});
  return elements.get(id);
}
const levels = [{value:0,color:'#99cc99',opacity:1},{value:2,color:'#ccffcc',opacity:1},
  {value:100,color:'#990000',opacity:.6}];
const catalog = {presets:[{id:'cs',layer:'Cs-137',name:'Cs',levels}],defaults:{'Cs-137':'cs'},revision:0};
const context = vm.createContext({document:{getElementById:el,dispatchEvent(){}},window:{},
  api:async()=>catalog, escapeHtml:s=>String(s),state:{canExport:true},console});
vm.runInContext(fs.readFileSync('src/pgss/web/static/map-legends.js','utf8'),context);
(async()=>{
  const legends = context.window.PGSSLegends;
  await legends.setLayer('Cs-137');
  assert.equal(legends.current().id,'cs');
  assert.equal(legends.classify(null,levels),null);
  assert.equal(legends.classify(-1,levels),0);
  assert.equal(legends.classify(1.99,levels),0);
  assert.equal(legends.classify(2,levels),1);
  assert.equal(legends.classify(100,levels),2);
  assert.equal(legends.classify(100000,levels),2);
  const colors=legends.scale(levels);
  assert.equal(colors[0][0],0);
  assert.equal(colors[colors.length-1][0],1);
  assert.equal(colors[1][0],colors[2][0]);
  assert.equal(colors[colors.length-1][1],'rgba(153,0,0,0.6)');
  assert.deepEqual(Array.from(legends.intervalLabels(levels)),['< 2','2 – < 100','≥ 100']);
  await legends.setLayer('total');
  assert.equal(legends.current(),null);
  assert.throws(()=>legends.validate([levels[1],levels[0]]));
  console.log('Legend UI: defaults, exact thresholds, under/overflow, NoData, alpha, discrete bands OK');
})().catch(error=>{console.error(error);process.exitCode=1;});
