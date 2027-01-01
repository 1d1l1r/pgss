# Gamma-ray logs by angle

[Overview](../README.md) · [Русский](ru/roseplot.md) · [Depth profiles](chartmap.md)

Open **ГК (По углам)** to compare readings by direction. PGSS implements this
workflow independently using RosePlot as a functional reference. Each polar chart
represents one group, typically a borehole at a particular depth. The source report
supplies the count rates.

## Prepare a batch

Select up to 100 XLS or XLSX files, at most 10 MiB each and 10,000 source rows
per project. The [spreadsheet reader](chartmap.md#import-measurements) uses cached
formula values. It recognizes CPS columns including `Общий CPS` and excludes MDA.

- A name like `1267_2_10 см_45 гр` gives group `1267_2_10 см` and angle 45°.
  The reader accepts decimal commas, `град`, `гр`, `г`, `deg`, `°` and names
  ending in `.csv` or `.chn`. It favours the column with the most angular names.
- Separate `Группа`, `Угол` and `CPS` columns are supported. The workbook name
  supplies a missing group. Valid angles range from 0° through 360°.
- For SAnalyzer reports with numerical names, use integer degrees in `Имя_файла`,
  `Имя` or the `_` column immediately after `N` or `№`. The workbook name becomes
  the group. Fractional or out-of-range entries in this format are flagged.
- To replace the current data, paste three semicolon-separated or tab-separated
  columns for group, angle and CPS, or use `Группа_45 гр` followed by the value.

Each row keeps its original angle, measurement name, group, CPS fields and file,
sheet and row number. Missing values remain empty. Apply file-specific prefixes
to distinguish duplicate group names. Invalid rows carry diagnostics.

## Interpret the plot

| Situation | Display and export |
| --- | --- |
| A missing direction | No interpolation between directions. Missing values remain missing. |
| 0° and 360° | Both refer to one direction. The exported source rows retain their original angles. |
| Repeated directions | Resolve group names or explicitly select an arithmetic mean. Live times may be absent, so the mean is unweighted. |
| Negative CPS | A marker stays at the centre with zero radius. The tooltip, table, CSV and database retain the signed reading. |

Automatic petal width accounts for neighbours across the 360° boundary.
A single direction uses 10°. Manual width changes the drawing only.
Repeat tooltips show the count and up to eight sources. The table and CSV keep all rows.

Zero points up and angles increase clockwise by default. Compass labels start off.
If the instrument orientation is known, set the zero azimuth and rotation direction
before enabling compass labels.

## Compare groups

Choose a common radial scale for direct comparisons or individual scales to
examine shape. Colours share a range across all selected groups, including those
on other pages. Choose automatic colours, fixed steps or a gradient. Map presets
and the [shared logging library](chartmap.md#choose-a-colour-scale) are available.

Clipping retains the full class containing the maximum for steps and the next
upper boundary for gradients. The boundary-label option places values at the
edges of equal-height blocks. A non-negative scale begins at zero and an open
upper class ends at infinity. These options persist in JSON and database
projects and appear in exported images.

Choose 1–100 charts per page (default one), 1–3 columns and a chart height.
Long headings wrap, narrow screens scroll and saved projects restore their layout.
Use full screen or enable individual CPS labels as needed.

## Save or export

PNG and SVG capture the current page. CSV exports all selected source rows
without averaging and escapes formula-like text. `PGSS-GK-Angles-1` JSON preserves
the rows, selected groups and scale snapshot.

`roseplot_project` stores angular views separately from depth profiles. Project
lists show 20 entries per page. Saving requires management access and a CSRF
token. A stale revision returns HTTP 409. See [original files and access](access-and-gk-data.md).

Under `/api/roseplot` use `POST /parse`, `POST /files`, `GET/POST /projects`
and `GET/PUT /projects/{project_id}`. The scale library uses `/api/chartmap/scales`.
The browser loads the full Plotly.js bundle locally for polar charts.
