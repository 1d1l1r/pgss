const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const context=vm.createContext({window:{}});
vm.runInContext(fs.readFileSync('src/pgss/web/static/chartmap-core.js','utf8'),context);
const core=context.window.PGSSDepth;
const row=(depth,value,site='S')=>({site,well:'1',depth,values:{CPS:value},source:'sample.xls',line:depth+1});
const options={cellHeight:5,divisions:2,maxGap:10,mode:'points'};
const rows=[row(10,-1),row(0,0),row(5,null),row(20,5,'Other')];
const key=core.wellKey(rows[0]);
let result=core.build(rows,'CPS',[key],options);
assert.equal(result.bars.length,2);assert.equal(result.points.length,2);
assert.equal(result.bars[0].a,0);assert.equal(result.bars[0].b,2.5);assert.equal(result.bars[0].value,0);
assert.equal(result.bars[1].a,7.5);assert.equal(result.bars[1].b,12.5);
assert.equal(rows[0].depth,10,'input order must remain unchanged');
result=core.build([row(0,0),row(5,10)],'CPS',[key],{...options,mode:'linear'});
assert.deepEqual(Array.from(result.bars,b=>b.value),[2.5,7.5]);
assert.equal(result.bars.at(-1).b,5,'no extrapolation beyond last measurement');
result=core.build([row(0,0),row(5,null),row(10,10)],'CPS',[key],{...options,mode:'linear'});
assert.equal(result.bars.length,0,'never bridge an explicit missing measurement');
assert.equal(result.points.filter(p=>p.isolated).length,2,'isolated valid points remain available for rendering');
result=core.build([row(0,0),row(20,10)],'CPS',[key],{...options,mode:'linear'});
assert.equal(result.bars.length,0,'respect maximum interpolation gap');
assert.equal(result.points.filter(p=>p.isolated).length,2);
result=core.build([row(0,0),row(5,10),row(10,3)],'CPS',[key],{...options,mode:'linear',divisions:30});
assert.equal(result.bars.length,60);
assert.equal(result.points.filter(p=>p.isolated).length,0,'endpoints of connected segments need no isolated marker');
assert.equal(result.points[1].value,10,'detail changes never overwrite measured values');
result=core.build([row(0,0),row(5,10)],'CPS',[key],{...options,mode:'intervals',cellHeight:3});
assert.equal(result.bars.at(-1).b,8,'last thickness is explicit, not copied from previous step');
assert.throws(()=>core.build([row(0,1),row(0,2)],'CPS',[key],options),/Повтор глубины/);
const levels=[{value:0,color:'#000000',opacity:1},{value:2,color:'#ff0000',opacity:.6},{value:100,color:'#ffffff',opacity:1}];
assert.equal(core.classify(-1,levels),0);assert.equal(core.classify(2,levels),1);assert.equal(core.classify(100,levels),2);
assert.equal(core.levelsScale(levels,false)[1][0],.02,'nonuniform gradient uses numeric spacing');
assert.equal(core.levelsScale(levels,true)[1][0],1/3);
assert.throws(()=>core.levelsScale([...levels].reverse(),true));
assert.equal(core.depthDisplay({'render-mode':'linear'}).interpolate,true,'old projects keep interpolation');
assert.equal(core.depthDisplay({'render-mode':'linear'}).mode,'points');
assert.equal(core.depthDisplay({'render-mode':'intervals',interpolate:true}).mode,'intervals','retain discrete presentation for toggling back');
assert.equal(core.depthDisplay({}).interpolate,false,'opening a discrete project clears a previous smoothing checkbox');
assert.equal(core.effectiveScale('steps',true),'gradient','smooth depth also needs continuous color transitions');
assert.equal(core.effectiveScale('steps',false),'steps','turning off smoothing restores interval colors');
assert.equal(core.effectiveScale('auto',true),'auto');
const amRows=[row(0,10),row(5,null),row(10,30)].map(r=>({...r,values:{CPS_Am:r.values.CPS}}));
const csRows=[row(0,2),row(5,3),row(10,4)].map(r=>({...r,values:{CPS_Cs:r.values.CPS},source:'other.docx'}));
const mixed=[...amRows,...csRows];
result=core.build(mixed,'CPS_Cs',[key],{...options,mode:'linear'});
assert.equal(result.bars.length,4,'separate nuclides at the same depth are not duplicate measurements');
result=core.build(mixed,'CPS_Am',[key],{...options,mode:'linear'});
assert.equal(result.bars.length,0,'the other nuclide must not fill the explicit Am gap');
assert.equal(core.metricRows(mixed,'CPS_Cs',[key]).length,3,'CSV includes only the selected metric sources');
const renamed=core.fileRows({rows:amRows,site:'Manual',well:'9',metric:'Am-241'});
assert.equal(renamed[0].site,'Manual');assert.equal(renamed[0].well,'9');
assert.equal(renamed[0].values['Am-241'],10);assert.equal(renamed[1].values['Am-241'],null);
assert.equal(amRows[0].site,'S');assert.ok(Object.hasOwn(amRows[0].values,'CPS_Am'),'retain original parsed source');
assert.equal(core.fileRows({rows:amRows,site:null,well:null})[0].well,'1','multiple-well files retain per-row names');
assert.throws(()=>core.fileRows({rows:amRows,metric:' '}),/показатель/);
// Colour identity survives trimming, not just the colours of the level anchors.
const fixedLevels=[{value:0,color:'#99cc99',opacity:.4},{value:5,color:'#e5ffd5',opacity:.7},
  {value:9,color:'#ff9966',opacity:1},{value:20,color:'#cc9933',opacity:.8},
  {value:30,color:'#996633',opacity:1},
  {value:150,color:'#e60000',opacity:1}];
