const state = {
  userId:null,isAdmin:false,capabilities:{},
  csrf: null, stageId: null, preview: null, files: [], canImport: false, canAnalyze: false, canExport: false,
  analysisBatches: [],
  exportRunIds: [], reportRecipients: [], analysisBusy: false,
  historyPage: 1, historyPageSize: 10, historyTotalPages: 1, historyRequest: 0,
  selectedHistoryRunIds: new Set(),
  savedSectorRunsRequest: 0, analysisOpenRequest: 0,
  spectrumRunId: null, spectrumItems: [], spectrumIndex: 0, spectrumDetail: null, currentAnalysisRunId: null,
  spectrumRequest: 0, chartRange: null, chartFullRange: null, chartDrag: null,
  chartHoverIndex: null, chartLayout: null
};
const $ = (id) => document.getElementById(id);
const escapeHtml = (value) => String(value).replace(/[&<>'"]/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" }[char]));
const qcLabels = {
  FILENAME_DETECTOR_CONFLICT: "Имя файла заявляет другой детектор — используется ручной паспорт",
  REPORTED_CALIBRATION_MISSING: "Коэффициент в файле отсутствует — будет рассчитан по Cs-137",
  TOTAL_COUNTS_MISMATCH: "Заявленная сумма не совпадает с суммой каналов",
  COORDINATES_MISSING_OR_INVALID: "Координаты отсутствуют или имеют неверный формат",
  DUPLICATE_RAW_FILE: "Полный дубликат исходного файла",
  LEGACY_CHN_CONVERTER_CHANNEL_SHIFT: "CSV создан старым CHN-конвертером со сдвигом каналов",
  LEGACY_CHN_LAST_CHANNEL_CORRUPT: "Последний канал повреждён старым CHN-конвертером"
};

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (state.csrf && options.method && !["GET", "HEAD"].includes(options.method)) headers.set("X-CSRF-Token", state.csrf);
  if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const response = await fetch(path, { credentials: "same-origin", ...options, headers });
  let body = null;
  try { body = await response.json(); } catch { body = {}; }
  if (!response.ok) {
    if(response.status===403)window.PGSSAccess?.queueRefresh();
    if(response.status===401&&state.csrf)window.PGSSAccess?.signedOut();
    throw new Error(typeof body.detail==='string'?body.detail:`HTTP ${response.status}`);
  }
  return body;
}

function showStatus(target, text, kind = "") {
  target.textContent = text;
  target.className = `status ${kind}`;
}

function applyIdentity(me){
  state.csrf=me.csrf;state.userId=me.id;state.isAdmin=me.is_admin;state.capabilities=me.capabilities||{};
  const spectra=state.capabilities.spectra||{};
  state.canImport=!!spectra.import;state.canAnalyze=!!spectra.analyze;state.canExport=!!spectra.export;
  $('identity').textContent=`${me.email} · ${state.isAdmin?'администратор':'пользователь'}`;
  $('report-settings').classList.toggle('hidden',!state.canExport);
  $('spectra-import-controls').classList.toggle('hidden',!state.canImport);
  $('upload').disabled=!state.canImport||!state.files.length;
  $('run-analysis').disabled=!state.canAnalyze||state.analysisBusy||!selectedAnalysisBatchIds().length;
  $('refresh-batches').disabled=!spectra.view;
  for(const id of ['recipient-emails','save-recipients'])$(id).disabled=!state.canExport;
  if(!state.canExport)for(const id of ['map-legend-save','map-legend-copy'])$(id).disabled=true;
  updateExportScope();updateHistorySelection();
}

let accessStamp='',accessRefresh=null,accessTimer=null;
async function refreshAccess(){
  if(accessRefresh)return accessRefresh;
  accessRefresh=(async()=>{const me=await api('/api/auth/me'),stamp=JSON.stringify([me.is_admin,me.capabilities]);applyIdentity(me);if(stamp!==accessStamp){accessStamp=stamp;await window.PGSSWorkspaces.applyAccess();}})();
  try{await accessRefresh;}finally{accessRefresh=null;}
}
window.PGSSAccess={refresh:refreshAccess,queueRefresh:()=>{if(!accessTimer)accessTimer=setTimeout(()=>{accessTimer=null;refreshAccess().catch(()=>{});},200);},signedOut:()=>{state.csrf=null;state.capabilities={};state.isAdmin=false;for(const id of ['import-panel','chartmap-panel','roseplot-panel','admin-panel','workspace-tabs','access-empty'])$(id).classList.add('hidden');$('login-panel').classList.remove('hidden');}};
$('refresh-access').addEventListener('click',()=>refreshAccess().catch(error=>showStatus($('global-status'),error.message,'error')));

async function initialize() {
  try {
    if(!window.PGSSWorkspaces)await new Promise(resolve=>document.addEventListener('DOMContentLoaded',resolve,{once:true}));
    const me = await api("/api/auth/me");
    applyIdentity(me);accessStamp=JSON.stringify([me.is_admin,me.capabilities]);
    setInterval(()=>{if(state.csrf&&document.visibilityState==='visible')refreshAccess().catch(()=>{});},60000);
    $("login-panel").classList.add("hidden");
    $("workspace-tabs").classList.remove("hidden");
    await window.PGSSWorkspaces.applyAccess();
  } catch { /* anonymous */ }
}

let spectraLoading=null,spectraLoaded=false,recipientsLoaded=false;
async function ensureSpectra(){
  if(!state.capabilities.spectra?.view)return;
  if(spectraLoading)return spectraLoading;
  spectraLoading=(async()=>{
    if (!state.canAnalyze) {
      showStatus($("analysis-status"), "Можно открывать сохранённые обработки. Запуск нового расчёта недоступен.");
    }
    if(!spectraLoaded){
    const detectors = await api("/api/reference/detectors");
    $("detector").innerHTML = detectors.map(item => `<option value="${escapeHtml(item.code)}">${escapeHtml(item.code)} · ${escapeHtml(item.crystal_serial)}</option>`).join("");
    await loadAnalysisBatches();
    await loadHistory();
    spectraLoaded=true;
    }
    if(state.canExport&&!recipientsLoaded){await loadReportRecipients();recipientsLoaded=true;}
  })();
  try{await spectraLoading;}catch(error){showStatus($('global-status'),error.message,'error');}finally{spectraLoading=null;}
}
window.PGSSSpectra={activate:ensureSpectra};

$("request-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/api/auth/request", { method: "POST", body: JSON.stringify({ username: $("username").value }) });
    $("verify-form").classList.remove("hidden");
    showStatus($("login-status"), "Код отправлен. Он действует 10 минут.");
    $("code").focus();
  } catch (error) { showStatus($("login-status"), error.message, "error"); }
});

$("verify-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const result = await api("/api/auth/verify", { method: "POST", body: JSON.stringify({ username: $("username").value, code: $("code").value }) });
    state.csrf = result.csrf;
    location.reload();
  } catch (error) { showStatus($("login-status"), error.message, "error"); }
});

$("mode").addEventListener("change", () => {
  $("single-sector-wrap").classList.toggle("hidden", $("mode").value !== "single_sector");
});

$("folder").addEventListener("change", () => {
  state.files = Array.from($("folder").files);
  const bytes = state.files.reduce((sum, file) => sum + file.size, 0);
  const root = state.files[0]?.webkitRelativePath.split("/")[0] || "";
  $("folder-summary").textContent = state.files.length ? `${root}: ${state.files.length} файлов, ${(bytes / 1048576).toFixed(1)} МБ` : "Папка ещё не выбрана";
  $("upload").disabled = !state.files.length || !state.canImport;
});

function validatePassport() {
  if (!$("site-code").value.trim() || !$("site-name").value.trim() || !$("detector").value) throw new Error("Заполните объект, код объекта и детектор.");
  if ($("mode").value === "single_sector" && !$("single-sector").value.trim()) throw new Error("Укажите достоверное название сектора.");
}

async function uploadOne(file) {
  const form = new FormData();
  form.append("relative_path", file.webkitRelativePath || file.name);
  form.append("file", file, file.name);
  return api(`/api/imports/staging/${state.stageId}/files`, { method: "POST", body: form });
}

async function uploadWithConcurrency(files, limit = 4) {
  let next = 0, done = 0;
  async function worker() {
    while (next < files.length) {
      const file = files[next++];
      await uploadOne(file);
      done += 1;
      $("progress").value = done / files.length * 100;
      $("progress-text").textContent = `${done} / ${files.length}`;
    }
  }
  await Promise.all(Array.from({ length: Math.min(limit, files.length) }, worker));
}

$("upload").addEventListener("click", async () => {
  try {
    validatePassport();
    $("upload").disabled = true;
    $("progress-wrap").classList.remove("hidden");
    showStatus($("global-status"), "Создаём черновик импорта…");
    const rootName = state.files[0].webkitRelativePath.split("/")[0];
    const stage = await api("/api/imports/staging", { method: "POST", body: JSON.stringify({ mode: $("mode").value, root_name: rootName }) });
    state.stageId = stage.id;
    await uploadWithConcurrency(state.files);
    const query = new URLSearchParams({ detector_code: $("detector").value });
    if ($("mode").value === "single_sector") query.set("sector_name", $("single-sector").value.trim());
    state.preview = await api(`/api/imports/staging/${state.stageId}/preview?${query}`);
    renderPreview(state.preview);
    showStatus($("global-status"), "Предпросмотр готов. Проверьте паспорт и названия секторов.");
  } catch (error) {
    showStatus($("global-status"), error.message, "error");
    $("upload").disabled = false;
  }
});

