# Contributing to PGSS

A useful report identifies a workflow, the smallest input that reproduces the
problem and the expected result. English and Russian reports are welcome.
Use synthetic examples and remove identifiers, paths and coordinates.
For sensitive reports see [SECURITY.md](SECURITY.md).

## Run the checks

From a checkout with Python 3.11+ and Node.js 22+, activate a virtual environment.

```sh
python -m pip install -e ".[web,dev]"
python examples/synthetic_survey.py
python -m pytest -q -rs
for test in tests/*.cjs; do
  node "$test" || exit 1
done
```

In PowerShell the JavaScript check is

```powershell
Get-ChildItem tests/*.cjs | ForEach-Object {
    node $_.FullName
    if ($LASTEXITCODE) { throw "Failed test $($_.Name)" }
}
```

The JavaScript tests use Node's built-in modules. Python tests use generated
data and local test databases where possible. Some optional checks skip when
the private `SAMPLE` fixtures are absent. `-rs` shows the reasons. The
[synthetic test](tests/test_synthetic_survey.py) exercises CHN and CSV input,
sector discovery, calibration and fitting in a clean checkout.

The optional [PostgreSQL integration test](tests/test_postgres_import.py)
writes to an initialized PostGIS database and requires local fixtures. Set
`PGSS_TEST_DATABASE_URL` to a disposable test database only. The
[test Compose override](compose.test.yaml) publishes the database on loopback
port 55432 by default. Keep it separate from the application database.

## Prepare a change

- Include a regression test. For parsers, cover missing fields, channel indexing
  and unit conventions. Preserve the source record when adding derived values.
- For analysis changes, document the model, assumptions, numerical tolerances,
  fallback behaviour and impact on saved runs. Update method versions when results change.
- For plots, check missing, zero and negative readings and compare exported values
  with the source. For API changes, exercise permissions and stale revisions.
- Update the relevant English guide and its [Russian counterpart](docs/ru)
  when applicable. Describe the checks run and any skips in the pull request.
- Keep third-party notices intact. Include only material you have permission
  to contribute under [Apache-2.0](LICENSE).
