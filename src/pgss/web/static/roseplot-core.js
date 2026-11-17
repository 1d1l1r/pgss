(() => {
  function validateRows(rows) {
    if(!Array.isArray(rows)||!rows.length||rows.length>10000)throw Error('Нужно от 1 до 10000 измерений.');
    for(const row of rows)if(typeof row.group!=='string'||!row.group.trim()||row.group.length>200||
      !Number.isFinite(row.angle)||row.angle<0||row.angle>360||typeof row.name!=='string'||row.name.length>255||
      typeof row.source!=='string'||row.source.length>255||!Number.isInteger(row.line)||row.line<1||
      !row.values||typeof row.values!=='object'||Array.isArray(row.values)||Object.keys(row.values).length<1||Object.keys(row.values).length>30||
      Object.entries(row.values).some(([key,value])=>!key.trim()||key.length>100||value!==null&&(!Number.isFinite(value)||Math.abs(value)>1e15)))throw Error('Некорректные данные: проверьте группу, угол и значения CPS.');
  }
  function build(rows,metric,selected,duplicates) {
    validateRows(rows);
    if(!['error','mean'].includes(duplicates))throw Error('Выберите обработку повторов угла.');
    const groups=new Map(),keep=new Set(selected);let missing=0;
    for(const row of rows){
      if(!keep.has(row.group))continue;
      if(row.values[metric]==null){missing++;continue;}
      if(!groups.has(row.group))groups.set(row.group,new Map());
      const angle=row.angle===360?0:row.angle,angles=groups.get(row.group);
      if(!angles.has(angle))angles.set(angle,[]);angles.get(angle).push(row);
    }
    let repeated=0,negative=0;
    const result=[];
    for(const name of selected){
      const angles=groups.get(name);if(!angles)continue;
      const points=Array.from(angles,([angle,items])=>{
        if(items.length>1){if(duplicates==='error')throw Error(`Повтор ${angle}°: ${name}. Уточните группы файлов или явно выберите среднее повторов. 360° совпадает с 0°.`);repeated+=items.length-1;}
        const value=items.reduce((sum,row)=>sum+row.values[metric]/items.length,0);
        if(value<0)negative++;
        return {angle,value,radius:Math.max(0,value),count:items.length,items};
      }).sort((a,b)=>a.angle-b.angle);
      points.forEach((p,i)=>{p.width=points.length===1?10:Math.min((p.angle-points[(i+points.length-1)%points.length].angle+360)%360,(points[(i+1)%points.length].angle-p.angle+360)%360);});
      result.push({name,points});
    }
    if(!result.length)throw Error('Нет числовых значений выбранного показателя в выбранных группах.');
    const values=result.flatMap(g=>g.points.map(p=>p.value));
    const max=Math.max(...values);
    return {groups:result,missing,repeated,negative,min:Math.min(...values),max,rmax:max>0?max:1};
  }
  const escape=value=>String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  function titleLines(value,limit){
    let rest=Array.from(String(value).replace(/\s+/g,' ').trim());const lines=[];
    while(rest.length>limit){
      let cut=limit;
      for(let i=limit-1;i>=Math.floor(limit/2);i--)if(/[\s_/-]/.test(rest[i])){cut=i+1;break;}
      lines.push(rest.slice(0,cut).join('').trim());rest=rest.slice(cut);
    }
    if(rest.length)lines.push(rest.join('').trim());
    return lines;
  }
  function figure(built,options) {
    const {page,size,columns,cellHeight,offset,width,scaleMode,levels}=options;
    if(!Number.isInteger(size)||size<1||size>100)throw Error('Диаграмм на странице — целое число от 1 до 100.');
    if(!Number.isInteger(page)||page<1||![1,2,3].includes(columns)||
      !Number.isFinite(cellHeight)||cellHeight<300||cellHeight>650||!Number.isFinite(offset)||Math.abs(offset)>360||
      !Number.isFinite(width)||width<0||width>360||!['auto','steps','gradient'].includes(scaleMode))throw Error('Проверьте размеры, страницу и угловые настройки.');
    const colorCore=window.PGSSDepth;
    let cmin=built.min,cmax=built.max,colorscale=options.palette,colorbar={title:{text:escape(options.unit)},thickness:16},extraLegend=null;
    if(cmin===cmax){const pad=Math.max(.01,Math.abs(cmin)*.01);cmin-=pad;cmax+=pad;}
    if(scaleMode!=='auto'){
      const fixed=colorCore.fixedScale(levels,built.max,{stepped:scaleMode==='steps',trim:!!options.trimScale,intervalLegend:!!options.intervalLegend});
      ({colorscale,cmin,cmax}=fixed.axis);
      colorbar={...colorbar,...fixed.axis.colorbar};
      extraLegend=fixed.legend;
      if(options.intervalLegend){
        // Class centres colour the data; ticks belong at the block edges.
        const legend=extraLegend||fixed.axis,count=Math.round(legend.cmax-legend.cmin);
        const edges={tickmode:'array',tickvals:Array.from({length:count+1},(_,i)=>i-.5),
          ticktext:Array.from({length:count+1},(_,i)=>i===0&&levels[0].value>=0?'0':String(levels[i]?.value??'∞'))};
        if(extraLegend)extraLegend={...extraLegend,colorbar:edges};
        else colorbar={...colorbar,...edges};
      }
    }
    const groups=built.groups.slice((page-1)*size,page*size);
    if(!groups.length)throw Error('На этой странице нет диаграмм.');
    const cols=Math.min(columns,groups.length),lines=Math.ceil(groups.length/cols);
    const margin={l:60,r:scaleMode==='steps'||extraLegend?160:110,t:80,b:35};
    const minWidth=Math.max(650,cols*400+margin.l+margin.r),columnWidth=(minWidth-margin.l-margin.r)/cols;
    const captions=groups.map(group=>titleLines(group.name,Math.floor((columnWidth-40)/8)));
    const rowTitles=Array.from({length:lines},(_,line)=>Math.max(...captions.slice(line*cols,(line+1)*cols).map(title=>title.length))*18+12);
    const rowHeights=rowTitles.map(title=>title+cellHeight+12),innerHeight=rowHeights.reduce((sum,h)=>sum+h,0);
    const rowOffsets=rowHeights.map((_,i)=>rowHeights.slice(0,i).reduce((sum,h)=>sum+h,0));
    const height=innerHeight+margin.t+margin.b;
    const layout={height,autosize:true,paper_bgcolor:'#fff',font:{family:'Arial',color:'#17231f'},showlegend:false,
      margin,title:{text:escape(options.title),font:{size:18},y:1,yanchor:'top',pad:{t:16}},
      coloraxis:{colorscale,cmin,cmax,colorbar,showscale:!extraLegend},
      ...(extraLegend?{coloraxis2:{...extraLegend,colorbar:{...colorbar,...extraLegend.colorbar},showscale:true}}:{}),
      annotations:[],uirevision:options.revision};
    const traces=[],directions=['N','NE','E','SE','S','SW','W','NW'];
    groups.forEach((group,index)=>{
      const key=index?'polar'+(index+1):'polar',col=index%cols,line=Math.floor(index/cols);
      const top=rowOffsets[line]+rowTitles[line];
      const domain={x:[(col+.12)/cols,(col+.88)/cols],
        y:[1-(top+cellHeight-35)/innerHeight,1-(top+35)/innerHeight]};
      const local=Math.max(...group.points.map(p=>p.radius)),max=options.commonRadius?built.rmax:local>0?local:1;
      layout[key]={domain,bgcolor:'#f8faf9',radialaxis:{range:[0,max*(options.labels?1.2:1.08)],angle:45,tickfont:{size:10},gridcolor:'#dce5e1'},
        angularaxis:{rotation:90-offset,direction:options.clockwise?'clockwise':'counterclockwise',tickmode:'array',tickvals:directions.map((_,i)=>i*45),ticktext:directions.map((_,i)=>{const bearing=((offset+(options.clockwise?1:-1)*i*45)%360+360)%360,compass=Math.abs(bearing/45-Math.round(bearing/45))<1e-8?directions[Math.round(bearing/45)%8]:`аз. ${Number(bearing.toFixed(2))}°`;return `${i*45}°${options.cardinal?' · '+compass:''}`;}),tickfont:{size:11},gridcolor:'#dce5e1'}};
      layout.annotations.push({x:(col+.5)/cols,y:1-rowOffsets[line]/innerHeight,xref:'paper',yref:'paper',
        text:captions[index].map(escape).join('<br>'),showarrow:false,xanchor:'center',yanchor:'top',align:'center',font:{size:13}});
      const points=group.points;
      traces.push({type:'barpolar',subplot:key,theta:points.map(p=>p.angle),r:points.map(p=>p.radius),width:points.map(p=>width||p.width),base:0,
        marker:{color:points.map(p=>scaleMode==='steps'?colorCore.classify(p.value,levels):p.value),coloraxis:'coloraxis',line:{width:options.borders?.6:0,color:'#fff'}},
        customdata:points.map(p=>[escape(group.name),p.value,p.count,p.items.slice(0,8).map(r=>`${escape(r.source)}:${r.line}`).join('<br>')]),
        hovertemplate:'<b>%{customdata[0]}</b><br>Угол: %{theta}°<br>CPS: %{customdata[1]:.5g}<br>Измерений: %{customdata[2]}<br>%{customdata[3]}<extra></extra>'});
      if(options.labels)traces.push({type:'scatterpolar',subplot:key,mode:'text',theta:points.map(p=>p.angle),r:points.map(p=>p.radius+max*.06),text:points.map(p=>p.value.toFixed(2)),textfont:{size:10},hoverinfo:'skip'});
      const zero=points.filter(p=>p.radius===0);
      if(zero.length)traces.push({type:'scatterpolar',subplot:key,mode:'markers',theta:zero.map(p=>p.angle),r:zero.map(()=>0),marker:{size:6,color:'#176b56'},customdata:zero.map(p=>[p.value,p.angle]),hovertemplate:'Измерено: %{customdata[0]:.5g} CPS<br>Угол %{customdata[1]}° · радиус 0<extra></extra>'});
    });
    if(extraLegend)traces.push({type:'scatterpolar',subplot:'polar',mode:'markers',theta:[null,null],r:[null,null],
      marker:{color:[extraLegend.cmin,extraLegend.cmax],coloraxis:'coloraxis2'},hoverinfo:'skip',showlegend:false});
    return {traces,layout,height,minWidth};
  }
  window.PGSSRose={validateRows,build,figure};
})();
