# Estimating the Cs-137 net count rate

[Overview](../README.md) · [Русский](ru/analysis-method.md) · [Processor](../src/pgss/web/processor.py)

The web profile `pgss-cps-poisson-0.5.0` produces one estimate per survey point,
in counts per second (CPS). It fits Cs-137 only. Labels for other nuclides in
imported logs or colour palettes describe those inputs. They do not extend this profile.

## From calibration to energy

1. The processor selects calibration files from the current import batch, skips duplicate
   file digests and fits the Cs-137 line at **661.657 keV**. The fit uses a Gaussian
   peak, a local linear continuum and Poisson deviance. The coefficient in the file
   remains available for comparison. With a single reference peak the fit fixes the
   offset at zero and estimates gain in keV per channel.
2. The processor interpolates offset and gain between timed calibration points.
   Outside their time span it uses the nearest endpoint. Missing measurement time or
   a lack of timed references triggers the median of the usable coefficients.
3. The full width at half maximum (FWHM) comes from usable calibration widths.
   The processor rejects outliers before taking the median. If no widths qualify,
   it uses the detector resolution at 662 keV. Inspect the stored resolution source.
4. If the batch lacks usable calibration files, the processor attempts the internal
   reference method below. If that fails too, the run stops with HTTP 422.

The [calibration fitter](../src/pgss/analysis/calibration.py) reports the centroid,
its uncertainty when available, peak width, reduced deviance and fit interval.
Inspect the time series and quality flags before comparing runs.

### Internal reference method

For the supported LaBr₃ configuration, the [fallback model](../src/pgss/analysis/self_calibration.py)
combines spectra in temporal blocks of approximately 30 measurements per run.
It estimates an affine scale `E = offset + gain × channel` from features at
36.4 and 1465 keV. The upper feature represents an effective instrument response.
Treat both anchors as instrument-specific assumptions requiring validation.

The run records `INTERNAL_LANTHANUM_SELF_CALIBRATION`, fitted centroids, quality,
offset and gain. Temporal pooling here estimates the energy scale. Each measurement
still has its own net count-rate estimate. The processor never borrows another sector's
calibration automatically.

For background on intrinsic LaBr₃ calibration see [Negm et al. (2013)](https://doi.org/10.1109/NSSMIC.2013.6829675)
and [Zeng et al. (2017)](https://doi.org/10.1016/j.apradiso.2016.12.016).
The references describe related approaches. Validate the exact PGSS anchors separately.

## Estimation and cross-checks

The [primary fit](../src/pgss/analysis/poisson_fit.py) uses native channels within
five FWHM of the nominal energy. It fits a non-negative peak rate, a small centroid
shift and a positive log-linear continuum. The current web processor enforces
`window_size = 1`. Combining neighbouring survey points can mask local maxima and
understate spatial variability.

The [reference calculation](../src/pgss/analysis/detection.py) uses an energy grid
with 1 keV bins. A region of interest (ROI) extends 1.5 FWHM to each side of the line.
Two sidebands spanning 2.0 to 3.5 FWHM on each side estimate the local continuum.
The reference and primary fit use the same observations.

| Signal in the run | What to check |
| --- | --- |
| `POISSON_REDUCED_DEVIANCE_HIGH` | Reduced deviance exceeds 2.5. Inspect the spectrum and continuum. |
| `CS137_CENTROID_SHIFT_LARGE` | The fitted shift exceeds half an FWHM. Check calibration and drift. |
| `POISSON_ROI_DISAGREEMENT` | The absolute difference exceeds both 1 CPS and three times the quadrature sum of the reported uncertainties. |
| `POISSON_FIT_FAILED` | The run used `energy_grid_local_roi_fallback`. Inspect the stored error and the ROI result. |

## Interpreting the result

The primary fit estimates standard uncertainty from local curvature, with a count-based
fallback when the curvature estimate is unusable. The profile sets the nominal false-positive
and false-negative probabilities to 5% each. The primary detection flag uses a one-sided
likelihood-ratio test with positive fitted signal. The reported decision threshold and
detection limit use a local Gaussian approximation. The ROI fallback has its own counting
uncertainty and decision rule.

A boundary estimate of 0 CPS remains a valid fit output. A negative net ROI estimate
can occur after background subtraction. Review `estimated_cps`, `standard_uncertainty_cps`,
`decision_threshold_cps`, `detection_limit_cps`, `detected` and quality flags together.
Any map-specific substitution belongs in `mapping_value_cps` with its method recorded.

## Limits

The profile does not determine activity, activity concentration, dose or an activity-based
minimum detectable activity. It omits legacy efficiency and weighting factors.
Extending it to Am-241, Eu-152 or overlapping U/Ra lines requires separate calibration,
interference modelling and validation. See the [synthetic example](../examples/synthetic_survey.py)
for a reproducible software check and the [run checklist](../CITATION.md) for reporting.
