const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const elements = new Map(), listeners = {};
function el(id){
  if(!elements.has(id))elements.set(id,{value:'',checked:false,handlers:{},classList:{add(){},remove(){},contains(){return false;}},
    addEventListener(event,handler){this.handlers[event]=handler;},on(){}});
  return elements.get(id);
}
const levels=[{value:0,color:'#99cc99',opacity:1},{value:2,color:'#ccffcc',opacity:1},{value:100,color:'#990000',opacity:.6}];
const catalog={presets:[{id:'cs',name:'Cs',layer:'Cs-137',levels}],defaults:{'Cs-137':'cs'},revision:0};
let rendered;
const payload={layer:'Cs-137',layers:[{id:'Cs-137',label:'Cs-137'}],points:[
  {x:0,y:0,value_cps:-1,coordinate_status:'original',filename:'one.csv'},
  {x:1,y:1,value_cps:150,coordinate_status:'original',filename:'two.csv'}],
  summary:{mapped_points:2,total_measurements:2,omitted_points:0,repaired_points:0},
  surface:{x:[0,1],y:[0,1],z:[[null,-1],[2,150]],radius_m:20,unique_positions:2},coordinate_system:'test'};
const plotly={react:async(plot,traces,layout)=>{rendered={traces,layout};},purge(){}};
const context=vm.createContext({document:{getElementById:el,dispatchEvent(event){listeners[event.type]?.();},addEventListener(e,h){listeners[e]=h;}},
  window:{Plotly:plotly},Plotly:plotly,Event,URLSearchParams,
  api:async url=>url.includes('map-legends')?catalog:payload,escapeHtml:String,dateOrDash:String,numberOrDash:String,state:{canExport:true},console});
el('map-grid-size').value='128';el('map-view').value='surface';el('map-points').checked=true;el('map-contours').checked=true;
vm.runInContext(fs.readFileSync('src/pgss/web/static/map-legends.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/pgss/web/static/sector-map.js','utf8'),context);
(async()=>{
  context.window.PGSSMap.setRun({id:'test'});
  for(let i=0;i<10&&!rendered;i++)await new Promise(resolve=>setImmediate(resolve));
  const heat=rendered.traces.find(t=>t.type==='heatmap');
  assert.deepEqual(JSON.parse(JSON.stringify(heat.z)),[[null,0],[1,2]],'surface must use discrete bins and retain NoData');
  assert.deepEqual(heat.customdata,payload.surface.z,'hover must show original CPS, not bin index');
  const points=rendered.traces.find(t=>t.meta?.measurementPoints);
  assert.deepEqual(Array.from(points.marker.color),[0,2]);
  const contours=rendered.traces.filter(t=>t.type==='contour');
  assert.equal(contours.length,3);
  assert.deepEqual(Array.from(contours,t=>t.contours.start),[0,2,100]);
  assert.equal(rendered.layout.coloraxis.cmin,-.5);
  assert.equal(rendered.layout.coloraxis.cmax,2.5);
  assert.deepEqual(Array.from(rendered.layout.coloraxis.colorbar.ticktext),['< 2','2 – < 100','≥ 100']);
  console.log('Legend map: same discrete surface/point colors, original hover CPS, exact contour levels, full legend OK');
})().catch(error=>{console.error(error);process.exitCode=1;});
