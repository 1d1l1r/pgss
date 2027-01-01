# Map legends

[Overview](../README.md) · [Русский](ru/map-legends.md) · [Map construction](architecture.md#maps)

Open a saved analysis run. The map follows the calibration diagnostics.
The [bundled LVL3 files](../src/pgss/web/legend_defaults) provide total CPS,
Cs, Eu, U and three Am scales. The top threshold in `Am0-3ккк.lvl` is 300,000.
The presence of a scale says nothing about which nuclides the run estimated.

## Read a scale

Each threshold starts an interval. A value exactly on the threshold takes the
new colour. Values outside the scale use the nearest end colour. Missing surface
cells stay empty. Equal-height legend blocks can represent unequal numeric ranges.
The point and surface layers share colours and opacity. Tooltips retain source CPS.
Contours follow numeric thresholds.

## Change a scale

Edit its name, metric, levels, colours and opacity. Add or remove levels as needed.

- **Применить к карте** updates the current view.
- **Сохранить** updates a shared scale.
- **Сохранить как новую** creates a copy. Use this to adapt a built-in scale to a different metric.
- Choose a default per metric or use **Авто** for a data-dependent palette.

Saving requires export permission and CSRF validation. `GET` and `POST` on
`/api/settings/map-legends` read and write `map_legend_settings`. The record
includes configuration, revision, editor and time. On HTTP 409, reload the shared
settings and reconcile the edits. Colour settings leave the numerical results intact.
