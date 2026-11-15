"""Three-frame sequences cut from large-eddy simulation (LES) output.

The LES itself runs elsewhere (see docs/LES_RUN_FORMAT.md). This module only reads its column output and
turns it into the same arrays and metadata the version 2 simulator produces, so training and scoring code
does not change. Everything made here is simulated; nothing is an observation.

One LES run directory holds
  run.json     dx_m, dt_out_s, source_x_m, source_y_m, emission_kgps, wind_forcing_mps, stability, seed, role, run_id, model
  column.npy   [T, NY, NX] float32, kg/m2: vertically integrated tracer mass
  flux_x.npy   [T, NY, NX] float32, kg/(m s): vertical integral of tracer * eastward wind
  flux_y.npy   [T, NY, NX] float32, kg/(m s): vertical integral of tracer * northward wind
Index ix grows east (x), iy grows north (y). Cell (iy, ix) is centred at ((ix + 0.5) dx, (iy + 0.5) dx).

Truth
- emission rate: exact (the tracer is passive, so the field scales linearly with the emission rate)
- plume velocity: flux / column = the mass-weighted wind that carries the column. For a frame pair it is the
  time mean, over every LES output between the two frames, of (sum of flux) / (sum of column) inside the scene.
- per-pixel flow: (flux / column at the first frame) * dt. This is an instantaneous approximation, not the
  true displacement, and no backward flow exists; metadata says so.
"""
from __future__ import annotations

import json
import math
import hashlib
import re
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy import sparse

from .geometry import bearing_unit
from .synth import PPM_M_TO_KG_M2
from .v2 import noise_v2

ROLES = ("train", "cal", "val", "test")
REQUIRED = ("run_id", "dx_m", "dt_out_s", "source_x_m", "source_y_m", "emission_kgps", "wind_forcing_mps", "role")
RUN_ACCEPTANCE_SCHEMA = "plume_wind_les_run_acceptance_v1"
RESAMPLING = "bilinear_pixel_area_midpoint_8x8_v1"


