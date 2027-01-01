# How a survey becomes a map

[Overview](../README.md) · [Русский](ru/architecture.md) · [Schema](../db/schema.sql)

PGSS keeps the original measurement, the interpretation of that measurement and
the exported presentation separate. To investigate a point on a map, open its spectrum
in the selected run, check the calibration and quality flags, then inspect the original
import before changing the analysis settings.

## Import

The operator supplies the site, sector, detector, survey mode, campaign or date
and source of coordinates. File names can provide timestamps and metadata claims.
Check conflicts against the operator's record.

- In single-sector mode, select the folder for one sector.
- In multi-sector mode, PGSS finds nested folders containing measurement spectra.
  Intermediate grouping folders, `Cal` and `Log` directories do not become sectors.
- One upload produces an `import_job` with an `import_batch` per sector.
  A repeat survey of an existing sector creates a separate batch.

The browser sends one file at a time with a relative path to a `staged_import`.
At confirmation the server parses the staged files again, resolves site and sector
records, deduplicates file contents by SHA-256 and stores the original bytes
in PostgreSQL `bytea`. A spectrum uses a single `int4[]` array for its channels.
The importer records coordinates, reported calibration, exclusions and quality flags.
Calibration records have their own role. Logs remain available for audit.

The integer CHN reader starts at byte 32 and preserves channel zero.
Older CSV files from a converter with a one-channel shift can carry
`LEGACY_CHN_CONVERTER_CHANNEL_SHIFT` and `LEGACY_CHN_LAST_CHANNEL_CORRUPT`.
Prefer the original CHN when available. See the [parsers](../src/pgss/ingest/parsers.py).

## Analysis and traceability

Choose a year, site and one or more sectors. The server creates a separate
`analysis_run` per batch. Each run records the profile, algorithm version,
calibration model, resolution model, actor and parameters. The links through
`analysis_spectrum` and `nuclide_result` preserve the individual estimates.
See the [analysis method](analysis-method.md).

The batch view lists saved runs with their date, profile, algorithm and author.
Opening a completed run retrieves its results without recomputing them.
History uses server-side pagination ordered by `created_at DESC, id DESC`.
Choose 10, 25, 50 or 100 items per page. Selection persists across pages
for up to 100 runs per bulk export.

## Maps

The point layer shows net CPS for the selected nuclide or total counts divided
by live time. Clicking a point opens its spectrum. Diamonds mark reconstructed
coordinates and can be hidden. The map reads the chosen run without updating it.

For the surface layer, PGSS combines coincident positions using live-time weights.
SciPy interpolates linearly in metric coordinates on a grid of up to 256 cells
along its longer side. Cells outside the convex hull or beyond the search radius
stay empty. For coincident or collinear points use the point and route layers.
[Colour levels](map-legends.md) determine contour values.

The browser loads Plotly.js locally and can export a PNG without a map service.
Spatial interpolation affects the display only. The underlying measurement
estimates remain independent.

## Reports and GIS compatibility

A CSV or Excel `export_run` records the file name, MIME type, bytes and SHA-256.
It keeps mapping values distinct from fitted values. A stored report can be
downloaded again. Multiple runs produce a ZIP with a distinct export ID per file.

| Excel sheet | Contents |
| --- | --- |
| `ГИС` | One row per point, projected coordinates and a CPS column per selected nuclide |
| `Паспорт` | Report and run metadata |
| `Данные` | Source coordinates, recovered positions and flags, estimates, uncertainty, thresholds and QC |

**Coordinate convention.** For legacy compatibility the exporter assigns EPSG:4284
to the input longitude and latitude and projects to EPSG:28413 without a datum
shift. Check that convention before combining the output with other GIS layers.
Only the GIS representation interpolates missing positions and isolated coordinate
outliers from nearby valid route points. Original coordinates remain available.

## Delivery and access

Users with export permissions can update the shared recipient list and select
addresses for each delivery. A single report uses Excel and a batch uses ZIP.
The attachment limit is 18 MiB. Delivery uses the configured SMTP service.

`report_delivery` records the actor, recipients, run and export IDs, attachment name,
digest, time and status. `sent` means SMTP acceptance, `partial` means that some
recipients were rejected and `failed` means no confirmation. The message and
history use the same metadata snapshot, including site, sector, detector, dates,
profile and archive members. Older entries may lack a snapshot.

Authentication uses single-use email codes. See [access control](access-and-gk-data.md)
and the [deployment guide](setup.md) for configuration.
