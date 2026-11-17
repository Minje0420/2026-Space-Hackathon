"""Power by operating segment (500 km, 1-axis drive + yaw steering panel).

Code version of the team's hand calculation "궤도이탈 전력 구간별 계산" (2026-11-15).
All inputs live in config/segment_profile.json so that the "확인 필요" items
(cooling power, downlink length, heater split, bus voltage ...) can be changed
in one place.

Two parts:
  segment_table(cfg, beta)  - one row per segment (1~11), same formulas as the hand calc
  worst_day(cfg, beta)      - 24 h integration at a fixed time step (default 1 s)

Sign convention: positive battery_wh = charge, negative = discharge.
Charge: (generation - load) x hours x charge_eff.  Discharge: (generation - load) x hours / discharge_eff.
Concept-design numbers; not a replacement for src/model.py.
"""
import math

from .season import eclipse_fraction

MU_KM3_S2 = 398600.4418
EARTH_RADIUS_KM = 6378.137


def period_s(altitude_km):
    return 2*math.pi*math.sqrt((EARTH_RADIUS_KM + altitude_km)**3/MU_KM3_S2)


def generation_w(cfg):
    """Panel facing the Sun, end of life, aphelion (the 69.2 W of the hand calc)."""
    g = cfg["generation"]
    if g.get("full_generation_w") is not None:      # handoff 2026-11-16: 0.35 m^2 wings, about 85.8 W
        return float(g["full_generation_w"])
    flux = g["solar_constant_w_m2"]/g["sun_distance_au"]**2
    return flux*g["panel_area_m2"]*g["cell_efficiency"]*g["transfer_efficiency"]*g["degradation_factor"]


def tracking_w(cfg, beta_deg=None):
    """1-axis drive (+Y). With yaw_steering_threshold_deg set, standby yaw steering is off for
    |beta| <= threshold (adcs/docs/SOLAR_ARRAY_TRACKERS.md) and the panel loses cos(beta)."""
    g = cfg["generation"]
    w = generation_w(cfg)*math.cos(math.radians(g["tracking_offset_deg"]))
    limit = g.get("yaw_steering_threshold_deg")
    if limit is not None and beta_deg is not None and abs(beta_deg) <= limit:
        w *= math.cos(math.radians(beta_deg))
    return w


def stare_w(cfg, beta_deg):
    """Drive stopped while staring: x cos(tilt) and, if enabled, x cos(beta)."""
    g = cfg["generation"]
    factor = math.cos(math.radians(g["stare_tilt_deg"]))
    if g.get("stare_uses_cos_beta", True):
        factor *= math.cos(math.radians(beta_deg))
    return generation_w(cfg)*factor


def base_load_w(cfg, eclipse):
    l = cfg["loads_w"]
    return l["adcs"] + l["obc"] + l["s_band_idle"] + (l["heater_eclipse"] if eclipse else l["heater_sunlit"])


def _battery_wh(cfg, net_w, seconds):
    b = cfg["battery"]
    hours = seconds/3600.0
    return net_w*hours*b["charge_efficiency"] if net_w >= 0 else net_w*hours/b["discharge_efficiency"]


def _row(cfg, key, name, seconds, load_w, gen_w, note=""):
    net = gen_w - load_w
    wh = _battery_wh(cfg, net, seconds)
    return {"segment": key, "name": name, "duration_s": seconds, "load_w": load_w, "generation_w": gen_w,
            "net_w": net, "consumed_wh": load_w*seconds/3600.0, "generated_wh": gen_w*seconds/3600.0,
            "battery_wh": wh, "soc_change": wh/cfg["battery"]["capacity_wh"], "note": note}


def event_loads(cfg):
    """Extra load above the base load for every event, in W (shared by table and timeline)."""
    l, e = cfg["loads_w"], cfg["events"]
    return {
        "prep": l["s_band_tx_extra"] + l["detector_precool"],
        "acquisition": l["detector_precool"] + e["acquisition_energy_wh"]/(e["acquisition_s"]/3600.0),
        "inspection": l["payload"] + e["slew_energy_wh"]*e["inspection_targets"]/(e["inspection_s"]/3600.0),
        "quantification": l["payload"] + l["wheel_tracking"],
        "downlink": l["x_band_tx"] + l["s_band_tx_extra"],
        "dump": l["magnetorquer_dump"],
        # handoff 2026-11-16 (on-board scheduler pass): FOG, detector cooling, imaging window average
        "fog": l.get("fog", 0.0),
        "cooling": l["detector_precool"],
        "onboard_imaging": onboard_imaging_w(cfg),
    }


