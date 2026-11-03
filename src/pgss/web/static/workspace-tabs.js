(() => {
  const tabs=document.getElementById('workspace-tabs');
  tabs.addEventListener('click',async event=>{
    const button=event.target.closest('[data-workspace]');if(!button)return;
    const workspace=button.dataset.workspace;
    for(const [key,id] of Object.entries({spectra:'import-panel',chartmap:'chartmap-panel',roseplot:'roseplot-panel'}))document.getElementById(id).classList.toggle('hidden',workspace!==key);
    for(const tab of tabs.querySelectorAll('[data-workspace]'))tab.setAttribute('aria-pressed',String(tab===button));
    if(workspace==='chartmap')await window.PGSSChartMap.activate();
    else if(workspace==='roseplot')await window.PGSSRosePlot.activate();
    else if(window.Plotly){const map=document.getElementById('sector-map-plot');if(map?.data)Plotly.Plots.resize(map);}
  });
})();