def file_sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(8 * 1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def canonical_sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _bound_file(root, relative, expected):
    p = Path(relative)
    if p.is_absolute() or ".." in p.parts or "\\" in str(relative):
        raise ValueError(f"unsafe run input path: {relative}")
    path = (root / p).resolve()
    if not path.is_relative_to(root.resolve()) or path.is_symlink() or not path.is_file():
        raise ValueError(f"missing/unsafe run input: {relative}")
    actual = file_sha(path)
    if not isinstance(expected, str) or actual != expected:
        raise ValueError(f"run input SHA mismatch: {relative}")
    return {"sha256": actual, "bytes": path.stat().st_size}


class Run:
    def __init__(self, path):
        self.path = Path(path)
        self.info = json.loads((self.path / "run.json").read_text(encoding="utf-8"))
        missing = [k for k in REQUIRED if k not in self.info]
        if missing:
            raise ValueError(f"{self.path}: run.json lacks {missing}")
        if self.info["role"] not in ROLES:
            raise ValueError(f"{self.path}: role must be one of {ROLES}")
        self.column = np.load(self.path / "column.npy", mmap_mode="r")
        self.flux_x = np.load(self.path / "flux_x.npy", mmap_mode="r")
        self.flux_y = np.load(self.path / "flux_y.npy", mmap_mode="r")
        if not (self.column.shape == self.flux_x.shape == self.flux_y.shape and self.column.ndim == 3):
            raise ValueError(f"{self.path}: column and flux arrays must share one [T, NY, NX] shape")
        if min(self.column.shape) < 2 or any(a.dtype != np.float32 for a in (self.column, self.flux_x, self.flux_y)):
            raise ValueError(f"{self.path}: LES arrays require float32 and nonempty time/spatial axes")
        self.dx = float(self.info["dx_m"])
        self.dt = float(self.info["dt_out_s"])
        self.q = float(self.info["emission_kgps"])
        self.source = (float(self.info["source_x_m"]), float(self.info["source_y_m"]))
        if not all(math.isfinite(x) and x > 0 for x in (self.dx, self.dt, self.q)):
            raise ValueError(f"{self.path}: dx, dt and release must be finite and positive")
        if not all(math.isfinite(x) for x in self.source):
            raise ValueError(f"{self.path}: invalid source coordinates")
        self._bulk = None

    @property
    def frames(self):
        return self.column.shape[0]

    def bulk(self, samples: int = 24):
        """(east, north) mass-weighted mean transport velocity of the whole run, m/s."""
        if self._bulk is None:
            idx = np.unique(np.linspace(0, self.frames - 1, samples).astype(int))
            fx = sum(float(self.flux_x[i].sum(dtype=np.float64)) for i in idx)
            fy = sum(float(self.flux_y[i].sum(dtype=np.float64)) for i in idx)
            m = sum(float(self.column[i].sum(dtype=np.float64)) for i in idx)
            if not math.isfinite(m) or m <= 0:
                raise ValueError(f"{self.path}: no positive tracer mass")
            self._bulk = (fx / m, fy / m)
        return self._bulk

    def downwind_length_m(self):
        """Distance from the source to the domain edge along the mean transport direction."""
        e, n = self.bulk()
        s = math.hypot(e, n)
        if not math.isfinite(s) or s <= 0:
            raise ValueError(f"{self.path}: zero/nonfinite transport speed")
        e, n = e / s, n / s
        ny, nx = self.column.shape[1:]
        lim = []
        if abs(e) > 1e-9:
            lim.append(((nx * self.dx if e > 0 else 0.0) - self.source[0]) / e)
        if abs(n) > 1e-9:
            lim.append(((ny * self.dx if n > 0 else 0.0) - self.source[1]) / n)
        return min(x for x in lim if x > 0)


def load_runs(root, role=None):
    # Solvers may be producing other roles concurrently. A run is published only
    # after all three complete arrays and the final run.json have been written.
    paths = [p.parent for p in sorted(Path(root).glob("*/run.json"))
             if all((p.parent / n).is_file() for n in ("column.npy", "flux_x.npy", "flux_y.npy"))]
    runs = [Run(p) for p in paths]
    ids = [r.info["run_id"] for r in runs]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate LES run_id")
    seeds = {}
    for r in runs:
        if "seed" in r.info:
            seed = r.info["seed"]
            if not isinstance(seed, int) or isinstance(seed, bool):
                raise ValueError("run seed must be an integer")
            if seed in seeds and seeds[seed] != r.info["role"]:
                raise ValueError("LES random seed shared between different roles")
            seeds[seed] = r.info["role"]
    return [r for r in runs if role is None or r.info["role"] == role]


def run_binding(run, *, test_only=False):
    """Validate physical provenance, then bind all exported truth and original inputs.

    A solver receipt does not prove turbulence by itself: the pilot and retained model
    inputs/logs supply that evidence. Artificial fixtures are explicitly ineligible.
    """
    info = run.info
    mock = info.get("test_only") is True
    if mock and not test_only:
        raise ValueError("artificial LES fixture cannot enter production data")
    inputs = {}
    if not mock:
        needed = ("model", "model_commit", "stability", "seed", "tier", "grid", "domain_height_m",
                  "turbulence_spinup_s", "tracer_release_s", "stored_start_s", "stored_end_s",
                  "source_extent_m", "input_files", "solver_provenance")
        if any(k not in info for k in needed):
            raise ValueError(f"{run.path}: missing physical LES provenance: {[k for k in needed if k not in info]}")
        model = str(info["model"]).lower()
        if model not in ("microhh", "palm", "wrf-les", "wrf_les") or not re.fullmatch(r"[0-9a-fA-F]{7,64}", str(info["model_commit"])):
            raise ValueError("production requires a pinned established LES solver")
        if info["stability"] not in ("neutral", "convective") or not isinstance(info["seed"], int) or isinstance(info["seed"], bool):
            raise ValueError("invalid LES stability/seed")
        ny, nx = run.column.shape[1:]
        grid = info["grid"]
        if not isinstance(grid, dict) or grid.get("nx") != nx or grid.get("ny") != ny or not isinstance(grid.get("nz"), int) or grid["nz"] < 2:
            raise ValueError("run grid does not match exported fields")
        values = [info[k] for k in ("domain_height_m", "turbulence_spinup_s", "source_extent_m")]
        if any(not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 for v in values):
            raise ValueError("positive height/spinup/source extent required")
        if info["source_extent_m"] > 2.5 * run.dx:
            raise ValueError("source is wider than approximately two LES cells")
        if not (0 <= run.source[0] < nx * run.dx and 0 <= run.source[1] < ny * run.dx):
            raise ValueError("source lies outside exported domain")
        reach, speed = run.downwind_length_m(), math.hypot(*run.bulk())
        if info["tier"] == "fine":
            valid = math.isclose(run.dx, 2.5) and reach >= 700 - 1e-6
        elif info["tier"] == "wide":
            valid = any(math.isclose(run.dx, dx) for dx in (5.0, 10.0)) and reach >= 4400 - 1e-6
        else:
            valid = False
        if not valid:
            raise ValueError("LES tier cell size/downwind reach does not meet run format")
        start, end, release = (float(info[k]) for k in ("stored_start_s", "stored_end_s", "tracer_release_s"))
        if not all(math.isfinite(v) for v in (start, end, release)) or release < 0 or start < info["turbulence_spinup_s"]:
            raise ValueError("invalid storage/release/spinup times")
        if start - release + 1e-6 < 1.5 * reach / speed:
            raise ValueError("LES tracer fill is shorter than 1.5 reach/actual transport")
        period = end - start
        minimum = 600.0 if str(info.get("storage_reduction_reason", "")).strip() else 1200.0
        if period < minimum - 1e-6 or run.dt > 2.0 or not math.isclose(period, (run.frames - 1) * run.dt, rel_tol=1e-7, abs_tol=1e-5):
            raise ValueError("output cadence/stored duration violates run format")
        p = info["solver_provenance"]
        if not isinstance(p, dict) or p.get("schema") != "plume_wind_les_solver_provenance_v1" or p.get("completed") is not True or p.get("turbulence_resolving") is not True:
            raise ValueError("missing completed turbulence-resolving solver receipt")
        if p.get("tracer_boundary") not in ("outflow", "nonperiodic", "no_return_during_storage") or p.get("flux_definition") != "integral_mass_concentration_times_instantaneous_velocity":
            raise ValueError("invalid scalar-boundary/instantaneous full-height flux declaration")
        for name in ("solver_executable_sha256", "conversion_source_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", str(p.get(name, ""))):
                raise ValueError(f"missing valid {name}")
        if not isinstance(info["input_files"], dict) or not info["input_files"]:
            raise ValueError("original solver input files must be retained and hashed")
        for relative, expected in info["input_files"].items():
            inputs[relative] = _bound_file(run.path, relative, expected)
        inputs[p.get("solver_log", "")] = _bound_file(run.path, p.get("solver_log", ""), p.get("solver_log_sha256"))
    arrays = {}
    for name, array in (("column.npy", run.column), ("flux_x.npy", run.flux_x), ("flux_y.npy", run.flux_y)):
        for i in range(run.frames):
            if not np.isfinite(array[i]).all() or (name == "column.npy" and np.min(array[i]) < -1e-12):
                raise ValueError(f"nonfinite/negative tracer or nonfinite flux: {name}")
        arrays[name] = {"sha256": file_sha(run.path / name), "bytes": (run.path / name).stat().st_size}
    files = {"run.json": {"sha256": file_sha(run.path / "run.json"), "bytes": (run.path / "run.json").stat().st_size}, **arrays, **inputs}
    return {"schema": RUN_ACCEPTANCE_SCHEMA, "run_id": info["run_id"], "role": info["role"],
            "seed": info.get("seed"), "tier": info.get("tier"), "stability": info.get("stability"),
            "model": info.get("model"), "model_commit": info.get("model_commit"), "test_only": mock,
            "dx_m": run.dx, "dt_out_s": run.dt, "stored_period_s": (run.frames - 1) * run.dt,
            "bulk_speed_mps": math.hypot(*run.bulk()), "downwind_length_m": run.downwind_length_m(),
            "files": files, "fingerprint": canonical_sha(files)}


def accepted_runs(root, role, *, test_only=False):
    """Require per-run checks bound to the current exported arrays, not a stale aggregate."""
    all_runs = load_runs(root)
    columns = {}
    selected, bindings = [], {}
    for run in all_runs:
        # Other roles may still be running. Audit cross-role identity for every completed
        # exported run; accept only this role's completed, physically checked runs.
        if not all((run.path / n).is_file() for n in ("column.npy", "flux_x.npy", "flux_y.npy")):
            continue
        col = file_sha(run.path / "column.npy")
        if col in columns and columns[col] != run.info["role"]:
            raise ValueError("identical tracer realization shared across roles")
        columns[col] = run.info["role"]
        if run.info["role"] != role:
            continue
        binding = run_binding(run, test_only=test_only)
        proof_path = run.path / "les_check.json"
        proof = json.loads(proof_path.read_text(encoding="utf-8"))
        if proof.get("schema") != RUN_ACCEPTANCE_SCHEMA or proof.get("pass") is not True or proof.get("run_binding") != binding:
            raise ValueError(f"missing/stale/failed physical run check: {run.path}")
        if bool(proof.get("test_only")) != bool(binding["test_only"]):
            raise ValueError("physical-check fixture eligibility mismatch")
        project = Path(__file__).resolve().parents[2]
        check_sources = {"src/plume_wind/les.py": file_sha(project / "src/plume_wind/les.py"),
                         "scripts/les_check.py": file_sha(project / "scripts/les_check.py")}
        if proof.get("checker_files") != check_sources:
            raise ValueError("physical check was made by a different checker version")
        if not test_only and (not isinstance(proof.get("methanet_binding"), dict)
                              or proof["methanet_binding"].get("md5") != "337c60ebdfbe0577c85f5acbcd9f4082"):
            raise ValueError("production check must bind the original MethaNet reference")
        binding = {**binding, "check_sha256": file_sha(proof_path)}
        selected.append(run)
        bindings[run.info["run_id"]] = {**binding, "path": str(run.path.resolve())}
    if not selected:
        raise ValueError(f"no accepted LES runs for role {role}")
    if not test_only and {r.info["tier"] for r in selected} != {"fine", "wide"}:
        raise ValueError("each production role must include both fine and wide tiers")
    return selected, bindings


def allowed_gsd(run: Run, gsd_list, size: int):
    """Pixel sizes this run can serve: not finer than the LES grid, and the scene must not reach past the
    end of the simulated plume (a plume cut off by the domain edge would look like a real plume end)."""
    reach = run.downwind_length_m()
    return [float(g) for g in gsd_list if g >= run.dx * 0.999 and size * g <= reach]


def _rotation(run: Run, toward_deg: float):
    """2x2 matrix R with R @ (LES vector) = scene vector, turning the run's transport direction to the bearing."""
    e, n = run.bulk()
    a = math.atan2(*bearing_unit(toward_deg)[::-1]) - math.atan2(n, e)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s], [s, c]])


