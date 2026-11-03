(() => {
  const tabs=document.getElementById('workspace-tabs'),panels={spectra:'import-panel',chartmap:'chartmap-panel',roseplot:'roseplot-panel',admin:'admin-panel'};
  let current='spectra';
  const allowed=key=>key==='admin'?state.isAdmin:!!state.capabilities?.[key]?.view;
  async function activate(workspace){
    if(!allowed(workspace))workspace=Object.keys(panels).find(allowed)||null;
    current=workspace;
    for(const [key,id] of Object.entries(panels))document.getElementById(id).classList.toggle('hidden',workspace!==key);
    document.getElementById('access-empty').classList.toggle('hidden',!!workspace);
    for(const tab of tabs.querySelectorAll('[data-workspace]'))tab.setAttribute('aria-pressed',String(tab.dataset.workspace===workspace));
    if(workspace==='chartmap')await window.PGSSChartMap.activate();
    else if(workspace==='roseplot')await window.PGSSRosePlot.activate();
    else if(workspace==='admin')await window.PGSSUsers.activate();
    else if(workspace==='spectra'){await window.PGSSSpectra?.activate();if(window.Plotly){const map=document.getElementById('sector-map-plot');if(map?.data)Plotly.Plots.resize(map);}}
  }
  tabs.addEventListener('click',async event=>{
    const button=event.target.closest('[data-workspace]');if(button&&allowed(button.dataset.workspace))await activate(button.dataset.workspace);
  });
  window.PGSSWorkspaces={applyAccess:async()=>{for(const tab of tabs.querySelectorAll('[data-workspace]')){const visible=allowed(tab.dataset.workspace);tab.classList.toggle('hidden',!visible);tab.disabled=!visible;}await activate(current);}};
})();
