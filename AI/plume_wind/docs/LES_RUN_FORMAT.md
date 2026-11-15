# Large-eddy simulation (LES) runs for plume_wind

Purpose: replace the simple particle simulator with turbulence-resolving simulations as the source of
three-frame plume sequences. The LES is run on the server; `src/plume_wind/les.py` only reads its output.
Everything here is simulated. None of it is an observation.

## What one run must deliver

A directory per run:

- `run.json` with: `run_id`, `model` and `model_commit`, `dx_m`, `dt_out_s`, `source_x_m`, `source_y_m`
  (from the south-west corner of the stored area), `emission_kgps` (the constant tracer release used),
  `wind_forcing_mps`, `stability` (`neutral` or `convective`), `seed`, `role` (`train`, `cal`, `val` or `test`),
  plus anything needed to rerun it (grid, domain, spin-up time, input file hashes).
- `column.npy`: `[T, NY, NX]` float32, kg/m2. Tracer mass integrated over the full height.
- `flux_x.npy`, `flux_y.npy`: `[T, NY, NX]` float32, kg/(m s). Height integral of tracer concentration times the
  eastward / northward wind **at the same instant** as `column.npy`.

Index `ix` grows east, `iy` grows north. One horizontal cell size (`dx_m`) in both directions.
If the stored area is smaller than the model domain, store only the part that holds the plume.

The flux arrays are required. Flux divided by column is the wind that actually carries the gas; it is the only
velocity truth, and `les_check.py` uses it to prove that the stored mass budget closes.
If the model cannot write a tracer-weighted column integral directly, integrate 3-D output offline and delete the
3-D files afterwards; never approximate the flux with a single-level or mean wind.

## Requirements on the simulation

- Passive tracer released continuously at ground level from a source no larger than about two cells.
- The tracer must not come back in through a periodic boundary: remove it in an outflow zone or use a domain long
  enough that nothing recirculates during the stored period. `les_check.py` fails a run with mass upwind of the source.
- Store output only after the turbulence has spun up **and** the plume has filled the stored area
  (at least 1.5 x downwind length / transport speed after the release starts).
- Output interval 2 s or shorter. Stored period at least 20 minutes per run.
- Two grid tiers, because the scenes are 128 pixels wide at 2.5 to 32.5 m per pixel:
  - fine tier: `dx_m` 2.5, at least 700 m downwind of the source. Serves 2.5 and 5 m pixels.
  - wide tier: `dx_m` 10 (5 if time allows), at least 4400 m downwind of the source. Serves 10, 25 and 32.5 m pixels.
  - cross-wind width: wide enough that the plume never touches the side edges.
- Transport speed (not just forcing) should cover about 1 to 10 m/s across the runs.
- Both a neutral and a convective boundary layer, since plume shape differs strongly between them.
- A run has exactly one role. Runs of different roles must differ in random seed and, where possible, in wind forcing.
  Never cut training and evaluation sequences from the same run.

Planned set: train 12 runs, cal 4, val 6, test 6; every role covers both tiers, both stabilities and low / middle / high wind.
Reduced set when time is short: train 8, cal 2, val 3, test 3; every role still covers both tiers.
More training runs are better than longer runs.

## Checks and conversion

    python scripts/les_check.py --runs-dir <runs> --methanet LES_original_MethaNet.h5
    python scripts/prepare_les.py --runs-dir <runs> --split les_cal --workers 24
    python scripts/prepare_les.py --runs-dir <runs> --split les_val --workers 24
    python scripts/prepare_les.py --runs-dir <runs> --split les_test --workers 24
    python scripts/prepare_les.py --runs-dir <runs> --train 8000 --shard 0 --workers 24

`les_check.py` gates each run on: tracer mass crossing four downwind lines equals the emission rate within 15 %,
less than 1 % of the mass upwind of the source, total mass drifting less than 25 % over the stored period.
It also reports the residence time within 500 m against the public MethaNet LES images
(Zenodo 10.5281/zenodo.22775616). That comparison is informative only; a factor-2 mismatch is flagged for a look.

`prepare_les.py` writes to `data/les/` with the same arrays and metadata keys as `data/v2/`:
`les_val_seq.npz`, `les_cal_seq.npz`, `les_test_seq.npz`, `aux_train_000.npz` and their `.meta.jsonl`.
Existing code reads them with `--data-dir data/les` and `--split les_val` / `--val-split les_cal`.
Pixel size, frame spacing, emission rate, bearing and noise are drawn exactly as in the version 2 simulator.

Differences from `data/v2` that code must respect:

- `flow` is flux / column at the first frame times the frame spacing: an approximation, usable as a weak
  training target at most. `flow_bw` is all NaN. Do not compute pixel end-point errors against these.
- `plume_velocity_east_north_mps` is the mass-weighted transport velocity inside the scene, averaged over the
  LES outputs between the two frames.
- `emission_mean_kgph` is exact.
- `source_kind` is `les_synthetic`.

## Target regime sets

The satellite is meant to find sources of 100 to 200 kg/h. `prepare_les.py --target tval|ttest --noise-ppm-m N`
writes 300 sequences with the emission rate drawn from that range and an absolute noise level of N ppm*m
(`les_tval_nNNN` from val runs, `les_ttest_nNNN` from test runs). The same scenes are used for every N.
Unlike the other sets, a weak source here really is harder to see than a strong one. Metadata: `noise_mode`.

## Outside check

`scripts/les_external.py` turns the ten public time-resolved simulations of Li & Bai
(Zenodo 10.5281/zenodo.14651586) into `data/external/gf5_seq.npz` (60 sequences, 30 m pixels).
The plume in those files is still growing and no velocity field is given, so they are an outside check of the
emission estimate only, never data for training, calibration or selection.

## References

- Jongaramrungruang et al., MethaNet, Remote Sensing of Environment 269, 112809 (2022): LES plumes at 5 m used to
  train a network that estimates emission rate from a single image. Data: Zenodo 10.5281/zenodo.22775616.
  The public file holds independent snapshots (7000 images), not time sequences.
- Varon et al., Atmos. Meas. Tech. 11, 5673 (2018): WRF-LES plumes used to calibrate the integrated-mass-enhancement
  and cross-sectional-flux methods.
- Raznjevic et al., Atmos. Chem. Phys. 22, 6489 (2022) and Atmos. Meas. Tech. 15, 3611 (2022): point-source
  plumes in MicroHH.
- Meier, Brunner & Kuhlmann, EGUsphere 2026-5235: MicroHH at 1 m compared with AVIRIS-4 plume images.
- Ouerghi et al., EGUsphere 2025-1075: MicroHH plumes at 30 m for emission-rate estimation in EnMAP / PRISMA.
- MicroHH: https://github.com/microhh/microhh (van Heerwaarden et al., Geosci. Model Dev. 10, 3145, 2017).
