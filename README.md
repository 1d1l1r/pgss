# PGSS · Field gamma spectrometry

[Русский](README.ru.md) · [Run the example](#run-the-example) · [Analysis method](docs/analysis-method.md) · [Web setup](docs/setup.md) · [Contributing](CONTRIBUTING.md)

PGSS reads field gamma spectra, estimates the net Cs-137 count rate at each survey point
and lets an analyst trace a point on a map back to its spectrum, calibration and source file.
Each new analysis has its own record, so an earlier run remains available for comparison.

![Synthetic spectrum showing the Cs-137 peak near channel 288 and an estimated net rate of 19.06 CPS](docs/synthetic-spectrum.svg)

*One simulated measurement. The dashed line marks 661.657 keV at the fitted gain.
Green bars highlight channels within 14 keV of that energy.*

**Scope.** PGSS is a research tool under development. The current analysis profile reports
counts per second (CPS). Activity, concentration and dose require additional information.
The example below checks the software workflow. Each instrument and survey protocol
requires independent validation before operational use.

## Run the example

Use Python 3.11 or later. The example needs NumPy and SciPy only.
After installation it runs offline without a database, account or field files.

```sh
git clone https://github.com/1d1l1r/pgss.git
cd pgss
python -m venv .venv
source .venv/bin/activate
python -m pip install .
python examples/synthetic_survey.py
```

In Windows PowerShell, replace the activation line with `.\.venv\Scripts\Activate.ps1`.

The [example](examples/synthetic_survey.py) generates an ORTEC CHN calibration file and a
1,024-channel field CSV using a fixed random seed. It estimates the gain from the calibration
peak and fits the field spectrum in its original channels. A reference run produced

```text
Synthetic Cs-137 | 1024 channels | 30 s live time
Fitted gain       2.2999 keV/channel
Simulated signal  18.00 CPS
Estimated signal  19.06 CPS
Std. uncertainty  0.90 CPS
Detected          True
```

The simulated counts include Poisson noise. The estimate can differ from the input rate.
For a closer look, keep the files in a **new** directory and inspect them using the CLI.

```sh
python examples/synthetic_survey.py --save outputs/demo
pgss preview-single outputs/demo
pgss parse outputs/demo/Cal/Cal_demo_01012000120000.Chn --fit-cs137
pgss parse outputs/demo/demo_01012000120100.csv
```

The preview should report one measurement, one calibration and a `ready` status.
Use `pgss preview-multi <folder>` to discover multiple sectors.

## Choose a workflow

| Task | Input | Output |
| --- | --- | --- |
| Inspect spectra from the command line | ORTEC CHN, field CSV or legacy CSV | JSON summary, file roles and quality flags |
| Process a survey in the web app | Sector folders with measurements and optional calibration files | Cs-137 net CPS, uncertainty, detection results, calibration diagnostics and maps |
| Compare boreholes | XLS, XLSX, DOCX or pasted rows | Depth profiles, original values in CSV and shareable plots |
| Compare measurement directions | XLS, XLSX or pasted rows | Polar plots by group, original rows and view settings |

The browser interface is in Russian. The [setup guide](docs/setup.md) covers FastAPI,
PostgreSQL/PostGIS, local email capture and the interface labels. The CLI and numerical
core work independently of the web service.

## Documentation

| Guide | What it covers |
| --- | --- |
| [Analysis method](docs/analysis-method.md) | Calibration, fitting, fallback methods, thresholds and interpretation |
| [Architecture](docs/architecture.md) | Source files, versioned runs, GIS exports and reporting |
| [Map legends](docs/map-legends.md) | Thresholds, colours and shared presets |
| [Borehole profiles](docs/chartmap.md) | Depth conventions, missing rows, interpolation and DOCX |
| [Angular plots](docs/roseplot.md) | Orientation, repeated angles and signed readings |
| [Access and imports](docs/access-and-gk-data.md) | Permissions, original files, view projects and migrations |
| [Database schema](db/schema.sql) | Tables and integrity constraints |
| [Contributor guide](CONTRIBUTING.md) | Local tests, synthetic fixtures and review checklist |

## Data and attribution

Use synthetic inputs for public examples and bug reports. Keep original survey files,
coordinates, credentials and exported reports out of Git. See the [reporting guide](SECURITY.md).

When reporting results, record the Git commit, analysis profile, calibration source,
detector configuration and run ID. Include the input provenance and any GIS export rules.
The [citation guide](CITATION.md) gives a reproducibility checklist.

## License

PGSS is licensed under the [Apache License, Version 2.0](LICENSE).

The bundled Plotly.js distribution carries its own [MIT licence](src/pgss/web/static/vendor/plotly-LICENSE.txt).