def _coords(run: Run, rot, gsd: float, size: int, src_rc):
    """LES fractional indices (iy, ix) of every scene pixel centre."""
    rows, cols = np.mgrid[0:size, 0:size].astype(np.float64)
    east = (cols - src_rc[1]) * gsd
    north = -(rows - src_rc[0]) * gsd
    x = rot[0, 0] * east + rot[1, 0] * north + run.source[0]  # R^T @ scene
    y = rot[0, 1] * east + rot[1, 1] * north + run.source[1]
    return np.stack([y / run.dx - 0.5, x / run.dx - 0.5])


def _pixel_operator(field_shape, coords, k, rot):
    """Compress quadrature/interpolation into one reusable scene projection."""
    rot = np.eye(2) if rot is None else np.asarray(rot)
    offsets = (np.arange(8, dtype=np.float64) + 0.5) / 8 - 0.5
    dr, dc = np.meshgrid(offsets, offsets, indexing="ij")
    de, dn = dc.ravel() * k, -dr.ravel() * k
    y = coords[0].ravel()[None] + (rot[0, 1] * de + rot[1, 1] * dn)[:, None]
    x = coords[1].ravel()[None] + (rot[0, 0] * de + rot[1, 0] * dn)[:, None]
    ny, nx = field_shape
    valid = (y >= 0) & (y <= ny - 1) & (x >= 0) & (x <= nx - 1)
    iy, ix = np.floor(y).astype(np.int64), np.floor(x).astype(np.int64)
    fy, fx = y - iy, x - ix
    rows = np.broadcast_to(np.arange(coords[0].size), y.shape)
    rr, cc, ww = [], [], []
    for dy, dx, w in ((0, 0, (1 - fy) * (1 - fx)), (0, 1, (1 - fy) * fx),
                      (1, 0, fy * (1 - fx)), (1, 1, fy * fx)):
        good = valid & (iy + dy < ny) & (ix + dx < nx) & (w > 0)
        rr.append(rows[good]); cc.append(((iy + dy) * nx + ix + dx)[good]); ww.append(w[good] / 64.0)
    op = sparse.coo_matrix((np.concatenate(ww), (np.concatenate(rr), np.concatenate(cc))),
                           shape=(coords[0].size, ny * nx)).tocsr()
    op.sum_duplicates()
    return op