const sample=(axis,value)=>{
  const t=Math.max(0,Math.min(1,(value-axis.cmin)/(axis.cmax-axis.cmin)));
  let i=0;while(i+1<axis.colorscale.length&&axis.colorscale[i+1][0]<=t)i++;
  const a=axis.colorscale[i],b=axis.colorscale[i+1]||a;
  const unpack=color=>color.match(/[\d.]+/g).map(Number);
  const x=unpack(a[1]),y=unpack(b[1]),f=b[0]===a[0]?0:(t-a[0])/(b[0]-a[0]);
  return x.map((v,j)=>v+(y[j]-v)*f);
};
for(const stepped of [false,true]){
  const full=core.fixedScale(fixedLevels,150,{stepped});
  for(const maximum of [0,2,5,8.9,9,18.25,20,20.01,150,300]){
    const cropped=core.fixedScale(fixedLevels,maximum,{stepped,trim:true,intervalLegend:true});
    for(const value of [-10,0,1,4.9,5,8.9,9,12,20,150].filter(v=>v<=maximum)){
      const before=sample(full.axis,full.color(value)),after=sample(cropped.axis,cropped.color(value));
      before.forEach((v,j)=>assert.ok(Math.abs(v-after[j])<1e-8,`colour changed at ${value}, max ${maximum}, stepped ${stepped}`));
    }
    assert.ok(cropped.axis.cmax>cropped.axis.cmin,'valid axis even when all measurements are zero');
  }
}
let fixed=core.fixedScale(fixedLevels,18.25,{stepped:true,trim:true,intervalLegend:true});
assert.deepEqual(Array.from(fixed.axis.colorbar.ticktext),['0 – < 5','5 – < 9','9 – < 20']);
assert.equal(fixed.axis.cmax,2.5);
assert.equal(fixed.axis.colorscale.at(-1)[1],'rgba(255,153,102,1)','upper legend colour is orange, not red');
fixed=core.fixedScale(fixedLevels,20,{stepped:true,trim:true});
assert.equal(fixed.axis.cmax,3.5,'exact boundary belongs to the next interval');
assert.equal(fixed.axis.colorbar.ticktext.at(-1),'20','an exact maximum needs no unused interval above it');
assert.equal(fixed.axis.colorbar.ticktext[0],'< 5','legacy labels stay unchanged unless requested');
fixed=core.fixedScale(fixedLevels,18.25,{trim:true,intervalLegend:true});
assert.equal(fixed.axis.cmax,20);
assert.equal(fixed.axis.colorbar.tickvals.at(-1),20,'cut at a configured boundary, not the observed maximum');
assert.deepEqual(Array.from(fixed.legend.colorbar.ticktext),['0 – < 5','5 – < 9','9 – ≤ 20']);
assert.deepEqual(Array.from(sample(fixed.axis,20)),Array.from(sample(fixed.legend,fixed.legend.cmax)),
  'legend ends in the colour of the configured upper boundary');
