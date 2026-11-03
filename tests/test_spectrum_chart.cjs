const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const elements = new Map();
const strokes = [];
const context2d = new Proxy({}, {
  get(target, name) {
    if (name === "stroke") return () => strokes.push(target.strokeStyle);
    return target[name] ?? (() => {});
  }
});
function element(id) {
  if (!elements.has(id)) elements.set(id, {
    value: "", style: { removeProperty(name) { delete this[name]; } },
    classList: { contains() { return false; }, add() {} },
    addEventListener() {}, getContext() { return context2d; }
  });
  return elements.get(id);
}
const document = { getElementById: element, addEventListener() {}, fullscreenElement: null };
const shell = element("spectrum-chart-shell");
Object.defineProperties(shell, {
  clientWidth: { get: () => 1000 },
  clientHeight: { get: () => Number.parseFloat(shell.style.height) || (document.fullscreenElement ? 760 : 430) }
});
element("spectrum-chart").parentElement = shell;
element("spectrum-source").value = "summed";
element("spectrum-axis").value = "energy";
element("spectrum-style").value = "line";
const sandbox = vm.createContext({
  document, window: { devicePixelRatio: 2, addEventListener() {} },
  requestAnimationFrame(callback) { callback(); }, console
});
const app = fs.readFileSync(path.join(__dirname, "../src/pgss/web/static/app.js"), "utf8");
vm.runInContext(app.replace(/initialize\(\);\s*$/, ""), sandbox);
const run = code => vm.runInContext(code, sandbox);
run(`
  state.spectrumDetail = {
    anchor: { counts: [1, 4, 10, 4, 1], zero_kev: 658, slope_kev_per_channel: 2 },
    support: [{}],
    energy_edges_kev: [657, 659, 661, 663, 665, 667],
    summed_energy_counts: [1, 4, 10, 4, 1],
    poisson_model: { expected_counts: [1, 4, 9, 4, 1], background_counts: [1, 1, 1, 1, 1] },
    result: { fit_quality: { fit_start_kev: 657, fit_end_kev: 667 } }
  };
  state.chartRange = [658, 666];
`);
function assertModelVisible() {
  strokes.length = 0;
  run("drawSpectrumChart()");
  assert(strokes.includes("#a43b35"), "Poisson peak line must be drawn");
  assert(strokes.includes("#8a6318"), "background line must be drawn");
}
assertModelVisible();
assert.equal(element("spectrum-chart").style.height, "428px");
document.fullscreenElement = element("spectrum-diagnostics");
run("syncSpectrumFullscreen()");
shell.style.height = "1100px";
assertModelVisible();
assert.equal(element("spectrum-chart").style.height, "1098px");
document.fullscreenElement = null;
run("syncSpectrumFullscreen()");
assert.equal(shell.style.height, undefined, "resized fullscreen height must be cleared on exit");
assert.equal(element("spectrum-chart").style.height, "428px");
assert.deepEqual(Array.from(run("state.chartRange")), [658, 666], "energy zoom must survive exit");
assertModelVisible();
element("spectrum-source").value = "raw";
for (const axis of ["energy", "channel"]) {
  element("spectrum-axis").value = axis;
  run("setSpectrumChartRange()");
  assertModelVisible();
}
element("spectrum-style").value = "bars";
element("spectrum-log").checked = true;
assertModelVisible();
assert.deepEqual(Array.from(run("rebinChartModel([0, 1, 2, 3, 4], [2, 2, 4, 4], [0, 2, 4])")), [4, 8]);
assert.deepEqual(Array.from(run("rebinChartModel([0, 2, 4], [4, 8], [0, 1, 2, 3, 4])")), [2, 2, 4, 4]);
console.log("Spectrum chart: fullscreen resize/exit, overlays, raw channels, log bars, bin integrals OK");
