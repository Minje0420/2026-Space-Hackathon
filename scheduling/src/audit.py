"""Independent, deterministic audit of the scheduling model's bounded claims.

This module deliberately does not import the planner or its search helpers.  It
checks the declared scheduling/resource constraints, not spacecraft dynamics or
physical observation success.  The conservative energy check uses one minimum
snapshot capacity per satellite; it never adds budget rows or charges baseline
loads again.
"""
from collections import Counter, defaultdict
import math

from . import priority as edm


def audit_schedule(request, inputs, schedule):
    """Return violations and comparable metrics without writing any files."""
    parameters = request.get("parameters", {})
    mission = request["mission"]
    windows = {row["window_id"]: row for row in inputs["observation_windows"]}
    tracking = {row["window_id"]: row for row in inputs["tracking_capability"]}
    budget = defaultdict(list)
    for row in inputs["energy_budget"]:
        budget[row["satellite_id"]].append(row)
    reserve = parameters.get("energy_reserve_wh", 0.0)
    capacity = {sat: max(0.0, min(row["usable_energy_wh"] for row in rows) - reserve)
                for sat, rows in budget.items()}
    transitions = {}
    violations = []

    def report(code, message, row=None, satellite_id=None):
        issue = {"code": code, "message": message}
        if row is not None:
            issue["window_id"] = row["window_id"]
            issue["satellite_id"] = row["satellite_id"]
        elif satellite_id is not None:
            issue["satellite_id"] = satellite_id
        violations.append(issue)

    for row in inputs["maneuver_estimates"]:
        key = (row["satellite_id"], row["from_window_id"], row["to_window_id"])
        if key in transitions:
            report("DUPLICATE_MANEUVER_COST", "Directed pair has multiple costs.",
                   satellite_id=row["satellite_id"])
        transitions[key] = row

    satellite_ids = {row["satellite_id"] for row in mission["satellites"]}
    feedback = inputs.get("power_assessment")
    blocked = set()
    if feedback and (feedback["feasible"] is False or feedback["requires_replan"]):
        blocked = {row["satellite_id"] for row in feedback["violations"]}
        if not blocked or not blocked <= satellite_ids:
            blocked = satellite_ids

    default_duration = parameters.get(
        "requested_duration_s", mission["constraints"]["stare_duration_target_s"])
    default_mode = parameters.get("observation_mode", "inspection")
    default_power = parameters.get("observation_extra_power_w", 20.0)
    now = parameters.get("replan_time_s", 0.0)
    max_cloud = parameters.get("max_cloud_fraction", 0.5)
    auto_mode = parameters.get("mode_policy", "fixed") in {"auto", "status"}
    status_mode = parameters.get("mode_policy", "fixed") == "status"
    if status_mode:
        status_cfg = edm.settings(parameters.get("priority_settings"), len(mission["facilities"]))
    mode_durations = parameters.get("mode_durations_s", {"inspection": 5, "quantification": 80})
    pre_pass = parameters.get("pre_pass_cloud_fraction", {})
    lookahead = parameters.get("lookahead_cloud_fraction", {})
    lookahead_limit = parameters.get("lookahead_max_cloud_fraction", max_cloud)
    st_windows = set(parameters.get("star_tracker_blocked_windows", []))
    settling = parameters.get("extra_settling_s", 0.0)
    excluded = set(parameters.get("failed_window_ids", [])) | set(
        parameters.get("unavailable_window_ids", []))
    energy = defaultdict(float)
    grouped = defaultdict(list)
    ids = Counter(row["observation_id"] for row in schedule)
    used_windows = Counter(row["window_id"] for row in schedule)
    expected_reward = 0.0
    weights = {"base": 1.0, "risk": 1.0, "age": 1.0, "repair": 5.0}
    weights.update(parameters.get("priority_weights", {}))
    priority_data = parameters.get("facility_priorities", {})
    age_scale = parameters.get("age_scale_s", 86400.0)
    for ident, count in ids.items():
        if count > 1:
            report("DUPLICATE_OBSERVATION_ID", f"Observation {ident} appears {count} times.")
    for ident, count in used_windows.items():
        if count > 1:
            report("DUPLICATE_WINDOW", f"Window {ident} is scheduled {count} times.")

    for row in schedule:
        sat = row["satellite_id"]
        wid = row["window_id"]
        start, end = row["start_s"], row["end_s"]
        if any(not isinstance(value, (int, float)) or isinstance(value, bool)
               or not math.isfinite(value) for value in (start, end)):
            report("INVALID_TIME", "Observation times must be finite numbers.", row)
            continue
        grouped[sat].append(row)
        if sat not in satellite_ids:
            report("UNKNOWN_SATELLITE", "Satellite is absent from mission.", row)
        if not 0 <= start < end <= mission["duration_s"]:
            report("MISSION_TIME", "Observation is outside the mission or nonpositive.", row)
        if start < now:
            report("PAST_OBSERVATION", "Observation begins before the replanning epoch.", row)
        if sat in blocked:
            report("POWER_FEEDBACK_BLOCK", "Satellite still has failing power feedback.", row)
        if wid in excluded:
            report("UNAVAILABLE_WINDOW", "Window was reported failed or unavailable.", row)
        data = priority_data.get(row["facility_id"], {})
        if parameters.get("priority_model", "additive") == "expected_detectable_emission":
            cfg = edm.settings(parameters.get("priority_settings"), len(mission["facilities"]))
            off = parameters.get("window_parameters", {}).get(wid, {}).get("off_nadir_deg", 0.0)
            reward = edm.score(data, now, cfg, off)[0]
        else:
            age = (now - data["last_observed_s"]) / age_scale if "last_observed_s" in data else 0.0
            reward = (weights["base"] * data.get("base_priority", 1.0)
                      + weights["risk"] * data.get("risk_score", 0.0)
                      + weights["age"] * age
                      + weights["repair"] * data.get("repair_confirmation", False))
        expected_reward += reward
        if not math.isclose(row["priority_score"], reward, rel_tol=1e-12, abs_tol=1e-9):
            report("PRIORITY_SCORE", "Reported priority differs from independent parameter arithmetic.", row)
        window = windows.get(wid)
        if window is None:
            report("UNKNOWN_WINDOW", "Window does not exist in the supplied input.", row)
        else:
            if not window["start_s"] <= start < end <= window["end_s"]:
                report("OUTSIDE_WINDOW", "Observation is outside its visibility window.", row)
            if sat != window["satellite_id"] or row["facility_id"] != window["facility_id"]:
                report("WINDOW_IDENTITY", "Observation and window identities differ.", row)
            if wid in lookahead:
                if lookahead[wid] > lookahead_limit:
                    report("CLOUD_LIMIT", "On-board look-ahead cloud exceeds its limit.", row)
            else:
                cloud = pre_pass.get(wid, window.get("cloud_fraction"))
                if cloud is None or cloud > max_cloud:
                    report("CLOUD_LIMIT", "Window has unknown or excessive reported cloud.", row)
            if wid in st_windows:
                report("STAR_TRACKER_SUN", "Pointing flagged for star tracker Sun exclusion.", row)
            if window["off_nadir_max_deg"] > mission["constraints"]["off_nadir_max_deg"]:
                report("OFF_NADIR_LIMIT", "Reported window exceeds the mission off-nadir limit.", row)
            if window["sun_elevation_min_deg"] < mission["constraints"]["min_sun_elevation_deg"]:
                report("SUN_ELEVATION_LIMIT", "Reported window violates the mission illumination limit.", row)
        capability = tracking.get(wid)
        if capability is None:
            report("MISSING_TRACKING", "Tracking capability was not evaluated.", row)
        elif end - start > capability["max_tracking_s"] + 1e-9:
            report("TRACKING_DURATION", "Observation exceeds tracking capability.", row)
        if (capability is not None and parameters.get("tracking_rate_limit_deg_s") is not None
                and "peak_rate_rad_s" in capability
                and capability["peak_rate_rad_s"] * parameters.get("rate_safety_factor", 1.15)
                > math.radians(parameters["tracking_rate_limit_deg_s"]) + 1e-12):
            report("TRACKING_RATE", "Peak body rate with safety factor exceeds the declared cap.", row)
        overrides = parameters.get("window_parameters", {}).get(wid, {})
        if status_mode and "mode" not in overrides:
            expected, _ = edm.observation_mode(data, now, status_cfg)
            if row["mode"] != expected:
                report("OBSERVATION_MODE", f"Facility status calls for {expected}, schedule used {row['mode']}.", row)
            default_for_row = mode_durations.get(expected, default_duration)
        elif auto_mode and "mode" not in overrides:
            if row["mode"] == "quantification" and not data.get("leak_suspected", False):
                report("OBSERVATION_MODE", "Quantification chosen for a facility not flagged as a suspected leak.", row)
            default_for_row = mode_durations.get(row["mode"], default_duration)
        else:
            default_for_row = (mode_durations.get(overrides.get("mode", default_mode), default_duration)
                               if auto_mode else default_duration)
        duration = overrides.get("requested_duration_s", default_for_row)
        if abs((end - start) - duration) > 1e-8:
            report("REQUESTED_DURATION", "Observation does not meet its requested duration.", row)
        mode = overrides.get("observation_mode", overrides.get("mode", default_mode))
        if auto_mode and "mode" not in overrides and "observation_mode" not in overrides:
            mode = row["mode"] if row["mode"] in ("inspection", "quantification") else mode
        if row["mode"] != mode:
            report("OBSERVATION_MODE", "Observation mode differs from its parameters.", row)
        power = overrides.get("observation_extra_power_w", default_power)
        energy[sat] += power * (end - start) / 3600.0
        snapshots = budget.get(sat, [])
        if not snapshots:
            report("MISSING_ENERGY_BUDGET", "No resource snapshots exist for satellite.", row)
        elif not min(sample["time_s"] for sample in snapshots) <= start < end <= max(
                sample["time_s"] for sample in snapshots):
            report("ENERGY_BUDGET_COVERAGE", "Observation needs budget extrapolation.", row)

    for sat, rows in grouped.items():
        ordered = sorted(rows, key=lambda row: (row["start_s"], row["end_s"], row["window_id"]))
        for previous, following in zip(ordered, ordered[1:]):
            if following["start_s"] < previous["end_s"]:
                report("OVERLAP", "Same satellite observations overlap.", following)
            key = (sat, previous["window_id"], following["window_id"])
            cost = transitions.get(key)
            if cost is None:
                report("MISSING_MANEUVER", "Consecutive directed transition was not evaluated.", following)
            else:
                if following["start_s"] - previous["end_s"] + 1e-9 < cost["duration_s"] + settling:
                    report("MANEUVER_TIME", "Insufficient maneuver and settling gap.", following)
                energy[sat] += cost["energy_wh"]
        if energy[sat] > capacity.get(sat, 0.0) + 1e-9:
            report("ENERGY_CAPACITY", "Extra observation and maneuver energy exceeds minimum snapshot capacity.",
                   satellite_id=sat)

    requested = {window["facility_id"] for window in windows.values()
                 if priority_data.get(window["facility_id"], {}).get("repair_confirmation", False)}
    satisfied = requested & {row["facility_id"] for row in schedule}
    metrics = {
        "constraint_violation_count": len(violations),
        "weighted_reward": expected_reward,
        "reported_weighted_reward": sum(row["priority_score"] for row in schedule),
        "scheduled_observation_count": len(schedule),
        "urgent_requested_facilities": len(requested),
        "urgent_satisfied_facilities": len(satisfied),
        "urgent_revisit_completion": len(satisfied) / len(requested) if requested else None,
        "energy_by_satellite_wh": dict(sorted(energy.items())),
        "resource_capacity_by_satellite_wh": dict(sorted(capacity.items())),
        "physically_successful_observation_count": None,
    }
    return {
        "violations": violations,
        "metrics": metrics,
        "scope": "Declared visibility/tracking/directed-transition constraints and conservative extra-energy accounting; initial acquisition, attitude/solar coupling, sub-sample SOC and observation success are not verified.",
    }
