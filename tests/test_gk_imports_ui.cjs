const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const elements=new Map(),opened=[];let manage=false,version=0,files=[],postWait=null,posted=null;
function el(id){if(!elements.has(id))elements.set(id,{value:'',textContent:'',innerHTML:'',disabled:false,className:'',listeners:{},addEventListener(name,fn){this.listeners[name]=fn;}});return elements.get(id);}
const batch={id:'batch-1',title:'Imported',site_name:'S',measurement_date:'2026-01-02',comment:'',author:'test@nnc.kz',document:{rows:[]},files:[{id:'file-1',filename:'original.xlsx',row_count:2,excluded:false,error_count:0,byte_size:123,sha256:'a'.repeat(64),parser_version:'gk-1',errors:[]}]};
const api=async(path,options={})=>{
  if(options.method==='POST'){posted=JSON.parse(options.body.get('metadata'));return postWait?await postWait:batch;}
  if(path.endsWith('/import-options'))return {years:[2026],sites:['S']};
  if(path.includes('/imports?'))return {items:[],total:0};
  return batch;
};
const window={};
vm.runInNewContext(fs.readFileSync('src/pgss/web/static/gk-imports.js','utf8'),{window,document:{getElementById:el},api,escapeHtml:value=>String(value),URLSearchParams,FormData});
const controller=window.PGSSGKImports.create({kind:'chartmap',prefix:'cm',canManage:()=>manage,getVersion:()=>version,getFiles:()=>files,getManualInput:()=>({text:'S_1_0 10'}),onOpen:async value=>opened.push(value.id),canReplace:()=>true});
const field=name=>el('cm-data-'+name);
(async()=>{
  await controller.activate();assert.equal(field('save').disabled,true);
  manage=true;await controller.activate();assert.equal(field('save').disabled,false);
  field('title').value='Dataset';field('site').value='Site';
  await field('save').listeners.click();
  assert.equal(posted.manual_input.text,'S_1_0 10');assert.equal(posted.site_name,'Site');
  assert.equal(controller.sourceId,'batch-1');assert.equal(field('save').disabled,true,'immutable imported data');
  assert.match(field('files').innerHTML,/\/api\/gk\/chartmap\/imports\/batch-1\/files\/file-1/);
  assert.equal(opened.length,1);
  controller.detach();files=[{raw:Object.assign(new Blob(['docx']),{name:'S_1_Am.docx'}),site:null,well:null,metric:'CPS_Am_60'}];
  field('title').value='DOCX';field('site').value='S';await field('save').listeners.click();
  assert.equal(posted.overrides[0].metric,'CPS_Am_60');assert.equal(posted.overrides[0].site,null);
  assert.equal(posted.manual_input,null,'DOCX keeps original bytes instead of a manual text substitute');
  controller.detach();
  controller.detach();files=[{raw:{size:1,name:'new.xlsx'}}];assert.throws(()=>controller.assertProjectSave(),/Сначала сохраните/);
  files=[{name:'legacy.xlsx'}];field('title').value='Legacy';field('site').value='S';
  await field('save').listeners.click();assert.match(field('status').textContent,/нет исходных байтов/);
  files=[];let resolvePost;postWait=new Promise(resolve=>resolvePost=resolve);
  field('title').value='Second';field('site').value='S';const pending=field('save').listeners.click();
  controller.detach();version++;resolvePost(batch);await pending;
  assert.equal(controller.sourceId,null);assert.equal(opened.length,2,'a late save must not replace a newer local workspace');
  assert.match(field('status').textContent,/Локальные правки/);
  console.log('GK import UI: readonly storage, original download links, legacy data and stale-save isolation OK');
})().catch(error=>{console.error(error);process.exitCode=1;});
