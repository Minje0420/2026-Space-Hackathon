"""Cross-file consistency checks, not physical performance verification."""

from .validation import require
from .grid_geometry import validate_grid_geometry, pixel_center_m


def validate_relations(request, datasets):
    mission = request["mission"]
    satellites = {s["satellite_id"] for s in mission["satellites"]}
    facilities = {s["facility_id"] for s in mission["facilities"]}
    require(len(satellites) == len(mission["satellites"]), "Duplicate satellite_id")
    require(len(facilities) == len(mission["facilities"]), "Duplicate facility_id")
    duration = mission["duration_s"]
    for artifact_type, data in datasets.items():
        if isinstance(data, list):
            for row in data:
                if "satellite_id" in row:
                    require(row["satellite_id"] in satellites, f"{artifact_type}: unknown satellite_id")
                if "facility_id" in row:
                    require(row["facility_id"] in facilities, f"{artifact_type}: unknown facility_id")
                for key in ("time_s", "start_s", "end_s", "reference_time_s"):
                    if key in row:
                        require(0 <= row[key] <= duration, f"{artifact_type}: {key} outside mission")
                if "start_s" in row and "end_s" in row:
                    require(row["end_s"] > row["start_s"], f"{artifact_type}: nonpositive interval")
    # v1.1 uses one conservative constant cost per directed window pair on a
    # satellite. reference_time_s describes that estimate; it does not select
    # a time-dependent sample. Reject duplicates before building any lookup,
    # including calls that do not carry observation_windows or a schedule.
    transitions = {}
    for row in datasets.get("maneuver_estimates", []):
        key = (row["satellite_id"], row["from_window_id"], row["to_window_id"])
        require(key not in transitions,
                f"Duplicate maneuver cost for {key}: one cost per satellite/from/to pair is required; "
                "reference_time_s is descriptive only")
        transitions[key] = row
    windows = {r["window_id"]: r for r in datasets.get("observation_windows", [])}
    if "observation_windows" in datasets:
        for row in datasets.get("tracking_capability", []):
            require(row["window_id"] in windows, "Tracking references an unknown window")
            window = windows[row["window_id"]]
            require(row["max_tracking_s"] <= window["end_s"] - window["start_s"],
                    "Tracking duration exceeds visibility window")
        for row in datasets.get("maneuver_estimates", []):
            require(row["from_window_id"] in windows and row["to_window_id"] in windows,
                    "Maneuver references an unknown window")
            require(windows[row["from_window_id"]]["satellite_id"] == row["satellite_id"]
                    == windows[row["to_window_id"]]["satellite_id"],
                    "Maneuver crosses satellite identities")
    schedule = datasets.get("observation_schedule", [])
    previous = {}
    tracking = {r["window_id"]: r for r in datasets.get("tracking_capability", [])}
    for row in sorted(schedule, key=lambda r: (r["satellite_id"], r["start_s"])):
        if "observation_windows" in datasets:
            require(row["window_id"] in windows, "Schedule references an unknown window")
            window = windows[row["window_id"]]
            require(row["satellite_id"] == window["satellite_id"]
                    and row["facility_id"] == window["facility_id"], "Schedule/window identity mismatch")
            require(window["start_s"] <= row["start_s"] < row["end_s"] <= window["end_s"],
                    "Schedule is outside the visibility window")
        if "tracking_capability" in datasets:
            require(row["window_id"] in tracking, "Missing tracking capability for a scheduled observation")
            require(row["end_s"] - row["start_s"] <= tracking[row["window_id"]]["max_tracking_s"],
                    "Scheduled duration exceeds tracking capability")
        prior = previous.get(row["satellite_id"])
        if prior:
            require(row["start_s"] >= prior["end_s"], "Overlapping observations on one satellite")
            if "maneuver_estimates" in datasets and prior["window_id"] != row["window_id"]:
                key = (row["satellite_id"], prior["window_id"], row["window_id"])
                require(key in transitions, "Missing maneuver cost for consecutive observations")
                require(row["start_s"] - prior["end_s"] >= transitions[key]["duration_s"],
                        "Insufficient transition time between observations")
        previous[row["satellite_id"]] = row
    grid = datasets.get("grid_metadata")
    if grid:
        validate_grid_geometry(grid)
        if "observation_schedule" in datasets:
            matches = [row for row in schedule if row["observation_id"] == grid["observation_id"]]
            require(len(matches) == 1 and matches[0]["facility_id"] == grid["facility_id"],
                    "Scene does not match a scheduled observation")
        require(grid["facility_id"] in facilities, "Scene references an unknown facility")
        for artifact_type in ("enhancement_grid", "reference_mask", "plume_mask"):
            rows = datasets.get(artifact_type)
            if rows is not None:
                expected = {(r, c) for r in range(int(grid["rows"])) for c in range(int(grid["columns"]))}
                require({(r["row"], r["column"]) for r in rows} == expected,
                        f"{artifact_type}: missing or out-of-range grid cells")
        for row in datasets.get("plume_candidates", []):
            require(row["scene_id"] == grid["scene_id"], "Candidate references another scene")
            pixel_center_m(grid, row["centroid_row"], row["centroid_column"])
            require(0 <= row["centroid_row"] < grid["rows"]
                    and 0 <= row["centroid_column"] < grid["columns"], "Candidate centroid outside grid")
        summary = datasets.get("detection_summary")
        if summary is not None:
            require(summary["scene_id"] == grid["scene_id"], "Detection summary references another scene")
            if "plume_candidates" in datasets:
                require(summary["candidate_count"] == len(datasets["plume_candidates"]),
                        "Detection summary count differs from candidate table")
