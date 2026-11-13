"""Read native runtime outputs; never feed reference generation/SOC to Basilisk.

Two comparisons have different scopes. Battery arithmetic is checked with the
external module's measured power as a common forcing. Project point-Sun outputs
are compared separately against finite-Sun Basilisk outputs with a predeclared
input-geometry bound for their physical difference. Neither checks cell voltage,
current, thermal behaviour, or native battery efficiencies other than one.
"""
import math

from src.model import AU_M, EARTH_RADIUS_M, Ephemeris, integrate_energy, solar_vector

SUN_RADIUS_M = 695000000.0
WH_TO_J = 3600.0


def _finite(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return float(value)


def _geometry(ephemeris, epoch, time_s, parameters):
    position = ephemeris.position(time_s)
    sun = solar_vector(epoch, time_s)
    to_sun = tuple(s-r for s, r in zip(sun, position))
    distance = math.sqrt(sum(v*v for v in to_sun))
    radius = math.sqrt(sum(v*v for v in position))
    cosine = sum(-r*s for r, s in zip(position, to_sun)) / (radius*distance)
    separation = math.acos(max(-1.0, min(1.0, cosine)))
    earth_angle = math.asin(EARTH_RADIUS_M/radius)
    sun_angle = math.asin(SUN_RADIUS_M/distance)
    clear_w = (parameters["solar_constant_w_m2"] * parameters["panel_area_m2"]
               * parameters["panel_efficiency"] * parameters["panel_degradation_factor"]
               * parameters["power_conversion_efficiency"] * (AU_M/distance)**2)
    guard = separation-earth_angle
    return dict(point_w=clear_w if guard >= 0 else 0.0, clear_w=clear_w,
                guard_rad=guard, sun_angle_rad=sun_angle,
                in_penumbra_band=abs(guard) <= sun_angle)


def _loads(time_s, baseline_w, events):
    return baseline_w + sum(float(e[2]) for e in events if e[0] <= time_s < e[1])


def _aggregate(rows, initial_wh, nominal_wh, threshold):
    intervals = [r for r in rows if r["dt_s"] > 0]
    unserved = math.fsum(r["unserved_wh"] for r in intervals)
    curtailed = math.fsum(r["curtailed_wh"] for r in intervals)
    generation = math.fsum(r["generation_w"]*r["dt_s"]/WH_TO_J for r in intervals)
    demand = math.fsum(r["load_w"]*r["dt_s"]/WH_TO_J for r in intervals)
    final = rows[-1]["energy_wh"]
    cumulative, first = 0.0, None
    for row in intervals:
        cumulative += row["unserved_wh"]
        if first is None and cumulative > threshold:
            first = row["time_s"]
    return dict(generated_wh=generation, load_wh=demand, initial_energy_wh=initial_wh,
                final_energy_wh=final, minimum_soc_fraction=min(initial_wh/nominal_wh,
                    *(r["energy_wh"]/nominal_wh for r in rows)),
                unserved_wh=unserved, curtailed_wh=curtailed,
                first_unserved_interval_end_s=first, shortage=unserved > threshold,
                energy_balance_residual_wh=initial_wh+generation-demand+unserved-curtailed-final)


def compare(context, runtime_rows):
    """Return CSV-ready differences, metrics, checks and explicit scope limits.

    This function does not assert that the runtime actually ran: the CLI must
    also require native module execution evidence. Synthetic unit rows only
    exercise this comparator and cannot produce runtime-success evidence.
    """
    if not runtime_rows:
        raise ValueError("No native runtime rows: import/skip is not runtime validation")
    request, inputs = context["request"], context["inputs"]
    p = request["parameters"]
    criteria = context["criteria"]
    tolerance = criteria["tolerances"]
    cap = _finite(p["battery_capacity_wh"], "battery capacity")
    floor = cap*p["minimum_soc_fraction"]
    ceiling = cap*p.get("maximum_soc_fraction", 1.0)
    initial = cap*p["initial_soc_fraction"]
    if p["charge_efficiency"] != 1 or p["discharge_efficiency"] != 1:
        raise ValueError("Native simpleBattery comparison requires explicit unit efficiencies")
    if initial < floor:
        raise ValueError("Initial energy below reserve is outside reserve-window equivalence")
    if not floor < ceiling or not floor <= initial <= ceiling:
        raise ValueError("Invalid reserve-window capacity or initial energy")
    sat = context["satellite_id"]
    duration = request["mission"]["duration_s"]
    epoch = request["mission"]["epoch_utc"]
    ephemeris = Ephemeris([r for r in inputs["ephemeris"] if r["satellite_id"] == sat],
                          duration, p.get("ephemeris_max_gap_s", 120))
    events = context.get("events", [])
    required = ("time_s", "interval_start_s", "dt_s", "forcing_time_s", "generation_w",
                "load_w", "energy_wh", "soc_fraction", "shadow_factor", "unserved_wh", "curtailed_wh",
                "raw_storage_j", "raw_capacity_j")
    rows = []
    for index, raw in enumerate(runtime_rows):
        row = dict(raw)
        for key in required:
            row[key] = _finite(raw[key], f"native row {index}.{key}")
        if row["dt_s"] < 0 or row["generation_w"] < 0 or row["load_w"] < 0:
            raise ValueError("Negative native interval/power")
        if not -1e-12 <= row["shadow_factor"] <= 1+1e-12:
            raise ValueError("Native eclipse factor outside [0,1]")
        if row["unserved_wh"] < -1e-10 or row["curtailed_wh"] < -1e-10:
            raise ValueError("Native clipped-energy diagnostics cannot be negative")
        if index == 0:
            if row["time_s"] != 0 or row["dt_s"] != 0:
                raise ValueError("Native rows must start with a zero-duration initial state")
        else:
            prior = rows[-1]["time_s"]
            if row["time_s"] <= prior or abs(row["interval_start_s"]-prior) > 1e-7:
                raise ValueError("Native intervals are not contiguous and increasing")
            if abs(row["time_s"]-prior-row["dt_s"]) > 1e-7:
                raise ValueError("Native dt does not match simulation-clock times")
            if not prior <= row["forcing_time_s"] <= row["time_s"]:
                raise ValueError("Forcing sample outside its integration interval")
        rows.append(row)
    if abs(rows[-1]["time_s"]-duration) > 1e-7:
        raise ValueError("Native output does not cover the requested time horizon")
    if context.get("mesh") is not None:
        if len(context["mesh"]) != len(rows) or any(abs(a-b["time_s"]) > 1e-7
                                                  for a, b in zip(context["mesh"], rows)):
            raise ValueError("Native output timestamps differ from the declared input mesh")

    # Determine physical-difference bounds from declared input geometry, before
    # looking at the measured powers or storage differences. Include cells which
    # touch a contact band and cells crossing its central point-Sun boundary.
    geometries, band_wh, band_duration, transition_cells, p_max = [], 0.0, 0.0, 0, 0.0
    max_step = max(r["dt_s"] for r in rows)
    for row in rows:
        probes = [_geometry(ephemeris, epoch, t, p) for t in
                  (row["interval_start_s"], row["forcing_time_s"], row["time_s"])]
        g = probes[1]
        touching = (any(v["in_penumbra_band"] for v in probes)
                    or min(v["guard_rad"] for v in probes) <= 0 <= max(v["guard_rad"] for v in probes))
        p_max = max(p_max, *(v["clear_w"] for v in probes))
        if touching and row["dt_s"] > 0:
            band_wh += max(v["clear_w"] for v in probes)*row["dt_s"]/WH_TO_J
            band_duration += row["dt_s"]
            transition_cells += 1
        geometries.append((g, touching))
    quadrature = tolerance["energy_balance_absolute_wh"] + p_max*transition_cells*max_step/WH_TO_J
    physical_bound = band_wh+quadrature
    aligned_energy = point_energy = initial
    aligned_rows, point_rows, differences = [], [], []
    max_aligned_error = max_aligned_soc_error = max_unserved_error = max_curtailed_error = 0.0
    max_raw_mapping_error = max_native_soc_error = max_load_power_error = 0.0
    max_outside_power_error, outside_samples = 0.0, 0
    initial_row = dict(rows[0], energy_wh=initial, soc_fraction=initial/cap,
                       unserved_wh=0.0, curtailed_wh=0.0)
    aligned_rows.append(initial_row)
    point_rows.append(initial_row)
    for index, (row, (geometry, touching)) in enumerate(zip(rows, geometries)):
        native_soc_error = abs(row["soc_fraction"]-row["energy_wh"]/cap)
        max_native_soc_error = max(max_native_soc_error, native_soc_error)
        if "raw_storage_j" in row:
            reconstructed = _finite(row["raw_storage_j"], "native raw storage")/WH_TO_J+floor
            max_raw_mapping_error = max(max_raw_mapping_error, abs(reconstructed-row["energy_wh"]))
        if "raw_capacity_j" in row:
            reconstructed_cap = _finite(row["raw_capacity_j"], "native raw capacity")/WH_TO_J
            max_raw_mapping_error = max(max_raw_mapping_error, abs(reconstructed_cap-(ceiling-floor)))
        expected_load = _loads(row["forcing_time_s"], p["baseline_load_w"], events)
        max_load_power_error = max(max_load_power_error, abs(expected_load-row["load_w"]))
        if not touching and (row["shadow_factor"] <= 1e-12 or row["shadow_factor"] >= 1-1e-12):
            max_outside_power_error = max(max_outside_power_error, abs(geometry["point_w"]-row["generation_w"]))
            outside_samples += 1
        if index:
            aligned = integrate_energy(aligned_energy, row["generation_w"], row["load_w"], row["dt_s"], p)
            aligned_energy = aligned["energy_wh"]
            point = integrate_energy(point_energy, geometry["point_w"], expected_load, row["dt_s"], p)
            point_energy = point["energy_wh"]
            aligned_rows.append(dict(row, energy_wh=aligned_energy, soc_fraction=aligned_energy/cap,
                                     unserved_wh=aligned["unserved_wh"], curtailed_wh=aligned["curtailed_wh"]))
            point_rows.append(dict(row, generation_w=geometry["point_w"], load_w=expected_load,
                                   energy_wh=point_energy, soc_fraction=point_energy/cap,
                                   unserved_wh=point["unserved_wh"], curtailed_wh=point["curtailed_wh"]))
            max_unserved_error = max(max_unserved_error, abs(row["unserved_wh"]-aligned["unserved_wh"]))
            max_curtailed_error = max(max_curtailed_error, abs(row["curtailed_wh"]-aligned["curtailed_wh"]))
        max_aligned_error = max(max_aligned_error, abs(row["energy_wh"]-aligned_energy))
        max_aligned_soc_error = max(max_aligned_soc_error, abs(row["soc_fraction"]-aligned_energy/cap))
        differences.append(dict(satellite_id=sat, time_s=row["time_s"], dt_s=row["dt_s"],
            forcing_time_s=row["forcing_time_s"], basilisk_generation_w=row["generation_w"],
            project_point_generation_w=geometry["point_w"], basilisk_load_w=row["load_w"],
            expected_load_w=expected_load, shadow_factor=row["shadow_factor"],
            geometry_penumbra_contact_cell=touching, basilisk_energy_wh=row["energy_wh"],
            common_external_forcing_energy_wh=aligned_energy, project_point_energy_wh=point_energy,
            basilisk_soc_fraction=row["soc_fraction"], common_external_forcing_soc_fraction=aligned_energy/cap,
            project_point_soc_fraction=point_energy/cap, storage_error_common_forcing_wh=row["energy_wh"]-aligned_energy,
            storage_difference_point_model_wh=row["energy_wh"]-point_energy,
            basilisk_unserved_wh=row["unserved_wh"], basilisk_curtailed_wh=row["curtailed_wh"]))
    threshold = tolerance["unserved_detection_threshold_wh"]
    native = _aggregate(rows, initial, cap, threshold)
    aligned = _aggregate(aligned_rows, initial, cap, threshold)
    point = _aggregate(point_rows, initial, cap, threshold)
    expected_load_wh = p["baseline_load_w"]*duration/WH_TO_J
    expected_load_wh += math.fsum((min(duration,e[1])-max(0,e[0]))*e[2]/WH_TO_J
                                 for e in events if min(duration,e[1]) > max(0,e[0]))
    checks = []

    def check(name, actual, limit, scope="common_numerical", applicable=True):
        checks.append(dict(name=name, passed=(actual <= limit) if applicable else None,
                           actual=actual, limit=limit, scope=scope, applicable=applicable))

    check("initial_energy_wh", abs(rows[0]["energy_wh"]-initial), tolerance["initial_energy_absolute_wh"])
    check("native_nominal_soc_mapping", max_native_soc_error, tolerance["aligned_soc_absolute"])
    check("native_reserve_window_mapping_wh", max_raw_mapping_error, tolerance["aligned_storage_energy_absolute_wh"])
    check("battery_energy_common_external_forcing_wh", max_aligned_error, tolerance["aligned_storage_energy_absolute_wh"])
    check("battery_soc_common_external_forcing", max_aligned_soc_error, tolerance["aligned_soc_absolute"])
    check("unserved_step_common_external_forcing_wh", max_unserved_error, tolerance["aligned_storage_energy_absolute_wh"])
    check("curtailed_step_common_external_forcing_wh", max_curtailed_error, tolerance["aligned_storage_energy_absolute_wh"])
    check("shortage_decision_common_external_forcing", 0 if native["shortage"] == aligned["shortage"] else 1, 0)
    native_first, aligned_first = native["first_unserved_interval_end_s"], aligned["first_unserved_interval_end_s"]
    first_error = (0.0 if native_first is None and aligned_first is None else
                   abs(native_first-aligned_first) if native_first is not None and aligned_first is not None else duration)
    check("first_unserved_time_common_external_forcing_s", first_error, tolerance["load_transition_time_absolute_s"])
    check("native_energy_balance_wh", abs(native["energy_balance_residual_wh"]), tolerance["energy_balance_absolute_wh"])
    check("load_integral_wh", abs(native["load_wh"]-expected_load_wh), tolerance["load_energy_absolute_wh"])
    check("load_power_w", max_load_power_error, tolerance["outside_penumbra_power_absolute_w"])
    boundaries = sorted({float(e[i]) for e in events for i in (0,1) if 0 < e[i] < duration})
    boundary_error = max((min(abs(row["time_s"]-t) for row in rows) for t in boundaries), default=0.0)
    check("load_transition_boundary_s", boundary_error, tolerance["load_transition_time_absolute_s"])
    ideal = context.get("attitude_mode", "ideal") == "ideal"
    check("generation_outside_penumbra_w", max_outside_power_error,
          tolerance["outside_penumbra_power_absolute_w"], applicable=ideal and outside_samples > 0)
    for key in ("generated_wh", "final_energy_wh"):
        check(key+"_point_finite_difference", abs(native[key]-point[key]), physical_bound,
              "physical_model_difference", ideal)
    check("minimum_soc_point_finite_difference", abs(native["minimum_soc_fraction"]-point["minimum_soc_fraction"]),
          physical_bound/cap, "physical_model_difference", ideal)
    for key in ("unserved_wh", "curtailed_wh"):
        check(key+"_point_finite_difference", abs(native[key]-point[key]), 2*physical_bound,
              "physical_model_difference", ideal)
    decision_agreement = native["shortage"] == point["shortage"]
    unresolved = ideal and (not decision_agreement or outside_samples == 0)
    limitation = [
        "Common battery comparison conditions the project integrator on native external power outputs; it is not an independent generation check.",
        "Project point-Sun and Basilisk finite-Sun eclipse physics are compared separately, using an input-geometry contact-band energy bound.",
        "Native simpleBattery equivalence applies only to explicit unit efficiencies and the reserve-window mapping; voltage/current/thermal dynamics are not verified.",
        "Comparator success alone does not establish full runtime execution; require native task/module evidence and original logs.",
    ]
    if not ideal:
        limitation.append("Attitude-trace experiment: ideal-reference point-Sun comparisons are counterfactual metrics and do not change the 1.1.0 attitude coupling policy.")
    if unresolved:
        limitation.append("Point/finite decision equivalence is unresolved, or no outside-penumbra sample exists to check common generation.")
    failed = any(c["passed"] is False for c in checks)
    return dict(rows=differences, metrics=dict(basilisk=native, common_external_forcing=aligned,
        project_point_reference=point, expected_load_wh=expected_load_wh,
        max_storage_error_common_forcing_wh=max_aligned_error,
        max_generation_error_outside_penumbra_w=max_outside_power_error,
        outside_penumbra_samples=outside_samples, load_transition_boundaries_s=boundaries,
        point_finite_shortage_decision_agreement=decision_agreement,
        first_unserved_time_difference_s=(None if native["first_unserved_interval_end_s"] is None
            or point["first_unserved_interval_end_s"] is None else
            native["first_unserved_interval_end_s"]-point["first_unserved_interval_end_s"]),
        bounds=dict(penumbra_input_energy_bound_wh=band_wh, quadrature_energy_bound_wh=quadrature,
                    point_finite_energy_bound_wh=physical_bound, penumbra_contact_duration_s=band_duration,
                    transition_cells=transition_cells, maximum_input_clear_power_w=p_max, maximum_step_s=max_step)),
        checks=checks, comparison_status="failed" if failed else "not_run" if unresolved else "passed",
        limitations=limitation)
