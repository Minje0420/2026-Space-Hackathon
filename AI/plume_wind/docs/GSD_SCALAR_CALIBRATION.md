# Optional correction by observable sensor GSD

`--gsd-calibration` adds a separate `_gcal` estimator variant. It fits five scalar corrections using only the full fixed300cal300cases. It is an instrument-bias calibration option, not a new AI model or an accuracy claim. The default remains off. Existing raw keys, `_cal`global correction, method signatures and numerical scoring remain unchanged.

Groups come from the **frozen canonical** `configs/v2.json` sensor settings:2.5,5,10,25and32.5m. The applied choice uses only observable `gsd_m`. It does not use trueSNR, true wind or emission truth at inference, and does not choose groups or parameters from validation/TESTresults. Exact numerical GSD matches are used; an unknown GSD gets the global fallback.

For each group with at least20positive finite cal300estimates, the factor is `exp(median(log(Q_reference/Q_estimate)))`. Groups with fewer than20such cases use the global cal300factor. The global factor has the existing rule: at least20positive finite estimates, otherwise identity1. All300cal300cases remain represented in the bank's total/positive/unknown-group counts, even when some estimates are missing. The threshold20and fallback policies are fixed implementation rules, not tunable CLI parameters.

Application multiplies each estimate by its group's factor. Unknown groups use the global factor. Missing/NaNestimates remain missing. The unchanged `success_record` scores every member of the original population; missing estimates still count as failures. Seven tolerances and all four subsets are retained. This correction cannot recover a missing estimate or remove a wrong velocity direction.

## Separate storage and provenance

The same versioned `outputs/v3/calibration.json` retains original `scopes` for `_cal`and adds `gsd_scopes` for `_gcal`. Original global entries are not replaced by group banks. Existing atomic locking/history records apply, with a separate `gsd_version` and per-entry `bank_version` identifying committed group banks. Repeating an identical fit does not change its bank version.

Each bank records schema `plume_wind_v3_gsd_scalar_v1`, full cal300input binding and metadata-order SHA, fixed group/config SHA, total and positive counts, group factors/fallback flags and global fallback. A new method signature binds the original raw-method signature, fixed policy/config and actual fit/apply/helper source. Corrected result records bind the bank entry SHA, bank version and factors. A `_gcal`record has no misleading single `calibration_factor`; it records group factors and its global fallback separately.

Fitting rejects other splits, partial populations, wrong metadata order and nonpositive/nonfinite reference emissions. Loading rejects stale method/config bindings, incomplete counts, wrong fallbacks, different frozen inputs and uncommitted bank versions. There is no `--freeze`, data generation, model training or validation-driven coefficient fitting in this option.

## Limit the first trial to one selected raw regressor

Use the exact frozen regressor/velocity combination and fresh output directories. The example key must be replaced by its actual registered tag/variant/alias; preserve the same weights and raw settings between cal300andval600.

```bash
RAW='tag|median|strict|none|-|fb0|learned:rg'
python scripts/v3_grid.py --split cal300 --only "$RAW" \
  --regressors rg=<completed-regressor.pt> --gsd-calibration --write-calibration \
  --output-dir <fresh-project-outputs/v3/results/cal300-directory>

python scripts/v3_grid.py --split val600 --only "${RAW}_gcal" \
  --regressors rg=<same-completed-regressor.pt> \
  --output-dir <fresh-project-outputs/v3/results/val600-directory>
```

The fit command targets a raw key; corrected keys cannot be fitted. An exact `--only ..._gcal`automatically enables group-bank lookup. Normal grids need explicit `--gsd-calibration`to emit available group-corrected variants. Original `_cal`coefficients continue to be fitted/used according to their existing behavior. Restricting `--only`avoids the full combinatorial grid and uses the existing single model forward path; fitting/applying five scalars adds negligible work relative to inference.

`v3_report.py`needs no source change: its existing seven-field key parser recognizes `_gcal`as an ordinary estimator choice and still separates oracle velocity/mask upper bounds. New compatibility fixtures check this classification. Final TESTuse remains governed by the selection seal and one exact final key. Validation outcomes must be reported honestly; this option does not establish that the80%target will be reached.

`tests/test_v3_gsd_calibration.py`contains artificial known-ratio,19/20boundary, unknown-group/globalfallback, NaN/full-population, order/split, bank/history, report-key and selected-regressor main-path fixtures. The integration fixture fits300synthetic values and applies the bank to150artificial validation values with one deliberate missing estimate, expecting149successes out of150. No model or real dataset is used by that fixture. These tests were prepared without local execution; server validation is required before any production trial.