function renderPreview(preview) {
  $("preview-card").classList.remove("hidden");
  $("summary-counters").innerHTML = [
    ["Секторов", preview.sector_count], ["Спектров", preview.measurement_files],
    ["Калибровок", preview.calibration_files], ["Log", preview.log_files],
    ["Исключено", preview.excluded_files], ["Блокирующих ошибок", preview.parse_error_count]
  ].map(([label, value]) => `<div class="counter"><b>${value}</b>${label}</div>`).join("");
  $("sector-rows").innerHTML = preview.sectors.map((sector, index) => {
    const qc = Object.entries(sector.qc_flags).map(([name, count]) => `${escapeHtml(qcLabels[name] || name)}: ${count}`).join("<br>") || "—";
    const errors = sector.parse_errors.map(item => `<div>${escapeHtml(item)}</div>`).join("");
    const exclusions = sector.excluded_files.map(item => `<div><b>Исключён ${escapeHtml(item.filename)}</b>: ${escapeHtml(item.reason)}</div>`).join("");
    const statusText = sector.status === "error" ? "ошибка" : sector.status === "warning" ? "предупреждение" : "готово";
    return `<tr data-folder="${escapeHtml(sector.folder)}"><td>${escapeHtml(sector.folder)}</td><td><input class="sector-name" value="${escapeHtml(sector.proposed_sector)}" data-index="${index}"></td><td>${sector.measurement_files}</td><td>${sector.calibration_files}</td><td>${sector.log_files}</td><td class="qc">${qc}${exclusions}${errors}</td><td><span class="badge ${sector.status === "error" ? "error" : ""}">${statusText}</span></td></tr>`;
  }).join("");
  $("confirm-truth").checked = false;
  $("confirm").disabled = true;
}

$("confirm-truth").addEventListener("change", () => {
  $("confirm").disabled = !$("confirm-truth").checked || state.preview?.status === "error";
});

$("confirm").addEventListener("click", async () => {
  try {
    validatePassport();
    $("confirm").disabled = true;
    const overrides = {};
    document.querySelectorAll("#sector-rows tr").forEach(row => { overrides[row.dataset.folder] = row.querySelector(".sector-name").value.trim(); });
    const body = {
      site_code: $("site-code").value.trim(), site_name: $("site-name").value.trim(), detector_code: $("detector").value,
      survey_mode: $("survey-mode").value, coordinate_mode: $("coordinate-mode").value,
      measurement_date: $("measurement-date").value || null, campaign_or_shift: $("campaign").value.trim() || null,
      operator_comment: $("comment").value.trim() || null, sector_name: $("single-sector").value.trim() || null,
      sector_overrides: overrides, timezone: "Asia/Qyzylorda"
    };
    showStatus($("global-status"), "Сохраняем исходники и спектры в PostgreSQL…");
    const result = await api(`/api/imports/staging/${state.stageId}/confirm`, { method: "POST", body: JSON.stringify(body) });
    showStatus($("global-status"), `Импорт завершён. ${result.measurement_files} измерений, ${result.calibration_files} калибровок. Job: ${result.import_job_id}`, "success");
    if (state.canAnalyze) await loadAnalysisBatches();
  } catch (error) {
    showStatus($("global-status"), error.message, "error");
    $("confirm").disabled = false;
  }
});

function selectedAnalysisBatchIds() {
  return Array.from(document.querySelectorAll("#analysis-sectors input:checked")).map(input => input.value);
}

function updateAnalysisRunButton() {
  $("run-analysis").disabled = state.analysisBusy || !state.canAnalyze || !selectedAnalysisBatchIds().length;
}

function clearOpenedAnalysis(message = "Выберите сохранённую обработку или запустите новый расчёт выбранных секторов.") {
  window.PGSSMap?.clear();
  state.analysisOpenRequest++;
  state.spectrumRequest++;
  $("analysis-summary").innerHTML = "";
  $("calibration-diagnostics").classList.add("hidden");
  $("spectrum-diagnostics").classList.add("hidden");
  $("export-card").classList.add("hidden");
  state.currentAnalysisRunId = null;
  state.exportRunIds = [];
  state.spectrumRunId = null;
  state.spectrumItems = [];
  state.spectrumDetail = null;
  $("saved-analysis-run").value = "";
  showStatus($("analysis-status"), message);
}

function renderAnalysisSites(preferredSiteCode = null) {
  const year = Number($("analysis-year").value);
  const sites = Array.from(new Map(
    state.analysisBatches.filter(item => Number(item.survey_year) === year)
      .map(item => [item.site_code, { code: item.site_code, name: item.site }])
  ).values()).sort((a, b) => a.name.localeCompare(b.name, "ru"));
  $("analysis-site").innerHTML = sites.length
    ? sites.map(site => `<option value="${escapeHtml(site.code)}">${escapeHtml(site.name)} · ${escapeHtml(site.code)}</option>`).join("")
    : '<option value="">Нет объектов за этот год</option>';
  if (preferredSiteCode && sites.some(site => site.code === preferredSiteCode)) $("analysis-site").value = preferredSiteCode;
}

function renderAnalysisSectors(preferredBatchIds = []) {
  const year = Number($("analysis-year").value);
  const siteCode = $("analysis-site").value;
  const selected = new Set(preferredBatchIds);
  const batches = state.analysisBatches.filter(item => Number(item.survey_year) === year && item.site_code === siteCode);
  $("analysis-sectors").innerHTML = batches.length ? batches.map(item => {
    const latest = item.latest_analysis_status ? ` · последний: ${item.latest_analysis_status}` : "";
    const duplicates = item.duplicate_measurement_count ? ` · ${item.duplicate_measurement_count} дублей исключаются` : "";
    const date = item.measurement_date ? new Date(`${item.measurement_date}T00:00:00`).toLocaleDateString("ru-RU") : "дата из спектров";
    return `<label class="sector-option"><input type="checkbox" value="${escapeHtml(item.id)}"${selected.has(item.id) ? " checked" : ""}>` +
      `<span><b>${escapeHtml(item.sector)}</b><small>${escapeHtml(date)} · ${escapeHtml(item.detector)} · ${escapeHtml(item.measurement_count)} спектров · ${escapeHtml(item.calibration_count)} Cal${escapeHtml(duplicates)}${escapeHtml(latest)}</small></span></label>`;
  }).join("") : '<span class="muted">Нет доступных секторов.</span>';
  updateAnalysisRunButton();
  refreshSavedSectorRuns();
}

async function refreshSavedSectorRuns() {
  const request = ++state.savedSectorRunsRequest;
  const batchIds = selectedAnalysisBatchIds();
  const block = $("saved-sector-runs");
  const picker = $("saved-analysis-run");
  block.classList.toggle("hidden", batchIds.length !== 1);
  picker.disabled = true;
  picker.innerHTML = '<option value="">Загружаем сохранённые обработки…</option>';
  if (batchIds.length !== 1) return;
  const batchId = batchIds[0];
  $("saved-sector-runs-status").textContent = "Загружаем список запусков этой партии сектора…";
  try {
    const data = await api(`/api/analysis/batches/${encodeURIComponent(batchId)}/runs`);
    if (request !== state.savedSectorRunsRequest || selectedAnalysisBatchIds().join() !== batchId) return;
    const items = data.items || [];
    const openable = items.filter(item => item.status === "completed" && Number(item.result_count) > 0);
    const statusLabels = {completed: "готово", failed: "ошибка", running: "выполняется", queued: "в очереди", cancelled: "отменено"};
    picker.innerHTML = '<option value="">Выберите сохранённую обработку</option>' + items.map(item => {
      const label = `${dateOrDash(item.created_at)} · ${item.profile_name} v${item.profile_version} · ${item.algorithm_version} · ${item.result_count} результатов · ${item.created_by} · ${statusLabels[item.status] || item.status} · ${item.id.slice(0, 8)}`;
      const disabled = item.status !== "completed" || !Number(item.result_count);
      return `<option value="${escapeHtml(item.id)}"${disabled ? " disabled" : ""}>${escapeHtml(label)}</option>`;
    }).join("");
    if (openable.some(item => item.id === state.currentAnalysisRunId)) picker.value = state.currentAnalysisRunId;
    picker.disabled = state.analysisBusy || !openable.length;
    $("saved-sector-runs-status").textContent = items.length
      ? `Сохранено запусков: ${items.length}. Доступно для просмотра: ${openable.length}. Выберите обработку — откроются результаты, диагностика и экспорт.`
      : "У этой партии сектора пока нет сохранённых обработок. Можно запустить первый расчёт.";
  } catch (error) {
    if (request !== state.savedSectorRunsRequest) return;
    picker.innerHTML = '<option value="">Не удалось загрузить обработки</option>';
    $("saved-sector-runs-status").textContent = error.message;
  }
}

function selectAnalysisBatch(batchId) {
  const batch = state.analysisBatches.find(item => item.id === batchId);
  if (!batch) return;
  $("analysis-year").value = String(batch.survey_year);
  renderAnalysisSites(batch.site_code);
  renderAnalysisSectors([batchId]);
}

async function loadAnalysisBatches(preferredBatchIds = null) {
  try {
    const previousYear = Number($("analysis-year").value);
    const previousSite = $("analysis-site").value;
    const previousSelection = preferredBatchIds == null
      ? selectedAnalysisBatchIds()
      : Array.isArray(preferredBatchIds) ? preferredBatchIds : [preferredBatchIds];
    const batches = await api("/api/analysis/batches");
    state.analysisBatches = batches;
    const years = Array.from(new Set(batches.map(item => Number(item.survey_year)))).sort((a, b) => b - a);
    $("analysis-year").innerHTML = years.length
      ? years.map(year => `<option value="${year}">${year}</option>`).join("")
      : '<option value="">Подтверждённых партий пока нет</option>';
    const preferred = batches.find(item => previousSelection.includes(item.id));
    if (preferred) $("analysis-year").value = String(preferred.survey_year);
    else if (years.includes(previousYear)) $("analysis-year").value = String(previousYear);
    renderAnalysisSites(preferred?.site_code || previousSite);
    renderAnalysisSectors(previousSelection);
  } catch (error) {
    showStatus($("analysis-status"), error.message, "error");
  }
}