def route_stares(cfg, route=None):
    """Stare lengths [s] of one pass route (2026-11-17: power follows the routes the on-board planner flies).

    events.onboard_pass_routes = [{"name", "stares_s"}, ...] (from run_landfill_ops / route_basilisk results).
    route = a route name -> that route; None -> the most energy-hungry route (worst case for power).
    Without routes, the single assumed list events.onboard_pass_stares_s (40 + 1 + 1 + 1 s); without that, None.
    """
    e = cfg["events"]
    routes = e.get("onboard_pass_routes")
    if routes:
        if route is not None:
            found = [r for r in routes if r["name"] == route]
            if not found:
                raise ValueError(f"unknown pass route {route!r}")
            return list(found[0]["stares_s"])
        return list(max(routes, key=lambda r: route_energy_wh(cfg, r["stares_s"]))["stares_s"])
    if route is not None:
        raise ValueError("pass route given but events.onboard_pass_routes is missing")
    return e.get("onboard_pass_stares_s")


def route_energy_wh(cfg, stares):
    """Payload and wheel energy of one pass route [Wh] = payload x sum of stares + slew Wh x number of targets."""
    _check_stares(cfg, stares)
    return cfg["loads_w"]["payload"]*sum(stares)/3600.0 + cfg["events"]["slew_energy_wh"]*len(stares)


def _check_stares(cfg, stares):
    if not stares or any(not isinstance(x, (int, float)) or x <= 0 for x in stares):
        raise ValueError("pass stares must be positive numbers")
    if sum(stares) > cfg["events"]["pass_sim_s"]:
        raise ValueError("pass stares do not fit in pass_sim_s")


def onboard_imaging_w(cfg, stares=None):
    """Average extra load over the on-board imaging window [W].

    stares: the pass route's stare lengths [s]; default route_stares(cfg) (the worst listed route, team decision
    2026-11-16: 40 s quantification with 3 photos, 1 s one-photo inspection per target)
    = (payload x sum of stares + slew Wh x number of stares) / pass_sim_s.
    Without any route, the handoff average loads_w.onboard_imaging_avg (10 s passes).
    """
    l, e = cfg["loads_w"], cfg["events"]
    if stares is None:
        stares = route_stares(cfg)
    if not stares:
        return l.get("onboard_imaging_avg", 0.0)
    return route_energy_wh(cfg, stares)*3600.0/e["pass_sim_s"]


def segment_table(cfg, beta_deg=0.0):
    o, e, b = cfg["orbit"], cfg["events"], cfg["battery"]
    period = period_s(o["altitude_km"])
    f = eclipse_fraction(o["altitude_km"], beta_deg)
    sunlit_s, eclipse_s = period*(1 - f), period*f
    sun, ecl = base_load_w(cfg, False), base_load_w(cfg, True)
    trk, stare = tracking_w(cfg, beta_deg), stare_w(cfg, beta_deg)
    x = event_loads(cfg)
    rows = [
        _row(cfg, "1", "대기, 일조", sunlit_s, sun, trk, "충전량은 SOC 상한에서 잘림"),
        _row(cfg, "2", "대기, 식", eclipse_s, ecl, 0.0),
        _row(cfg, "3", "통과 준비 (S밴드 송신 + 검출기 냉각)", e["precool_s"], sun + x["prep"], trk),
        _row(cfg, "4", f"신속 관측 (표적 {e['inspection_targets']}곳, 전환 포함)", e["inspection_s"], sun + x["inspection"], stare,
             "패널 구동 정지"),
        _row(cfg, "5", "초기 표적 포착", e["acquisition_s"], sun + x["acquisition"], stare, "패널 구동 정지"),
        _row(cfg, "6", "정량 촬영", e["quantification_s"], sun + x["quantification"], stare, "패널 구동 정지"),
        _row(cfg, "7", "다운링크, 일조", e["downlink_day_s"], sun + x["downlink"], trk),
        _row(cfg, "8", "다운링크, 식", e["downlink_night_s"], ecl + x["downlink"], 0.0),
        _row(cfg, "9", "모멘텀 덤핑, 일조", e["dump_s"], sun + x["dump"], trk),
        _row(cfg, "9e", "모멘텀 덤핑, 식", e["dump_s"], ecl + x["dump"], 0.0),
    ]
    # Whole eclipse with the night downlink, starting full (95 %) -> lowest point of the day.
    rest = max(0.0, eclipse_s - e["downlink_night_s"])
    night = _row(cfg, "8+2", "식 전체 (다운링크 + 나머지 대기)", eclipse_s,
                 ((ecl + x["downlink"])*e["downlink_night_s"] + ecl*rest)/eclipse_s, 0.0)
    night["soc_after_from_full"] = b["soc_max"] + night["soc_change"]
    rows.append(night)
    dl = rows[7]
    dl["discharge_current_a"] = dl["load_w"]/b["discharge_efficiency"]/b["bus_voltage_v"]
    dl["c_rate"] = dl["discharge_current_a"]/(b["capacity_wh"]/b["bus_voltage_v"])
    return {"beta_deg": beta_deg, "period_s": period, "eclipse_fraction": f, "sunlit_s": sunlit_s,
            "eclipse_s": eclipse_s, "generation_full_w": generation_w(cfg), "tracking_w": trk, "stare_w": stare,
            "rows": rows}


