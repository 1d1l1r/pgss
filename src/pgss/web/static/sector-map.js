(() => {
  let run = null, data = null, request = 0, clickBound = false;
  const el = id => document.getElementById(id);
  const plot = el("sector-map-plot");
  const panel = el("sector-map");
  const status = (message, error = false) => {
    el("map-status").textContent = message;
    el("map-status").className = `status${error ? " error" : ""}`;
  };
  const labels = {
    original: "исходные координаты", interpolated_missing: "интерполяция пропуска",
    interpolated_outlier: "интерполяция выброса", nearest_valid_for_missing: "ближайшая достоверная точка",
    nearest_valid_for_outlier: "ближайшая достоверная точка вместо выброса"
  };

  async function loadMap() {
    if (!run) return;
    const id = ++request;
    const radius = el("map-radius").value.trim();
    if (radius && (!Number.isFinite(Number(radius)) || Number(radius) < 1 || Number(radius) > 10000)) {
      status("Радиус должен быть от 1 до 10000 м, либо оставьте поле пустым для автонастройки.", true);
      return;
    }
    const params = new URLSearchParams({
      layer: el("map-layer").value, size: el("map-grid-size").value,
      include_repaired: String(el("map-repaired").checked)
    });
    if (radius) params.set("radius_m", radius);
    el("map-refresh").disabled = true;
    status("Строим карту по результатам выбранного запуска…");
    try {
      const next = await api(`/api/analysis/runs/${encodeURIComponent(run.id)}/map?${params}`);
      if (id !== request) return;
      data = next;
      el("map-layer").innerHTML = data.layers.map(layer => `<option value="${escapeHtml(layer.id)}">${escapeHtml(layer.label)}</option>`).join("");
      el("map-layer").value = data.layer;
      try {
        await window.PGSSLegends?.setLayer(data.layer);
      } catch (error) {
        el("map-legend-status").textContent = `Не удалось загрузить шкалы: ${error.message}. Доступна автоматическая палитра.`;
      }
      if (id !== request) return;
      const summary = data.summary;
      el("map-counters").innerHTML = [
        ["Точек", `${summary.mapped_points} / ${summary.total_measurements}`],
        ["Восстановленных", summary.repaired_points],
        ["Без отображения", summary.omitted_points],
        ["Минимум, CPS", numberOrDash(summary.minimum_cps)],
        ["Максимум, CPS", numberOrDash(summary.maximum_cps)],
        ["Радиус поверхности", data.surface ? `${data.surface.radius_m.toFixed(1)} м` : "—"]
      ].map(([label, value]) => `<div class="counter"><b>${escapeHtml(value)}</b>${escapeHtml(label)}</div>`).join("");
      await drawMap();
      if (id !== request) return;
      status(data.note || `${data.coordinate_system}. Поверхность рассчитана по ${data.surface.unique_positions} уникальным позициям.`);
    } catch (error) {
      if (id === request) status(error.message, true);
    } finally {
      if (id === request) el("map-refresh").disabled = false;
    }
  }

  function routeTrace(points) {
    const x = [], y = [];
    let previous = null;
    const maxDistance = Math.max(100, (data.surface?.radius_m || 20) * 6);
    for (const point of points) {
      const gap = previous && point.acquired_at && previous.acquired_at
        ? (new Date(point.acquired_at) - new Date(previous.acquired_at)) / 1000 : 0;
      if (previous && (gap > 60 || Math.hypot(point.x - previous.x, point.y - previous.y) > maxDistance)) {
        x.push(null); y.push(null);
      }
      x.push(point.x); y.push(point.y); previous = point;
    }
    return {type: "scatter", mode: "lines", name: "Маршрут", x, y,
      line: {width: 1, color: "rgba(60,75,68,.5)"}, hoverinfo: "skip", connectgaps: false};
  }

  function pointTrace(points, repaired, legend) {
    return {
      type: "scatter", mode: "markers", name: repaired ? "Восстановленные координаты" : "Измерения",
      meta: {measurementPoints: true},
      x: points.map(point => point.x), y: points.map(point => point.y),
      customdata: points.map(point => [point.measurement_id, point.analysis_spectrum_id,
        escapeHtml(point.filename), escapeHtml(dateOrDash(point.acquired_at)),
        escapeHtml(labels[point.coordinate_status] || point.coordinate_status),
        numberOrDash(point.uncertainty_cps), point.value_cps]),
      marker: {size: repaired ? 9 : 6, symbol: repaired ? "diamond" : "circle",
        color: points.map(point => legend ? window.PGSSLegends.classify(point.value_cps, legend.levels) : point.value_cps), coloraxis: "coloraxis",
        line: {color: repaired ? "#17231f" : "rgba(255,255,255,.7)", width: repaired ? 1.5 : 0.5}},
      hovertemplate: "<b>%{customdata[6]:.3f} CPS</b><br>u(CPS): %{customdata[5]}<br>" +
        "%{customdata[2]}<br>%{customdata[3]}<br>X: %{x:.2f} м; Y: %{y:.2f} м<br>%{customdata[4]}<extra></extra>"
    };
  }

  async function drawMap() {
    if (!data || !run) return;
    if (!window.Plotly) throw new Error("Библиотека карты не загрузилась. Обновите страницу.");
    const traces = [], view = el("map-view").value;
    const surface = data.surface;
    const legend = window.PGSSLegends?.current();
    const classify = value => legend ? window.PGSSLegends.classify(value, legend.levels) : value;
    if (surface && view === "surface") traces.push({
      type: "heatmap", x: surface.x, y: surface.y, z: surface.z.map(row => row.map(classify)), coloraxis: "coloraxis",
      customdata: surface.z,
      showlegend: false,
      zsmooth: false, connectgaps: false, hoverongaps: false,
      hovertemplate: "Интерполяция: %{customdata:.3f} CPS<br>X: %{x:.2f} м; Y: %{y:.2f} м<extra></extra>"
    });
    if (surface && view !== "points" && (el("map-contours").checked || view === "contours")) {
      const contour = {
      type: "contour", x: surface.x, y: surface.y, z: surface.z,
      showlegend: false,
      contours: {coloring: "none", showlabels: true, labelfont: {size: 10, color: "#273b32"}},
      line: {width: 1, color: "rgba(35,54,44,.65)"}, ncontours: 10,
      showscale: false, connectgaps: false, hoverinfo: "skip"
      };
      if (legend) {
        for (const level of legend.levels) traces.push({...contour, autocontour: false,
          contours: {...contour.contours, start: level.value, end: level.value, size: 1}});
      } else traces.push(contour);
    }
    if (el("map-route").checked) traces.push(routeTrace(data.points));
    if (el("map-points").checked || view !== "surface" || !surface) {
      const original = data.points.filter(point => point.coordinate_status === "original");
      const repaired = data.points.filter(point => point.coordinate_status !== "original");
      if (original.length) traces.push(pointTrace(original, false, legend));
      if (repaired.length) traces.push(pointTrace(repaired, true, legend));
    }
    const values = data.points.map(point => point.value_cps);
    let min = values.length ? Math.min(...values) : 0, max = values.length ? Math.max(...values) : 1;
    if (min === max) { const pad = Math.max(0.01, Math.abs(min) * .01); min -= pad; max += pad; }
    const layout = {
      autosize: true, margin: {l: 82, r: legend ? 145 : 90, t: 48, b: 88},
      title: {text: `${escapeHtml(run.site || data.site_name || "")} / ${escapeHtml(run.sector || data.sector || "")} · ${escapeHtml(data.layers.find(item => item.id === data.layer)?.label || data.layer)}`,
        font: {size: 14}, x: .06},
      paper_bgcolor: "#f8faf9", plot_bgcolor: "#f8faf9",
      font: {family: "Arial, sans-serif", size: 12, color: "#17231f"},
      xaxis: {title: {text: "X, м (восток)"}, tickformat: ".0f", nticks: 6, showexponent: "none"},
      yaxis: {title: {text: "Y, м (север)"}, tickformat: ".0f", scaleanchor: "x", scaleratio: 1, showexponent: "none"},
      coloraxis: {colorscale: legend ? window.PGSSLegends.scale(legend.levels) : el("map-palette").value,
        cmin: legend ? -.5 : min, cmax: legend ? legend.levels.length - .5 : max,
        colorbar: {title: {text: "CPS"}, thickness: 16, len: .85,
          ...(legend ? {tickmode: "array", tickvals: legend.levels.map((_, index) => index),
            ticktext: window.PGSSLegends.intervalLabels(legend.levels), tickfont: {size: 10}} : {})}},
      dragmode: "pan", hovermode: "closest",
      legend: {orientation: "h", y: -.18, x: 0},
      uirevision: `${run.id}:${el("map-repaired").checked}`
    };
    await Plotly.react(plot, traces, layout, {responsive: true, scrollZoom: true,
      displaylogo: false, modeBarButtonsToRemove: ["select2d", "lasso2d"],
      toImageButtonOptions: {format: "png", filename: `pgss_map_${run.id}_${data.layer}`, scale: 2}});
    if (!clickBound) {
      plot.on("plotly_click", async event => {
        const clicked = event.points?.find(point => point.data?.meta?.measurementPoints);
        if (!clicked || !run) return;
        const runId = run.id, spectrumId = clicked.customdata?.[1];
        try {
          if (state.currentAnalysisRunId !== runId) return;
          if (state.spectrumRunId !== runId) await loadSpectrumResults(runId);
          if (state.currentAnalysisRunId !== runId) return;
          const index = state.spectrumItems.findIndex(item => item.id === spectrumId);
          if (index < 0) throw new Error("Результат этого спектра не найден в выбранном запуске.");
          if (document.fullscreenElement === panel) await document.exitFullscreen();
          panel.classList.remove("map-expanded");
          await loadSpectrumDetail(index);
          el("spectrum-diagnostics").scrollIntoView({behavior: "smooth", block: "start"});
        } catch (error) { status(error.message, true); }
      });
      clickBound = true;
    }
  }

  function clear() {
    ++request; run = null; data = null;
    panel.classList.add("hidden");
    if (window.Plotly && clickBound) Plotly.purge(plot);
    clickBound = false;
  }

  window.PGSSMap = {
    clear,
    setRun(next) {
      clear(); run = next;
      panel.classList.remove("hidden");
      el("map-caption").textContent = `${next.site} / ${next.sector} · ${next.detector}`;
      el("map-layer").innerHTML = '<option value="total">Общий CPS</option>';
      el("map-layer").value = "total";
      el("map-counters").innerHTML = "";
      loadMap();
    }
  };
  for (const id of ["map-layer", "map-grid-size", "map-repaired"]) el(id).addEventListener("change", loadMap);
  el("map-refresh").addEventListener("click", loadMap);
  for (const id of ["map-view", "map-points", "map-route", "map-contours", "map-palette"]) {
    el(id).addEventListener("change", () => drawMap().catch(error => status(error.message, true)));
  }
  document.addEventListener("pgss-legend-change", () => drawMap().catch(error => status(error.message, true)));
  el("map-reset").addEventListener("click", () => {
    if (data && window.Plotly) Plotly.relayout(plot, {"xaxis.autorange": true, "yaxis.autorange": true});
  });
  function syncFullscreen() {
    const active = document.fullscreenElement === panel || panel.classList.contains("map-expanded");
    el("map-fullscreen").textContent = active ? "Свернуть" : "На весь экран";
    if (data && window.Plotly) requestAnimationFrame(() => Plotly.Plots.resize(plot));
  }
  el("map-fullscreen").addEventListener("click", async () => {
    try {
      if (document.fullscreenElement === panel) await document.exitFullscreen();
      else if (panel.requestFullscreen) await panel.requestFullscreen();
      else { panel.classList.toggle("map-expanded"); syncFullscreen(); }
    } catch (error) { status(error.message, true); }
  });
  document.addEventListener("fullscreenchange", syncFullscreen);
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && panel.classList.contains("map-expanded")) {
      panel.classList.remove("map-expanded"); syncFullscreen();
    }
  });
  if ("ResizeObserver" in window) new ResizeObserver(() => {
    if (data && !panel.classList.contains("hidden") && window.Plotly) Plotly.Plots.resize(plot);
  }).observe(plot);
})();
