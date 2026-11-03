(() => {
  const el = id => document.getElementById(id);
  let catalog = null, loading = null, active = null, layer = "total", editingId = null;
  const choices = new Map();
  const notify = () => document.dispatchEvent(new Event("pgss-legend-change"));
  const message = text => { el("map-legend-status").textContent = text; };
  const clone = value => JSON.parse(JSON.stringify(value));

  function rgba(level) {
    const rgb = level.color.slice(1).match(/../g).map(value => parseInt(value, 16));
    return `rgba(${rgb.join(",")},${level.opacity})`;
  }
  function classify(value, levels) {
    if (value == null || !Number.isFinite(Number(value))) return null;
    let index = 0;
    for (let i = 1; i < levels.length; i++) { if (value >= levels[i].value) index = i; else break; }
    return index;
  }
  function scale(levels) {
    const n = levels.length;
    return levels.flatMap((level, index) => [[index / n, rgba(level)], [(index + 1) / n, rgba(level)]]);
  }
  function intervalLabels(levels) {
    return levels.map((level, index) => index === levels.length - 1 ? `≥ ${level.value}`
      : index === 0 ? `< ${levels[1].value}` : `${level.value} – < ${levels[index + 1].value}`);
  }

  async function ensure() {
    if (catalog) return catalog;
    if (!loading) loading = api("/api/settings/map-legends").then(value => { catalog = value; return value; }).finally(() => { loading = null; });
    return loading;
  }
  function populate(preferred) {
    const picker = el("map-legend-preset");
    picker.innerHTML = '<option value="auto">Авто: по диапазону данных</option>' + catalog.presets.map(preset =>
      `<option value="${escapeHtml(preset.id)}">${escapeHtml(preset.name)} · ${escapeHtml(preset.layer)}</option>`).join("");
    const selected = preferred ?? choices.get(layer) ?? catalog.defaults[layer] ?? "auto";
    picker.value = catalog.presets.some(preset => preset.id === selected) ? selected : "auto";
    active = catalog.presets.find(preset => preset.id === picker.value) || null;
    choices.set(layer, picker.value);
    el("map-palette").disabled = !!active;
    message(active ? `Шкала: ${active.name}. Цветовые интервалы фиксированы, крайние значения используют крайний цвет.` : "Автоматический диапазон по значениям этого сектора.");
  }
  async function setLayer(next) {
    layer = next;
    el("map-legend-editor").classList.add("hidden");
    await ensure();
    if (layer === next) populate();
  }
  function drawEditor(levels) {
    el("map-legend-levels").innerHTML = levels.map(level =>
      `<tr><td><input class="legend-value" aria-label="Нижняя граница CPS" type="number" step="any" value="${level.value}"></td>` +
      `<td><input class="legend-color" aria-label="Цвет интервала" type="color" value="${level.color}"></td>` +
      `<td><input class="legend-opacity" aria-label="Непрозрачность" type="number" min="0" max="100" step="any" value="${level.opacity * 100}"></td>` +
      '<td><button class="legend-remove" type="button">Удалить</button></td></tr>').join("");
  }
  function readEditor(minLevels = 2) {
    const levels = Array.from(el("map-legend-levels").querySelectorAll("tr")).map(row => {
      const input = row.querySelector(".legend-value"), opacity = row.querySelector(".legend-opacity");
      if (!input.value.trim() || !opacity.value.trim()) throw new Error("Заполните границы и непрозрачность всех уровней.");
      return {value: Number(input.value), color: row.querySelector(".legend-color").value, opacity: Number(opacity.value) / 100};
    });
    validate(levels, minLevels);
    const name = el("map-legend-name").value.trim(), target = el("map-legend-layer").value.trim();
    if (!name || !/^[A-Za-z0-9_-]{1,50}$/.test(target)) throw new Error("Укажите название и показатель (например total, Cs-137 или Am-241).");
    return {name, layer: target, levels};
  }
  function validate(levels, minLevels = 2) {
    if (levels.length < minLevels || levels.length > 40) throw new Error("Нужно от 2 до 40 уровней.");
    levels.forEach((level, i) => {
      if (!Number.isFinite(level.value) || !Number.isFinite(level.opacity) || level.opacity < 0 || level.opacity > 1 || !/^#[0-9a-f]{6}$/i.test(level.color)) throw new Error("Проверьте значение CPS, цвет и непрозрачность (0–100%).");
      if (i && level.value <= levels[i - 1].value) throw new Error("Границы должны строго возрастать сверху вниз.");
    });
  }
  el("map-legend-preset").addEventListener("change", () => {
    choices.set(layer, el("map-legend-preset").value); populate();
    el("map-legend-editor").classList.add("hidden"); notify();
  });
  el("map-legend-edit").addEventListener("click", async () => {
    try {
      await ensure();
      editingId = active?.id || null;
      el("map-legend-name").value = active?.name || "Новая шкала";
      el("map-legend-layer").value = active?.layer || layer;
      el("map-legend-default").checked = catalog.defaults[active?.layer || layer] === editingId;
      drawEditor(active?.levels || [{value: 0, color: "#99cc99", opacity: 1}, {value: 10, color: "#ff0000", opacity: 1}]);
      el("map-legend-save").disabled = !state.canExport || !editingId;
      el("map-legend-copy").disabled = !state.canExport;
      el("map-legend-editor").classList.remove("hidden");
    } catch (error) { message(error.message); }
  });
  el("map-legend-levels").addEventListener("click", event => {
    if (event.target.closest(".legend-remove")) event.target.closest("tr").remove();
  });
  el("map-legend-add").addEventListener("click", () => {
    try {
      const draft = readEditor(0);
      const last = draft.levels[draft.levels.length - 1] || {value: -1, color: "#99cc99", opacity: 1};
      if (draft.levels.length >= 40) throw new Error("Максимум 40 уровней.");
      drawEditor([...draft.levels, {...last, value: last.value + Math.max(1, Math.abs(last.value) * .1)}]);
    } catch (error) { message(error.message); }
  });
  el("map-legend-apply").addEventListener("click", () => {
    try { active = {...readEditor(), id: editingId}; message("Шкала применена к карте. Для постоянного хранения сохраните её."); notify(); }
    catch (error) { message(error.message); }
  });
  async function save(asNew) {
    el("map-legend-save").disabled = true;
    el("map-legend-copy").disabled = true;
    try {
      const draft = readEditor();
      const result = await api("/api/settings/map-legends", {method: "POST", body: JSON.stringify({
        ...draft, id: asNew ? null : editingId, make_default: el("map-legend-default").checked, revision: catalog.revision
      })});
      catalog = result; editingId = result.saved_id;
      choices.set(layer, result.saved_id); populate(result.saved_id);
      el("map-legend-save").disabled = !state.canExport;
      message("Шкала сохранена в БД" + (el("map-legend-default").checked ? ` и выбрана по умолчанию для ${draft.layer}.` : "."));
      notify();
    } catch (error) { message(error.message); }
    finally {
      el("map-legend-save").disabled = !state.canExport || !editingId;
      el("map-legend-copy").disabled = !state.canExport;
    }
  }
  el("map-legend-save").addEventListener("click", () => save(false));
  el("map-legend-copy").addEventListener("click", () => save(true));
  el("map-legend-cancel").addEventListener("click", () => el("map-legend-editor").classList.add("hidden"));
  el("map-legend-reload").addEventListener("click", async () => {
    try { catalog = null; await ensure(); populate(); el("map-legend-editor").classList.add("hidden"); notify(); }
    catch (error) { message(error.message); }
  });
  window.PGSSLegends = {setLayer, current: () => active, classify, scale, intervalLabels, validate};
})();
