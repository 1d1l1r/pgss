(() => {
  const el=id=>document.getElementById('rp-'+id),core=window.PGSSRose,colors=window.PGSSDepth,plot=el('plot');
  let rows=[],files=[],notes=[],projectId=null,revision=0,dirty=false,inputDirty=false,change=0,request=0,projectPage=1,chartPage=1,initialized=false,ready=false,saving=false,plotGeneration=0,scaleRevision=0,scaleSaving=false;
  let catalog=[],drawTask=Promise.resolve(),drawFailed=false;
  const canManage=()=>!!state.capabilities?.roseplot?.manage;
  const defaultLevels=[{value:0,color:'#99cc99',opacity:1},{value:100,color:'#e60000',opacity:1}];
  const ids=['metric','duplicates','scale-mode','trim-scale','palette','preset','columns','cell-height','direction','offset','width','page-size','cardinal','common-radius','labels','borders','title','unit'];
  const msg=(text,error=false)=>{el('status').textContent=text;el('status').className='status'+(error?' error':'');};
  const run=action=>async()=>{try{await action();}catch(error){msg(error.message,true);}};
  function markDirty(){change++;dirty=true;el('project-state').textContent=projectId?'Есть несохранённые изменения':'Новый проект';}
  function syncDataControls(){const locked=!canManage()||!!gkStore.sourceId||gkStore.saving;for(const id of ['upload','files','parse','text'])el(id).disabled=locked;for(const input of el('file-list').querySelectorAll('input,button'))input.disabled=locked;el('json-file').disabled=!canManage();el('save').disabled=saving||!canManage();el('save-copy').disabled=saving||!canManage();}
  function selected(){return Array.from(el('groups').querySelectorAll('input:checked'),input=>input.value);}
  function readLevels(){return Array.from(el('levels').querySelectorAll('tr'),tr=>{const value=tr.querySelector('.rp-value').value,alpha=tr.querySelector('.rp-alpha').value;if(!value.trim()||!alpha.trim())throw Error('Заполните границы и прозрачность шкалы.');return {value:Number(value),color:tr.querySelector('.rp-color').value,opacity:Number(alpha)/100};});}
  function showLevels(levels){el('levels').innerHTML=levels.map(l=>`<tr><td><input class="rp-value" type="number" step="any" aria-label="Граница" value="${l.value}"></td><td><input class="rp-color" type="color" aria-label="Цвет" value="${l.color}"></td><td><input class="rp-alpha" type="number" min="0" max="100" step="any" aria-label="Непрозрачность" value="${l.opacity*100}"></td><td><button type="button" class="secondary rp-remove-level">Удалить</button></td></tr>`).join('');}
  function toggle(){el('scale-editor').classList.toggle('hidden',el('scale-mode').value==='auto');el('scale-save').disabled=!canManage()||scaleSaving;syncDataControls();}
  function settings(){const result={};for(const id of ids){const input=el(id);result[id]=input.type==='checkbox'?input.checked:input.value;}return {...result,levels:readLevels(),selected:selected()};}
  function refreshData(config){
    const metrics=Array.from(new Set(rows.flatMap(row=>Object.keys(row.values)))),metric=config?.metric||el('metric').value;
    el('metric').innerHTML=metrics.map(v=>`<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`).join('');if(metrics.includes(metric))el('metric').value=metric;
    const groups=Array.from(new Set(rows.map(row=>row.group))),keep=config?.selected;
    el('groups').innerHTML=groups.map(group=>`<label class="check"><input type="checkbox" value="${escapeHtml(group)}" ${!keep||keep.includes(group)?'checked':''}>${escapeHtml(group)}</label>`).join('');
    el('counts').textContent=`Измерений: ${rows.length} · Групп: ${groups.length} · Показателей: ${metrics.length}`;
    el('preview').innerHTML=rows.slice(0,100).map(row=>`<tr><td>${escapeHtml(row.group)}</td><td>${row.angle}</td><td>${Object.entries(row.values).map(([k,v])=>`${escapeHtml(k)}: ${v??'пропуск'}`).join('<br>')}</td><td>${escapeHtml(row.source)}:${row.line}<br>${escapeHtml(row.name)}</td></tr>`).join('');
    el('preview-note').textContent=rows.length>100?`Первые 100 строк из ${rows.length}. В проект входят все исходные строки.`:'';
    el('notes').textContent=Array.from(new Set(notes)).join('\n');
  }
  function filesFromRows(){const grouped=new Map();for(const row of rows){if(!grouped.has(row.source))grouped.set(row.source,[]);grouped.get(row.source).push(row);}return Array.from(grouped,([name,items])=>({name,rows:items,prefix:'',notes}));}
  function refreshFiles(){el('file-list').innerHTML=files.map((file,i)=>`<tr><td>${escapeHtml(file.name)}<br><small>${file.rows.length} строк</small></td><td><input data-file="${i}" value="${escapeHtml(file.prefix)}" maxlength="100" aria-label="Префикс групп файла"></td><td><button type="button" class="secondary" data-remove-file="${i}">Исключить</button></td></tr>`).join('');}
  function useFiles(){const next=files.flatMap(file=>file.rows.map(row=>({...row,group:file.prefix?`${file.prefix} · ${row.group}`:row.group})));if(next.length)core.validateRows(next);rows=next;notes=files.flatMap(f=>f.notes);chartPage=1;markDirty();refreshData();gkStore.localChanged();}
  async function uploadFiles(list){
    if(gkStore.sourceId)throw Error('Исходные данные уже сохранены. Создайте новый проект для нового импорта.');
    if(list.length>100)throw Error('Выберите до 100 файлов за раз.');
    if(rows.length&&!files.length)files=filesFromRows();
    const token=++request,loaded=[],errors=[];el('upload').disabled=true;
    try{
      for(let i=0;i<list.length;i++){
        const file=list[i];el('load-progress').textContent=`Читаем ${i+1}/${list.length}: ${file.name}`;
        try{
          if(file.size>10*1024*1024)throw Error('Файл больше 10 МиБ.');
          const body=new FormData();body.append('file',file);const data=await api('/api/roseplot/files',{method:'POST',body});if(token!==request)return;
          if(loaded.reduce((sum,f)=>sum+f.rows.length,rows.length)+data.rows.length>10000)throw Error('В проекте максимум 10000 измерений.');
          const warnings=data.errors.map(e=>`${e.source}:${e.line}: ${e.message}`);
          loaded.push({raw:file,name:file.name,rows:data.rows,prefix:'',notes:[...data.notes,...warnings.slice(0,50)]});errors.push(...warnings);
        }catch(error){const warning=`${file.name}: ${error.message}`;errors.push(warning);loaded.push({raw:file,name:file.name,rows:[],prefix:'',notes:[warning]});}
      }
      if(token!==request)return;files.push(...loaded);useFiles();refreshFiles();inputDirty=false;el('text').value='';el('errors').textContent=errors.join('\n');
      el('load-progress').textContent=`Добавлено: ${loaded.length}/${list.length}. Замечаний: ${errors.length}.`;
      msg(`Добавлено файлов: ${loaded.length}. Проверьте группы и выбранный показатель.`,!!errors.length);if(loaded.length)await draw();
    }finally{syncDataControls();el('files').value='';}
  }
  async function parse(){if(gkStore.sourceId)throw Error('Нельзя изменять сохранённый импорт. Создайте новый проект.');const token=++request;const data=await api('/api/roseplot/parse',{method:'POST',body:JSON.stringify({text:el('text').value})});if(token!==request)return;if(!data.rows.length)throw Error(data.errors[0]?.message||'Нет измерений.');rows=data.rows;files=[];notes=data.errors.map(e=>`Строка ${e.line}: ${e.message}`);inputDirty=false;chartPage=1;markDirty();refreshData();refreshFiles();el('errors').textContent=notes.join('\n');gkStore.localChanged();msg(`Прочитано: ${rows.length}. Исключено строк: ${data.errors.length}.`,!!data.errors.length);await draw();}
  function body(){if(inputDirty)throw Error('Сначала примените изменённую вставку.');core.validateRows(rows);const config=settings();colors.levelsScale(config.levels,config['scale-mode']==='steps');return {title:el('project-title').value.trim(),rows,settings:config,input_text:el('text').value,source_notes:Array.from(new Set(notes)).slice(0,200),revision,source_import_id:gkStore.sourceId};}
  async function save(copy){
    if(saving)return;gkStore.assertProjectSave();const data=body();if(!data.title)throw Error('Укажите название проекта.');if(copy)data.revision=0;
    const savedChange=change;saving=true;el('save').disabled=true;el('save-copy').disabled=true;
    try{const item=await api('/api/roseplot/projects'+(!copy&&projectId?'/'+projectId:''),{method:!copy&&projectId?'PUT':'POST',body:JSON.stringify(data)});projectId=item.id;revision=item.revision;dirty=change!==savedChange;el('project-state').textContent=dirty?'Есть несохранённые изменения':`Сохранено · версия ${revision}`;await projects();msg('Проект сохранён в БД.');}
    finally{saving=false;el('save').disabled=!canManage();el('save-copy').disabled=!canManage();}
  }
  async function projects(){const data=await api(`/api/roseplot/projects?page=${projectPage}&size=20`);el('project-page').textContent=`${projectPage} / ${Math.max(1,Math.ceil(data.total/20))} · проектов ${data.total}`;el('project-prev').disabled=projectPage===1;el('project-next').disabled=projectPage*20>=data.total;el('projects').innerHTML=data.items.map(item=>`<button type="button" class="cm-project secondary" data-project="${item.id}"><b>${escapeHtml(item.title)}</b><small>${escapeHtml(item.author||'')} · ${escapeHtml(new Date(item.updated_at).toLocaleString())} · v${item.revision}</small></button>`).join('')||'<p class="muted">Пока нет сохранённых проектов.</p>';}
  function applyDocument(data){core.validateRows(data.rows);const config=data.settings||{};if(config.levels)colors.levelsScale(config.levels,config['scale-mode']==='steps');rows=data.rows;notes=Array.isArray(data.source_notes)?data.source_notes.map(String):[];files=filesFromRows();el('trim-scale').checked=!!config['trim-scale'];for(const id of ids){if(config[id]===undefined)continue;if(id==='preset'&&![...el(id).options].some(o=>o.value===config[id]))el(id).add(new Option('Шкала проекта',config[id]));const input=el(id);if(input.type==='checkbox')input.checked=!!config[id];else input.value=String(config[id]);}showLevels(config.levels||defaultLevels);el('text').value=data.input_text||'';inputDirty=false;chartPage=1;plotGeneration++;refreshData(config);refreshFiles();el('errors').textContent='';gkStore.setSource(data.source_import_id);toggle();}
  async function openProject(id){if(dirty&&!confirm('Заменить несохранённые данные проектом?'))return;const token=++request,item=await api('/api/roseplot/projects/'+encodeURIComponent(id));if(token!==request)return;applyDocument(item.document);projectId=item.id;revision=item.revision;dirty=false;el('project-title').value=item.title;el('project-state').textContent=`Версия ${revision} · ${item.author}`;await draw();msg('Открыт сохранённый проект.');}
  async function loadScales(){const current=el('preset').value;const [scales,maps]=await Promise.all([api('/api/chartmap/scales'),api('/api/settings/map-legends')]);scaleRevision=scales.revision;catalog=[...maps.presets.map(p=>({...p,mode:'steps'})),...scales.presets];el('preset').innerHTML='<option value="default">ГК · зелёный–красный</option>'+catalog.map(p=>`<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`).join('');if(current!=='default'&&!catalog.some(p=>p.id===current))el('preset').add(new Option('Шкала проекта',current));el('preset').value=current;}
  async function saveScale(){if(scaleSaving)return;const name=el('scale-name').value.trim(),mode=el('scale-mode').value,levels=readLevels();if(!name||!['steps','gradient'].includes(mode))throw Error('Укажите название и фиксированный режим шкалы.');colors.levelsScale(levels,mode==='steps');scaleSaving=true;toggle();try{const data=await api('/api/chartmap/scales',{method:'POST',body:JSON.stringify({name,mode,levels,revision:scaleRevision})});await loadScales();el('preset').value=data.saved_id;markDirty();el('scale-status').textContent=`«${name}» сохранена в общей библиотеке ГК.`;}finally{scaleSaving=false;toggle();}}
  async function render(){
    if(!rows.length){ready=false;Plotly.purge(plot);el('page-label').textContent='Нет диаграмм';el('prev').disabled=true;el('next').disabled=true;el('drawing-note').textContent='Загрузите измерения, чтобы построить диаграммы.';return;}
    const built=core.build(rows,el('metric').value,selected(),el('duplicates').value),size=Number(el('page-size').value),pages=Math.ceil(built.groups.length/size);
    chartPage=Math.max(1,Math.min(chartPage,pages));
    const figure=core.figure(built,{page:chartPage,size,columns:Number(el('columns').value),cellHeight:Number(el('cell-height').value),offset:Number(el('offset').value),width:Number(el('width').value),scaleMode:el('scale-mode').value,trimScale:el('trim-scale').checked,levels:readLevels(),palette:el('palette').value,unit:el('unit').value,title:el('title').value,
      clockwise:el('direction').value==='clockwise',cardinal:el('cardinal').checked,commonRadius:el('common-radius').checked,labels:el('labels').checked,borders:el('borders').checked,revision:`rose:${plotGeneration}:${chartPage}:${el('metric').value}:${selected().join('|')}`});
    ready=false;plot.style.height=figure.height+'px';plot.style.minWidth=figure.minWidth+'px';
    await Plotly.react(plot,figure.traces,figure.layout,{responsive:true,displaylogo:false,scrollZoom:true,toImageButtonOptions:{format:'png',filename:'PGSS_GK_angles',scale:2}});ready=true;
    el('page-label').textContent=`${chartPage} / ${pages} · групп ${built.groups.length}`;el('prev').disabled=chartPage===1;el('next').disabled=chartPage===pages;
    el('drawing-note').textContent=`Показатель: ${el('metric').value}. Пропусков CPS: ${built.missing}. Усреднённых повторов: ${built.repeated}. Отрицательных оценок: ${built.negative} (радиус 0, исходные значения сохранены). Цветовая шкала общая для всех выбранных групп.`;
    if(drawFailed){drawFailed=false;msg('Диаграммы построены. Исходные замечания доступны в блоке данных.');}
  }
  function draw(){drawTask=drawTask.catch(()=>{}).then(async()=>{try{await render();}catch(error){ready=false;drawFailed=true;Plotly.purge(plot);el('page-label').textContent='Нет диаграмм';el('prev').disabled=true;el('next').disabled=true;el('drawing-note').textContent='Диаграммы не построены. Исправьте замечание ниже.';throw error;}});return drawTask;}
  function download(content,name,type){const url=URL.createObjectURL(new Blob([content],{type})),a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
  el('upload').addEventListener('click',()=>el('files').click());el('files').addEventListener('change',run(()=>uploadFiles(Array.from(el('files').files))));
  el('file-list').addEventListener('change',run(async()=>{for(const input of el('file-list').querySelectorAll('input'))files[Number(input.dataset.file)].prefix=input.value.trim();useFiles();await draw();}));
  el('file-list').addEventListener('click',event=>{const button=event.target.closest('[data-remove-file]');if(button)run(async()=>{files.splice(Number(button.dataset.removeFile),1);useFiles();refreshFiles();await draw();})();});
  el('text').addEventListener('input',()=>{inputDirty=true;markDirty();});el('project-title').addEventListener('input',markDirty);el('parse').addEventListener('click',run(parse));el('draw').addEventListener('click',run(draw));
  for(const id of ids.filter(id=>id!=='preset'))el(id).addEventListener('change',()=>{markDirty();if(['metric','page-size'].includes(id))chartPage=1;toggle();run(draw)();});
  el('groups').addEventListener('change',()=>{chartPage=1;markDirty();run(draw)();});
  for(const [id,checked] of [['all',true],['none',false]])el(id).addEventListener('click',()=>{for(const input of el('groups').querySelectorAll('input'))input.checked=checked;chartPage=1;markDirty();run(draw)();});
  el('levels').addEventListener('change',markDirty);el('levels').addEventListener('click',event=>{if(event.target.closest('.rp-remove-level')){event.target.closest('tr').remove();markDirty();}});
  el('add-level').addEventListener('click',run(()=>{const levels=readLevels();if(levels.length>=40)throw Error('Максимум 40 уровней.');const last=levels.at(-1)||{value:0,color:'#ff0000',opacity:1};showLevels([...levels,{...last,value:last.value+Math.max(1,Math.abs(last.value)*.1)}]);markDirty();}));
  el('preset').addEventListener('change',()=>{const preset=catalog.find(p=>p.id===el('preset').value);showLevels(preset?.levels||defaultLevels);el('scale-mode').value=preset?.mode||'gradient';markDirty();toggle();run(draw)();});
  el('scale-save').addEventListener('click',run(saveScale));el('scales-refresh').addEventListener('click',run(async()=>{await loadScales();el('scale-status').textContent='Библиотека обновлена. Текущие границы и цвета сохранены.';}));
  el('save').addEventListener('click',run(()=>save(false)));el('save-copy').addEventListener('click',run(()=>save(true)));el('refresh-projects').addEventListener('click',run(projects));el('projects').addEventListener('click',event=>{const button=event.target.closest('[data-project]');if(button)run(()=>openProject(button.dataset.project))();});
  el('project-prev').addEventListener('click',run(async()=>{if(projectPage>1){projectPage--;await projects();}}));el('project-next').addEventListener('click',run(async()=>{projectPage++;await projects();}));
  el('new').addEventListener('click',()=>{if(dirty&&!confirm('Очистить несохранённый проект?'))return;gkStore.detach();request++;rows=[];files=[];notes=[];projectId=null;revision=0;dirty=false;inputDirty=false;ready=false;chartPage=1;plotGeneration++;el('project-title').value='';el('text').value='';el('errors').textContent='';el('load-progress').textContent='';refreshData();refreshFiles();Plotly.purge(plot);el('project-state').textContent='Новый проект';msg('Создан пустой проект.');});
  el('prev').addEventListener('click',run(async()=>{if(chartPage>1){chartPage--;await draw();}}));el('next').addEventListener('click',run(async()=>{chartPage++;await draw();}));el('reset').addEventListener('click',run(async()=>{plotGeneration++;await draw();}));
  el('json').addEventListener('click',run(()=>download(JSON.stringify({format:'PGSS-GK-Angles-1',...body()},null,2),'PGSS_GK_angles.json','application/json')));
  el('json-file').addEventListener('change',run(async()=>{const file=el('json-file').files[0];if(!file)return;if(file.size>5*1024*1024)throw Error('JSON больше 5 МиБ.');const data=JSON.parse(await file.text());if(data.format!=='PGSS-GK-Angles-1')throw Error('Это не проект ГК по углам.');if(dirty&&!confirm('Заменить несохранённые данные?'))return;request++;applyDocument({...data,source_import_id:null});projectId=null;revision=0;el('project-title').value=data.title||'';markDirty();await draw();}));
  el('csv').addEventListener('click',run(()=>{if(!rows.length)throw Error('Сначала загрузите измерения.');const metric=el('metric').value,keep=new Set(selected()),cell=value=>typeof value==='number'?String(value):`"${String(value??'').replace(/^[=+@-]/,"'$&").replace(/"/g,'""')}"`;const data=[['Группа','Угол_град',metric,'Источник','Строка','Имя'],...rows.filter(r=>keep.has(r.group)).map(r=>[r.group,r.angle,r.values[metric],r.source,r.line,r.name])];download('\ufeff'+data.map(row=>row.map(cell).join(';')).join('\r\n'),'PGSS_GK_angles_data.csv','text/csv;charset=utf-8');}));
  for(const format of ['png','svg'])el(format).addEventListener('click',run(async()=>{if(!ready)throw Error('Сначала постройте диаграммы.');await Plotly.downloadImage(plot,{format,filename:`PGSS_GK_angles_page_${chartPage}`,scale:2});}));
  el('fullscreen').addEventListener('click',run(async()=>{if(document.fullscreenElement===el('chart-card'))await document.exitFullscreen();else await el('chart-card').requestFullscreen();}));document.addEventListener('fullscreenchange',()=>{el('fullscreen').textContent=document.fullscreenElement===el('chart-card')?'Свернуть':'На весь экран';if(ready)Plotly.Plots.resize(plot);});
  if('ResizeObserver'in window)new ResizeObserver(()=>{if(ready&&!document.getElementById('roseplot-panel').classList.contains('hidden'))Plotly.Plots.resize(plot);}).observe(plot.parentElement);
  const gkStore=window.PGSSGKImports.create({kind:'roseplot',prefix:'rp',canManage,getVersion:()=>change,
    canReplace:()=>!dirty||confirm('Открыть импорт и заменить несохранённый проект?'),
    getFiles:()=>{if(inputDirty)throw Error('Сначала примените изменённую вставку.');return files;},getManualInput:()=>({text:el('text').value}),
    suggestTitle:()=>el('project-title').value||files[0]?.name||'',onStateChange:syncDataControls,
    onOpen:async data=>{const doc=data.document;if(doc.rows.length)core.validateRows(doc.rows);rows=doc.rows;files=[];notes=doc.source_notes||[];inputDirty=false;projectId=null;revision=0;chartPage=1;plotGeneration++;change++;dirty=canManage();el('text').value=doc.manual_input?.text||'';el('project-title').value=data.title;el('project-state').textContent=canManage()?'Новый проект для сохранённого импорта':'Чтение данных из БД';refreshFiles();refreshData();toggle();await run(draw)();}});
  showLevels(defaultLevels);toggle();
  window.PGSSRosePlot={activate:async()=>{try{el('save').disabled=!canManage();el('save-copy').disabled=!canManage();toggle();await gkStore.activate();if(!initialized){await Promise.all([projects(),loadScales()]);initialized=true;}if(ready)Plotly.Plots.resize(plot);}catch(error){msg(error.message,true);}}};
})();
