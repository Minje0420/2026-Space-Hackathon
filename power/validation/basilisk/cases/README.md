# Native Basilisk comparison inputs

Generate with `python -B validation/basilisk/generate_cases.py`. The generator
checks the frozen criteria SHA-256 before producing any inputs, refuses to
replace differing validation evidence, and does not change the original model,
requests, ephemeris, fixtures, `_interface`, root runner or Notion.

The suite request is `suite.json`; each entry points to a wrapper JSON in this
directory. Wrappers point to new 1.1.0 model requests in `models/`. Their artifact
paths are portable relative references to the preserved, fully covered one-orbit
ephemeris and schedules in `examples/model_cases/one_orbit/`. All file, mission,
contract and run references are recomputed for the new requests. Each scenario's
budget/verify pair has identical parameters. The external wrapper's step size is
separate from the frozen 1.1.0 integration parameters.

| Wrapper | Deliberate input / scope |
| --- | --- |
| `normal_budget.json` | One-orbit baseline plus known communication, no scheduled imaging/maneuver load |
| `normal_verify.json` | Same hardware/policy and original sufficient schedule; external step 2 s |
| `eclipse_load.json` | Synthetic incremental 80 W event over [100,400) s during initial eclipse, using the existing communication event mechanism; no real radio specification |
| `imaging_maneuver_concentrated.json` | Original one-orbit shortage schedule with two 1500 s quantification observations and their explicit incremental transition cost |
| `capacity_shortage.json` | Nominal capacity 20 Wh with unchanged 0.3..0.95 SOC policy and 0.8 initial fraction |
| `initial_low_soc.json` | Initial SOC 0.31, inside the reserve window but with little deliverable energy |
| `initial_below_floor.json` | Initial SOC 0.2 below floor 0.3; expect external `not_run` with explicit mapping reason; retain project result without fabricating initial energy |
| `native_efficiency.json` | Keep native project charge/discharge efficiencies 0.9; expect external `not_run` because unmodified SimpleBattery has no equivalent efficiency policy; retain original losses separately |
| `attitude_independent.json` | Independent analytic body-z rotation from identity to 45 degrees, fixed body panel normal, full-coverage 30 s quaternion/rate trace; not ADCS output |
| `normal_step4.json`, `normal_step1.json` | Same normal verify model request and policies at external 4/1 s resolution; compare with base 2 s |
| `shortage_step4.json`, `shortage_step1.json` | Same capacity-shortage model request and policies at external 4/1 s resolution; compare with base 2 s |

All common numerical comparisons explicitly use charge/discharge efficiencies
equal to one. Native Basilisk battery storage is mapped to the active reserve
window: `E_BSK=(E_actual-C_nominal*SOC_floor)*3600 J`, capacity is
`C_nominal*(SOC_ceiling-SOC_floor)*3600 J`. Mapping back preserves nominal SOC
and initial actual energy. Unsupported efficiency or below-floor input is not
silently changed to make the runtime pass.

The geometry, solar coefficient, loads, period and epoch are shared controlled
inputs. Basilisk must compute its own eclipse, panel generation and battery
storage in a real scheduled runtime. Supplying geometry and requested load is
allowed; injecting project generated-power or SOC CSV values is not validation.
The project retains its point-Sun binary eclipse while Basilisk uses a finite
solar disk. Their penumbra differences must be reported against the predeclared
geometry-based bound rather than labelled exact numerical equality.

`attitude_independent.csv` contains eight columns: time, Hamilton active
body-to-GCRS quaternion wxyz, and body angular velocity xyz in rad/s. Its
metadata gives epoch, coverage, convention, source and exact hashes of the
trace and model request. The 1.1.0 ideal-sun-tracking/not-modelled policy remains
unchanged; this trace is a separate experiment and cannot certify pointing,
actual panel actuation or spacecraft attitude performance.

These are synthetic engineering assumptions rather than flight component
ratings, a physically feasible imaging plan, current/voltage validation or R05
thermal/electrical reproduction. Creating inputs, a blocked installation,
import success, skipped cases and isolated function execution cannot establish
native runtime success.
