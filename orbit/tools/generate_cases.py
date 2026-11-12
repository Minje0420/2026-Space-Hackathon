"""Generate reproducible, synthetic design requests; never change fixtures.

Run with the module virtualenv. Existing generated files require --force.
All paths and imports remain in this independently distributable orbit folder.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

import erfa
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from _interface.runtime import load_inputs
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json
from src.dynamics import sso_inclination_deg
from src.frames import FrameContext

DEFAULT_EPOCH = "2025-06-21T00:00:00Z"


def sso_elements(epoch_utc, base_ltan_hours=10.5, same_plane=False):
    """Mean-of-date node/Sun RA design, transformed to contract GCRS axes.

    The Sun RA uses get_sun's apparent GCRS vector, rotated to the mean
    equator/equinox of epoch. This approximates solar local time, rather than
    computing a fully averaged mean Sun or performing an LTAN optimization.
    """
    frame = FrameContext(epoch_utc)
    tt = frame.epoch.tt
    gcrs_to_mean = erfa.pmat06(tt.jd1, tt.jd2)
    sun_mean = gcrs_to_mean @ frame.sun_gcrs(0.0)
    sun_ra = float(np.rad2deg(np.arctan2(sun_mean[1], sun_mean[0])) % 360)
    inclination = sso_inclination_deg(500000.0)
    elements, nodes = [], []
    for index in range(3):
        offset = 0 if same_plane else 120 * index
        node = (sun_ra + 15.0 * (base_ltan_hours - 12.0) + offset) % 360
        inc, raan = np.deg2rad([inclination, node])
        normal_mean = np.array([np.sin(inc)*np.sin(raan),
                                -np.sin(inc)*np.cos(raan), np.cos(inc)])
        normal_gcrs = gcrs_to_mean.T @ normal_mean
        inclination_gcrs = float(np.rad2deg(np.arccos(normal_gcrs[2])))
        raan_gcrs = float(np.rad2deg(np.arctan2(normal_gcrs[0], -normal_gcrs[1])) % 360)
        elements.append((inclination_gcrs, raan_gcrs))
        nodes.append(node)
    return elements, {
        "nominal_mean_equator_inclination_deg": inclination,
        "sun_ra_mean_equator_deg": sun_ra,
        "raan_mean_equator_deg": nodes,
        "nominal_ltan_hours": [(base_ltan_hours + (0 if same_plane else 8*index)) % 24
                                for index in range(3)],
        "ltan_definition": "epoch apparent Sun RA rotated GCRS->mean equator/equinox with ERFA pmat06; approximate local solar time, not optimized mean LTAN",
        "plane_conversion": "mean-of-date plane normals transformed to GCRS; reported GCRS inclinations and node separations differ slightly from nominal mean-frame values",
        "inclination_design": "first-order circular J2 secular node rate equals 360 deg/tropical year; osculating elements not corrected to mean elements",
    }


def make_request(base, name, days, inclination=40.0, epoch=DEFAULT_EPOCH,
                 phases=(0.0, 0.0, 0.0), sso=None):
    request = deepcopy(base)
    request["run_id"] = f"model-{name}-v1"
    request["inputs"] = {}
    mission = request["mission"]
    mission["mission_id"] = f"synthetic-orbit-{name}-v1"
    mission["epoch_utc"] = epoch
    mission["duration_s"] = float(days * 86400)
    mission["facilities"] = [
        {"facility_id": f"syn{lat}", "name": f"Synthetic latitude {lat} deg; not a real facility",
         "latitude_deg": float(lat), "longitude_deg": 127.0, "altitude_m": 0.0}
        for lat in (20, 36, 40, 50, 70)
    ]
    sso_design = None
    if sso:
        planes, sso_design = sso_elements(epoch, same_plane=sso == "same_plane")
    else:
        planes = [(inclination, 120.0*index) for index in range(3)]
    for index, satellite in enumerate(mission["satellites"]):
        satellite["mass_kg"] = 50.0
        satellite["altitude_m"] = 500000.0
        satellite["inclination_deg"], satellite["raan_deg"] = planes[index]
        satellite["argument_of_latitude_deg"] = float(phases[index])
    mission["constraints"]["off_nadir_max_deg"] = 30.0
    mission["constraints"]["min_sun_elevation_deg"] = 30.0
    mission["constraints"]["stare_duration_target_s"] = 80.0
    mission["assumptions"] = {
        "facilities": "Five synthetic point targets at longitude127 deg and latitude20/36/40/50/70 deg; no real facility coordinates or observations used.",
        "initial_phase": f"GCRS argument-of-latitude degrees {list(phases)}; fixed before calculation, not optimized.",
        "initial_state": "Circular osculating GCRS state; a=WGS84 equatorial radius+500 km. This is not constant geodetic altitude.",
        "weather": "No cloud data; cloud_fraction=0 explicitly assumes clear sky, not a weather observation.",
        "sensor": "Instantaneous ground footprint reference 11 km distinct from +/-30 deg pointing reach; point-target opportunity assumes ideal tracking, not exposure or methane detection success.",
        "forces": "Newtonian Earth two-body plus Cartesian J2 about frozen epoch CIP; drag, higher harmonics, third bodies, SRP omitted.",
        "epoch": "2025 dates chosen inside bundled IERS coverage; seasonal labels identify prescribed epoch, not an optimized constellation.",
        "baseline": "GCRS inclination40 deg, RAAN0/120/240 deg, all u0 unless named sensitivity; no claimed optimized phase.",
    }
    if sso_design:
        mission["assumptions"]["sso"] = json.dumps(sso_design, sort_keys=True)
    request["parameters"] = {
        "force_model": "j2", "rtol": 1e-10, "atol": 1e-5, "max_step_s": 120.0,
        "event_step_s": 60.0, "ephemeris_step_s": 300.0,
        "event_tolerance_s": 0.001, "frame_interpolation_step_s": 60.0,
        "cloud_fraction": 0.0,
        "sensor_instantaneous_ground_width_m": 11000.0,
        "configuration_status": "synthetic design study; no verified spacecraft hardware or real facility data",
    }
    return request


def build_cases(base):
    cases = {}
    for days in (1, 3, 7, 90):
        name = f"baseline_40_{days}d"
        cases[name] = make_request(base, name, days)
    for days in (7, 90):
        name = f"comparison_45_{days}d"
        cases[name] = make_request(base, name, days, inclination=45.0)
        for architecture in ("three_plane", "same_plane"):
            name = f"sso_{architecture}_{days}d"
            phases = (0, 120, 240) if architecture == "same_plane" else (0, 0, 0)
            cases[name] = make_request(base, name, days, sso=architecture, phases=phases)
    for month, epoch in (("march", "2025-03-20T00:00:00Z"),
                         ("september", "2025-09-22T00:00:00Z"),
                         ("december", "2025-12-21T00:00:00Z")):
        name = f"seasonal_{month}_7d"
        cases[name] = make_request(base, name, 7, epoch=epoch)
    for label, phases in (("staggered", (0, 120, 240)), ("60", (60, 60, 60)),
                          ("120", (120, 120, 120))):
        name = f"phase_{label}_7d"
        cases[name] = make_request(base, name, 7, phases=phases)
    return cases


def generate(force=False):
    source = ROOT / "examples" / "request.json"
    directory = ROOT / "examples" / "model_cases"
    cases = build_cases(load_json(source))
    targets = [directory / f"{name}.json" for name in cases]
    provenance_path = directory / "provenance.json"
    existing = [str(path.relative_to(ROOT)) for path in [*targets, provenance_path] if path.exists()]
    if existing and not force:
        raise FileExistsError("Generated files already exist; use --force to regenerate: " + ", ".join(existing))
    # Validate all request objects before making any file mutations.
    for name, request in cases.items():
        load_inputs(request, directory / f"{name}.json")
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "1.1.0",
        "contract_sha256": contract_hash(),
        "generator": "tools/generate_cases.py", "generator_sha256": file_hash(__file__),
        "base_request": "examples/request.json", "base_request_sha256": file_hash(source),
        "input_artifacts": [],
        "input_artifacts_note": "orbit.analyze has no file inputs; mission and parameters are inline. No invented input hashes.",
        "facilities_source_kind": "synthetic",
        "request_validation": "Every generated request passed unchanged _interface.runtime.load_inputs",
        "cases": {},
    }
    for name, request in cases.items():
        path = directory / f"{name}.json"
        path.write_text(json.dumps(request, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        reread = load_json(path)
        load_inputs(reread, path)
        manifest["cases"][name] = {
            "path": path.relative_to(ROOT).as_posix(),
            "sha256": file_hash(path),
            "mission_sha256": canonical_hash(reread["mission"]),
            "parameters_sha256": canonical_hash(reread["parameters"]),
            "contract_sha256": manifest["contract_sha256"],
            "run_id": reread["run_id"],
            "epoch_utc": reread["mission"]["epoch_utc"],
            "duration_s": reread["mission"]["duration_s"],
        }
    provenance_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Generated and validated {len(cases)} model requests in {directory}")
    print(f"Contract SHA256: {manifest['contract_sha256']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="replace only generated case files and provenance")
    generate(parser.parse_args().force)