def _sample(field, coords, k: float, rot=None, operator=None):
    """8x8 midpoint pixel-area quadrature of the bilinear cell-centre reconstruction.

    The footprint retains its fractional width and scene rotation, including k=2.5
    and 3.25. Interior constants/ramps are exact. The midpoint integration error is
    O(1/8**2) for smooth fields; analytic mass tests bound representative errors.
    This does not claim exact reconstruction of unresolved sub-cell physics.
    """
    f = np.asarray(field, dtype=np.float32)
    op = _pixel_operator(f.shape, coords, k, rot) if operator is None else operator
    return np.asarray(op @ f.ravel()).reshape(coords.shape[1:]).astype(np.float32)


def render(run: Run, t: int, coords, rot, k: float, operator=None):
    """Scene column (kg/m2) and scene-frame flux (east, north) at LES output index t."""
    m = _sample(run.column[t], coords, k, rot, operator)
    fx = _sample(run.flux_x[t], coords, k, rot, operator)
    fy = _sample(run.flux_y[t], coords, k, rot, operator)
    return m, rot[0, 0] * fx + rot[0, 1] * fy, rot[1, 0] * fx + rot[1, 1] * fy


def draw_sequence(run: Run, cfg: dict, rng: np.random.Generator, psf_sigma_px=None, emission_kgph_range=None):
    """One three-frame sequence from one run, or None when the draw shows no visible plume.
    emission_kgph_range overrides the configured (log-uniform) emission range, e.g. (100, 200) for the target regime."""
    s = cfg["sampling"]
    size = int(cfg["grid"]["size"])
    choices = allowed_gsd(run, s["gsd_m"], size)
    if not choices:
        raise ValueError(f"run {run.info['run_id']}: no pixel size in {s['gsd_m']} fits (dx {run.dx} m, reach {run.downwind_length_m():.0f} m)")
    gsd = float(rng.choice(choices))
    speed = math.hypot(*run.bulk())
    cap = s["max_displacement_px"] * gsd / speed
    steps = [max(1, int(round(min(rng.uniform(*s["dt_s"]), cap) / run.dt))) for _ in range(2)]
    if run.frames <= sum(steps):
        raise ValueError(f"run {run.info['run_id']}: only {run.frames} outputs, need more than {sum(steps)}")
    t0 = int(rng.integers(0, run.frames - sum(steps)))
    t_idx = [t0, t0 + steps[0], t0 + steps[0] + steps[1]]
    toward = float(rng.uniform(0, 360))
    emission_kgph = float(math.exp(rng.uniform(*np.log(emission_kgph_range or s["emission_kgph_log"]))))
    scale = emission_kgph / 3600.0 / run.q / PPM_M_TO_KG_M2  # LES kg/m2 -> ppm*m at this emission rate

    e_hat, n_hat = bearing_unit(toward)
    offset = float(cfg["simulation"]["source_offset_fraction"]) * size
    src_rc = (size / 2 + offset * n_hat, size / 2 - offset * e_hat)
    rot = _rotation(run, toward)
    coords = _coords(run, rot, gsd, size, src_rc)
    k = gsd / run.dx
    operator = _pixel_operator(run.column.shape[1:], coords, k, rot)
    psf = float(cfg["simulation"]["psf_sigma_px"]) if psf_sigma_px is None else float(psf_sigma_px)

    clean = np.zeros((3, size, size), dtype=np.float32)
    flow = np.zeros((2, 2, size, size), dtype=np.float32)
    velocity = []
    for j, t in enumerate(t_idx):
        m, fe, fn = render(run, t, coords, rot, k, operator)
        clean[j] = ndimage.gaussian_filter(m * scale, psf, mode="constant")
        if j < 2:
            dt = steps[j] * run.dt
            ok = m > m.max() * 1e-4
            flow[j, 0][ok] = (fe[ok] / m[ok]) * dt / gsd
            flow[j, 1][ok] = -(fn[ok] / m[ok]) * dt / gsd
            ve, vn = [], []
            for tt in range(t, t_idx[j + 1] + 1):
                mm, ee, nn = (m, fe, fn) if tt == t else render(run, tt, coords, rot, k, operator)
                tot = float(mm.sum(dtype=np.float64))
                if tot > 0:
                    ve.append(float(ee.sum(dtype=np.float64)) / tot)
                    vn.append(float(nn.sum(dtype=np.float64)) / tot)
            velocity.append([float(np.mean(ve)), float(np.mean(vn))] if ve else [float("nan"), float("nan")])

    peak = float(np.percentile(clean, 99.9))
    if not (peak > 0 and int((clean[0] > 0.1 * peak).sum()) >= s["min_valid_pixels"] and np.isfinite(velocity).all()):
        return None
    times = [0.0, steps[0] * run.dt, (steps[0] + steps[1]) * run.dt]
    meta = {
        "size": size, "gsd_m": gsd, "wind_speed_mps": float(speed), "wind_toward_deg": toward,
        "dt1_s": times[1], "dt2_s": times[2] - times[1], "frame_times_s": times,
        "emission_kgph": emission_kgph, "emission_mean_kgph": emission_kgph,
        "source_row": float(src_rc[0]), "source_col": float(src_rc[1]), "psf_sigma_px": psf,
        "plume_velocity_east_north_mps": velocity, "plume_height_m": 0.0, "parallax_px": [[0.0, 0.0]] * 3,
        "source_kind": "les_synthetic", "flow_truth": "instantaneous_flux_over_column", "backward_flow_truth": "none",
        "les_run_id": run.info["run_id"], "les_role": run.info["role"], "les_output_index": t_idx,
        "les_dx_m": run.dx, "les_wind_forcing_mps": float(run.info["wind_forcing_mps"]), "les_stability": run.info.get("stability", "unknown"),
        "les_resampling": RESAMPLING,
    }
    return {"clean": clean, "flow": flow, "flow_bw": np.full((2, 2, size, size), np.nan, dtype=np.float32), "meta": meta}