for(const [maximum,top] of [[0,5],[2,5],[5,5],[8.9,9],[9,9],[18.8,20],[20,20],[20.01,30],[30,30],[70,150],[300,150]]){
  for(const intervalLegend of [false,true]){
    const cropped=core.fixedScale(fixedLevels,maximum,{trim:true,intervalLegend});
    assert.equal(cropped.axis.cmax,top,`upper preset boundary for ${maximum}`);
    assert.ok(Array.from(cropped.axis.colorbar.tickvals).every(value=>fixedLevels.some(level=>level.value===value)),
      'numeric legend contains configured values only');
    if(intervalLegend)assert.ok(!cropped.legend.colorbar.ticktext.some(label=>label.includes('18.8')));
  }
}
fixed=core.fixedScale(fixedLevels,20,{trim:true,intervalLegend:true});
assert.equal(fixed.legend.colorbar.ticktext.at(-1),'9 – ≤ 20','no empty 20–20 band at an exact gradient boundary');
fixed=core.fixedScale(fixedLevels,200,{trim:true,intervalLegend:true});
assert.equal(fixed.legend.colorbar.ticktext.at(-1),'≥ 150','preserve overflow interval above the last level');
fixed=core.fixedScale(fixedLevels,-1,{trim:true,intervalLegend:true});
assert.equal(fixed.legend.colorscale.length,2);
const negativeLevels=[{value:-5,color:'#000000',opacity:1},{value:-1,color:'#999999',opacity:1},{value:10,color:'#ffffff',opacity:1}];
assert.equal(core.fixedScale(negativeLevels,2,{stepped:true,intervalLegend:true}).axis.colorbar.ticktext[0],'< -1');
assert.throws(()=>core.fixedScale(fixedLevels,NaN),/максимум/);
for(const trim of [false,true])for(const maximum of [-1,0,18.8,20,300])for(const intervalLegend of [false,true]){
  const base=core.fixedScale(fixedLevels,maximum,{trim,intervalLegend});
  const solid=core.fixedScale(fixedLevels,maximum,{trim,intervalLegend,discreteLegend:true});
  assert.deepEqual(JSON.parse(JSON.stringify(solid.axis)),JSON.parse(JSON.stringify(base.axis)),
    'solid legend must not alter the colour transfer function used by the profile');
  assert.equal(solid.color(12),base.color(12));
  assert.equal(solid.legend.colorbar.ticktext[0],intervalLegend?'0 – < 5':'< 5');
  for(let i=0;i<solid.legend.colorscale.length;i+=2){
    assert.equal(solid.legend.colorscale[i][1],solid.legend.colorscale[i+1][1],
      'each legend band has a uniform colour, with no gradient');
    assert.equal(solid.legend.colorscale[i][1],`rgba(${fixedLevels[i/2].color.slice(1).match(/../g).map(c=>parseInt(c,16)).join(',')},${fixedLevels[i/2].opacity})`,
      'legend uses the configured colour and opacity for each interval');
  }
}
fixed=core.fixedScale(fixedLevels,18.8,{trim:true,intervalLegend:true,discreteLegend:true});
assert.equal(fixed.axis.cmax,20);
assert.equal(fixed.legend.colorscale.at(-1)[1],'rgba(255,153,102,1)');
assert.equal(fixed.legend.colorbar.ticktext.at(-1),'9 – < 20');
const reportedLevels=[0,5,10,20,50].map((value,i)=>({value,color:['#008000','#ffff00','#ff8800','#ff0000','#9900ff'][i],opacity:1}));
for(const trim of [false,true]){
  const reported=core.fixedScale(reportedLevels,37,{trim,intervalLegend:true,discreteLegend:true});
  assert.ok(reported.legend.colorbar.ticktext.includes('20 – < 50'),'37 must retain the whole 20–50 interval');
  assert.ok(reported.legend.colorscale.some(stop=>stop[1]==='rgba(255,0,0,1)'),'37 must retain the 20–50 colour');
}
for(const maximum of [5,10,20,50]){
  const boundary=core.fixedScale(reportedLevels,maximum,{trim:true,intervalLegend:true,discreteLegend:true});
  const index=core.classify(maximum,reportedLevels);
  assert.equal(boundary.legend.colorscale.at(-1)[1],`rgba(${reportedLevels[index].color.slice(1).match(/../g).map(c=>parseInt(c,16)).join(',')},1)`,
    `the colour assigned to the exact maximum ${maximum} must remain visible in the legend`);
}
const solidDisplay=core.depthDisplay({'render-mode':'points',interpolate:true,solid:true});
assert.equal(solidDisplay.solid,true);assert.equal(solidDisplay.interpolate,false,'solid mode wins over a conflicting saved smoothing flag');
assert.equal(core.depthDisplay({interpolate:true}).solid,false,'old projects do not acquire the new mode');
assert.equal(core.effectiveScale('auto',false,true),'steps','solid mode uses the configured classes, not automatic shades');
assert.equal(core.effectiveScale('gradient',true,true),'steps');
const solidRows=[row(0,1),row(10,6),row(25,17.98),row(40,37)];
const solidBars=core.build(solidRows,'CPS',[key],{...options,mode:'intervals',cellHeight:3}).bars;
assert.deepEqual(Array.from(solidBars,b=>[b.a,b.b]),[[0,10],[10,25],[25,40],[40,43]],'adjacent measurements fill the depth column without gaps');
assert.deepEqual(Array.from(solidBars,b=>b.value),[1,6,17.98,37],'no interpolation or averaging of values');
const solidScale=core.fixedScale(reportedLevels,37,{stepped:true,trim:true,intervalLegend:true});
for(const bar of solidBars){
  const channels=sample(solidScale.axis,solidScale.color(bar.value));
  const preset=reportedLevels[core.classify(bar.value,reportedLevels)];
  assert.deepEqual(Array.from(channels),[...preset.color.slice(1).match(/../g).map(v=>parseInt(v,16)),1],
    'every solid profile colour is an exact colour from its legend');
}
const solidGap=core.build([row(0,1),row(10,null),row(20,5)],'CPS',[key],{...options,mode:'intervals'});
assert.deepEqual(Array.from(solidGap.bars,b=>[b.a,b.b]),[[0,10],[20,25]],'a genuine missing value retains its own empty interval');
console.log('ChartMap: depths, gaps, zeros, negative values, duplicates, explicit last layer, interpolation and colors OK');
