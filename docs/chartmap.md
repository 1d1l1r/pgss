# Gamma-ray logs by depth

[Overview](../README.md) · [Русский](ru/chartmap.md) · [Angular plots](roseplot.md)

Open **ГК (Скважины)** to compare count rates along boreholes. The PGSS
implementation was written independently using ChartMap as a functional reference.

## Import measurements

Use **Добавить Excel / DOCX** to select up to 100 files at once. Mixed XLS, XLSX
and DOCX batches are supported. Files are read sequentially, with a 10 MiB limit
per file and 10,000 usable measurements per project. Review exclusions before saving.
A bad file leaves the other parsed files available.

| Input | Interpretation |
| --- | --- |
| Excel | Sheets need `Имя_файла` or numerical `Глубина` plus `CPS_*` or `Общий CPS`. Unrelated sheets are skipped. |
| Depth like `0 см` | The workbook name supplies the site and borehole. For example, `1267_1B.xls` gives site 1267 and borehole 1B. |
| Full identifier | `site_borehole_depth` supplies all three fields. Unrecognized names never become sequential depths. |
| Pasted rows | Paste an identifier and value, a column with start and step, or four columns for site, borehole, depth and value. Decimal commas are accepted. |

The reader uses xlrd for XLS and openpyxl in read-only, data-only mode for XLSX.
A formula needs a cached result. Each record retains the file, sheet, row, depth
and available metrics. MDA columns are excluded from the metric list. An older
report that replaced a reading with an MDA value cannot recover that reading here.

Empty or invalid rows in a pasted column still occupy their depth, keeping later
readings aligned. Missing cells remain gaps. Zero and negative values are retained.

### DOCX tables

Use ordinary two-column tables with an optional header, for example `101_3_10`
and `2,94`. If the first cell contains only a depth such as `10 см`, the document
name supplies the site and borehole. A full identifier in a row takes precedence.
The suffix in `101_3_Cs.docx` gives `CPS_Cs`. Am, Eu and U work the same way.
An unknown suffix defaults to `Значение`. Editing a metric name leaves the units
unchanged. Use **Из таблицы** to retain multiple borehole names within one file.

A usable identifier with a missing value leaves a gap. A bad identifier produces
an exclusion note. Separate documents for different metrics may share depths.
Each plot and CSV selects one metric. Duplicate depths within the same metric
and borehole require correction or exclusion.

Limits include 20 tables and 40 MB of uncompressed document data. Merged and
nested tables and binary DOC files are unsupported. The parser does not launch
Word, execute macros or follow external links. Rejected documents in a saved
import remain available with the reason for exclusion.

## Read the plot

Boreholes follow insertion order. Horizontal separation is categorical, with distinct
keys for identical borehole numbers at different sites. Resolve duplicate depths
before plotting. An error clears the previous plot.

| Mode | Geometry |
| --- | --- |
| Centred cells | A cell centres on the measurement, clips at the surface and shrinks if neighbours would overlap. Its height is a drawing parameter. |
| Intervals | A value spans its depth to the next measurement. Specify the final interval height. |
| Solid colour intervals | Each interval uses one fixed class without a border. A missing value leaves the whole interval empty. |
| Smooth depth gradient | Linear interpolation joins valid neighbours within the gap limit. It stops at missing readings and at the ends of the measured range. |

Smooth and solid modes are mutually exclusive. In smooth mode, choose 1–100 cells
per interval (default 20). More cells refine the drawing without changing the
measured values. Isolated measurements remain visible. Tooltips distinguish
interpolated cells. Older `render-mode=linear` projects reopen in smooth mode.

## Choose a colour scale

Automatic mode uses the observed range. Fixed steps include each threshold in
the class that starts there. Gradients respect the distance between numerical
levels. The end colours continue beyond the scale.

Use a map preset as a starting point. Local edits stay in the project unless
you save a named scale to the shared logging library. A saved view preserves
its own snapshot even after the library changes.

- **Clip to data maximum** uses the maximum original reading for the selected
  metric and boreholes. A gradient stops at the next level (18.8 → 20).
  Steps retain the entire class containing the maximum (37 → 20–50).
  A maximum on a threshold retains its colour. All-zero data retain one interval.
- **Start the first legend interval at zero** shows equal-height classes such
  as `0 – < 5`. A negative first threshold keeps the open lower label.
- **Discrete legend colours** gives a gradient plot solid legend blocks.
  It retains the entire top class and leaves the plot interpolation intact.

These options apply to preset levels and default to off in older projects.
PNG and SVG include the selected legend. Zoom, pan, labels, height, widths,
opacity, cell outlines and full screen affect presentation only.

## Save or export

PNG renders at triple scale. SVG preserves vectors. CSV includes the selected
original readings without interpolated cells and escapes formula-like text.
JSON preserves all source rows and settings for another workstation.

`chartmap_project` stores a shared view, name, revision, authors and timestamps.
The list contains 20 entries per page. Writes require management permission.
On HTTP 409, reload the latest revision before reconciling changes.
[Source imports](access-and-gk-data.md) store the original files separately.

Under `/api/chartmap` use `POST /parse`, `POST /files`, `GET/POST /projects`,
`GET/PUT /projects/{project_id}` and `GET/POST /scales`.
Up to 100 custom scales share the `chartmap_presets` key in
`map_legend_settings.configuration`. Concurrent changes use revision checks.