def make_sequence(runs, cfg: dict, seed_seq: np.random.SeedSequence, tries: int = 40, emission_kgph_range=None):
    """Draw from the given runs (one role only) until a visible plume comes out. Returns (sequence, noise seed)."""
    roles = {r.info["role"] for r in runs}
    if len(roles) != 1:
        raise ValueError(f"runs of several roles mixed: {sorted(roles)}")
    draw_seq, noise_seq = seed_seq.spawn(2)
    rng = np.random.default_rng(draw_seq)
    for _ in range(tries):
        out = draw_sequence(runs[int(rng.integers(len(runs)))], cfg, rng, emission_kgph_range=emission_kgph_range)
        if out is not None:
            return out, noise_seq
    raise RuntimeError("could not draw a visible plume from the LES runs")


def add_eval_noise(out: dict, cfg: dict, noise_seq, sigma_ppm_m=None):
    """Same noise model and metadata as the version 2 evaluation data.
    With sigma_ppm_m the noise level is absolute (a sensor property) instead of a fraction of the plume peak,
    so a weak source really is harder to see than a strong one."""
    snr = None if sigma_ppm_m is None else float(np.percentile(out["clean"], 99.9)) / float(sigma_ppm_m)
    noisy, sigma = noise_v2(out["clean"], cfg, np.random.default_rng(noise_seq), snr=snr)
    out["meta"]["noise_mode"] = "relative_to_peak" if sigma_ppm_m is None else "absolute_ppm_m"
    out["meta"].update({"noise_sigma_ppm_m": sigma, "clutter_sigma_ppm_m": 0.0, "snr": float(np.percentile(out["clean"], 99.9)) / sigma})
    return noisy.astype(np.float32)