function formatBytes(value) {
  if (value == null) return "файл не сохранён";
  if (value < 1024) return `${value} Б`;
  if (value < 1048576) return `${(value / 1024).toFixed(1)} КБ`;
  return `${(value / 1048576).toFixed(1)} МБ`;
}

async function loadHistory() {
  const request = ++state.historyRequest;
  try {
    const data = await api(`/api/history?limit=${state.historyPageSize}&page=${state.historyPage}`);
    if (request !== state.historyRequest) return;
    state.historyPage = data.page;
    state.historyTotalPages = data.total_pages;
    $("history-page").value = String(data.page);
    $("history-page").max = String(data.total_pages);
    $("history-page-total").textContent = `из ${data.total_pages}`;
    $("history-first").disabled = $("history-prev").disabled = data.page <= 1;
    $("history-next").disabled = $("history-last").disabled = data.page >= data.total_pages;
    $("history-counters").innerHTML = [
      ["Всего запусков", data.total],
      ["Выгрузок", data.export_count],
      ["Сохранённых файлов", data.stored_file_count]
    ].map(([label, value]) => `<div class="counter"><b>${escapeHtml(value)}</b>${escapeHtml(label)}</div>`).join("");
    $("history-rows").innerHTML = (data.runs || []).map(run => {
      const status = { completed: "готов", failed: "ошибка", running: "выполняется", queued: "в очереди", cancelled: "отменён" }[run.status] || run.status;
      const exports = (run.exports || []).map(item => {
        const format = (item.parameters?.format || "файл").toUpperCase();
        const mode = item.parameters?.mapping_mode || item.profile;
        const disabled = !item.available || !(state.capabilities?.spectra?.view??state.canExport) ? " disabled" : "";
        const title = item.available ? "Скачать сохранённый файл" : "Файл старой выгрузки не был сохранён";
        return `<div class="history-export"><div><b>${escapeHtml(format)} · ${escapeHtml(mode)}</b>` +
          `<small>${escapeHtml(dateOrDash(item.created_at))} · ${escapeHtml(item.created_by)} · ${escapeHtml(formatBytes(item.output_bytes))}</small>` +
          `<small>SHA-256: ${escapeHtml(item.sha256 ? item.sha256.slice(0, 16) + "…" : "—")}</small></div>` +
          `<button class="history-download" data-export-id="${escapeHtml(item.id)}" title="${escapeHtml(title)}"${disabled}>Скачать</button></div>`;
      }).join("") || '<span class="muted">Пока нет</span>';
      return `<tr><td><input class="history-run-select" type="checkbox" value="${escapeHtml(run.id)}" aria-label="Выбрать ${escapeHtml(run.sector)}"${state.selectedHistoryRunIds.has(run.id) ? " checked" : ""}${run.status !== "completed" || !state.canExport ? " disabled" : ""}></td><td><b>${escapeHtml(dateOrDash(run.created_at))}</b><br><span class="badge">${escapeHtml(status)}</span></td>` +
        `<td>${escapeHtml(run.site_name)}<br><b>${escapeHtml(run.sector)}</b></td>` +
        `<td>${escapeHtml(run.detector)}</td>` +
        `<td>${escapeHtml(run.result_count)} результатов<br>${escapeHtml(run.detected_count)} обнаружено<br>μ ${numberOrDash(run.mean_cps)} CPS</td>` +
        `<td>${escapeHtml(run.algorithm_version)}<br><span class="muted">${escapeHtml(run.created_by)}</span></td>` +
        `<td><div class="history-exports">${exports}</div></td>` +
        `<td><button class="history-open secondary" data-run-id="${escapeHtml(run.id)}" type="button">Открыть</button></td></tr>`;
    }).join("");
    updateHistorySelection();
    const first = (data.page - 1) * data.limit + 1;
    showStatus($("history-status"), data.total ? `Запуски ${first}–${first + data.runs.length - 1} из ${data.total}.` : "Запусков анализа пока нет.");
    await loadReportDeliveries();
  } catch (error) {
    if (request !== state.historyRequest) return;
    showStatus($("history-status"), error.message, "error");
  }
}

async function openHistoryRun(runId, { scroll = true } = {}) {
  const request = ++state.analysisOpenRequest;
  showStatus($("analysis-status"), "Открываем сохранённую обработку…");
  const run = await api(`/api/analysis/runs/${runId}`);
  if (request !== state.analysisOpenRequest) return;
  if (run.batch_id) selectAnalysisBatch(run.batch_id);
  renderAnalysisRun(run);
  await loadAnalysisResults(run.id);
  if (request !== state.analysisOpenRequest) return;
  try {
    await loadCalibrationDiagnostics(run.id);
    await loadSpectrumResults(run.id);
  } catch (error) {
    if (request !== state.analysisOpenRequest) return;
    showStatus($("analysis-status"), `Результаты открыты. Диагностика не загрузилась: ${error.message}`, "error");
  }
  if (request !== state.analysisOpenRequest) return;
  if (scroll) $("analysis-card").scrollIntoView({ behavior: "smooth", block: "start" });
  showStatus($("history-status"), `Запуск ${run.id} открыт.`, "success");
}

async function downloadStoredExport(exportId) {
  const response = await fetch(`/api/exports/${exportId}/download`, { credentials: "same-origin" });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try { detail = (await response.json()).detail || detail; } catch { /* response is not JSON */ }
    throw new Error(detail);
  }
  const blob = await response.blob();
  const disposition = response.headers.get("Content-Disposition") || "";
  const filename = disposition.match(/filename="([^"]+)"/)?.[1] || "pgss_export";
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url; link.download = filename; document.body.appendChild(link); link.click(); link.remove();
  URL.revokeObjectURL(url);
}

function renderAnalysisRun(run) {
  window.PGSSMap?.setRun(run);
  state.currentAnalysisRunId = run.id;
  state.exportRunIds = [run.id];
  updateExportScope();
  const summary = run.summary || {};
  $("analysis-summary").innerHTML = [
    ["Результатов", summary.result_count ?? 0],
    ["Обнаружено", summary.detected_count ?? 0],
    ["Средний CPS", summary.mean_cps == null ? "—" : Number(summary.mean_cps).toFixed(3)],
    ["Минимум", summary.min_cps == null ? "—" : Number(summary.min_cps).toFixed(3)],
    ["Максимум", summary.max_cps == null ? "—" : Number(summary.max_cps).toFixed(3)],
    ["Средняя u(CPS)", summary.mean_uncertainty_cps == null ? "—" : Number(summary.mean_uncertainty_cps).toFixed(3)],
    ["Контрольный ROI", summary.mean_roi_cps == null ? "—" : Number(summary.mean_roi_cps).toFixed(3)],
    ["Poisson − ROI", summary.mean_poisson_minus_roi_cps == null ? "—" : Number(summary.mean_poisson_minus_roi_cps).toFixed(3)],
    ["QC фитов", summary.fit_qc_count ?? 0],
    ["Откат на ROI", summary.poisson_fallback_count ?? 0]
  ].map(([label, value]) => `<div class="counter"><b>${escapeHtml(value)}</b>${escapeHtml(label)}</div>`).join("");
  showStatus(
    $("analysis-status"),
    `Готово: ${run.site} / ${run.sector}, ${run.detector}. Запуск ${run.id}. Алгоритм ${run.algorithm_version}.`,
    "success"
  );
}

async function loadAnalysisResults(runId) {
  const data = await api(`/api/analysis/runs/${runId}/results?limit=200`);
  if (state.currentAnalysisRunId !== runId) return;
  const items = data.items || [];
  const summary = data.summary || {};
  $("export-card").classList.remove("hidden");
  $("export-counters").innerHTML = [
    ["Всего результатов", data.total],
    ["Показано", items.length],
    ["С координатами", summary.coordinate_count ?? 0],
    ["Обнаружено", summary.detected_count ?? 0],
    ["С флагами QC", summary.qc_count ?? 0]
  ].map(([label, value]) => `<div class="counter"><b>${escapeHtml(value)}</b>${escapeHtml(label)}</div>`).join("");
  $("result-rows").innerHTML = items.map((item, index) => {
    const coordinates = item.longitude == null || item.latitude == null
      ? "—"
      : `${Number(item.longitude).toFixed(6)}, ${Number(item.latitude).toFixed(6)}`;
    const qc = [...new Set([...(item.fit_qc_flags || []), ...(item.quality_flags || [])])];
    return `<tr><td>${data.offset + index + 1}</td>` +
      `<td><b>${escapeHtml(item.original_filename)}</b><br><span class="muted">${escapeHtml(dateOrDash(item.acquired_at))}</span></td>` +
      `<td>${escapeHtml(coordinates)}</td><td>${numberOrDash(item.estimated_cps)}</td>` +
      `<td>${numberOrDash(item.standard_uncertainty_cps)}</td><td>${numberOrDash(item.decision_threshold_cps)}</td>` +
      `<td>${numberOrDash(item.detection_limit_cps)}</td><td>${item.detected ? "обнаружено" : "нет"}</td>` +
      `<td>${qc.length ? escapeHtml(qc.join("; ")) : "—"}</td></tr>`;
  }).join("");
  showStatus(
    $("export-status"),
    data.total > items.length ? `Показаны первые ${items.length} из ${data.total}. Excel и CSV содержат все результаты.` : `Показаны все ${data.total} результатов.`
  );
}

