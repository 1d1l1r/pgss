const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const elements = new Map();
function element(id) {
  if (!elements.has(id)) elements.set(id, {
    value: "", handlers: {}, classList: {add() {}, toggle() {}},
    addEventListener(event, callback) { this.handlers[event] = callback; }
  });
  return elements.get(id);
}
class Input {
  constructor(value) { this.value = value; this.checked = true; this.classList = {contains: () => true}; }
}
const requests = [];
const sandbox = vm.createContext({
  document: {getElementById: element, addEventListener() {}, querySelectorAll: () => []},
  window: {addEventListener() {}}, HTMLInputElement: Input, console
});
vm.runInContext(fs.readFileSync(path.join(__dirname, "../src/pgss/web/static/app.js"), "utf8")
  .replace(/initialize\(\);\s*$/, ""), sandbox);
sandbox.mockApi = async url => {
  requests.push(url);
  const page = Number(new URL(url, "http://test").searchParams.get("page"));
  return {page, total_pages: 21, total: 205, limit: 10, run_count: 1, export_count: 1,
    stored_file_count: 1, runs: [{id: `run-${page}`, sector: `sector-${page}`, status: "completed", exports: []}]};
};
vm.runInContext("api = mockApi; loadReportDeliveries = async () => {}; state.canExport = true;", sandbox);
(async () => {
  await vm.runInContext("loadHistory()", sandbox);
  assert.equal(requests[0], "/api/history?limit=10&page=1");
  element("history-rows").handlers.change({target: new Input("run-1")});
  vm.runInContext("state.historyPage = 11", sandbox);
  await vm.runInContext("loadHistory()", sandbox);
  assert.equal(requests[1], "/api/history?limit=10&page=11");
  assert.equal(element("history-selection-count").textContent, "Выбрано: 1");
  element("history-rows").handlers.change({target: new Input("run-11")});
  vm.runInContext("state.historyPage = 1", sandbox);
  await vm.runInContext("loadHistory()", sandbox);
  assert(element("history-rows").innerHTML.includes('value="run-1" aria-label="Выбрать sector-1" checked'));
  assert.equal(vm.runInContext("state.selectedHistoryRunIds.size", sandbox), 2);
  const html = vm.runInContext(`deliveryPassportHtml({passport: {sectors: [{site_name:'<b>site</b>',sector:'101',result_count:2}],
    recipients:['gis@nnc.kz'],format:'xlsx',mapping_mode:'native',sector_count:1,result_count:2},run_ids:['run']})`, sandbox);
  assert(html.includes("&lt;b&gt;site&lt;/b&gt;"));
  assert(html.includes("Паспорт отправки"));
  console.log("History UI: default size, page beyond 100, preserved selection, escaped passport OK");
})().catch(error => {console.error(error); process.exitCode = 1;});
