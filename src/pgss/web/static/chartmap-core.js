(() => {
  const wellKey = row => JSON.stringify([row.site, row.well]);
  const wellLabel = row => row.site ? `${row.site}_${row.well}` : row.well;
  const metricRows = (rows, metric, selected) => rows.filter(row=>selected.includes(wellKey(row))&&Object.hasOwn(row.values,metric));
  function fileRows(file) {
    if(file.metric!==undefined&&!file.metric.trim())throw Error('Укажите показатель файла.');
    return file.rows.map(row=>({...row,site:file.site??row.site,well:file.well??row.well,
      values:file.metric===undefined?row.values:{[file.metric.trim()]:Object.values(row.values)[0]}}));
  }
  function validateRows(rows) {
    if (!Array.isArray(rows) || !rows.length || rows.length > 10000) throw Error("Нужно от 1 до 10000 измерений.");
    for (const row of rows) {
      if (typeof row.site !== "string" || row.site.length>150 || typeof row.well !== "string" || !row.well.trim() || row.well.length>150 ||
          typeof row.source!=="string" || row.source.length>255 || !Number.isInteger(row.line) || row.line<1 ||
          !Number.isFinite(row.depth) || row.depth < 0 || row.depth > 1e6 ||
          !row.values || typeof row.values !== "object" || Array.isArray(row.values) ||
          Object.keys(row.values).length<1 || Object.keys(row.values).length>30 || Object.keys(row.values).some(key=>!key.trim()||key.length>100) ||
          Object.values(row.values).some(value => value !== null && (!Number.isFinite(value) || Math.abs(value) > 1e15))) {
        throw Error("Некорректная строка проекта: нужны объект, скважина, глубина и числовые показатели.");
      }
    }
  }
  function build(rows, metric, selected, options) {
    validateRows(rows);
    const height = Number(options.cellHeight), divisions = Number(options.divisions), maxGap = Number(options.maxGap);
    if (!(height > 0 && height <= 1e6) || !Number.isInteger(divisions) || divisions < 1 || divisions > 100 || !(maxGap > 0)) throw Error("Проверьте высоту ячейки и параметры интерполяции.");
    const groups = new Map();
    for (const row of metricRows(rows,metric,selected)) {
      const key = wellKey(row);
      if (!selected.includes(key)) continue;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(row);
    }
    const bars = [], points = [], wells = [];
    for (const key of selected) {
      if (!groups.has(key)) continue;
      const group = groups.get(key).slice().sort((a, b) => a.depth - b.depth);
      const x = wells.length;
      wells.push({key, label: wellLabel(group[0])});
      for (let i = 0; i < group.length; i++) {
        const item = group[i], value = item.values[metric];
        if (i && item.depth === group[i-1].depth) throw Error(`Повтор глубины ${item.depth} см: ${wellLabel(item)}. Уточните объект/скважину у файлов или исключите лишний файл.`);
        if (value == null) continue;
        const connects = other => other && other.values[metric] != null && Math.abs(other.depth-item.depth)<=maxGap;
        points.push({...item, x, value, isolated:options.mode==='linear'&&!connects(group[i-1])&&!connects(group[i+1])});
        if (options.mode === "linear" && group.length > 1) {
          const next = group[i+1], gap = next ? next.depth - item.depth : 0;
          if (!next || next.values[metric] == null || gap > maxGap) continue;
          for (let j = 0; j < divisions; j++) {
            const a = item.depth + gap * j / divisions, b = item.depth + gap * (j + 1) / divisions;
            bars.push({x, a, b, value: value + (next.values[metric] - value) * (j + .5) / divisions,
              label: wellLabel(item), source: `${item.source} · строки ${item.line}–${next.line}`, interpolated: true});
          }
        } else {
          let a, b;
          if (options.mode === "intervals") {
            a = item.depth; b = group[i+1]?.depth ?? item.depth + height;
          } else {
            const span = Math.min(height, i ? item.depth-group[i-1].depth : height,
              group[i+1] ? group[i+1].depth-item.depth : height);
            a = Math.max(0, item.depth-span/2); b = item.depth+span/2;
          }
          bars.push({x, a, b, value, label: wellLabel(item), source: `${item.source} · строка ${item.line}`, interpolated: false});
        }
        if (bars.length > 40000) throw Error("Слишком много ячеек. Уменьшите детализацию интерполяции или число скважин.");
      }
    }
    if (!points.length) throw Error("Нет числовых значений выбранного показателя в выбранных скважинах.");
    return {bars, points, wells};
  }
  function levelsScale(levels, stepped) {
    if (!Array.isArray(levels) || levels.length < 2 || levels.length > 40) throw Error("Шкале нужно от 2 до 40 уровней.");
    for (let i=0; i<levels.length; i++) {
      const v=levels[i];
      if (!Number.isFinite(v.value) || !/^#[0-9a-f]{6}$/i.test(v.color) || !Number.isFinite(v.opacity) || v.opacity < 0 || v.opacity > 1 || (i && v.value<=levels[i-1].value)) throw Error("Границы шкалы должны возрастать; проверьте цвета и непрозрачность.");
    }
    const color = level => `rgba(${level.color.slice(1).match(/../g).map(c=>parseInt(c,16)).join(',')},${level.opacity})`;
    const n=levels.length, first=levels[0].value, last=levels[n-1].value;
    return stepped ? levels.flatMap((level,i)=>[[i/n,color(level)],[(i+1)/n,color(level)]])
      : levels.map(level=>[(level.value-first)/(last-first),color(level)]);
  }
  function classify(value, levels) {
    let i=0; while(i+1<levels.length && value>=levels[i+1].value)i++; return i;
  }
  const rgba = level => [...level.color.slice(1).match(/../g).map(c=>parseInt(c,16)), level.opacity];
  const cssColor = channels => `rgba(${channels.join(',')})`;
  function colorAt(value, levels) {
    const i=classify(value,levels), a=rgba(levels[i]), next=levels[i+1];
    if(value<=levels[0].value||!next)return a;
    const t=(value-levels[i].value)/(next.value-levels[i].value), b=rgba(next);
    return a.map((v,j)=>v+(b[j]-v)*t);
  }
  function intervalLabel(levels, i, fromZero=false) {
    const level=levels[i], next=levels[i+1];
    if(!next)return `≥ ${level.value}`;
    if(i===0)return fromZero&&level.value>=0?`0 – < ${next.value}`:`< ${next.value}`;
    return `${level.value} – < ${next.value}`;
  }
  // Cut at an existing upper boundary and retain the transfer function below it.
  // Merely changing cmax would stretch the palette and recolour every well.
  function fixedScale(levels, maximum, {stepped=false,trim=false,intervalLegend=false,discreteLegend=false}={}) {
    const full=levelsScale(levels,stepped);
    if(!Number.isFinite(maximum))throw Error('Не определён максимум показателя.');
    const first=levels[0].value, last=levels.at(-1).value;
    let axis, legend=null;
    if(stepped){
      const count=trim?classify(maximum,levels)+1:levels.length;
      const visible=levels.slice(0,count);
      axis={colorscale:visible.flatMap((level,i)=>[[i/count,cssColor(rgba(level))],[(i+1)/count,cssColor(rgba(level))]]),
        cmin:-.5,cmax:count-.5,colorbar:{tickmode:'array',tickvals:visible.map((_,i)=>i),
          ticktext:visible.map((level,i)=>trim&&i>0&&i===count-1&&i<levels.length-1&&maximum===level.value
            ?String(level.value):intervalLabel(levels,i,intervalLegend))}};
    }else{
      const cut=trim&&maximum<last;
      const top=cut?levels.find((level,i)=>i>0&&level.value>=maximum).value:last;
      const stops=levels.filter(level=>level.value<=top);
      axis={colorscale:cut?stops.map(level=>[(level.value-first)/(top-first),cssColor(rgba(level))]):full,
        cmin:first,cmax:top,colorbar:{tickmode:'array',tickvals:stops.map(level=>level.value),
          ticktext:stops.map(level=>String(level.value))}};
      if(discreteLegend){
        // A discrete legend uses the same interval membership as a discrete
        // profile. In particular, a value exactly on a boundary belongs to
        // the interval starting there; the continuous cut must not remove it.
        legend=fixedScale(levels,maximum,{stepped:true,trim,intervalLegend}).axis;
      }else if(intervalLegend){
        const bins=[];
        for(let i=0;i<levels.length;i++){
          const low=levels[i].value, next=levels[i+1];
          if(cut&&low>=top&&i>0)break;
          const upper=next?next.value:low;
          let label=intervalLabel(levels,i,intervalLegend);
          if(cut&&next&&upper===top)label=label.replace(' – < ',' – ≤ ');
          const a=cssColor(rgba(levels[i]));
          bins.push({label,a,b:cssColor(colorAt(Math.max(low,upper),levels))});
        }
        const n=bins.length;
        legend={colorscale:bins.flatMap((bin,i)=>[[i/n,bin.a],[(i+1)/n,bin.b]]),
          cmin:-.5,cmax:n-.5,colorbar:{tickmode:'array',tickvals:bins.map((_,i)=>i),ticktext:bins.map(bin=>bin.label)}};
      }
    }
    return {axis,legend,color:value=>stepped?classify(value,levels):value};
  }
  function depthDisplay(config) {
    const solid=!!config.solid;
    return {mode:config['render-mode']==='intervals'?'intervals':'points',solid,
      interpolate:!solid&&(config.interpolate===undefined?config['render-mode']==='linear':!!config.interpolate)};
  }
  const effectiveScale = (mode, interpolate, solid=false) => solid?'steps':interpolate && mode==='steps'?'gradient':mode;
  window.PGSSDepth = {wellKey, wellLabel, fileRows, metricRows, build, validateRows, levelsScale, classify, fixedScale, depthDisplay, effectiveScale};
})();
