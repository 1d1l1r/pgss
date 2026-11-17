const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const context=vm.createContext({window:{}});
for(const file of ['chartmap-core.js','roseplot-core.js'])vm.runInContext(fs.readFileSync('src/pgss/web/static/'+file,'utf8'),context);
const core=context.window.PGSSRose;
const row=(group,angle,value,line=1)=>({group,angle,values:{CPS:value},source:'sample.xls',line,name:`${group}_${angle} гр`});
const input=[row('A',0,10),row('A',360,20,2),row('A',90,0),row('A',180,-2),row('A',270,null),row('B',0,100)];
assert.throws(()=>core.build(input,'CPS',['A'],'error'),/Повтор 0°/);
const built=core.build(input,'CPS',['B','A'],'mean');
assert.equal(built.groups[0].name,'B');assert.equal(built.groups[1].points[0].value,15);
assert.equal(built.groups[1].points[0].count,2);assert.equal(built.groups[1].points[2].radius,0);
assert.equal(input[1].angle,360,'preserve original angles and values');assert.equal(input[3].values.CPS,-2);
assert.equal(built.missing,1);assert.equal(built.repeated,1);assert.equal(built.negative,1);
assert.equal(built.rmax,100);
const options={page:1,size:6,columns:2,cellHeight:380,offset:0,width:0,scaleMode:'auto',levels:[],palette:'Viridis',unit:'CPS',title:'Angles',clockwise:true,cardinal:false,commonRadius:true,labels:false,borders:true};
let figure=core.figure(built,options);
assert.equal(figure.traces[0].type,'barpolar');assert.equal(figure.traces[0].r[0],100);
assert.equal(figure.layout.polar.radialaxis.range[1],figure.layout.polar2.radialaxis.range[1]);
assert.equal(figure.layout.polar.angularaxis.ticktext[0],'0°','no geographic orientation implied');
assert.equal(figure.traces[1].customdata[0][1],15);
figure=core.figure(built,{...options,offset:90,clockwise:false,cardinal:true,commonRadius:false});
assert.equal(figure.layout.polar.angularaxis.ticktext[0],'0° · E');
assert.equal(figure.layout.polar.angularaxis.ticktext[2],'90° · N');
assert.equal(figure.layout.polar.angularaxis.rotation,0);
assert.notEqual(figure.layout.polar.radialaxis.range[1],figure.layout.polar2.radialaxis.range[1]);
const small=core.build([row('A',0,.001)],'CPS',['A'],'error');
assert.equal(small.rmax,.001,'do not flatten low CPS profiles with a radius floor of 1');
const levels=[{value:0,color:'#000000',opacity:1},{value:10,color:'#ff0000',opacity:.5}];
figure=core.figure(built,{...options,scaleMode:'steps',levels});
assert.equal(figure.traces[0].marker.color[0],1);assert.equal(figure.traces[0].customdata[0][1],100,'color classes never replace hover CPS');
const many=core.build(Array.from({length:7},(_,i)=>row('G'+i,0,i)),'CPS',Array.from({length:7},(_,i)=>'G'+i),'error');
assert.equal(core.figure(many,{...options,page:2}).traces[0].customdata[0][0],'G6');
assert.throws(()=>core.figure(built,{...options,page:2}),/нет диаграмм/);
assert.throws(()=>core.build([row('A',361,0)],'CPS',['A'],'mean'));
const fixedLevels=[0,5,10,20,50,100].map((value,i)=>({value,color:['#99cc99','#ddffcc','#ffff99','#ff9966','#996633','#ff0000'][i],opacity:1}));
const fixedOptions={...options,levels:fixedLevels,trimScale:true};
const capped=maximum=>core.build([row('A',0,0),row('A',90,maximum)],'CPS',['A'],'error');
figure=core.figure(capped(18.8),{...fixedOptions,scaleMode:'gradient'});
assert.equal(figure.layout.coloraxis.cmax,20,'gradient stops at the next configured boundary');
assert.equal(figure.layout.coloraxis.colorbar.tickvals.at(-1),20);
assert.equal(figure.layout.coloraxis.colorscale.at(-1)[1],'rgba(255,153,102,1)','keep the configured boundary colour');
assert.equal(figure.traces[0].marker.color[1],18.8,'never replace CPS with the legend cutoff');
const steps=core.figure(capped(37),{...fixedOptions,scaleMode:'steps'});
assert.equal(steps.layout.coloraxis.colorbar.ticktext.at(-1),'20 – < 50','keep the whole top interval containing 37');
assert.equal(steps.layout.coloraxis.colorscale.at(-1)[1],'rgba(255,153,102,1)');
assert.equal(steps.traces[0].marker.color[1],3);
assert.equal(steps.traces[0].r[1],37,'trimming the colour legend must not change the radius');
const untrimmed=core.figure(capped(37),{...fixedOptions,scaleMode:'steps',trimScale:false});
assert.deepEqual(Array.from(steps.traces[0].marker.color),Array.from(untrimmed.traces[0].marker.color),'class membership stays unchanged');
assert.equal(untrimmed.layout.coloraxis.colorbar.ticktext.at(-1),'≥ 100');
figure=core.figure(capped(20),{...fixedOptions,scaleMode:'steps'});
assert.equal(figure.layout.coloraxis.colorbar.ticktext.at(-1),'20','an exact boundary retains its assigned colour');
assert.equal(figure.layout.coloraxis.colorscale.at(-1)[1],'rgba(255,153,102,1)');
const paged=core.build(Array.from({length:7},(_,i)=>row('G'+i,0,i?i:37)),'CPS',Array.from({length:7},(_,i)=>'G'+i),'error');
assert.equal(core.figure(paged,{...fixedOptions,scaleMode:'gradient',page:1}).layout.coloraxis.cmax,50);
assert.equal(core.figure(paged,{...fixedOptions,scaleMode:'gradient',page:2}).layout.coloraxis.cmax,50,'scale must not jump on another page');
assert.equal(core.figure(capped(18.8),{...fixedOptions,scaleMode:'auto'}).layout.coloraxis.cmax,18.8,'automatic range ignores the fixed-scale checkbox');
for(const mode of ['gradient','steps'])for(const maximum of [0,-2,150]){
  const axis=core.figure(capped(maximum),{...fixedOptions,scaleMode:mode}).layout.coloraxis;
  assert(axis.cmax>axis.cmin,'zero, negative and overflow data keep a valid legend');
}
const intervals=core.figure(capped(37),{...fixedOptions,scaleMode:'steps',intervalLegend:true});
assert.deepEqual(Array.from(intervals.layout.coloraxis.colorbar.ticktext),['0','5','10','20','50']);
assert.deepEqual(Array.from(intervals.layout.coloraxis.colorbar.tickvals),[-.5,.5,1.5,2.5,3.5]);
assert.deepEqual(intervals.traces[0].marker,steps.traces[0].marker,'interval labels preserve data colours');
for(const [maximum,labels] of [[4.8,['0','5']],[8,['0','5','10']]]){
  const single=core.figure(capped(maximum),{...fixedOptions,scaleMode:'steps',intervalLegend:true});
  const axis=single.layout.coloraxis;
  assert.deepEqual(Array.from(axis.colorbar.ticktext),labels);
  assert.equal(axis.colorbar.tickvals[0],axis.cmin,'first number belongs at the bottom edge');
  assert.equal(axis.colorbar.tickvals.at(-1),axis.cmax,'last number belongs at the top edge');
  assert.equal(axis.colorscale.length,2*(labels.length-1),'one solid colour per interval');
}
const overflow=core.figure(capped(150),{...fixedOptions,scaleMode:'steps',intervalLegend:true});
assert.equal(overflow.layout.coloraxis.colorbar.ticktext.at(-1),'∞','do not invent an upper bound for the open class');
const gradient=core.figure(capped(18.8),{...fixedOptions,scaleMode:'gradient'});
const gradientIntervals=core.figure(capped(18.8),{...fixedOptions,scaleMode:'gradient',intervalLegend:true});
assert.equal(gradientIntervals.layout.coloraxis.showscale,false);
assert.equal(gradientIntervals.layout.coloraxis2.showscale,true);
assert.deepEqual(Array.from(gradientIntervals.layout.coloraxis2.colorbar.ticktext),['0','5','10','20']);
assert.deepEqual(Array.from(gradientIntervals.layout.coloraxis2.colorbar.tickvals),[-.5,.5,1.5,2.5]);
assert.deepEqual(gradientIntervals.layout.coloraxis.colorscale,gradient.layout.coloraxis.colorscale,'interval legend must not recolour the gradient');
assert.deepEqual(gradientIntervals.traces[0],gradient.traces[0],'measurements and radii stay unchanged');
assert.equal(gradientIntervals.traces.at(-1).type,'scatterpolar');
assert.equal(gradientIntervals.traces.at(-1).marker.coloraxis,'coloraxis2');
assert(gradientIntervals.traces.at(-1).r.every(value=>value===null),'legend carrier adds no visible measurements');
const automatic=core.figure(capped(18.8),{...fixedOptions,scaleMode:'auto',intervalLegend:true});
assert.equal(automatic.layout.coloraxis2,undefined,'automatic scales ignore interval labels');
assert.equal(automatic.layout.coloraxis.showscale,true);
for(const size of [1,2,3,5,7,10,100]){
  const first=core.figure(many,{...options,size});
  assert.equal(first.traces.filter(trace=>trace.type==='barpolar').length,Math.min(size,7));
  if(size<7)assert.equal(core.figure(many,{...options,size,page:2}).traces[0].customdata[0][0],'G'+size);
}
for(const size of [0,101,1.5,NaN])assert.throws(()=>core.figure(many,{...options,size}),/от 1 до 100/);
const longNames=Array.from({length:7},(_,i)=>(i+'_<длинное имя скважины>_Объект & участок_').repeat(6).slice(0,200));
const longBuilt=core.build(longNames.map(name=>row(name,0,1)),'CPS',longNames,'error');
for(const columns of [1,2,3]){
  const f=core.figure(longBuilt,{...options,size:7,columns,cellHeight:300});
  const plotHeight=f.height-f.layout.margin.t-f.layout.margin.b;
  for(let i=0;i<7;i++){
    const caption=f.layout.annotations[i],domain=f.layout[i?'polar'+(i+1):'polar'].domain;
    const captionLines=caption.text.split('<br>');
    assert(captionLines.length>1,'wrap long names rather than overlap adjacent columns');
    assert.equal(caption.xanchor,'center');assert.equal(caption.yanchor,'top');
    assert(Math.abs(caption.x-(domain.x[0]+domain.x[1])/2)<1e-12);
    assert(!caption.text.replaceAll('<br>','').includes('<'),'escape measurement names before adding line breaks');
    assert((caption.y-domain.y[1])*plotHeight>=captionLines.length*18+30,'reserve room between the title and the upper angular label');
    if(i>=columns){
      const above=i-columns,previous=f.layout[above?'polar'+(above+1):'polar'].domain;
      assert((previous.y[0]-caption.y)*plotHeight>=40,'reserve room below the preceding angular labels');
    }
  }
  assert.equal(f.traces[0].customdata[0][0],longNames[0].replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('& участок','&amp; участок'),'wrapping does not shorten the original name in the tooltip');
}
console.log('GK angles: pagination from 1 to 100, long title layout, orientation and colour legends OK');
