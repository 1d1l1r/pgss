(() => {
  const el=id=>document.getElementById(id), core=window.PGSSDepth;
  let rows=[], files=[], notes=[], projectId=null, revision=0, page=1, total=0, initialized=false;
  let activeRequest=0, dirty=false, plotGeneration=0, ready=false, inputDirty=false, saving=false, change=0;
  const plot=el('cm-plot'), catalog=[];
  const canManage=()=>!!state.capabilities?.chartmap?.manage;
  let scaleRevision=0, scaleSaving=false;
  const msg=(text,error=false)=>{el('cm-status').textContent=text;el('cm-status').className=`status${error?' error':''}`;};
  const defaultLevels=[0,5,7,9,20,30,50,70,100,150].map((value,i)=>({value,color:['#99cc99','#e5ffd5','#f7f0a8','#ff9966','#cc9933','#996633','#6e3a0a','#800000','#a80000','#e60000'][i],opacity:1}));
  function download(content,name,type){const url=URL.createObjectURL(new Blob([content],{type})),a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
  function markDirty(){change++;dirty=true;el('cm-project-state').textContent=projectId?'Есть несохранённые изменения':'Новый проект';}
  function syncDataControls(){
    const locked=!canManage()||!!gkStore.sourceId||gkStore.saving;
    for(const id of ['upload','files','parse','text','source-mode','site','well','start','step'])el('cm-'+id).disabled=locked;
    for(const input of el('cm-file-list').querySelectorAll('input,button'))input.disabled=locked;
    el('cm-json-file').disabled=!canManage();
    el('cm-save').disabled=saving||!canManage();el('cm-save-copy').disabled=saving||!canManage();
  }
  function readLevels(){return Array.from(el('cm-levels').querySelectorAll('tr')).map(tr=>{
    const v=tr.querySelector('.cm-value'),a=tr.querySelector('.cm-alpha');
    if(!v.value.trim()||!a.value.trim())throw Error('Заполните все границы и непрозрачности шкалы.');
    return {value:Number(v.value),color:tr.querySelector('.cm-color').value,opacity:Number(a.value)/100};});}
  function showLevels(levels){el('cm-levels').innerHTML=levels.map(v=>`<tr><td><input class="cm-value" aria-label="Граница" type="number" step="any" value="${v.value}"></td><td><input class="cm-color" aria-label="Цвет" type="color" value="${v.color}"></td><td><input class="cm-alpha" aria-label="Непрозрачность" type="number" step="any" min="0" max="100" value="${v.opacity*100}"></td><td><button type="button" class="secondary cm-level-remove">Удалить</button></td></tr>`).join('');}
  function scaleButtons(){
    el('cm-scale-save-new').disabled=scaleSaving||!canManage();
    el('cm-scale-update').disabled=scaleSaving||!canManage()||!catalog.find(p=>p.id===el('cm-preset').value)?.editable;
    el('cm-scale-refresh').disabled=scaleSaving;
  }
  function showCatalog(data,mapPresets,current){
    scaleRevision=data.revision;catalog.splice(0,catalog.length,...mapPresets.map(p=>({...p,mode:'steps'})),...data.presets.map(p=>({...p,editable:true})));
    el('cm-preset').innerHTML='<option value="legacy">ГК · исходная шкала</option>'+catalog.map(p=>`<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}${p.editable?' · своя':''}</option>`).join('');
    el('cm-preset').value=catalog.some(p=>p.id===current)?current:'legacy';scaleButtons();
  }
  async function loadScales(){
    const current=el('cm-preset').value;
    const [data,maps]=await Promise.all([api('/api/chartmap/scales'),api('/api/settings/map-legends')]);
    showCatalog(data,maps.presets,current);
  }
  async function saveScale(copy){
    if(scaleSaving)return;
    const name=el('cm-scale-name').value.trim(),mode=el('cm-scale-mode').value,levels=readLevels();
    if(!name)throw Error('Укажите название своей шкалы.');
    if(!['steps','gradient'].includes(mode))throw Error('Для сохранения выберите фиксированные интервалы или градиент.');
    core.levelsScale(levels,mode==='steps');
    const chosen=catalog.find(p=>p.id===el('cm-preset').value);
    if(!copy&&!chosen?.editable)throw Error('Готовую шкалу можно сохранить как новую.');
    scaleSaving=true;scaleButtons();el('cm-scale-status').textContent='Сохраняем шкалу…';
    try{
      const data=await api('/api/chartmap/scales',{method:'POST',body:JSON.stringify({id:copy?null:chosen.id,name,mode,levels,revision:scaleRevision})});
      showCatalog(data,catalog.filter(p=>!p.editable),data.saved_id);markDirty();
      el('cm-scale-status').textContent=`«${name}» сохранена в общей библиотеке ГК. Доступна в других проектах.`;
    }catch(error){el('cm-scale-status').textContent=error.message;throw error;}
    finally{scaleSaving=false;scaleButtons();}
  }
  const settingIds=['metric','render-mode','interpolate','solid','cell-height','divisions','max-gap','scale-mode','trim-scale','interval-legend','discrete-legend','palette','preset','title','unit','x-label','y-label','bar-width','height','borders','points','source-mode','site','well','start','step'];
  function settings(){const result={};for(const id of settingIds){const input=el('cm-'+id);result[id]=input.type==='checkbox'?input.checked:input.value;}result.levels=readLevels();result.selected=selected();return result;}
  function selected(){return Array.from(el('cm-wells').querySelectorAll('input:checked')).map(input=>input.value);}
  function setOptions(select,values,current){select.innerHTML=values.map(v=>`<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`).join('');if(values.includes(current))select.value=current;}
  function refreshData(saved){
    const metrics=Array.from(new Set(rows.flatMap(row=>Object.keys(row.values))));
    setOptions(el('cm-metric'),metrics,saved?.metric||el('cm-metric').value);
    const wells=new Map();for(const row of rows)wells.set(core.wellKey(row),core.wellLabel(row));
    const keep=saved?.selected;
    el('cm-wells').innerHTML=Array.from(wells,([key,label])=>`<label class="check"><input type="checkbox" value="${escapeHtml(key)}" ${!keep||keep.includes(key)?'checked':''}>${escapeHtml(label)}</label>`).join('');
    el('cm-counts').textContent=`Измерений: ${rows.length} · Скважин: ${wells.size} · Показателей: ${metrics.length}`;
    el('cm-preview').innerHTML=rows.slice(0,100).map(row=>`<tr><td>${escapeHtml(row.source)}:${row.line}</td><td>${escapeHtml(core.wellLabel(row))}</td><td>${row.depth}</td><td>${Object.entries(row.values).map(([key,value])=>`${escapeHtml(key)}: ${value??'пропуск'}`).join('<br>')}</td></tr>`).join('');
    el('cm-notes').textContent=Array.from(new Set(notes)).join('\n');
    el('cm-preview-note').textContent=rows.length>100?`Первые 100 строк из ${rows.length}. В график и проект входят все строки.`:'';
  }
  function refreshFiles(){el('cm-file-list').innerHTML=files.map((file,i)=>`<tr><td>${escapeHtml(file.name)}<br><small>${file.rows.length} строк</small></td><td><input data-file="${i}" data-field="site" value="${escapeHtml(file.site??'')}" placeholder="Из таблицы" aria-label="Объект файла"></td><td><input data-file="${i}" data-field="well" value="${escapeHtml(file.well??'')}" placeholder="Из таблицы" aria-label="Скважина файла"></td>${file.metric!==undefined?`<td class="cm-file-metric"><label>Показатель<input data-file="${i}" data-field="metric" value="${escapeHtml(file.metric)}" maxlength="100" aria-label="Показатель файла"></label></td>`:''}<td><button type="button" class="secondary" data-remove-file="${i}">Исключить</button></td></tr>`).join('');}
  function filesFromRows(){const groups=new Map();for(const item of rows){const key=JSON.stringify([item.source,item.site,item.well]);if(!groups.has(key))groups.set(key,[]);groups.get(key).push(item);}return Array.from(groups.values(),group=>({name:group[0].source,site:group[0].site,well:group[0].well,rows:group,notes}));}
  function useFiles(){rows=files.flatMap(file=>core.fileRows(file));notes=files.flatMap(file=>file.notes);markDirty();refreshData();gkStore.localChanged();}
  async function uploadFiles(list){
    if(gkStore.sourceId)throw Error('Исходные данные уже сохранены. Создайте новый проект для нового импорта.');
    if(list.length>100)throw Error('Выберите не более 100 файлов за раз.');
    if(rows.length&&!files.length){
      files=filesFromRows();
    }
    const token=++activeRequest;el('cm-upload').disabled=true;
    const loaded=[],errors=[];
    try{
      for(let i=0;i<list.length;i++){
        const file=list[i];msg(`Читаем ${i+1}/${list.length}: ${file.name}`);el('cm-load-progress').textContent=`Читаем ${i+1}/${list.length}: ${file.name}`;
        try{
          if(file.size>10*1024*1024)throw Error('Файл больше 10 МБ.');
          const body=new FormData();body.append('file',file);
          const result=await api('/api/chartmap/files',{method:'POST',body});
          if(token!==activeRequest)return;
          if(loaded.reduce((sum,x)=>sum+x.rows.length,rows.length)+result.rows.length>10000)throw Error('Лимит проекта 10000 измерений.');
          const name=file.name.replace(/\.[^.]+$/,''), split=name.lastIndexOf('_');
          const metadata=result.file_metadata||{site:split<0?'':name.slice(0,split),well:split<0?name:name.slice(split+1)};
          loaded.push({raw:file,name:file.name,rows:result.rows,notes:[...result.notes,...result.errors.slice(0,30).map(e=>`${e.source}:${e.line}: ${e.message}`)],...metadata});
          errors.push(...result.errors.map(e=>`${e.source}:${e.line}: ${e.message}`));
        }catch(error){const warning=`${file.name}: ${error.message}`;errors.push(warning);loaded.push({raw:file,name:file.name,rows:[],notes:[warning],site:'',well:file.name.replace(/\.[^.]+$/,'')||file.name});}
      }
      files.push(...loaded);useFiles();refreshFiles();inputDirty=false;el('cm-text').value='';
      el('cm-errors').textContent=errors.join('\n');
      msg(`Добавлено файлов: ${loaded.length}. Замечаний: ${errors.length}. Проверьте объект, скважины и показатель.`,!!errors.length);
      el('cm-load-progress').textContent=`Добавлено: ${loaded.length}/${list.length}. Замечаний: ${errors.length}.`;
      if(loaded.length)await draw();
    }finally{syncDataControls();el('cm-files').value='';}
  }
  async function parse(){
    if(gkStore.sourceId)throw Error('Нельзя изменять сохранённый импорт. Создайте новый проект.');
    const text=el('cm-text').value;const result=await api('/api/chartmap/parse',{method:'POST',body:JSON.stringify({
      text,mode:el('cm-source-mode').value,site:el('cm-site').value,well:el('cm-well').value,start:Number(el('cm-start').value),step:Number(el('cm-step').value)
    })});
    if(!result.rows.length)throw Error(result.errors[0]?.message||'Нет измерений.');
    files=[];rows=result.rows;notes=[...result.notes,...result.errors.slice(0,100).map(e=>`Строка ${e.line}: ${e.message}`)];inputDirty=false;refreshFiles();refreshData();markDirty();
    el('cm-errors').textContent=result.errors.map(e=>`Строка ${e.line}: ${e.message}`).join('\n');
    gkStore.localChanged();msg(`Прочитано: ${rows.length}. Исключено строк: ${result.errors.length}.`,!!result.errors.length);await draw();
  }
  function body(){if(inputDirty)throw Error('Вставка изменена. Сначала примените её кнопкой «Заменить данные вставкой».');core.validateRows(rows);const config=settings();return {title:el('cm-project-title').value.trim(),rows,settings:config,input_text:el('cm-text').value,source_notes:notes.slice(0,200),revision,source_import_id:gkStore.sourceId};}
  async function save(copy){
    if(saving)return;
    gkStore.assertProjectSave();
    const data=body();if(!data.title)throw Error('Укажите название проекта.');
    if(copy)data.revision=0;
    const savedChange=change;saving=true;el('cm-save').disabled=true;el('cm-save-copy').disabled=true;
    try{const result=await api('/api/chartmap/projects'+(!copy&&projectId?'/'+projectId:''),{method:!copy&&projectId?'PUT':'POST',body:JSON.stringify(data)});
      projectId=result.id;revision=result.revision;dirty=change!==savedChange;el('cm-project-state').textContent=dirty?'Есть несохранённые изменения':`Сохранено · версия ${revision}`;await projects();msg('Проект сохранён в БД.');
    }finally{saving=false;el('cm-save').disabled=!canManage();el('cm-save-copy').disabled=!canManage();}
  }
  async function projects(){
    const data=await api(`/api/chartmap/projects?page=${page}&size=20`);total=data.total;
    el('cm-project-page').textContent=`${page} / ${Math.max(1,Math.ceil(total/20))} · проектов ${total}`;
    el('cm-project-prev').disabled=page===1;el('cm-project-next').disabled=page*20>=total;
    el('cm-projects').innerHTML=data.items.map(item=>`<button type="button" class="cm-project secondary" data-project="${item.id}"><b>${escapeHtml(item.title)}</b><small>${escapeHtml(item.author||'')} · ${escapeHtml(new Date(item.updated_at).toLocaleString())} · v${item.revision}</small></button>`).join('')||'<p class="muted">Пока нет сохранённых проектов.</p>';
  }
  function applyDocument(data){
    core.validateRows(data.rows);const config=data.settings||{};
    if(config.levels)core.levelsScale(config.levels,config['scale-mode']==='steps');
    rows=data.rows;inputDirty=false;notes=Array.isArray(data.source_notes)?data.source_notes.map(String):[];files=filesFromRows();
    for(const id of settingIds){if(config[id]===undefined)continue;const input=el('cm-'+id);if(input.type==='checkbox')input.checked=!!config[id];else input.value=String(config[id]);}
    const display=core.depthDisplay(config);
    el('cm-render-mode').value=display.mode;el('cm-interpolate').checked=display.interpolate;
    el('cm-solid').checked=display.solid;
    for(const id of ['trim-scale','interval-legend','discrete-legend'])el('cm-'+id).checked=!!config[id];
    el('cm-scale-name').value=catalog.find(p=>p.id===el('cm-preset').value&&p.editable)?.name||'';
    showLevels(config.levels||defaultLevels);el('cm-text').value=data.input_text||'';refreshFiles();refreshData(config);
    el('cm-errors').textContent='';gkStore.setSource(data.source_import_id);toggleInputs();
  }
  async function openProject(id){
    if(dirty&&!confirm('Открыть проект и заменить несохранённые данные?'))return;
    const token=++activeRequest;const item=await api('/api/chartmap/projects/'+encodeURIComponent(id));if(token!==activeRequest)return;applyDocument(item.document);
    projectId=item.id;revision=item.revision;el('cm-project-title').value=item.title;dirty=false;
    el('cm-project-state').textContent=`Версия ${revision} · ${item.author}`;await draw();msg('Открыт сохранённый проект.');
  }
  function toggleInputs(){
    el('cm-column-fields').classList.toggle('hidden',el('cm-source-mode').value!=='column');
    const solid=el('cm-solid').checked;
    if(solid)el('cm-scale-mode').value='steps';
    el('cm-scale-mode').disabled=solid;el('cm-palette').disabled=solid;
    el('cm-scale-editor').classList.toggle('hidden',el('cm-scale-mode').value==='auto');
    const smooth=el('cm-interpolate').checked;
    el('cm-linear-fields').classList.toggle('hidden',!smooth);
    el('cm-render-mode').disabled=smooth||solid;el('cm-cell-height').disabled=smooth;
    el('cm-borders').disabled=smooth||solid;
    el('cm-discrete-legend').disabled=core.effectiveScale(el('cm-scale-mode').value,smooth,solid)!=='gradient';
    el('cm-divisions-value').textContent=el('cm-divisions').value;
    scaleButtons();
    syncDataControls();
    const help={named:'Объект_Скважина_Глубина Значение. Например: 1267_1B_5 58,97. Объект может содержать подчёркивания.',column:'Один показатель на строку. Глубины задаются стартом и шагом. Ошибочная строка занимает своё место по глубине.',table:'Четыре столбца: Объект, Скважина, Глубина, Значение. Можно вставить из Excel (табуляция) или CSV с точкой с запятой.'};
    el('cm-input-help').textContent=help[el('cm-source-mode').value];
  }
  async function draw(){try{await renderChart();}catch(error){ready=false;Plotly.purge(plot);el('cm-drawing-note').textContent='График не построен. Исправьте замечание ниже.';throw error;}}
  async function renderChart(){
    if(!rows.length){ready=false;Plotly.purge(plot);el('cm-drawing-note').textContent='Загрузите данные, чтобы построить профили.';return;}
    ready=false;const metric=el('cm-metric').value, solid=el('cm-solid').checked, smooth=!solid&&el('cm-interpolate').checked, mode=solid?'intervals':smooth?'linear':el('cm-render-mode').value;
    if(!['points','intervals','linear'].includes(mode))throw Error('Выберите представление глубины.');
    const barWidth=Number(el('cm-bar-width').value);if(!(barWidth>=.1&&barWidth<=1))throw Error('Ширина колонки — от 0,1 до 1.');
    const built=core.build(rows,metric,selected(),{mode,cellHeight:Number(el('cm-cell-height').value),divisions:Number(el('cm-divisions').value),maxGap:Number(el('cm-max-gap').value)});
    const scaleMode=core.effectiveScale(el('cm-scale-mode').value,smooth,solid), levels=readLevels();
    let colorscale=el('cm-palette').value,cmin=Math.min(...built.points.map(p=>p.value)),cmax=Math.max(...built.points.map(p=>p.value));
    if(cmin===cmax&&scaleMode==='auto'){const pad=Math.max(.01,Math.abs(cmin)*.01);cmin-=pad;cmax+=pad;}
    let colorbar={title:{text:escapeHtml(el('cm-unit').value)},thickness:18};
    let fixed=null;
    if(scaleMode!=='auto'){
      fixed=core.fixedScale(levels,cmax,{stepped:scaleMode==='steps',trim:el('cm-trim-scale').checked,intervalLegend:el('cm-interval-legend').checked,discreteLegend:el('cm-discrete-legend').checked});
      ({colorscale,cmin,cmax}=fixed.axis);colorbar={...colorbar,...fixed.axis.colorbar};
    }
    const color=fixed?.color||(value=>value);
    const bars=built.bars;
    const traces=[{type:'bar',orientation:'v',x:bars.map(b=>b.x),y:bars.map(b=>b.b-b.a),base:bars.map(b=>b.a),width:barWidth,
      marker:{color:bars.map(b=>color(b.value)),coloraxis:'coloraxis',line:{width:!smooth&&!solid&&el('cm-borders').checked?.6:0,color:'#23382d'}},
      customdata:bars.map(b=>[escapeHtml(b.label),b.a,b.b,b.value,escapeHtml(b.source),b.interpolated?'Интерполяция':'Исходное значение']),
      hovertemplate:'<b>%{customdata[0]}</b><br>%{customdata[5]}: %{customdata[3]:.4g}<br>Ячейка %{customdata[1]:.3f}–%{customdata[2]:.3f} см<br>%{customdata[4]}<extra></extra>',showlegend:false}];
    const visiblePoints=el('cm-points').checked?built.points:built.points.filter(p=>p.isolated);
    if(visiblePoints.length)traces.push({type:'scatter',mode:'markers',x:visiblePoints.map(p=>p.x),y:visiblePoints.map(p=>p.depth),
      marker:{size:5,color:visiblePoints.map(p=>color(p.value)),coloraxis:'coloraxis',line:{color:'#17231f',width:1}},
      customdata:visiblePoints.map(p=>[escapeHtml(core.wellLabel(p)),p.value,escapeHtml(p.source),p.line]),
      hovertemplate:'<b>%{customdata[0]}</b><br>Измерено на %{y} см: %{customdata[1]:.4g}<br>%{customdata[2]}:%{customdata[3]}<extra></extra>',showlegend:false});
    const extraLegend=fixed?.legend;
    if(extraLegend)traces.push({type:'scatter',mode:'markers',x:[null,null],y:[null,null],
      marker:{color:[extraLegend.cmin,extraLegend.cmax],coloraxis:'coloraxis2'},hoverinfo:'skip',showlegend:false});
    const height=Number(el('cm-height').value);if(!Number.isFinite(height)||height<350||height>1800)throw Error('Высота графика — от 350 до 1800 px.');
    plot.style.height=height+'px';plot.style.minWidth=Math.max(700,built.wells.length*65)+'px';
    await Plotly.react(plot,traces,{height,barmode:'overlay',paper_bgcolor:'#ffffff',plot_bgcolor:'#f8faf9',
      margin:{l:80,r:scaleMode==='steps'||extraLegend?160:100,t:65,b:120},
      title:{text:escapeHtml(el('cm-title').value),font:{size:18}},
      xaxis:{title:{text:escapeHtml(el('cm-x-label').value)},tickmode:'array',tickvals:built.wells.map((_,i)=>i),ticktext:built.wells.map(w=>escapeHtml(w.label)),tickangle:-35,range:[-.65,built.wells.length-.35],zeroline:false},
      yaxis:{title:{text:escapeHtml(el('cm-y-label').value)},autorange:'reversed',rangemode:'nonnegative'},
      coloraxis:{colorscale,cmin,cmax,colorbar,showscale:!extraLegend},
      ...(extraLegend?{coloraxis2:{...extraLegend,colorbar:{...colorbar,...extraLegend.colorbar},showscale:true}}:{}),
      font:{family:'Arial',color:'#17231f'},dragmode:'pan',
      uirevision:`chartmap:${plotGeneration}:${metric}:${selected().join('|')}`
    },{responsive:true,scrollZoom:true,displaylogo:false,toImageButtonOptions:{format:'png',filename:'PGSS_ChartMap',scale:3}});
    plot.classList.toggle('cm-smooth',smooth);
    plot.classList.toggle('cm-solid',solid);
    ready=true;el('cm-drawing-note').textContent=solid?`Сплошные цветовые интервалы: каждое измерение показано от своей глубины до следующей, строго цветом заданного интервала шкалы. Исходные значения не усредняются. Последний слой: ${el('cm-cell-height').value} см — параметр отображения.`:mode==='linear'?'Линейная интерполяция только между пригодными соседними точками, без продолжения за крайние измерения. Пропуски и большие разрывы не соединяются; изолированные измерения показаны точками. Все исходные значения доступны в предпросмотре и по чекбоксу точек.':mode==='points'?'Цветные ячейки показывают измерения на заданных глубинах. Их высота — настройка отображения, а не установленная толщина слоя.':`Каждое значение показано от своей глубины до следующей. Последний слой: ${el('cm-cell-height').value} см — задано вручную.`;
  }
  function run(action){return async()=>{try{await action();}catch(error){msg(error.message,true);}};}
  el('cm-upload').addEventListener('click',()=>el('cm-files').click());
  el('cm-files').addEventListener('change',run(()=>uploadFiles(Array.from(el('cm-files').files))));
  el('cm-file-list').addEventListener('change',event=>{const input=event.target;if(!input.dataset.field)return;run(async()=>{files[Number(input.dataset.file)][input.dataset.field]=input.value;useFiles();await draw();})();});
  el('cm-file-list').addEventListener('click',event=>{const button=event.target.closest('[data-remove-file]');if(!button)return;files.splice(Number(button.dataset.removeFile),1);useFiles();refreshFiles();run(draw)();});
  el('cm-parse').addEventListener('click',run(parse));
  el('cm-draw').addEventListener('click',run(draw));
  for(const id of settingIds.filter(id=>id!=='preset'))el('cm-'+id).addEventListener('change',()=>{if(id==='solid'&&el('cm-solid').checked)el('cm-interpolate').checked=false;if(id==='interpolate'&&el('cm-interpolate').checked)el('cm-solid').checked=false;markDirty();toggleInputs();if(!['source-mode','site','well','start','step'].includes(id))run(draw)();});
  el('cm-divisions').addEventListener('input',()=>{el('cm-divisions-value').textContent=el('cm-divisions').value;});
  el('cm-text').addEventListener('input',()=>{inputDirty=true;markDirty();});el('cm-project-title').addEventListener('input',markDirty);
  el('cm-wells').addEventListener('change',()=>{markDirty();run(draw)();});
  el('cm-all').addEventListener('click',()=>{for(const input of el('cm-wells').querySelectorAll('input'))input.checked=true;markDirty();run(draw)();});
  el('cm-none').addEventListener('click',()=>{for(const input of el('cm-wells').querySelectorAll('input'))input.checked=false;markDirty();run(draw)();});
  el('cm-levels').addEventListener('click',event=>{if(event.target.closest('.cm-level-remove')){event.target.closest('tr').remove();markDirty();}});
  el('cm-levels').addEventListener('change',markDirty);
  el('cm-add-level').addEventListener('click',run(()=>{const list=readLevels(),last=list.at(-1)||{value:0,color:'#ff0000',opacity:1};if(list.length>=40)throw Error('Максимум 40 уровней.');showLevels([...list,{...last,value:last.value+Math.max(1,Math.abs(last.value)*.1)}]);markDirty();}));
  el('cm-preset').addEventListener('change',()=>{const preset=catalog.find(p=>p.id===el('cm-preset').value);showLevels(preset?.levels||defaultLevels);el('cm-scale-mode').value=preset?.mode||'steps';el('cm-scale-name').value=preset?.editable?preset.name:'';markDirty();toggleInputs();run(draw)();});
  el('cm-scale-save-new').addEventListener('click',run(()=>saveScale(true)));
  el('cm-scale-update').addEventListener('click',run(()=>saveScale(false)));
  el('cm-scale-refresh').addEventListener('click',run(async()=>{await loadScales();el('cm-scale-status').textContent='Библиотека обновлена. Текущие границы и цвета в редакторе сохранены.';}));
  el('cm-save').addEventListener('click',run(()=>save(false)));el('cm-save-copy').addEventListener('click',run(()=>save(true)));
  el('cm-refresh-projects').addEventListener('click',run(projects));
  el('cm-projects').addEventListener('click',event=>{const button=event.target.closest('[data-project]');if(button)run(()=>openProject(button.dataset.project))();});
  el('cm-project-prev').addEventListener('click',run(async()=>{if(page>1){page--;await projects();}}));
  el('cm-project-next').addEventListener('click',run(async()=>{if(page*20<total){page++;await projects();}}));
  el('cm-new').addEventListener('click',()=>{if(dirty&&!confirm('Очистить несохранённый проект?'))return;gkStore.detach();activeRequest++;rows=[];files=[];notes=[];projectId=null;revision=0;dirty=false;inputDirty=false;plotGeneration++;ready=false;el('cm-text').value='';el('cm-errors').textContent='';el('cm-project-title').value='';refreshFiles();refreshData();Plotly.purge(plot);el('cm-project-state').textContent='Новый проект';msg('Создан пустой проект.');});
  el('cm-json').addEventListener('click',run(()=>download(JSON.stringify({format:'PGSS-ChartMap-1',...body()},null,2),'PGSS_ChartMap.json','application/json')));
  el('cm-json-file').addEventListener('change',run(async()=>{const file=el('cm-json-file').files[0];if(!file)return;if(file.size>5*1024*1024)throw Error('Проект больше 5 МБ.');const data=JSON.parse(await file.text());if(data.format!=='PGSS-ChartMap-1')throw Error('Это не проект PGSS ChartMap.');if(dirty&&!confirm('Заменить несохранённые данные проектом из файла?'))return;applyDocument({...data,source_import_id:null});projectId=null;revision=0;el('cm-project-title').value=data.title||'';markDirty();plotGeneration++;await draw();}));
  el('cm-csv').addEventListener('click',run(()=>{if(!rows.length)throw Error('Сначала загрузите данные.');const metric=el('cm-metric').value;const cell=v=>typeof v==='number'?String(v):`"${String(v??'').replace(/^[=+@-]/,"'$&").replace(/"/g,'""')}"`;const data=[['Объект','Скважина','Глубина_см',metric,'Источник','Строка'],...core.metricRows(rows,metric,selected()).map(r=>[r.site,r.well,r.depth,r.values[metric],r.source,r.line])];download('\ufeff'+data.map(r=>r.map(cell).join(';')).join('\r\n'),'PGSS_ChartMap_data.csv','text/csv;charset=utf-8');}));
  for(const format of ['png','svg'])el('cm-'+format).addEventListener('click',run(async()=>{if(!ready)throw Error('Сначала постройте график.');await Plotly.downloadImage(plot,{format,filename:'PGSS_ChartMap',scale:3});}));
  el('cm-reset').addEventListener('click',run(async()=>{plotGeneration++;await draw();}));
  el('cm-fullscreen').addEventListener('click',run(async()=>{const panel=el('cm-chart-card');if(document.fullscreenElement===panel)await document.exitFullscreen();else await panel.requestFullscreen();}));
  document.addEventListener('fullscreenchange',()=>{el('cm-fullscreen').textContent=document.fullscreenElement===el('cm-chart-card')?'Свернуть':'На весь экран';if(ready)Plotly.Plots.resize(plot);});
  if('ResizeObserver'in window)new ResizeObserver(()=>{if(ready&&!el('chartmap-panel').classList.contains('hidden'))Plotly.Plots.resize(plot);}).observe(el('cm-chart-scroll'));
  const gkStore=window.PGSSGKImports.create({kind:'chartmap',prefix:'cm',canManage,getVersion:()=>change,
    canReplace:()=>!dirty||confirm('Открыть импорт и заменить несохранённый проект?'),
    getFiles:()=>{if(inputDirty)throw Error('Сначала примените изменённую вставку.');return files;},
    getManualInput:()=>({text:el('cm-text').value,mode:el('cm-source-mode').value,site:el('cm-site').value,well:el('cm-well').value,start:Number(el('cm-start').value),step:Number(el('cm-step').value)}),
    suggestTitle:()=>el('cm-project-title').value||files[0]?.name||'',onStateChange:syncDataControls,
    onOpen:async data=>{const doc=data.document;if(doc.rows.length)core.validateRows(doc.rows);rows=doc.rows;files=[];notes=doc.source_notes||[];inputDirty=false;projectId=null;revision=0;plotGeneration++;change++;dirty=canManage();el('cm-text').value=doc.manual_input?.text||'';el('cm-project-title').value=data.title;el('cm-project-state').textContent=canManage()?'Новый проект для сохранённого импорта':'Чтение данных из БД';refreshFiles();refreshData();toggleInputs();await run(draw)();}});
  showLevels(defaultLevels);toggleInputs();
  window.PGSSChartMap={activate:async()=>{try{el('cm-save').disabled=!canManage();el('cm-save-copy').disabled=!canManage();scaleButtons();await gkStore.activate();if(!initialized){await projects();await loadScales();initialized=true;}if(ready)Plotly.Plots.resize(plot);}catch(error){msg(error.message,true);}}};
})();
