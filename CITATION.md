# Citing PGSS and recording a run

For a software citation, use the exact source revision you ran. A suggested format is

> PGSS contributors. *PGSS — Field gamma spectrometry*. Software, version
> [package version], revision [full commit SHA]. https://github.com/1d1l1r/pgss

Use `git rev-parse HEAD` for the commit and `python -c "from importlib.metadata import version; print(version('pgss'))"`
for the installed package version. Note local modifications and archive the environment
with the study. Package and analysis algorithm versions are independent.

For a reproducible analysis, keep the following with the run record.

- Input batch and source checksums, detector configuration, acquisition times and live times.
- Run ID, profile, algorithm, calibration and resolution model versions.
- Calibration source, fitted coefficients, quality flags and fallback counts.
- Net CPS, standard uncertainty, decision rule, limits and detection flag.
- Coordinate conventions, recovered positions, interpolation and any export substitutions.

For a public report, use only metadata cleared for disclosure. The
[synthetic example](examples/synthetic_survey.py) provides a shareable software check.