function renderCalibrationDiagnostics(data) {
  const quality = data.quality || {};
  const resolution = quality.resolution_at_662kev || data.coefficients?.resolution_at_662kev || {};
  const points = data.coefficients?.points || [];
  const scopeLabels = {
    current_batch_cal: "Cs-137 из Cal этого сектора",
    internal_lanthanum_blocks: "Внутренние линии LaBr₃ рабочих спектров"
  };
  $("calibration-diagnostics").classList.remove("hidden");
  $("calibration-counters").innerHTML = [
    ["Метод", scopeLabels[quality.source_scope] || quality.source_scope || "—"],
    ["Опорных точек", quality.accepted_calibrations ?? points.length],
    ["Cal сектора", quality.target_batch_calibrations ?? 0],
    ["La-блоков", quality.internal_lanthanum_points ?? 0],
    ["FWHM @ 662", resolution.fwhm_kev_662 == null ? "—" : `${Number(resolution.fwhm_kev_662).toFixed(2)} кэВ`],
    ["Источник FWHM", resolution.source === "current_batch_cs137_cal" ? "Cal этого сектора" : "паспортный prior"],
    ["Макс. разрыв", quality.nearest_calibration_max_gap_s == null ? "—" : `${Math.round(quality.nearest_calibration_max_gap_s / 60)} мин`]
  ].map(([label, value]) => `<div class="counter"><b>${escapeHtml(value)}</b>${escapeHtml(label)}</div>`).join("");

  const gains = points.map(point => Number(point.slope_kev_per_channel)).filter(Number.isFinite);
  if (gains.length) {
    const width = 900, height = 200, left = 56, right = 18, top = 16, bottom = 30;
    let min = Math.min(...gains), max = Math.max(...gains);
    const pad = Math.max((max - min) * 0.15, 0.002);
    min -= pad; max += pad;
    const x = index => left + index * (width - left - right) / Math.max(1, gains.length - 1);
    const y = value => top + (max - value) * (height - top - bottom) / (max - min);
    const path = gains.map((value, index) => `${index ? "L" : "M"}${x(index).toFixed(1)},${y(value).toFixed(1)}`).join(" ");
    const dots = gains.map((value, index) => `<circle class="chart-dot" cx="${x(index)}" cy="${y(value)}" r="4"><title>${value.toFixed(6)} кэВ/канал</title></circle>`).join("");
    $("calibration-chart").innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Дрейф коэффициента калибровки"><line class="chart-axis" x1="${left}" y1="${top}" x2="${left}" y2="${height-bottom}"/><line class="chart-axis" x1="${left}" y1="${height-bottom}" x2="${width-right}" y2="${height-bottom}"/><text class="chart-label" x="4" y="${top+4}">${max.toFixed(4)}</text><text class="chart-label" x="4" y="${height-bottom}">${min.toFixed(4)}</text><text class="chart-label" x="${width/2-45}" y="${height-6}">Опорные точки по времени</text><path class="chart-line" d="${path}"/>${dots}</svg>`;
  } else {
    $("calibration-chart").textContent = "Нет точек для графика.";
  }

  $("calibration-rows").innerHTML = points.map(point => {
    const kind = point.source_kind === "la138_internal" ? "LaBr₃, рабочий блок" : "Cs-137, Cal";
    const centroid = point.source_kind === "la138_internal"
      ? `${Number(point.low_centroid_channel).toFixed(2)} / ${Number(point.high_centroid_channel).toFixed(2)}`
      : Number(point.centroid_channel).toFixed(2);
    const time = point.acquired_at ? new Date(point.acquired_at).toLocaleString("ru-RU") : "нет времени";
    const deviance = point.source_kind === "la138_internal"
      ? `${Number(point.low_reduced_deviance).toFixed(1)} / ${Number(point.high_reduced_deviance).toFixed(2)}`
      : Number(point.reduced_deviance).toFixed(2);
    const fwhm = point.fwhm_kev == null ? "—" : Number(point.fwhm_kev).toFixed(2);
    return `<tr><td>${escapeHtml(time)}</td><td>${escapeHtml(kind)}</td><td>${escapeHtml(point.sector || "—")}</td><td>${escapeHtml(centroid)}</td><td>${escapeHtml(fwhm)}</td><td>${Number(point.zero_kev || 0).toFixed(3)}</td><td>${Number(point.slope_kev_per_channel).toFixed(6)}</td><td>${escapeHtml(deviance)}</td></tr>`;
  }).join("");
  const qc = data.qc || [];
  showStatus(
    $("calibration-qc"),
    qc.length ? qc.map(item => `${item.severity}: ${item.code}`).join("\n") : "QC калибровки: замечаний нет.",
    qc.some(item => item.severity === "error") ? "error" : ""
  );
}

async function loadCalibrationDiagnostics(runId) {
  const diagnostics = await api(`/api/analysis/runs/${runId}/calibration`);
  if (state.currentAnalysisRunId !== runId) return;
  renderCalibrationDiagnostics(diagnostics);
}

const numberOrDash = (value, digits = 3) => value == null || !Number.isFinite(Number(value)) ? "—" : Number(value).toFixed(digits);
const dateOrDash = value => value ? new Date(value).toLocaleString("ru-RU") : "—";

function spectrumLabel(item, index) {
  const sequence = item.sequence_no == null ? index + 1 : item.sequence_no;
  const detected = item.detected ? "●" : "○";
  return `${index + 1}. ${detected} №${sequence} · ${numberOrDash(item.estimated_cps)} CPS · ${item.original_filename}`;
}

async function loadSpectrumResults(runId) {
  const data = await api(`/api/analysis/runs/${runId}/spectra`);
  if (state.currentAnalysisRunId !== runId) return;
  state.spectrumRunId = runId;
  state.spectrumItems = (data.items || []).filter(item => Number(item.window_size) === 1);
  state.spectrumIndex = 0;
  $("spectrum-picker").innerHTML = state.spectrumItems.map((item, index) =>
    `<option value="${escapeHtml(item.id)}">${escapeHtml(spectrumLabel(item, index))}</option>`
  ).join("");
  $("spectrum-diagnostics").classList.toggle("hidden", !state.spectrumItems.length);
  if (state.spectrumItems.length) await loadSpectrumDetail(0);
}

async function loadSpectrumDetail(index) {
  if (!state.spectrumItems.length) return;
  const bounded = Math.max(0, Math.min(state.spectrumItems.length - 1, index));
  const item = state.spectrumItems[bounded];
  const preservedEnergyRange = currentEnergyRange();
  const preservedScroll = { x: window.scrollX, y: window.scrollY };
  const request = ++state.spectrumRequest;
  state.spectrumIndex = bounded;
  $("spectrum-picker").value = item.id;
  $("spectrum-prev").disabled = bounded === 0;
  $("spectrum-next").disabled = bounded === state.spectrumItems.length - 1;
  $("spectrum-position").textContent = `${bounded + 1} / ${state.spectrumItems.length}`;
  $("spectrum-details").innerHTML = '<div class="muted">Загружаем исходный спектр и восстанавливаем расчёт…</div>';
  const detail = await api(`/api/analysis/runs/${state.spectrumRunId}/spectra/${item.id}`);
  if (request !== state.spectrumRequest) return;
  state.spectrumDetail = detail;
  state.chartHoverIndex = null;
  renderSpectrumDetail(detail, preservedEnergyRange);
  requestAnimationFrame(() => window.scrollTo({ left: preservedScroll.x, top: preservedScroll.y, behavior: "auto" }));
}