def safe_mode(cfg, beta_deg=0.0, offset_deg=None):
    """Segment 10: body-pointing safe mode. Net SOC per orbit and recovery time 30 % -> 95 %."""
    o, b, s = cfg["orbit"], cfg["battery"], cfg["safe_mode"]
    offset = cfg["generation"]["safe_mode_offset_deg"] if offset_deg is None else offset_deg
    period = period_s(o["altitude_km"])
    f = eclipse_fraction(o["altitude_km"], beta_deg)
    gen = generation_w(cfg)*max(0.0, math.cos(math.radians(offset)))
    sun = _battery_wh(cfg, gen - s["load_sunlit_w"], period*(1 - f))
    ecl = _battery_wh(cfg, -(s["load_sunlit_w"] + s["heater_eclipse_extra_w"]), period*f)
    net = sun + ecl
    need = (b["soc_max"] - b["soc_min"])*b["capacity_wh"]
    orbits = need/net if net > 0 else math.inf
    return {"offset_deg": offset, "generation_w": gen, "sunlit_wh": sun, "eclipse_wh": ecl, "net_wh_per_orbit": net,
            "net_soc_per_orbit": net/b["capacity_wh"], "recovery_orbits": orbits,
            "recovery_hours": orbits*period/3600.0}


def safe_mode_break_even_deg(cfg, beta_deg=0.0):
    """Largest Sun offset at which safe mode still gains charge over one orbit."""
    lo, hi = 0.0, 90.0
    for _ in range(60):
        mid = (lo + hi)/2
        if safe_mode(cfg, beta_deg, mid)["net_wh_per_orbit"] > 0:
            lo = mid
        else:
            hi = mid
    return lo


def separation(cfg, generation_avg_w=0.0):
    """Segment 11: just after separation. Hours until SOC falls from start_soc to soc_min."""
    b, s = cfg["battery"], cfg["separation"]
    usable = (s["start_soc"] - b["soc_min"])*b["capacity_wh"]
    drain = max(0.0, s["load_w"] - generation_avg_w)/b["discharge_efficiency"]
    return {"usable_wh": usable, "drain_wh_per_h": drain, "soc_per_h": -drain/b["capacity_wh"],
            "hours": usable/drain if drain > 0 else math.inf}


def _day_events(cfg, period, sunlit_s):
    """(start, end, extra_w, stare) for one day, orbit numbers relative to day start."""
    e, w, x = cfg["events"], cfg["worst_day"], event_loads(cfg)
    out = []
    for p in w["day_passes"]:
        t = p["orbit"]*period + 600.0          # 10 min after the orbit's sunrise
        if p["mode"] == "onboard":
            # FOG on fog_lead_s before the first window, cooling cooling_lead_s before it, then the
            # imaging simulation window (slews + 10 s stares) whose panel output is pass_generation_factor
            # of tracking (sun near the drive axis while pointing at targets; power/src/handoff.py).
            first = t + e["fog_lead_s"]
            sim0 = first - e["sim_lead_s"]
            end = sim0 + e["pass_sim_s"]
            out.append((t, end, x["fog"], False, "fog"))
            out.append((first - e["cooling_lead_s"], end, x["cooling"], False, "cooling"))
            imaging = onboard_imaging_w(cfg, route_stares(cfg, p.get("route"))) if p.get("route") else x["onboard_imaging"]
            out.append((sim0, end, imaging, float(e["pass_generation_factor"]), "onboard_imaging"))
            if e.get("downlink_day_s", 0) > 0:
                out.append((end, end + e["downlink_day_s"], x["downlink"], False, "downlink"))
                end += e["downlink_day_s"]
            if end > p["orbit"]*period + sunlit_s:
                raise ValueError(f"day pass on orbit {p['orbit']} does not fit in sunlight")
            continue
        for name, length, stare in (("prep", e["precool_s"], False), ("acquisition", e["acquisition_s"], True),
                                    (p["mode"], e[f"{p['mode']}_s"], True), ("downlink", e["downlink_day_s"], False)):
            out.append((t, t + length, x[name], stare, name))
            t += length
        if t > p["orbit"]*period + sunlit_s:
            raise ValueError(f"day pass on orbit {p['orbit']} does not fit in sunlight")
    for k in w["night_downlink_orbits"]:
        t = k*period + sunlit_s
        out.append((t, t + e["downlink_night_s"], x["downlink"], False, "downlink_night"))
    t = w["dump_orbit"]*period + 600.0
    out.append((t, t + e["dump_s"], x["dump"], False, "dump"))
    return out


