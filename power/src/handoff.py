"""Generation, SOC and battery current for the scheduling -> power handoff (2026-11-16).

Input: power_timeline_<sat>_<pass>.csv from adcs/scripts/export_schedule_power.py (1 s rows):
  t_s, mode, target, base_w, fog_w, cooling_w, payload_w, wheel_w, total_w, q_w..q_z, sun_body_x..z
  sun_body_* is filled only inside the pass simulation (from 90 s before the first window);
  before that the satellite waits in nadir standby (blank rows).

Panel model (adcs/docs/SOLAR_ARRAY_TRACKERS.md, team decision 2026-11-15):
  wings on body +/-Y, one drive axis = body +Y, normal at drive 0 deg = body -Z, total 0.35 m^2,
  full generation 85.8 W (handoff document). Yaw steering is used in standby only when |beta| > 20 deg.
  For a Sun direction s in body axes:
    drive tracking : best normal in the X-Z plane -> incidence = sqrt(sx^2 + sz^2)
    drive frozen   : normal fixed at the angle it had when the stare began -> incidence = max(0, n0 . s)
    blank rows     : nadir standby -> 1 with yaw steering, cos(beta) without it
All values are concept-design assumptions; this does not replace power.verify.
"""
import csv
import math

FIELDS = ("t_s", "mode", "target", "base_w", "fog_w", "cooling_w", "payload_w", "wheel_w", "total_w")


def read_timeline(path):
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            missing = [k for k in FIELDS if k not in r]
            if missing:
                raise ValueError(f"{path}: missing columns {missing}")
            row = {"t_s": float(r["t_s"]), "mode": r["mode"], "target": r["target"],
                   **{k: float(r[k]) for k in FIELDS[3:]}}
            sun = [r.get(f"sun_body_{a}", "") for a in "xyz"]
            row["sun"] = tuple(float(v) for v in sun) if all(v not in ("", None) for v in sun) else None
            rows.append(row)
    if not rows:
        raise ValueError(f"{path}: no rows")
    return rows


def best_drive_angle(sun):
    """Drive angle phi (about +Y) whose normal (-sin phi, 0, -cos phi) points closest to the Sun."""
    return math.atan2(-sun[0], -sun[2])


def normal(phi):
    return (-math.sin(phi), 0.0, -math.cos(phi))


def incidence(row, phi_frozen, yaw_steering, beta_deg, policy):
    """Return (incidence, drive angle in use)."""
    if row["sun"] is None:
        return (1.0 if yaw_steering else math.cos(math.radians(beta_deg))), None
    s = row["sun"]
    if policy == "frozen_during_stare" and row["mode"] == "stare" and phi_frozen is not None:
        n = normal(phi_frozen)
        return max(0.0, sum(a*b for a, b in zip(n, s))), phi_frozen
    return math.hypot(s[0], s[2]), best_drive_angle(s)


def simulate(rows, *, full_w=85.8, beta_deg=0.0, yaw_threshold_deg=20.0, policy="frozen_during_stare",
             soc0=0.85, capacity_wh=120.0, soc_min=0.30, soc_max=0.95, charge_eff=0.9, discharge_eff=0.9,
             bus_v=28.0, sunlit=None):
    """Integrate one pass. `sunlit(t_s) -> bool` may be given (eclipse check); default all sunlit."""
    if policy not in ("frozen_during_stare", "tracking"):
        raise ValueError("policy must be frozen_during_stare or tracking")
    yaw = abs(beta_deg) > yaw_threshold_deg
    energy = soc0*capacity_wh
    out = {"generated_wh": 0.0, "load_wh": 0.0, "ideal_wh": 0.0, "shortfall_wh": 0.0,
           "min_soc": soc0, "max_discharge_a": 0.0, "max_charge_a": 0.0, "eclipse_s": 0.0,
           "sim_incidence_mean": None}
    phi, prev_mode, sim_inc, trace = None, None, [], []
    for i, r in enumerate(rows):
        dt = rows[i+1]["t_s"]-r["t_s"] if i+1 < len(rows) else 1.0
        if dt <= 0:
            raise ValueError("t_s must increase")
        lit = True if sunlit is None else bool(sunlit(r["t_s"]))
        if r["mode"] == "stare" and prev_mode != "stare" and r["sun"] is not None:
            phi = best_drive_angle(r["sun"])          # drive stops at the angle it had reached
        inc, _ = incidence(r, phi, yaw, beta_deg, policy)
        gen = full_w*inc if lit else 0.0
        if not lit:
            out["eclipse_s"] += dt
        if r["sun"] is not None:
            sim_inc.append(inc)
        load = r["total_w"]
        net = gen-load
        h = dt/3600.0
        if net >= 0:
            energy = min(soc_max*capacity_wh, energy+net*h*charge_eff)
            out["max_charge_a"] = max(out["max_charge_a"], net*charge_eff/bus_v)
        else:
            take = -net*h/discharge_eff
            if energy-take < soc_min*capacity_wh:
                out["shortfall_wh"] += (soc_min*capacity_wh-(energy-take))*discharge_eff
                energy = soc_min*capacity_wh
            else:
                energy -= take
            out["max_discharge_a"] = max(out["max_discharge_a"], -net/discharge_eff/bus_v)
        out["generated_wh"] += gen*h
        out["ideal_wh"] += (full_w if lit else 0.0)*h
        out["load_wh"] += load*h
        out["min_soc"] = min(out["min_soc"], energy/capacity_wh)
        trace.append({"t_s": r["t_s"], "mode": r["mode"], "load_w": load, "generation_w": gen,
                      "incidence": inc, "soc": energy/capacity_wh})
        prev_mode = r["mode"]
    out["end_soc"] = energy/capacity_wh
    out["sim_incidence_mean"] = sum(sim_inc)/len(sim_inc) if sim_inc else None
    out["max_discharge_c"] = out["max_discharge_a"]/(capacity_wh/bus_v)
    out["yaw_steering_standby"] = yaw
    return out, trace


def ephemeris_sunlit(ephemeris_rows, epoch_utc):
    """Build sunlit(t) from GCRS ephemeris rows (one satellite) with the repo's spherical-Earth shadow."""
    from .model import EARTH_RADIUS_M, solar_vector
    pts = sorted((float(r["time_s"]), (float(r["x_m"]), float(r["y_m"]), float(r["z_m"]))) for r in ephemeris_rows)
    times = [p[0] for p in pts]
    import bisect

    def sunlit(t):
        k = min(max(bisect.bisect_left(times, t), 1), len(times)-1)
        (t0, a), (t1, b) = pts[k-1], pts[k]
        f = 0.0 if t1 == t0 else (t-t0)/(t1-t0)
        r = tuple(x+(y-x)*f for x, y in zip(a, b))
        s = solar_vector(epoch_utc, t)
        sn = math.sqrt(sum(x*x for x in s))
        u = tuple(x/sn for x in s)
        along = sum(x*y for x, y in zip(r, u))
        if along >= 0:
            return True
        perp = math.sqrt(max(0.0, sum(x*x for x in r)-along*along))
        return perp > EARTH_RADIUS_M
    return sunlit