function renderSpectrumDetail(detail, preservedEnergyRange = null) {
  const result = detail.result || {};
  const fit = result.fit_quality || {};
  const anchor = detail.anchor || {};
  const location = anchor.location || {};
  const roi = fit.roi_reference || fit;
  const methodLabel = fit.method === "native_channel_joint_poisson"
    ? "Poisson fit"
    : fit.method === "live_time_weighted_neighbor_smoothing"
      ? "Сглаживание соседей"
      : "ROI fallback";
  $("spectrum-counters").innerHTML = [
    ["CPS", numberOrDash(result.estimated_cps)],
    ["Метод", methodLabel],
    ["u(CPS)", numberOrDash(result.standard_uncertainty_cps)],
    ["Порог решения", numberOrDash(result.decision_threshold_cps)],
    ["Предел обнаружения", numberOrDash(result.detection_limit_cps)],
    ["Решение", result.detected ? "обнаружено" : "не обнаружено"],
    ["Live time суммы", `${numberOrDash(detail.summed_live_time_s, 1)} с`],
    ["Спектров в окне", detail.support?.length ?? 0],
    ["Контрольный ROI", roi.estimated_cps == null ? "—" : `${numberOrDash(roi.estimated_cps)} CPS`]
  ].map(([label, value]) => `<div class="counter"><b>${escapeHtml(value)}</b>${escapeHtml(label)}</div>`).join("");

  const coordinate = location.latitude == null || location.longitude == null
    ? "нет координат"
    : `${Number(location.latitude).toFixed(6)}, ${Number(location.longitude).toFixed(6)}`;
  const csChannel = (661.657 - Number(anchor.zero_kev)) / Number(anchor.slope_kev_per_channel);
  const netCounts = Number(result.estimated_cps) * Number(detail.summed_live_time_s);
  const fittedBackground = fit.fitted_background_counts ?? fit.background_counts;
  const qcFlags = fit.qc_flags || [];
  $("spectrum-details").innerHTML = `
    <div class="detail-grid">
      <section><h4>Исходная точка</h4><dl>
        <dt>Файл</dt><dd title="${escapeHtml(anchor.relative_path || "")}">${escapeHtml(anchor.original_filename || "—")}</dd>
        <dt>Время / №</dt><dd>${escapeHtml(dateOrDash(anchor.acquired_at))} · ${escapeHtml(anchor.sequence_no ?? "—")}</dd>
        <dt>Координаты</dt><dd>${escapeHtml(coordinate)}</dd>
        <dt>Live time / импульсы</dt><dd>${numberOrDash(anchor.live_time_s, 1)} с · ${escapeHtml(anchor.total_counts ?? "—")}</dd>
      </dl></section>
      <section><h4>Калибровка этой точки</h4><dl>
        <dt>Уравнение</dt><dd>E = ${numberOrDash(anchor.zero_kev, 4)} + ${numberOrDash(anchor.slope_kev_per_channel, 6)} × channel</dd>
        <dt>Cs-137 ожидается</dt><dd>канал ${numberOrDash(csChannel, 2)} → 661.657 кэВ</dd>
        <dt>Назначение</dt><dd>${escapeHtml(anchor.calibration_assignment || "—")}</dd>
        <dt>Модель</dt><dd>${escapeHtml(detail.calibration_version || "—")}</dd>
      </dl></section>
      <section><h4>Основной расчёт</h4><dl>
        <dt>Метод</dt><dd>${escapeHtml(methodLabel)}</dd>
        <dt>Centroid</dt><dd>${numberOrDash(fit.centroid_energy_kev, 3)} кэВ; сдвиг ${numberOrDash(fit.centroid_shift_kev, 3)} кэВ</dd>
        <dt>Peak / фон</dt><dd>${numberOrDash(fit.fitted_peak_counts ?? netCounts, 1)} / ${numberOrDash(fittedBackground, 1)} имп.</dd>
        <dt>Значимость</dt><dd>${numberOrDash(fit.significance_sigma, 2)} σ; q₀ = ${numberOrDash(fit.likelihood_ratio_q0, 2)}</dd>
        <dt>${fit.method === "live_time_weighted_neighbor_smoothing" ? "Неоднородность" : "Deviance"}</dt><dd>${numberOrDash(fit.reduced_deviance, 2)}</dd>
      </dl></section>
      <section><h4>Контрольный ROI</h4><dl>
        <dt>ROI</dt><dd>${numberOrDash(fit.roi_start_kev, 2)}–${numberOrDash(fit.roi_end_kev, 2)} кэВ</dd>
        <dt>Gross / фон</dt><dd>${numberOrDash(roi.gross_counts, 1)} / ${numberOrDash(roi.background_counts, 1)} имп.</dd>
        <dt>Net ROI</dt><dd>${numberOrDash(roi.estimated_cps == null ? null : roi.estimated_cps * detail.summed_live_time_s, 1)} имп. → ${numberOrDash(roi.estimated_cps)} CPS</dd>
        <dt>Разница методов</dt><dd>${roi.estimated_cps == null ? "—" : numberOrDash(result.estimated_cps - roi.estimated_cps)} CPS</dd>
        <dt>FWHM</dt><dd>${numberOrDash(detail.analysis_quality?.fwhm_kev, 2)} кэВ</dd>
      </dl></section>
      <section><h4>Воспроизводимость</h4><dl>
        <dt>Запуск</dt><dd>${escapeHtml(detail.run_id)}</dd>
        <dt>Алгоритм</dt><dd>${escapeHtml(detail.algorithm_version || "—")}</dd>
        <dt>Модель разрешения</dt><dd>${escapeHtml(detail.resolution_model_version || "—")}</dd>
        <dt>ID результата</dt><dd>${escapeHtml(detail.id)}</dd>
        <dt>QC</dt><dd>${qcFlags.length ? qcFlags.map(escapeHtml).join("; ") : "замечаний нет"}</dd>
      </dl></section>
    </div>`;

  $("spectrum-support-rows").innerHTML = (detail.support || []).map((item, index) => `
    <tr><td>${index + 1}</td><td><b>${escapeHtml(item.original_filename)}</b><br><span class="muted">${escapeHtml(dateOrDash(item.acquired_at))}</span></td>
    <td>${numberOrDash(item.live_time_s, 1)} с</td><td>${numberOrDash(item.zero_kev, 4)}</td>
    <td>${numberOrDash(item.slope_kev_per_channel, 6)}</td><td>${escapeHtml(item.calibration_assignment)}</td></tr>`).join("");
  setSpectrumChartRange(preservedEnergyRange);
}

function currentSpectrumSeries() {
  const detail = state.spectrumDetail;
  if (!detail) return null;
  const anchor = detail.anchor;
  const source = $("spectrum-source").value;
  const axis = $("spectrum-axis").value;
  let counts, energies, channels, expected = null, background = null;
  if (source === "raw") {
    counts = anchor.counts.map(Number);
    channels = counts.map((_, index) => index);
    energies = channels.map(channel => Number(anchor.zero_kev) + Number(anchor.slope_kev_per_channel) * channel);
    if (detail.poisson_model && detail.support?.length === 1) {
      const nativeEdges = Array.from({ length: counts.length + 1 }, (_, index) =>
        Number(anchor.zero_kev) + Number(anchor.slope_kev_per_channel) * (index - 0.5));
      expected = rebinChartModel(detail.energy_edges_kev, detail.poisson_model.expected_counts, nativeEdges);
      background = rebinChartModel(detail.energy_edges_kev, detail.poisson_model.background_counts, nativeEdges);
    }
  } else {
    counts = detail.summed_energy_counts.map(Number);
    const edges = detail.energy_edges_kev.map(Number);
    energies = counts.map((_, index) => (edges[index] + edges[index + 1]) / 2);
    channels = energies.map(energy => (energy - Number(anchor.zero_kev)) / Number(anchor.slope_kev_per_channel));
    if (detail.poisson_model) {
      expected = detail.poisson_model.expected_counts.map(Number);
      background = detail.poisson_model.background_counts.map(Number);
    }
  }
  return { counts, energies, channels, expected, background, x: axis === "energy" ? energies : channels, source, axis };
}

// Model values are bin integrals. Preserve that meaning on the native channel grid.
function rebinChartModel(sourceEdges, sourceCounts, targetEdges) {
  const result = new Array(targetEdges.length - 1).fill(0);
  let sourceIndex = 0;
  for (let targetIndex = 0; targetIndex < result.length; targetIndex++) {
    const left = Number(targetEdges[targetIndex]), right = Number(targetEdges[targetIndex + 1]);
    while (sourceIndex < sourceCounts.length && Number(sourceEdges[sourceIndex + 1]) <= left) sourceIndex++;
    for (let index = sourceIndex; index < sourceCounts.length && Number(sourceEdges[index]) < right; index++) {
      const sourceLeft = Number(sourceEdges[index]), sourceRight = Number(sourceEdges[index + 1]);
      const overlap = Math.min(right, sourceRight) - Math.max(left, sourceLeft);
      const value = Number(sourceCounts[index]);
      if (overlap > 0 && sourceRight > sourceLeft && Number.isFinite(value)) {
        result[targetIndex] += value * overlap / (sourceRight - sourceLeft);
      }
    }
  }
  return result;
}

function currentEnergyRange() {
  if (!state.spectrumDetail || !state.chartRange) return null;
  if ($("spectrum-axis").value === "energy") return [...state.chartRange];
  const zero = Number(state.spectrumDetail.anchor.zero_kev);
  const slope = Number(state.spectrumDetail.anchor.slope_kev_per_channel);
  return state.chartRange.map(channel => zero + slope * channel);
}

function setSpectrumChartRange(energyRange = null) {
  const series = currentSpectrumSeries();
  if (!series || !series.x.length) return;
  state.chartFullRange = [series.x[0], series.x[series.x.length - 1]];
  state.chartRange = [...state.chartFullRange];
  if (energyRange && energyRange.every(Number.isFinite)) {
    const desired = series.axis === "energy"
      ? energyRange
      : energyRange.map(energy => (energy - Number(state.spectrumDetail.anchor.zero_kev)) / Number(state.spectrumDetail.anchor.slope_kev_per_channel));
    fitChartRange(desired[0], desired[1]);
  }
  state.chartHoverIndex = null;
  $("spectrum-tooltip").classList.add("hidden");
  drawSpectrumChart();
}

function resetSpectrumChart() { setSpectrumChartRange(null); }

function fitChartRange(min, max) {
  const [fullMin, fullMax] = state.chartFullRange;
  const fullSpan = fullMax - fullMin;
  const minSpan = fullSpan / 500;
  let span = Math.max(max - min, minSpan);
  span = Math.min(span, fullSpan);
  if (min < fullMin) { min = fullMin; max = min + span; }
  if (max > fullMax) { max = fullMax; min = max - span; }
  state.chartRange = [min, max];
}

function rangeToChartX(energy, detail, axis) {
  return axis === "energy" ? energy : (energy - Number(detail.anchor.zero_kev)) / Number(detail.anchor.slope_kev_per_channel);
}

