const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const elements = new Map();
function element(id) {
  if (!elements.has(id)) {
    const classes = new Set();
    elements.set(id, {
      value: "", handlers: {},
      classList: {
        add: name => classes.add(name),
        contains: name => classes.has(name),
        toggle(name, enabled) { if (enabled) classes.add(name); else classes.delete(name); }
      },
      addEventListener(event, callback) { this.handlers[event] = callback; },
      scrollIntoView() { throw new Error("Sector picker must not scroll the page"); }
    });
  }
  return elements.get(id);
}
let selected = ["sector-a"];
const requests = [];
const context = vm.createContext({
  document: {
    getElementById: element, addEventListener() {},
    querySelectorAll(selector) { return selector === "#analysis-sectors input:checked" ? selected.map(value => ({value})) : []; }
  }, window: {addEventListener() {}}, console
});
vm.runInContext(fs.readFileSync(path.join(__dirname, "../src/pgss/web/static/app.js"), "utf8")
  .replace(/initialize\(\);\s*$/, ""), context);
context.mockApi = async (url, options) => {
  assert.equal(options?.method, undefined, "Opening a saved run must only read data");
  requests.push(url);
  if (url.includes("/batches/")) return {items: [
    {id:"saved-run",status:"completed",result_count:30,profile_name:"Cs-137",profile_version:"1",created_by:"analyst",algorithm_version:"0.5"},
    {id:"failed-run",status:"failed",result_count:0,profile_name:"Cs-137",profile_version:"1",created_by:"analyst",algorithm_version:"0.5"}
  ]};
  return {id:"saved-run",summary:{},batch_id:"sector-a",sector:"a"};
};
vm.runInContext(`
  api = mockApi;
  state.canExport = true;
  loadAnalysisResults = async () => {};
  loadCalibrationDiagnostics = async () => {};
  loadSpectrumResults = async () => {};
`, context);
(async () => {
  await vm.runInContext("refreshSavedSectorRuns()", context);
  assert.equal(element("saved-sector-runs").classList.contains("hidden"), false);
  assert(element("saved-analysis-run").innerHTML.includes('value="failed-run" disabled'));
  element("saved-analysis-run").value = "saved-run";
  await element("saved-analysis-run").handlers.change();
  assert.equal(vm.runInContext("state.currentAnalysisRunId", context), "saved-run");
  assert.deepEqual(Array.from(vm.runInContext("state.exportRunIds", context)), ["saved-run"]);
  assert(requests.includes("/api/analysis/runs/saved-run"));
  selected = ["sector-a", "sector-b"];
  await vm.runInContext("refreshSavedSectorRuns()", context);
  assert.equal(element("saved-sector-runs").classList.contains("hidden"), true);
  // A late response from sector A must not replace the newer list for sector B.
  let resolveOld;
  context.pendingApi = async url => url.includes("sector-a")
    ? new Promise(resolve => { resolveOld = resolve; }) : {items: []};
  vm.runInContext("api = pendingApi", context);
  selected = ["sector-a"];
  const old = vm.runInContext("refreshSavedSectorRuns()", context);
  selected = ["sector-b"];
  await vm.runInContext("refreshSavedSectorRuns()", context);
  resolveOld({items:[{id:"stale-run",status:"completed",result_count:1}]});
  await old;
  assert(!element("saved-analysis-run").innerHTML.includes("stale-run"));
  assert.equal(element("saved-analysis-run").disabled, true);
  console.log("Saved sector runs: single selection, open without recalculation, multi-hide, stale response OK");
})().catch(error => {console.error(error); process.exitCode = 1;});
