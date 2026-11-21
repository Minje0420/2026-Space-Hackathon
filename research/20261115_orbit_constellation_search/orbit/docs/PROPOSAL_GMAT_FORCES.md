# Proposal-check Stage E GMAT adapter

This file documents the isolated working-copy addition `tools/proposal_gmat_forces.py`.
No file under the original `C:\SPACE\methane_project` is changed.

## Fixed physical configuration

- Earth gravity: official GMAT R2026a `data/gravity/earth/EGM96.cof`, degree20/order20, no tides. Its POTFIELD header has GM=3.986004415e14 m3/s2 and reference radius6378136.3m. The measured gravity coefficients, native evolving Earth pole and constants differ from the current fixed-CIP WGS84 geometric-J2 model; this is deliberately a physical-model sensitivity, not a like-for-like implementation test.
- Third bodies: Sun and Luna (GMAT's name for the Moon). Relativistic correction off; station keeping absent.
- Spacecraft: mass50kg, Cd2.2, Cr1.8, spherical constant drag area0.15/0.25/0.5m2, SRP area0.5m2.
- Atmosphere: MSISE90. HistoricWeatherSource and PredictedWeatherSource both ConstantFluxAndGeoMag. F107=F107A=100/150/200SFU; MagneticIndex=Kp3. Kp3 is the explicitly supported GMAT input and is not renamed Ap15. These are prescribed assumptions, not observed or forecast space weather.
- SRP: on, spherical, radiative flux1367W/m2 at1AU. This radiative flux is distinct from the atmospheric F107/F107A in SFU.
- The nine drag-area/solar-flux combinations are a full Cartesian grid. One no-drag control per season holds high-order gravity, third bodies and SRP fixed. It permits a causal drag-toggle decay diagnostic; it does not isolate every perturbation individually.

## Interfaces and execution

`generate_full_force_script(mission, initial_states, output_dir, gmat_root, drag_area_m2=.25, solar_flux=150, max_step_s=30, drag_enabled=True)` returns metadata compatible with the existing ReportFile conventions. `initial_states` is a satellite-ID→six-component GCRS m,m/s map at the supplied seasonal UTC epoch. No TLE or element refit is used. Input and output coordinates use Earth origin and ICRF axes, avoiding an unqualified MJ2000Eq/GCRS identification.

`run_generated(meta, executable, timeout_s=1800)` really launches GMAT. Each process gets its own startup output, update and GUI directories and raw stdout/stderr, command, executable/startup/script hashes and exit code. One uninterrupted Propagate covers the entire horizon. ReportFile emits accepted integrator steps, not restarted 30-second propagation segments.

`parse_generated(meta, output_npz=None)` returns `{satellite_id: (actual_elapsed_seconds, states_m_m_s)}`. It checks exact column names/frame, numeric finiteness, strictly increasing times, complete horizon, maximum gap, LEO scale and the supplied initial position/velocity. It has no one-day or five-second restriction. Position interpolation should use the reported position+velocity Hermite spline; interpolate the reported velocity separately rather than differentiating quantized timestamps.

`generate_matched_j2_script(..., force_epoch_utc='2025-01-01T00:00:00Z')` is the matched-J2 control from arbitrary seasonal initial states. It preserves Stage A's Jan1 fixed force pole even though the integration starts Jun21 or Dec21. Resetting the pole to the seasonal epoch would silently change the reference model. This control uses the existing custom FrozenEarth frame, J2geo, GM and radius.

## Numerical preflight, not production results

- The original56 unit tests passed before modifying the server source copy; all223 uploaded file hashes were unchanged.
- Full-force60s,3sat configuration smoke: actual GMAT exit0 and complete parsed reports.
- Matched-J2 custom-state/Jan1-pole60s smoke: actual exit0; maximum position difference0.00090732m and velocity1.00560e-6m/s against a tight local numerical evaluation of that same force law.
- Full-force2day,3sat maximum-step5s versus30s comparison: actual two GMAT runs. With1s common Hermite evaluation, maximum position difference0.022418m and velocity0.00023123m/s. Predeclared configuration thresholds were1m and0.001m/s. These are numerical resolution checks, not Stage E90day statistics or independent access verification.
- Raw scripts, states, per-process settings and logs are preserved under server `control/gmat_fullforces_smoke_v1`, `gmat_matched_j2_custom_state_smoke_v1`, and `gmat_fullforces_step_convergence_2day_v1`.

## Decay, spacing and rough lifetime diagnostics

`daily_orbit_diagnostics` uses time-weighted means over elapsed dynamical days. It reports mean geocentric radius minus WGS84 equatorial radius (an altitude proxy), osculating Kepler semimajor axis, and unwrapped GCRS RAAN. These are diagnostics in a non-Keplerian model, not fitted elements or geodetic altitude. `plane_spacing_diagnostics` reports the original ordered three-plane node gaps and their departures from120deg.

`rough_lifetime_from_drag_controls` regresses daily mean-a differences between drag-on and no-drag controls. With positive decay d at the nominal500km reference, it integrates the illustrative exponential-density law dh/dt=-d*exp((h0-h)/H):

`time_days = H_m / d_m_per_day * [1-exp(-(h0-h_reentry)/H_m)]`.

The assumed reentry interface is120km and H=50km, bracketed by40/70km. The full90day interval is used for the drag-difference fit. No positive inferred decay means an undefined estimate, not an invented lifetime. Constant solar activity and ballistic areas, no future solar-cycle forecast and a single scale height make this deliberately rough. It is not an actual propagation to reentry, a forecast, or disposal-compliance certification.

## Primary references

- NASA GMAT software catalog: https://software.nasa.gov/software/GSC-19640-1
- Official R2026a distribution and its installed `docs/help/html/ForceModel.html`, `SpacecraftBallisticMass.html`, `Propagator.html`, `ReportFile.html`, `CoordinateSystem.html` and `SpacecraftOrbitState.html`. In particular the documented Drag.F107, Drag.F107A, Drag.MagneticIndex and constant-weather enumeration are used directly; logs confirm the installed engine accepted them.
- Existing R2026a Linux distribution provenance, original archive SHA and executable SHA are retained in server setup evidence. The reused official archive is `gmat-ubuntu-x64-R2026a.tar.gz`, SHA256 `fe124b4a606b2e3b704a6fbb1c37b87598d5df0d18cb661c304b5f60074a7754`; executable SHA256 `f7cf5b3188902353ed4245bb21c22c1afa0451efdd221b7e19f6a74dc7ed1d93`.