function drawSpectrumChart() {
  const series = currentSpectrumSeries();
  const detail = state.spectrumDetail;
  if (!series || !detail || !state.chartRange) return;
  const canvas = $("spectrum-chart");
  if (canvas.parentElement.clientWidth <= 0 || canvas.parentElement.clientHeight <= 0) return;
  const cssWidth = Math.max(320, canvas.parentElement.clientWidth);
  const cssHeight = Math.max(320, canvas.parentElement.clientHeight - 2);
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(cssWidth * dpr);
  canvas.height = Math.round(cssHeight * dpr);
  canvas.style.width = `${cssWidth}px`;
  canvas.style.height = `${cssHeight}px`;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const layout = { left: 64, right: 22, top: 24, bottom: 48, width: cssWidth, height: cssHeight };
  layout.plotWidth = cssWidth - layout.left - layout.right;
  layout.plotHeight = cssHeight - layout.top - layout.bottom;
  const [xMin, xMax] = state.chartRange;
  const visible = series.x.map((value, index) => ({ value, index })).filter(item => item.value >= xMin && item.value <= xMax);
  const fit = detail.result.fit_quality || {};
  const modelScaleValues = series.expected
    ? visible.filter(item => series.energies[item.index] >= Number(fit.fit_start_kev) && series.energies[item.index] <= Number(fit.fit_end_kev)).map(item => series.expected[item.index])
    : [];
  const log = $("spectrum-log").checked;
  const transformY = value => log ? Math.log10(value + 1) : value;
  const yMax = Math.max(1, ...visible.map(item => transformY(series.counts[item.index])), ...modelScaleValues.map(transformY));
  const px = value => layout.left + (value - xMin) / (xMax - xMin) * layout.plotWidth;
  const py = value => layout.top + (1 - transformY(value) / yMax) * layout.plotHeight;
  state.chartLayout = { ...layout, xMin, xMax, px, py, series };

  ctx.clearRect(0, 0, cssWidth, cssHeight);
  ctx.fillStyle = "#fbfcfb";
  ctx.fillRect(0, 0, cssWidth, cssHeight);
  const shaded = [
    [fit.left_sideband_kev, "rgba(232,179,79,.16)", "фон"],
    [[fit.roi_start_kev, fit.roi_end_kev], "rgba(24,106,80,.14)", "ROI"],
    [fit.right_sideband_kev, "rgba(232,179,79,.16)", "фон"]
  ];
  shaded.forEach(([bounds, color, label]) => {
    if (!Array.isArray(bounds) || bounds.length < 2) return;
    const start = rangeToChartX(Number(bounds[0]), detail, series.axis);
    const end = rangeToChartX(Number(bounds[1]), detail, series.axis);
    const clippedStart = Math.max(xMin, start), clippedEnd = Math.min(xMax, end);
    if (clippedEnd <= clippedStart) return;
    ctx.fillStyle = color;
    ctx.fillRect(px(clippedStart), layout.top, px(clippedEnd) - px(clippedStart), layout.plotHeight);
    ctx.fillStyle = label === "ROI" ? "#186a50" : "#8a6318";
    ctx.font = "11px system-ui";
    ctx.fillText(label, px(clippedStart) + 4, layout.top + 14);
  });

  ctx.strokeStyle = "#dce4df";
  ctx.fillStyle = "#63706b";
  ctx.font = "11px system-ui";
  ctx.textAlign = "right";
  for (let tick = 0; tick <= 5; tick++) {
    const y = layout.top + tick / 5 * layout.plotHeight;
    ctx.beginPath(); ctx.moveTo(layout.left, y); ctx.lineTo(cssWidth - layout.right, y); ctx.stroke();
    const transformed = yMax * (1 - tick / 5);
    const value = log ? Math.pow(10, transformed) - 1 : transformed;
    ctx.fillText(value >= 1000 ? value.toFixed(0) : value.toFixed(1), layout.left - 8, y + 4);
  }
  ctx.textAlign = "center";
  for (let tick = 0; tick <= 6; tick++) {
    const value = xMin + tick / 6 * (xMax - xMin);
    const x = px(value);
    ctx.beginPath(); ctx.moveTo(x, layout.top); ctx.lineTo(x, cssHeight - layout.bottom); ctx.stroke();
    ctx.fillText(value.toFixed(xMax - xMin < 20 ? 2 : 0), x, cssHeight - layout.bottom + 18);
  }
  ctx.fillStyle = "#17231f";
  ctx.fillText(series.axis === "energy" ? "Энергия, кэВ" : "Канал", layout.left + layout.plotWidth / 2, cssHeight - 10);
  ctx.save(); ctx.translate(15, layout.top + layout.plotHeight / 2); ctx.rotate(-Math.PI / 2);
  ctx.fillText(log ? "log₁₀(импульсы + 1)" : "Импульсы", 0, 0); ctx.restore();

  if ($("spectrum-style").value === "bars") {
    ctx.fillStyle = "rgba(23, 110, 83, .72)";
    visible.forEach((item, position) => {
      const previous = visible[position - 1];
      const next = visible[position + 1];
      const leftValue = previous ? (previous.value + item.value) / 2 : item.value - ((next?.value ?? item.value + 1) - item.value) / 2;
      const rightValue = next ? (item.value + next.value) / 2 : item.value + (item.value - (previous?.value ?? item.value - 1)) / 2;
      const left = Math.max(layout.left, px(Math.max(xMin, leftValue)));
      const right = Math.min(cssWidth - layout.right, px(Math.min(xMax, rightValue)));
      const top = py(series.counts[item.index]);
      ctx.fillRect(left, top, Math.max(1, right - left), layout.top + layout.plotHeight - top);
    });
  } else {
    ctx.strokeStyle = "#176e53";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    visible.forEach((item, position) => {
      const x = px(item.value), y = py(series.counts[item.index]);
      if (position === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
  }

  const modelStart = Number(fit.fit_start_kev);
  const modelEnd = Number(fit.fit_end_kev);
  const modelVisible = visible.filter(item => series.expected && series.energies[item.index] >= modelStart && series.energies[item.index] <= modelEnd);
  if (series.expected && modelVisible.length) {
    const drawModel = (values, color, dashed = false) => {
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.setLineDash(dashed ? [6, 5] : []);
      ctx.beginPath();
      modelVisible.forEach((item, position) => {
        const x = px(item.value), y = py(values[item.index]);
        if (position === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      });
      ctx.stroke();
      ctx.setLineDash([]);
    };
    drawModel(series.background, "#8a6318", true);
    drawModel(series.expected, "#a43b35");
    ctx.textAlign = "left";
    ctx.font = "11px system-ui";
    ctx.fillStyle = "#176e53"; ctx.fillText("наблюдение", layout.left + 8, layout.top + 32);
    ctx.fillStyle = "#a43b35"; ctx.fillText("Poisson-модель", layout.left + 92, layout.top + 32);
    ctx.fillStyle = "#8a6318"; ctx.fillText("фон модели", layout.left + 198, layout.top + 32);
  }

  if (state.chartHoverIndex != null) {
    const index = state.chartHoverIndex;
    const xValue = series.x[index];
    if (xValue >= xMin && xValue <= xMax) {
      const x = px(xValue), y = py(series.counts[index]);
      ctx.strokeStyle = "#33433d"; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x, layout.top); ctx.lineTo(x, cssHeight - layout.bottom); ctx.stroke();
      ctx.fillStyle = "#fff"; ctx.strokeStyle = "#176e53"; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(x, y, 4, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    }
  }
}

function hoverSpectrumChart(event) {
  if (state.chartDrag || !state.chartLayout) return;
  const rect = $("spectrum-chart").getBoundingClientRect();
  const mouseX = event.clientX - rect.left;
  const layout = state.chartLayout;
  if (mouseX < layout.left || mouseX > layout.width - layout.right) {
    state.chartHoverIndex = null; $("spectrum-tooltip").classList.add("hidden"); drawSpectrumChart(); return;
  }
  const value = layout.xMin + (mouseX - layout.left) / layout.plotWidth * (layout.xMax - layout.xMin);
  const series = layout.series;
  let best = 0;
  for (let index = 1; index < series.x.length; index++) {
    if (Math.abs(series.x[index] - value) < Math.abs(series.x[best] - value)) best = index;
  }
  state.chartHoverIndex = best;
  const tooltip = $("spectrum-tooltip");
  const modelLine = series.expected ? `<br>Модель ${numberOrDash(series.expected[best], 2)}; фон ${numberOrDash(series.background[best], 2)}` : "";
  tooltip.innerHTML = `<b>Канал ${numberOrDash(series.channels[best], 2)}</b><br>Энергия ${numberOrDash(series.energies[best], 2)} кэВ<br>Импульсы ${numberOrDash(series.counts[best], 2)}${modelLine}`;
  tooltip.style.left = `${Math.min(rect.width - 190, Math.max(8, mouseX + 12))}px`;
  tooltip.style.top = `${Math.max(8, event.clientY - rect.top - 72)}px`;
  tooltip.classList.remove("hidden");
  drawSpectrumChart();
}

$("spectrum-picker").addEventListener("change", () => {
  const index = state.spectrumItems.findIndex(item => item.id === $("spectrum-picker").value);
  if (index >= 0) loadSpectrumDetail(index).catch(error => showStatus($("analysis-status"), error.message, "error"));
});
$("spectrum-prev").addEventListener("click", () => loadSpectrumDetail(state.spectrumIndex - 1));
$("spectrum-next").addEventListener("click", () => loadSpectrumDetail(state.spectrumIndex + 1));
document.addEventListener("keydown", event => {
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  if (event.ctrlKey || event.altKey || event.metaKey || event.shiftKey) return;
  const target = event.target;
  if (target instanceof HTMLElement && (target.isContentEditable || target.closest("input, select, textarea, button"))) return;
  if ($("spectrum-diagnostics").classList.contains("hidden") || !state.spectrumItems.length) return;
  const step = event.key === "ArrowLeft" ? -1 : 1;
  const next = state.spectrumIndex + step;
  if (next < 0 || next >= state.spectrumItems.length) return;
  event.preventDefault();
  loadSpectrumDetail(next).catch(error => showStatus($("analysis-status"), error.message, "error"));
});
$("spectrum-source").addEventListener("change", resetSpectrumChart);
$("spectrum-axis").addEventListener("change", resetSpectrumChart);
$("spectrum-log").addEventListener("change", drawSpectrumChart);
$("spectrum-style").addEventListener("change", drawSpectrumChart);
$("spectrum-reset").addEventListener("click", resetSpectrumChart);
async function toggleSpectrumFullscreen() {
  const panel = $("spectrum-diagnostics");
  if (document.fullscreenElement === panel) {
    await document.exitFullscreen();
  } else if (panel.requestFullscreen) {
    await panel.requestFullscreen();
  } else {
    panel.classList.toggle("pseudo-fullscreen");
    syncSpectrumFullscreen();
  }
}
function syncSpectrumFullscreen() {
  const panel = $("spectrum-diagnostics");
  const active = document.fullscreenElement === panel || panel.classList.contains("pseudo-fullscreen");
  // Native CSS resizing writes inline dimensions, which otherwise override normal-mode CSS.
  const shell = $("spectrum-chart-shell");
  shell.style.removeProperty("height");
  shell.style.removeProperty("width");
  state.chartDrag = null;
  state.chartHoverIndex = null;
  $("spectrum-tooltip").classList.add("hidden");
  $("spectrum-fullscreen").textContent = active ? "Свернуть" : "На весь экран";
  requestAnimationFrame(drawSpectrumChart);
}
$("spectrum-fullscreen").addEventListener("click", () => {
  toggleSpectrumFullscreen().catch(error => showStatus($("analysis-status"), error.message, "error"));
});
document.addEventListener("fullscreenchange", syncSpectrumFullscreen);
document.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  const panel = $("spectrum-diagnostics");
  if (!panel.classList.contains("pseudo-fullscreen")) return;
  panel.classList.remove("pseudo-fullscreen");
  syncSpectrumFullscreen();
});
$("spectrum-chart").addEventListener("wheel", event => {
  if (!state.chartRange || !state.chartFullRange) return;
  event.preventDefault();
  const rect = event.currentTarget.getBoundingClientRect();
  const layout = state.chartLayout;
  const fraction = Math.max(0, Math.min(1, (event.clientX - rect.left - layout.left) / layout.plotWidth));
  const [min, max] = state.chartRange;
  const center = min + fraction * (max - min);
  const factor = Math.exp(event.deltaY * 0.0015);
  fitChartRange(center - (center - min) * factor, center + (max - center) * factor);
  state.chartHoverIndex = null; $("spectrum-tooltip").classList.add("hidden"); drawSpectrumChart();
}, { passive: false });
$("spectrum-chart").addEventListener("pointerdown", event => {
  if (!state.chartRange) return;
  state.chartDrag = { x: event.clientX, range: [...state.chartRange] };
  event.currentTarget.setPointerCapture(event.pointerId);
});
$("spectrum-chart").addEventListener("pointermove", event => {
  if (!state.chartDrag) { hoverSpectrumChart(event); return; }
  const span = state.chartDrag.range[1] - state.chartDrag.range[0];
  const dx = event.clientX - state.chartDrag.x;
  const shift = -dx / state.chartLayout.plotWidth * span;
  fitChartRange(state.chartDrag.range[0] + shift, state.chartDrag.range[1] + shift);
  $("spectrum-tooltip").classList.add("hidden"); drawSpectrumChart();
});
$("spectrum-chart").addEventListener("pointerup", event => {
  state.chartDrag = null;
  try { event.currentTarget.releasePointerCapture(event.pointerId); } catch { /* already released */ }
});
$("spectrum-chart").addEventListener("pointerleave", () => {
  if (!state.chartDrag) { state.chartHoverIndex = null; $("spectrum-tooltip").classList.add("hidden"); drawSpectrumChart(); }
});
$("spectrum-chart").addEventListener("dblclick", resetSpectrumChart);
window.addEventListener("resize", () => { if (state.spectrumDetail) drawSpectrumChart(); });
if ("ResizeObserver" in window) {
  new ResizeObserver(() => {
    if (state.spectrumDetail) requestAnimationFrame(drawSpectrumChart);
  }).observe($("spectrum-chart-shell"));
}

$("refresh-batches").addEventListener("click", () => loadAnalysisBatches());
$("analysis-year").addEventListener("change", () => {
  renderAnalysisSites();
  renderAnalysisSectors();
  clearOpenedAnalysis();
});
$("analysis-site").addEventListener("change", () => {
  renderAnalysisSectors();
  clearOpenedAnalysis();
});
$("analysis-sectors").addEventListener("change", event => {
  if (!(event.target instanceof HTMLInputElement)) return;
  updateAnalysisRunButton();
  clearOpenedAnalysis();
  refreshSavedSectorRuns();
});
$("select-all-sectors").addEventListener("click", () => {
  document.querySelectorAll("#analysis-sectors input").forEach(input => { input.checked = true; });
  updateAnalysisRunButton();
  clearOpenedAnalysis();
  refreshSavedSectorRuns();
});
$("clear-sectors").addEventListener("click", () => {
  document.querySelectorAll("#analysis-sectors input").forEach(input => { input.checked = false; });
  updateAnalysisRunButton();
  clearOpenedAnalysis();
  refreshSavedSectorRuns();
});
$("saved-analysis-run").addEventListener("change", async () => {
  const runId = $("saved-analysis-run").value;
  if (!runId || state.analysisBusy) return;
  try {
    await openHistoryRun(runId, { scroll: false });
  } catch (error) {
    if ($("saved-analysis-run").value === runId) showStatus($("analysis-status"), error.message, "error");
  }
});
$("run-analysis").addEventListener("click", async () => {
  const batchIds = selectedAnalysisBatchIds();
  try {
    if (!batchIds.length) throw new Error("Выберите хотя бы один сектор для обработки.");
    state.analysisBusy = true;
    $("saved-analysis-run").disabled = true;
    clearOpenedAnalysis();
    $("run-analysis").disabled = true;
    const completed = [], failed = [];
    for (let index = 0; index < batchIds.length; index++) {
      const batchId = batchIds[index];
      const batch = state.analysisBatches.find(item => item.id === batchId);
      showStatus(
        $("analysis-status"),
        `Обрабатываем ${index + 1} из ${batchIds.length}: ${batch?.site || "объект"} / ${batch?.sector || batchId}. Калибруем и считаем Cs-137…`
      );
      try {
        completed.push(await api("/api/analysis/runs", {
          method: "POST",
          body: JSON.stringify({ batch_id: batchId })
        }));
      } catch (error) {
        failed.push(`${batch?.sector || batchId}: ${error.message}`);
      }
    }
    if (completed.length) {
      const run = completed[completed.length - 1];
      renderAnalysisRun(run);
      state.exportRunIds = completed.map(item => item.id);
      updateExportScope();
      await loadAnalysisResults(run.id);
      try {
        await loadCalibrationDiagnostics(run.id);
        await loadSpectrumResults(run.id);
      } catch (error) {
        showStatus($("export-status"), `Отчёты готовы. Диагностика последнего сектора не загрузилась: ${error.message}`, "error");
      }
    }
    await loadAnalysisBatches(batchIds);
    await loadHistory();
    if (failed.length) {
      showStatus(
        $("analysis-status"),
        `Готово ${completed.length} из ${batchIds.length}. Каждый сектор сохранён отдельным запуском и отчётом. Ошибки:\n${failed.join("\n")}`,
        "error"
      );
    } else {
      showStatus(
        $("analysis-status"),
        `Готово ${completed.length} сектор(а/ов). Для каждого создан отдельный запуск; отчёты доступны по отдельности в истории.`,
        "success"
      );
    }
  } catch (error) {
    showStatus($("analysis-status"), error.message, "error");
  } finally {
    state.analysisBusy = false;
    updateAnalysisRunButton();
    refreshSavedSectorRuns();
  }
});

$("mapping-mode").addEventListener("change", () => {
  const legacy = $("mapping-mode").value !== "native";
  showStatus(
    $("mapping-warning"),
    legacy
      ? "Legacy-режим изменяет только mapping_value_cps в выгрузке. estimated_cps остаётся исходным. Подстановка среднего не является результатом измерения."
      : "Рекомендуемый режим: исходный CPS. Нулевое значение является данными, а не пропуском.",
    legacy ? "error" : ""
  );
});

async function downloadExport(format) {
  const button = $(format === "xlsx" ? "download-xlsx" : "download-csv");
  try {
    if (!state.exportRunIds.length) throw new Error("Сначала выполните обработку или выберите запуски в истории.");
    button.disabled = true;
    showStatus($("export-status"), `Формируем версионную ${format === "xlsx" ? "Excel" : "CSV"}-выгрузку…`);
    const response = await fetch("/api/reports/download", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": state.csrf },
      body: JSON.stringify({ run_ids: state.exportRunIds, format, mapping_mode: $("mapping-mode").value })
    });
    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try { detail = (await response.json()).detail || detail; } catch { /* response is not JSON */ }
      throw new Error(detail);
    }
    const blob = await response.blob();
    const disposition = response.headers.get("Content-Disposition") || "";
    const filename = disposition.match(/filename="([^"]+)"/)?.[1] || `pgss_export.${format}`;
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url; link.download = filename; document.body.appendChild(link); link.click(); link.remove();
    URL.revokeObjectURL(url);
    const sectorCount = response.headers.get("X-Sector-Count") || "1";
    const count = response.headers.get("X-Result-Count") || "—";
    showStatus($("export-status"), `Секторов: ${sectorCount}. Результатов: ${count}. ${Number(sectorCount) > 1 ? "ZIP с отдельными отчётами" : "Отчёт"} скачан.`, "success");
    await loadHistory();
  } catch (error) {
    showStatus($("export-status"), error.message, "error");
  } finally {
    button.disabled = false;
  }
}

