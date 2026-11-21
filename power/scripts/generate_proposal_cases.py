"""Generate a separate Table 11 load-budget reference without changing fixtures.

The orbit is the independent analytic circle used by the existing model cases.
The schedule intentionally reproduces a concept duty cycle; it is not evidence
of target visibility, ADCS tracking, contact availability or thermal behaviour.
"""
from copy import deepcopy
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json
from scripts.generate_cases import (FAC, PERIOD_S, SAT, ephemeris, mission,
                                    write_csv, write_json)

OUT = ROOT / "examples" / "proposal_cases"
DURATION_S = 86400.0


def build_schedule(duration_s):
    """Fifteen percent imaging in each complete or time-scaled partial block."""
    rows = []
    index = 0
    while index * PERIOD_S < duration_s:
        block_start = index * PERIOD_S
        span = min(PERIOD_S, duration_s - block_start)
        rows.append(dict(observation_id=f"proposal-table11-observation-{index:02d}",
            satellite_id=SAT, facility_id=FAC, window_id="proposal-table11-electrical-window",
            start_s=block_start + 0.1 * span, end_s=block_start + 0.25 * span,
            mode="inspection", priority_score=1))
        index += 1
    return rows


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    parameters = load_json(ROOT / "config/model_parameters.json")
    configured_hash = canonical_hash(parameters)
    scenario_mission = mission(DURATION_S, "proposal-table11-v1")
    scenario_mission["mission_id"] = "power-proposal-table11-v1"
    scenario_mission["assumptions"].update({
        "load_budget": "Table 11 concept loads: ADCS 9.5 W (team decision 2026-11-17; 8.9 W continuous here, FOG 7 W as a pass load) + OBC 8 W continuous; payload 20 W at 15%; S-band 5 W at 30%; X-band 20 W at 10%; thermal/other 5 W at 50%. All are proposal assumptions, not measurements.",
        "schedules": "Synthetic electrical duty-cycle schedule only. A single wide protocol window does not certify visibility, Sun elevation, tracking or science. Both imaging modes use the Table 11 20 W concept value.",
        "maneuver_accounting": "Table 11 budgets continuous ADCS 8.9 W (9.5 W minus the FOG average, which is a pass load). This reference has zero separate initial acquisition and no inter-window maneuvers; no claim is made that actual maneuver consumption is covered by 8.9 W.",
        "partial_period": "Each final partial nominal-orbit block is time-scaled to preserve exactly the Table 11 duty fractions over the requested duration; this is a load-budget arithmetic reference, not a predicted operational schedule.",
    })
    schedule = build_schedule(DURATION_S)
    datasets = {
        "ephemeris": list(ephemeris(DURATION_S)),
        "observation_windows": [dict(window_id="proposal-table11-electrical-window",
            satellite_id=SAT, facility_id=FAC, start_s=0, end_s=DURATION_S,
            off_nadir_max_deg=30, sun_elevation_min_deg=30, cloud_fraction=0)],
        "maneuver_estimates": [],
        "observation_schedule": schedule,
    }
    for name, rows in datasets.items():
        write_csv(OUT / (name + ".csv"), name, rows)
    base = dict(schema_version="1.1.0", run_id="power-proposal-budget-v1", module="power",
                mission=scenario_mission, parameters=parameters)
    mission_hash = canonical_hash(scenario_mission)
    contract_digest = contract_hash()
    names = []
    for operation in ("budget", "verify"):
        request = deepcopy(base)
        request["operation"] = operation
        request["inputs"] = {}
        artifacts = ("ephemeris",) if operation == "budget" else tuple(datasets)
        for name in artifacts:
            path = OUT / (name + ".csv")
            request["inputs"][name] = dict(path=path.name, artifact_type=name,
                source_kind="synthetic", sha256=file_hash(path), mission_sha256=mission_hash,
                contract_sha256=contract_digest, source_run_id=request["run_id"])
        target = OUT / f"request_{operation}.json"
        write_json(target, request)
        load_inputs(request, target)
        assert canonical_hash(request["parameters"]) == configured_hash
        names.append(target.name)
    imaging_seconds = sum(row["end_s"] - row["start_s"] for row in schedule)
    assert abs(imaging_seconds - 0.15 * DURATION_S) < 1e-7
    metadata = dict(generator="scripts/generate_proposal_cases.py", requests=names,
        duration_s=DURATION_S, nominal_period_s=PERIOD_S,
        ephemeris_rows=len(datasets["ephemeris"]), observations=len(schedule),
        imaging_seconds=imaging_seconds, expected_baseline_wh=405.6,
        expected_communication_wh=84, expected_auxiliary_wh=60,
        expected_imaging_wh=72, expected_budget_load_wh=549.6,
        expected_verify_load_wh=621.6, expected_verify_mean_load_w=25.9,
        note="verify loads exclude the FOG/cooling pass loads; Table 11 mean with ADCS 9.5 W = 26.5 W (25.9 W + FOG average 0.6 W)",
        parameters_sha256=configured_hash, mission_sha256=mission_hash,
        contract_sha256=contract_digest,
        source="Proposal Table 11, PDF pages 23-24; concept assumptions, not measured hardware")
    write_json(OUT / "case_metadata.json", metadata)
    print(json.dumps(metadata, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