# ---------------------------------------------------------------- checks of a run

def _line_flux(run: Run, t: int, dist_m: float, half_width_m: float, n: int = 400):
    """Tracer mass crossing, per second, a line perpendicular to the mean transport at dist_m from the source."""
    e, nn = run.bulk()
    s = math.hypot(e, nn)
    d = np.array([e / s, nn / s])
    p = np.array([-d[1], d[0]])
    w = np.linspace(-half_width_m, half_width_m, n)
    x = run.source[0] + dist_m * d[0] + w * p[0]
    y = run.source[1] + dist_m * d[1] + w * p[1]
    c = np.stack([y / run.dx - 0.5, x / run.dx - 0.5])
    fx = ndimage.map_coordinates(np.asarray(run.flux_x[t], dtype=np.float32), c, order=1, mode="constant")
    fy = ndimage.map_coordinates(np.asarray(run.flux_y[t], dtype=np.float32), c, order=1, mode="constant")
    return float(((fx * d[0] + fy * d[1]).sum()) * (w[1] - w[0]))


def residence_time_s(column_kg_m2, source_xy_idx, dx: float, radius_m: float, emission_kgps: float):
    """Mass within radius of the source divided by the emission rate (the quantity the IME method relies on)."""
    ny, nx = column_kg_m2.shape
    yy, xx = np.mgrid[0:ny, 0:nx]
    inside = (xx - source_xy_idx[0]) ** 2 + (yy - source_xy_idx[1]) ** 2 <= (radius_m / dx) ** 2
    return float(np.asarray(column_kg_m2, dtype=np.float64)[inside].sum() * dx * dx / emission_kgps)