def routes_from_landfill_ops(summary):
    """Pass routes flown in adcs/scripts/run_landfill_ops.py output (summary.json "chain"):
    [{"name": "pass01", "stares_s": [...], "targets": [...], "modes": [...]}, ...]; passes with nothing observed are skipped."""
    out = []
    for k, rep in enumerate(summary.get("chain", [])):
        obs = sorted(rep.get("observed", []), key=lambda o: o["stare_start_s"])
        if obs:
            out.append({"name": f"pass{k+1:02d}", "stares_s": [float(o["stare_s"]) for o in obs],
                        "targets": [o["facility_id"] for o in obs], "modes": [o.get("mode") for o in obs]})
    if not out:
        raise ValueError("no observed pass in the run_landfill_ops summary")
    return out


def route_table(cfg):
    """Energy of every listed pass route (payload + wheel, and the imaging-window average load)."""
    rows = []
    for r in cfg["events"].get("onboard_pass_routes", []):
        s = r["stares_s"]
        rows.append({"name": r["name"], "stares_s": s, "quantification": sum(1 for x in s if x >= 40.0),
                     "inspection": sum(1 for x in s if x < 40.0), "stare_total_s": sum(s),
                     "energy_wh": route_energy_wh(cfg, s), "imaging_avg_w": onboard_imaging_w(cfg, s),
                     "route": r.get("route", "")})
    return rows


def worst_day(cfg, beta_deg=0.0, timeline_every_s=None):
    o, b, w = cfg["orbit"], cfg["battery"], cfg["worst_day"]
    period = period_s(o["altitude_km"])
    f = eclipse_fraction(o["altitude_km"], beta_deg)
    sunlit_s = period*(1 - f)
    dt, day = float(w["time_step_s"]), float(w["duration_s"])
    days = int(w.get("warmup_days", 0)) + 1
    events = []
    for d in range(days):
        shift = d*int(day//period)*period       # whole orbits per day keep the Sun geometry aligned
        events += [(s + shift, e + shift, xw, st, n) for s, e, xw, st, n in _day_events(cfg, period, sunlit_s)]
    events.sort()
    cap, emin, emax = b["capacity_wh"], b["soc_min"]*b["capacity_wh"], b["soc_max"]*b["capacity_wh"]
    energy = b["initial_soc"]*cap
    trk, stare = tracking_w(cfg, beta_deg), stare_w(cfg, beta_deg)
    report_start = (days - 1)*day
    stats = {"min_soc": 1.0, "min_soc_time_s": None, "shortfall_wh": 0.0, "consumed_wh": 0.0,
             "available_wh": 0.0, "curtailed_wh": 0.0, "peak_load_w": 0.0}
    timeline, i, active = [], 0, []
    steps = int(round(days*day/dt))
    for n in range(steps):
        t = n*dt
        mid = t + dt/2
        while i < len(events) and events[i][0] <= mid:
            active.append(events[i]); i += 1
        active = [ev for ev in active if ev[1] > mid]
        sunlit = (mid % period) < sunlit_s
        load = base_load_w(cfg, not sunlit) + sum(ev[2] for ev in active)
        factors = [ev[3] for ev in active if isinstance(ev[3], float)]
        if not sunlit:
            gen = 0.0
        elif factors:
            gen = trk*min(factors)
        else:
            gen = stare if any(ev[3] is True for ev in active) else trk
        net = gen - load
        hours = dt/3600.0
        shortfall = curtailed = 0.0
        if net >= 0:
            add = net*hours*b["charge_efficiency"]
            curtailed = max(0.0, energy + add - emax)/b["charge_efficiency"]
            energy = min(emax, energy + add)
        else:
            take = -net*hours/b["discharge_efficiency"]
            if energy - take < emin:
                shortfall = (emin - (energy - take))*b["discharge_efficiency"]
                energy = emin
            else:
                energy -= take
        if t >= report_start:
            soc = energy/cap
            if soc < stats["min_soc"]:
                stats["min_soc"], stats["min_soc_time_s"] = soc, t + dt - report_start
            stats["shortfall_wh"] += shortfall
            stats["consumed_wh"] += load*hours
            stats["available_wh"] += gen*hours
            stats["curtailed_wh"] += curtailed
            stats["peak_load_w"] = max(stats["peak_load_w"], load)
            if timeline_every_s and n % int(round(timeline_every_s/dt)) == 0:
                timeline.append({"time_s": t - report_start, "sunlit": sunlit, "load_w": load,
                                 "generation_w": gen, "soc": soc,
                                 "events": "+".join(ev[4] for ev in active)})
    stats["mean_load_w"] = stats["consumed_wh"]/(day/3600.0)
    stats.update(beta_deg=beta_deg, eclipse_fraction=f, period_s=period)
    return stats, timeline