function updateExportScope() {
  const count = state.exportRunIds.length;
  $("export-scope").textContent = count > 1
    ? `Для выгрузки выбрано ${count} секторов. Скачивание — ZIP с отдельным отчётом на каждый сектор. Ниже показан последний открытый сектор.`
    : "Выгрузка текущего сектора: отдельный отчёт.";
  $("download-xlsx").textContent = count > 1 ? `Скачать Excel (${count}, ZIP)` : "Скачать Excel";
  $("download-csv").textContent = count > 1 ? `Скачать CSV (${count}, ZIP)` : "Скачать CSV";
  $("download-xlsx").disabled = !state.canExport || !count;
  $("download-csv").disabled = !state.canExport || !count;
  updateSendReportsButton();
}

function updateSendReportsButton() {
  $("send-reports").disabled = !state.canExport || !state.exportRunIds.length ||
    !document.querySelectorAll("#report-recipients input:checked").length;
}

async function loadReportRecipients() {
  const data = await api("/api/settings/report-recipients");
  state.reportRecipients = data.emails || [];
  $("recipient-emails").value = state.reportRecipients.join("\n");
  $("report-recipients").innerHTML = state.reportRecipients.length
    ? state.reportRecipients.map(email => `<label><input type="checkbox" value="${escapeHtml(email)}">${escapeHtml(email)}</label>`).join("")
    : '<span class="muted">Добавьте адреса в настройках получателей ниже.</span>';
  updateSendReportsButton();
}