def check_run(run: Run, samples: int = 120, tolerance: float = 0.15):
    """Physical sanity of one run. The mass that crosses any line downwind must equal the emission rate on
    average; nothing may sit upwind of the source; the plume must be in a steady state over the stored period."""
    idx = np.unique(np.linspace(0, run.frames - 1, samples).astype(int))
    reach = run.downwind_length_m()
    ny, nx = run.column.shape[1:]
    half = 0.5 * min(nx, ny) * run.dx
    closure = {}
    for frac in (0.1, 0.25, 0.5, 0.75):
        closure[f"{frac:.2f}"] = float(np.mean([_line_flux(run, int(t), frac * reach, half) for t in idx]) / run.q)
    e, n = run.bulk()
    s = math.hypot(e, n)
    yy, xx = np.mgrid[0:ny, 0:nx]
    along = ((xx + 0.5) * run.dx - run.source[0]) * e / s + ((yy + 0.5) * run.dx - run.source[1]) * n / s
    upwind = along < -max(5 * run.dx, 0.02 * reach)
    mass = np.array([float(run.column[int(t)].sum(dtype=np.float64)) for t in idx])
    up = float(np.mean([float(np.asarray(run.column[int(t)], dtype=np.float64)[upwind].sum()) for t in idx]) / mass.mean())
    drift = float(np.polyfit(np.arange(len(mass)), mass, 1)[0] * (len(mass) - 1) / mass.mean())
    src_idx = (run.source[0] / run.dx - 0.5, run.source[1] / run.dx - 0.5)
    tau = float(np.mean([residence_time_s(run.column[int(t)], src_idx, run.dx, 500.0, run.q) for t in idx])) if reach >= 500 else None
    out = {
        "run_id": run.info["run_id"], "role": run.info["role"], "outputs": int(run.frames), "dt_out_s": run.dt, "dx_m": run.dx,
        "wind_forcing_mps": float(run.info["wind_forcing_mps"]), "bulk_speed_mps": float(s), "downwind_length_m": float(reach),
        "flux_over_emission_by_distance_fraction": closure, "upwind_mass_share": up, "mass_drift_over_period": drift,
        "residence_time_500m_s": tau,
    }
    out["pass"] = bool(all(abs(v - 1) <= tolerance for v in closure.values()) and up <= 0.01 and abs(drift) <= 0.25)
    return out
