const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

const elements = new Map();
function element(id) {
  if (!elements.has(id)) elements.set(id, {
    value: "", handlers: {}, classList: { add() {}, toggle() {} },
    addEventListener(event, callback) { this.handlers[event] = callback; },
    scrollIntoView() {}
  });
  return elements.get(id);
}
const selected = [{value: "batch-a"}, {value: "batch-b"}];
const document = {
  getElementById: element, addEventListener() {},
  querySelectorAll(selector) { return selector === "#analysis-sectors input:checked" ? selected : []; }
};
const sandbox = vm.createContext({document, window: {addEventListener() {}}, console});
const source = fs.readFileSync(path.join(__dirname, "../src/pgss/web/static/app.js"), "utf8");
vm.runInContext(source.replace(/initialize\(\);\s*$/, ""), sandbox);
vm.runInContext(`
  state.canAnalyze = true;
  state.canExport = true;
  state.analysisBatches = [{id:'batch-a',sector:'a'},{id:'batch-b',sector:'b'}];
  api = async (url, options) => ({
    id: options ? JSON.parse(options.body).batch_id + '-run' : 'history-run',
    summary: {}, sector:'sector', site:'site', detector:'detector'
  });
  loadCalibrationDiagnostics = async () => {};
  loadSpectrumResults = async () => {};
  loadAnalysisResults = async () => {};
  loadAnalysisBatches = async () => {};
  loadHistory = async () => {};
`, sandbox);
(async () => {
  await element("run-analysis").handlers.click();
  const ids = Array.from(vm.runInContext("state.exportRunIds", sandbox));
  assert.deepEqual(ids, ["batch-a-run", "batch-b-run"], "bulk export must keep every completed run");
  assert.match(element("download-xlsx").textContent, /2, ZIP/);
  await vm.runInContext("openHistoryRun('history-run')", sandbox);
  assert.deepEqual(Array.from(vm.runInContext("state.exportRunIds", sandbox)), ["history-run"]);
  assert.equal(element("download-xlsx").textContent, "Скачать Excel");
  console.log("Report UI: multi-sector scope and single history-run scope OK");
})().catch(error => { console.error(error); process.exitCode = 1; });
