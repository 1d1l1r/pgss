const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const elements=new Map(),calls=[];
function element(id){if(!elements.has(id)){const classes=new Set();elements.set(id,{dataset:{},disabled:false,attributes:{},listeners:{},classList:{toggle(name,hidden){if(hidden)classes.add(name);else classes.delete(name);},contains:name=>classes.has(name)},setAttribute(key,value){this.attributes[key]=value;},addEventListener(key,fn){this.listeners[key]=fn;}});}return elements.get(id);}
const tabs=element('workspace-tabs'),buttons=['spectra','chartmap','roseplot','admin'].map(key=>{const node=element('tab-'+key);node.dataset.workspace=key;return node;});tabs.querySelectorAll=()=>buttons;
const state={isAdmin:false,capabilities:{spectra:{view:false},chartmap:{view:true,manage:false},roseplot:{view:true,manage:true}}};
const window={PGSSChartMap:{activate:async()=>calls.push('chartmap')},PGSSRosePlot:{activate:async()=>calls.push('roseplot')},PGSSUsers:{activate:async()=>calls.push('admin')}};
vm.runInNewContext(fs.readFileSync('src/pgss/web/static/workspace-tabs.js','utf8'),{window,state,document:{getElementById:element}});
(async()=>{
  await window.PGSSWorkspaces.applyAccess();
  assert.equal(buttons[0].disabled,true);assert.equal(buttons[3].classList.contains('hidden'),true);
  assert.equal(element('chartmap-panel').classList.contains('hidden'),false);
  assert.equal(element('import-panel').classList.contains('hidden'),true);
  assert.equal(element('roseplot-panel').classList.contains('hidden'),true);
  assert.equal(calls.at(-1),'chartmap');
  await tabs.listeners.click({target:{closest:()=>buttons[3]}});
  assert.equal(calls.at(-1),'chartmap','a hidden admin tab cannot be activated');
  await tabs.listeners.click({target:{closest:()=>buttons[2]}});
  assert.equal(calls.at(-1),'roseplot');
  state.isAdmin=true;await window.PGSSWorkspaces.applyAccess();
  await tabs.listeners.click({target:{closest:()=>buttons[3]}});
  assert.equal(calls.at(-1),'admin');
  state.isAdmin=false;state.capabilities={};await window.PGSSWorkspaces.applyAccess();
  for(const id of ['import-panel','chartmap-panel','roseplot-panel','admin-panel'])assert.equal(element(id).classList.contains('hidden'),true);
  assert.equal(element('access-empty').classList.contains('hidden'),false,'no fallback into a forbidden section');
  console.log('Workspace access: hidden/read/manage navigation, admin revocation and no-access fallback OK');
})().catch(error=>{console.error(error);process.exitCode=1;});