async function loadReportDeliveries() {
  const data = await api("/api/reports/deliveries");
  const labels = {pending: "Отправка начата", sent: "Принято почтовым сервером", partial: "Часть адресов отклонена", failed: "Не подтверждено сервером"};
  $("delivery-rows").innerHTML = data.items.length ? data.items.map(item =>
    `<tr><td>${escapeHtml(dateOrDash(item.created_at))}<br>${escapeHtml(item.created_by)}</td>` +
    `<td>${item.recipients.map(escapeHtml).join("<br>")}</td>` +
    `<td>${deliveryPassportHtml(item)}</td>` +
    `<td>${escapeHtml(labels[item.status] || item.status)}${item.error ? `<br><span class="qc">${escapeHtml(item.error)}</span>` : ""}</td></tr>`
  ).join("") : '<tr><td colspan="4" class="muted">Отправок пока нет.</td></tr>';
}

function deliveryPassportHtml(item) {
  const passport = item.passport;
  if (!passport) return `${item.run_ids.length} сектор(а/ов)<br>${escapeHtml(item.filename)}<br><small class="muted">Паспорт для старой отправки не сохранён.</small>`;
  const sectors = (passport.sectors || []).map(sector =>
    `<div class="delivery-sector"><b>${escapeHtml(sector.site_name || "—")} [${escapeHtml(sector.site_code || "—")}] / ${escapeHtml(sector.sector || "—")}</b>` +
    `<small>${escapeHtml(sector.detector || "—")} · ${escapeHtml(sector.measurement_date || "дата не задана")} · ${escapeHtml(sector.result_count)} результатов</small></div>`
  ).join("");
  const mode = passport.mapping_mode === "native" ? "Исходный CPS" : "Legacy: среднее для CPS ≤ 0";
  const entries = [
    ["ID отправки", passport.delivery_id],
    ["Сформировано", `${dateOrDash(passport.prepared_at)} (${passport.timezone})`],
    ["Автор", passport.author_name ? `${passport.author_name} <${passport.author_email}>` : passport.author_email],
    ["Получатели", (passport.recipients || []).join(", ")],
    ["Выгрузка", `${passport.format.toUpperCase()} · ${mode}`],
    ["Секторов / результатов", `${passport.sector_count} / ${passport.result_count}`],
    ["Вложение", `${passport.filename} (${formatBytes(passport.size_bytes)})`],
    ["SHA-256", passport.sha256]
  ];
  const files = (passport.sectors || []).map(sector =>
    `<div class="delivery-sector"><b>${escapeHtml(sector.filename)}</b><small>Измерения: ${escapeHtml(dateOrDash(sector.measured_from))} — ${escapeHtml(dateOrDash(sector.measured_to))}</small>` +
    `<small>Профиль: ${escapeHtml(sector.profile_name || "—")} · ${escapeHtml(sector.profile_version || "—")}; алгоритм ${escapeHtml(sector.algorithm_version || "—")}</small>` +
    `<small>Запуск: ${escapeHtml(sector.analysis_run_id)}; выгрузка: ${escapeHtml(sector.export_id)}</small></div>`
  ).join("");
  return sectors + `<details class="delivery-passport"><summary>Паспорт отправки и состав файлов</summary><dl>${entries.map(([label, value]) => `<dt>${escapeHtml(label)}</dt><dd>${escapeHtml(value || "—")}</dd>`).join("")}</dl>${files}</details>`;
}

$("report-recipients").addEventListener("change", updateSendReportsButton);
$("save-recipients").addEventListener("click", async () => {
  try {
    $("save-recipients").disabled = true;
    const source = $("recipient-emails").value.trim();
    const emails = source.startsWith("[") ? JSON.parse(source) : source.split(/[\s,;]+/).filter(Boolean);
    if (!Array.isArray(emails) || emails.some(email => typeof email !== "string")) throw new Error("Нужен список email-адресов.");
    await api("/api/settings/report-recipients", { method: "PUT", body: JSON.stringify({ emails }) });
    await loadReportRecipients();
    showStatus($("recipient-settings-status"), "Список сохранён. Выберите получателей в блоке экспорта.", "success");
  } catch (error) {
    showStatus($("recipient-settings-status"), error.message, "error");
  } finally {
    $("save-recipients").disabled = false;
  }
});

$("send-reports").addEventListener("click", async () => {
  try {
    const recipients = Array.from(document.querySelectorAll("#report-recipients input:checked")).map(input => input.value);
    if (!state.exportRunIds.length || !recipients.length) throw new Error("Выберите отчёты и получателей.");
    $("send-reports").disabled = true;
    showStatus($("report-mail-status"), "Формируем отчёты и отправляем письмо…");
    const result = await api("/api/reports/email", {
      method: "POST", body: JSON.stringify({
        run_ids: state.exportRunIds, format: "xlsx", mapping_mode: $("mapping-mode").value, recipients
      })
    });
    showStatus($("report-mail-status"), result.status === "sent"
      ? `Письмо принято почтовым сервером. Получатели: ${result.recipients.join(", ")}. Вложение: ${result.filename}.`
      : result.error || "Проверьте статус в истории отправок.", result.status === "sent" ? "success" : "error");
    await loadHistory();
  } catch (error) {
    showStatus($("report-mail-status"), error.message, "error");
  } finally {
    updateSendReportsButton();
  }
});

$("use-history-selection").addEventListener("click", async () => {
  try {
    const runIds = Array.from(state.selectedHistoryRunIds);
    if (!runIds.length) throw new Error("Отметьте завершённые запуски в истории.");
    await openHistoryRun(runIds[runIds.length - 1]);
    state.exportRunIds = runIds;
    updateExportScope();
    $("export-card").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    showStatus($("history-status"), error.message, "error");
  }
});

$("download-xlsx").addEventListener("click", () => downloadExport("xlsx"));
$("download-csv").addEventListener("click", () => downloadExport("csv"));
$("refresh-history").addEventListener("click", loadHistory);
function updateHistorySelection() {
  $("history-selection-count").textContent = `Выбрано: ${state.selectedHistoryRunIds.size}`;
  $("use-history-selection").disabled = !state.canExport || !state.selectedHistoryRunIds.size;
}
$("history-rows").addEventListener("change", event => {
  const input = event.target;
  if (!(input instanceof HTMLInputElement) || !input.classList.contains("history-run-select")) return;
  if (input.checked && state.selectedHistoryRunIds.size >= 100 && !state.selectedHistoryRunIds.has(input.value)) {
    input.checked = false;
    showStatus($("history-status"), "За один раз можно выгрузить до 100 запусков.", "error");
    return;
  }
  if (input.checked) state.selectedHistoryRunIds.add(input.value);
  else state.selectedHistoryRunIds.delete(input.value);
  updateHistorySelection();
});
$("clear-history-selection").addEventListener("click", () => {
  state.selectedHistoryRunIds.clear();
  document.querySelectorAll(".history-run-select").forEach(input => { input.checked = false; });
  updateHistorySelection();
});
$("history-page-size").addEventListener("change", () => {
  state.historyPageSize = Number($("history-page-size").value);
  state.historyPage = 1;
  loadHistory();
});
function goToHistoryPage(page) {
  state.historyPage = Math.max(1, Math.min(state.historyTotalPages, Math.trunc(Number(page)) || 1));
  loadHistory();
}
$("history-page").addEventListener("change", () => goToHistoryPage($("history-page").value));
$("history-first").addEventListener("click", () => goToHistoryPage(1));
$("history-prev").addEventListener("click", () => goToHistoryPage(state.historyPage - 1));
$("history-next").addEventListener("click", () => goToHistoryPage(state.historyPage + 1));
$("history-last").addEventListener("click", () => goToHistoryPage(state.historyTotalPages));
$("history-rows").addEventListener("click", async event => {
  const openButton = event.target.closest(".history-open");
  const downloadButton = event.target.closest(".history-download");
  try {
    if (openButton) await openHistoryRun(openButton.dataset.runId);
    if (downloadButton && !downloadButton.disabled) {
      downloadButton.disabled = true;
      await downloadStoredExport(downloadButton.dataset.exportId);
      showStatus($("history-status"), "Сохранённая выгрузка скачана без пересчёта.", "success");
      downloadButton.disabled = false;
    }
  } catch (error) {
    if (downloadButton) downloadButton.disabled = false;
    showStatus($("history-status"), error.message, "error");
  }
});

initialize();
