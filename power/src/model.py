"""Bus-side Wh reference model, interface 1.1.0.

Ideal Sun tracking only. Low-order Sun and spherical point-source Earth eclipse.
This is not an attitude, thermal, cell-voltage or current model. The runner writes
artifacts. simulate exposes offline diagnostics; run_model returns contract keys.
"""
from bisect import bisect_right
from datetime import datetime, timezone
import math

from _interface.errors import InterfaceError
from _interface.power_policy import validate_power_parameters
from _interface.semantics import validate_relations
from .adcs_load import slew_energy_wh

AU_M = 149597870700.0
EARTH_RADIUS_M = 6378137.0


def _require(ok, message):
    if not ok:
        raise InterfaceError("MODEL_INPUT_INVALID", message)


def _number(value, name, lower=0.0, upper=math.inf, positive=False):
    _require(isinstance(value, (int, float)) and not isinstance(value, bool)
             and math.isfinite(value), f"{name} must be a finite number")
    _require(lower <= value <= upper and (not positive or value > 0),
             f"{name} outside permitted range")
    return float(value)


def _battery_parameters(p):
    values = {}
    for name in ("battery_capacity_wh", "charge_efficiency", "discharge_efficiency",
                 "minimum_soc_fraction", "maximum_soc_fraction"):
        default = 1.0 if name == "maximum_soc_fraction" else None
        _require(name in p or default is not None, f"Missing explicit parameter: {name}")
        values[name] = _number(p.get(name, default), name,
            upper=(math.inf if name == "battery_capacity_wh" else 1),
            positive=name in ("battery_capacity_wh", "charge_efficiency", "discharge_efficiency"))
    _require(values["minimum_soc_fraction"] < values["maximum_soc_fraction"], "SOC floor must be below ceiling")
    return values


def integrate_energy(energy_wh, generation_w, load_w, dt_s, parameters):
    """Exact constant-power step; unserved/curtailed energy are bus Wh.

    Energy below the reserve is retained, never silently raised. Discharge stops
    at the reserve; unmet demand is unserved. Direct solar use has no battery loss.
    """
    p = _battery_parameters(parameters)
    cap = p["battery_capacity_wh"]
    floor, ceiling = cap*p["minimum_soc_fraction"], cap*p["maximum_soc_fraction"]
    e = _number(energy_wh, "energy_wh", upper=ceiling + 1e-9)
    seconds = _number(dt_s, "dt_s")
    g = _number(generation_w, "generation_w") * seconds/3600
    load = _number(load_w, "load_w") * seconds/3600
    eta_c, eta_d = p["charge_efficiency"], p["discharge_efficiency"]
    lost_c = lost_d = unserved = curtailed = 0.0
    if g >= load:
        accepted = min(g-load, max(0.0, ceiling-e)/eta_c)
        e += accepted*eta_c
        lost_c = accepted*(1-eta_c)
        curtailed = max(0.0, g-load-accepted)
    else:
        delivered = min(load-g, max(0.0, e-floor)*eta_d)
        e -= delivered/eta_d
        lost_d = delivered*(1/eta_d-1)
        unserved = max(0.0, load-g-delivered)
    return dict(energy_wh=e, generated_wh=g, load_wh=load, unserved_wh=unserved,
                curtailed_wh=curtailed, charge_loss_wh=lost_c, discharge_loss_wh=lost_d)


def solar_vector(epoch_utc, time_s):
    """Low-order JPL Earth Kepler elements in J2000, 1800--2050.

    Sun = minus heliocentric Earth/EM-barycentre. Lunar offset, aberration,
    nutation and relativistic GCRS terms omitted; no certified eclipse timing.
    """
    epoch = datetime.fromisoformat(epoch_utc.replace("Z", "+00:00"))
    jd = (epoch-datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds()/86400+2451545
    t = (jd+time_s/86400-2451545)/36525
    _require(-2 <= t <= 0.5, "Low-order solar model supports epochs 1800--2050 only")
    a = 1.00000261+0.00000562*t
    ecc = 0.01671123-0.00004392*t
    inc = math.radians(-0.00001531-0.01294668*t)
    longitude = 100.46457166+35999.37244981*t
    peri = math.radians(102.93768193+0.32327364*t)
    mean = math.radians((longitude-math.degrees(peri)) % 360)
    eccentric = mean
    for _ in range(8):
        eccentric -= (eccentric-ecc*math.sin(eccentric)-mean)/(1-ecc*math.cos(eccentric))
    x = a*(math.cos(eccentric)-ecc)
    y = a*math.sqrt(1-ecc*ecc)*math.sin(eccentric)
    xe = x*math.cos(peri)-y*math.sin(peri)
    ye = (x*math.sin(peri)+y*math.cos(peri))*math.cos(inc)
    ze = (x*math.sin(peri)+y*math.cos(peri))*math.sin(inc)
    obliquity = math.radians(23.43929111)
    return (-xe*AU_M, -(ye*math.cos(obliquity)-ze*math.sin(obliquity))*AU_M,
            -(ye*math.sin(obliquity)+ze*math.cos(obliquity))*AU_M)


class Ephemeris:
    """Cubic Hermite position from supplied GCRS positions and velocities."""
    def __init__(self, rows, duration_s, max_gap_s):
        self.rows = sorted(rows, key=lambda r: r["time_s"])
        self.times = [r["time_s"] for r in self.rows]
        _require(len(rows) >= 2 and self.times[0] == 0 and self.times[-1] == duration_s,
            "Each mission satellite needs ephemeris covering exactly 0..duration_s; no extrapolation")
        for r in self.rows:
            _require(r["frame"] == "GCRS", "Ephemeris frame must be GCRS")
            for k in ("time_s", "x_m", "y_m", "z_m", "vx_m_s", "vy_m_s", "vz_m_s"):
                _number(r[k], k, lower=-math.inf)
        for a, b in zip(self.times, self.times[1:]):
            _require(0 < b-a <= max_gap_s, "Ephemeris duplicate times or gap exceeds ephemeris_max_gap_s")

    def position(self, t):
        i = min(len(self.rows)-2, max(0, bisect_right(self.times, t)-1))
        a, b = self.rows[i:i+2]
        dt = b["time_s"]-a["time_s"]
        u = (t-a["time_s"])/dt
        _require(0 <= u <= 1, "Ephemeris extrapolation forbidden")
        h00, h10 = 2*u**3-3*u*u+1, u**3-2*u*u+u
        h01, h11 = -2*u**3+3*u*u, u**3-u*u
        p = tuple(h00*a[k+"_m"]+h10*dt*a["v"+k+"_m_s"]+h01*b[k+"_m"]+h11*dt*b["v"+k+"_m_s"]
                  for k in ("x", "y", "z"))
        _require(math.sqrt(sum(v*v for v in p)) > EARTH_RADIUS_M, "Ephemeris intersects spherical Earth")
        return p


def _environment(ephem, epoch, t):
    r, sun = ephem.position(t), solar_vector(epoch, t)
    s = tuple(a-b for a, b in zip(sun, r))
    distance = math.sqrt(sum(x*x for x in s))
    radius = math.sqrt(sum(x*x for x in r))
    cosine = sum(-a*b for a, b in zip(r, s))/(radius*distance)
    separation = math.acos(max(-1.0, min(1.0, cosine)))
    # Negative guard: point Sun behind Earth's apparent spherical disk.
    return separation-math.asin(EARTH_RADIUS_M/radius), distance


POINTING_MODELS = ("none", "zenith_fixed_panel", "single_axis_yaw_frozen_stare")
MANEUVER_ENERGY_MODELS = ("adcs_estimate", "datasheet_scaled", "datasheet_peak")


def _unit(v):
    n = math.sqrt(sum(x*x for x in v))
    return tuple(x/n for x in v)


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def facility_gcrs(lat_deg, lon_deg, epoch_utc, time_s):
    """Spherical-Earth site rotated by the Earth rotation angle (precession/nutation neglected)."""
    epoch = datetime.fromisoformat(epoch_utc.replace("Z", "+00:00"))
    jd = (epoch-datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds()/86400+2451545+time_s/86400
    era = 2*math.pi*((0.7790572732640+1.00273781191135448*(jd-2451545)) % 1.0)
    lat, lon = math.radians(lat_deg), math.radians(lon_deg)+era
    return (EARTH_RADIUS_M*math.cos(lat)*math.cos(lon), EARTH_RADIUS_M*math.cos(lat)*math.sin(lon),
            EARTH_RADIUS_M*math.sin(lat))


def frozen_panel_incidence(u0, u1, sun0, sun1):
    """Component spec: 1-axis drive + yaw steering keeps the panel on the Sun, but the
    drive stops during a stare. The panel (Sun-facing at stare start) then turns with
    the body. Free roll = minimum rotation taking line of sight u0 to u1 (Rodrigues);
    incidence = cos(angle between the rotated panel normal and the current Sun)."""
    axis = _cross(u0, u1)
    sin_a, cos_a = math.sqrt(_dot(axis, axis)), max(-1.0, min(1.0, _dot(u0, u1)))
    n = sun0
    if sin_a > 1e-15:
        k = tuple(x/sin_a for x in axis)
        kxn, kn = _cross(k, n), _dot(k, n)
        n = tuple(n[i]*cos_a+kxn[i]*sin_a+k[i]*kn*(1-cos_a) for i in range(3))
    return max(0.0, _dot(n, sun1))


def pointing_incidence(r_sat, sun):
    """Proposal p.19: while the payload stares at Earth the panel cannot track
    the Sun. Model: panel normal along local zenith (opposite the payload),
    incidence = max(0, cos(zenith, Sun)). The +-30 deg stare tilt is neglected."""
    s = tuple(a-b for a, b in zip(sun, r_sat))
    rn, sn = math.sqrt(sum(x*x for x in r_sat)), math.sqrt(sum(x*x for x in s))
    return max(0.0, sum(a*b for a, b in zip(r_sat, s))/(rn*sn))


def _config(parameters):
    validate_power_parameters(parameters)
    p = dict(parameters)
    p.update(_battery_parameters(p))
    for key in ("panel_area_m2", "panel_efficiency", "panel_degradation_factor", "power_conversion_efficiency",
                "baseline_load_w", "imaging_incremental_w", "initial_soc_fraction"):
        _require(key in p, f"Missing explicit model parameter: {key}; fixture values are not hardware specifications")
    for key in ("panel_area_m2", "baseline_load_w"):
        p[key] = _number(p[key], key)
    for key in ("panel_efficiency", "panel_degradation_factor", "power_conversion_efficiency"):
        p[key] = _number(p[key], key, upper=1)
    _number(p["initial_soc_fraction"], "initial_soc_fraction", upper=p["maximum_soc_fraction"])
    _require(isinstance(p["imaging_incremental_w"], dict), "imaging_incremental_w must be a mode mapping")
    for mode in ("inspection", "quantification"):
        _require(mode in p["imaging_incremental_w"], f"Missing imaging power for {mode}")
        _number(p["imaging_incremental_w"][mode], f"imaging_incremental_w.{mode}")
    for key, default in (("solar_constant_w_m2", 1361), ("integration_step_s", 20),
                         ("eclipse_search_step_s", 10), ("ephemeris_max_gap_s", 120)):
        p[key] = _number(p.get(key, default), key, positive=True)
    for key in ("communication_incremental_w", "initial_acquisition_energy_wh", "initial_acquisition_duration_s"):
        p[key] = _number(p.get(key, 0), key)
    _require(p["initial_acquisition_duration_s"] > 0 or p["initial_acquisition_energy_wh"] == 0,
             "Positive acquisition Wh requires positive duration")
    _require(isinstance(p.get("communication_events", []), list), "communication_events must be a list")
    for event in p.get("communication_events", []):
        _require(isinstance(event, dict) and {"satellite_id", "start_s", "end_s"} <= event.keys(),
                 "Each communication event needs satellite_id, start_s, end_s")
        _require(isinstance(event["satellite_id"], str), "Communication satellite_id must be a string")
    _require(isinstance(p.get("periodic_loads", []), list), "periodic_loads must be a list")
    for event in p.get("periodic_loads", []):
        _require(isinstance(event, dict) and
                 {"name", "category", "power_w", "period_s", "duty_fraction", "phase_fraction"} <= event.keys(),
                 "Periodic loads need name, category, power_w, period_s, duty_fraction, phase_fraction")
        _require(isinstance(event["name"], str) and bool(event["name"]), "Periodic load name must be nonempty")
        _require(event["category"] in ("communication", "auxiliary"), "Unsupported periodic load category")
        _number(event["power_w"], "periodic power_w")
        _number(event["period_s"], "periodic period_s", positive=True)
        duty = _number(event["duty_fraction"], "periodic duty_fraction", upper=1)
        phase = _number(event["phase_fraction"], "periodic phase_fraction", upper=1)
        _require(duty + phase <= 1, "Periodic load phase + duty must not exceed one cycle")
    p["pointing_power_loss_model"] = p.get("pointing_power_loss_model", "none")
    _require(p["pointing_power_loss_model"] in POINTING_MODELS,
             "pointing_power_loss_model must be none, zenith_fixed_panel or single_axis_yaw_frozen_stare")
    p["maneuver_energy_model"] = p.get("maneuver_energy_model", "adcs_estimate")
    # Handoff 2026-11-16: loads switched on before each imaging pass (FOG, detector cooling).
    loads = p.get("pass_auxiliary_loads", [])
    _require(isinstance(loads, list) and all(isinstance(x, dict) and set(x) == {"name", "power_w", "lead_s"}
                                             and isinstance(x["name"], str) for x in loads),
             "pass_auxiliary_loads must be a list of {name, power_w, lead_s}")
    p["pass_auxiliary_loads"] = [dict(x, power_w=_number(x["power_w"], "pass_auxiliary_loads.power_w"),
                                      lead_s=_number(x["lead_s"], "pass_auxiliary_loads.lead_s")) for x in loads]
    p["pass_gap_s"] = _number(p.get("pass_gap_s", 1200.0), "pass_gap_s", positive=True)
    _require(p["maneuver_energy_model"] in MANEUVER_ENERGY_MODELS,
             "maneuver_energy_model must be adcs_estimate, datasheet_scaled or datasheet_peak")
    if "max_bus_load_w" in p:
        _number(p["max_bus_load_w"], "max_bus_load_w", positive=True)
    return p


def _events(request, inputs, p, sat):
    """(start,end,incremental W,kind); slews immediately precede next shot."""
    duration = request["mission"]["duration_s"]
    events = []
    known = {s["satellite_id"] for s in request["mission"]["satellites"]}
    # Concept duty profiles apply independently to every satellite. The final
    # partial block is scaled to preserve the requested mean duty over a finite
    # horizon; these are synthetic load timings, not ground contacts/thermostats.
    for event in p.get("periodic_loads", []):
        period = event["period_s"]
        for cycle in range(math.ceil(duration / period)):
            base = cycle * period
            span = min(period, duration - base)
            start = base + event["phase_fraction"] * span
            end = base + (event["phase_fraction"] + event["duty_fraction"]) * span
            if end > start:
                events.append((start, end, event["power_w"], event["category"]))
    for e in p.get("communication_events", []):
        _require(e["satellite_id"] in known, "Unknown communication satellite")
        start, end = _number(e["start_s"], "communication start"), _number(e["end_s"], "communication end")
        _require(start < end <= duration, "Communication event outside mission")
        if e["satellite_id"] == sat:
            events.append((start, end, p["communication_incremental_w"], "communication"))
    if request["operation"] == "budget":
        return events
    schedule = sorted((r for r in inputs["observation_schedule"] if r["satellite_id"] == sat), key=lambda r: r["start_s"])
    costs = {(r["satellite_id"], r["from_window_id"], r["to_window_id"]): r for r in inputs["maneuver_estimates"]}
    prior = None
    for obs in schedule:
        events.append((obs["start_s"], obs["end_s"], p["imaging_incremental_w"][obs["mode"]], "imaging"))
        if prior is None:
            seconds, wh = p["initial_acquisition_duration_s"], p["initial_acquisition_energy_wh"]
            earliest = 0
        elif prior["window_id"] != obs["window_id"]:
            cost = costs[(sat, prior["window_id"], obs["window_id"])]
            seconds, wh = cost["duration_s"], cost["energy_wh"]
            if p["maneuver_energy_model"] != "adcs_estimate":
                # Component spec: recompute slew Wh from RW-0.06 datasheet peak power.
                wh = slew_energy_wh(seconds, _number(cost.get("peak_torque_nm", 0.0), "peak_torque_nm"),
                                    peak_momentum_nms=_number(cost.get("peak_momentum_nms", 0.0), "peak_momentum_nms"),
                                    model=p["maneuver_energy_model"])
            earliest = prior["end_s"]
        else:
            seconds = wh = 0
            earliest = prior["end_s"]
        _require(seconds > 0 or wh == 0, "Positive maneuver Wh requires positive duration; impulse peaks cannot be verified")
        _require(obs["start_s"]-seconds >= earliest, "Acquisition/maneuver does not fit before observation")
        if seconds > 0:
            events.append((obs["start_s"]-seconds, obs["start_s"], wh*3600/seconds, "maneuver"))
        prior = obs
    if p["pass_auxiliary_loads"] and schedule:
        # A pass = observations whose gaps are <= pass_gap_s. Each load runs from lead_s before the
        # pass's first observation until its last observation ends (on-board scheduler, 2026-11-16).
        passes, first, last = [], schedule[0]["start_s"], schedule[0]["end_s"]
        for obs in schedule[1:]:
            if obs["start_s"]-last > p["pass_gap_s"]:
                passes.append((first, last))
                first = obs["start_s"]
            last = max(last, obs["end_s"])
        passes.append((first, last))
        for first, last in passes:
            for load in p["pass_auxiliary_loads"]:
                if load["power_w"] > 0:
                    events.append((max(0.0, first-load["lead_s"]), last, load["power_w"], "auxiliary"))
    return events


def _stares(request, inputs, sat):
    """(start, end, lat, lon) of each scheduled stare for the frozen-panel model."""
    if request["operation"] == "budget":
        return []
    sites = {f["facility_id"]: f for f in request["mission"].get("facilities", [])}
    out = []
    for obs in inputs["observation_schedule"]:
        if obs["satellite_id"] == sat:
            site = sites.get(obs["facility_id"])
            _require(site is not None, "Frozen-panel model needs facility coordinates for every stare")
            out.append((obs["start_s"], obs["end_s"], site["latitude_deg"], site["longitude_deg"]))
    return out


def _mesh(ephem, epoch, duration, events, p):
    # Split at knots, bounded steps, event edges and eclipse crossings. Both
    # half-steps scanned; very narrow grazing eclipses need a finer search step.
    step = min(p["integration_step_s"], p["eclipse_search_step_s"])
    nodes = {0.0, float(duration), *ephem.times}
    nodes.update(min(duration, k*step) for k in range(1, math.ceil(duration/step)))
    for start, end, _, _ in events:
        nodes.update((start, end))
    ordered, roots = sorted(nodes), []
    for a, b in zip(ordered, ordered[1:]):
        probes = (a, (a+b)/2, b)
        guards = [_environment(ephem, epoch, t)[0] for t in probes]
        for left, right, gl, gr in zip(probes, probes[1:], guards, guards[1:]):
            if gl*gr < 0:
                for _ in range(40):
                    m = (left+right)/2
                    gm = _environment(ephem, epoch, m)[0]
                    if gl*gm <= 0:
                        right = m
                    else:
                        left, gl = m, gm
                    if right-left < 1e-7:
                        break
                roots.append((left+right)/2)
    return sorted(nodes.union(roots))


def simulate(request, inputs):
    """Contractual outputs plus offline-only trace and energy diagnostics."""
    _require(request["operation"] in ("budget", "verify"), "Unsupported operation")
    p = _config(request["parameters"])
    validate_relations(request, inputs)
    duration = _number(request["mission"]["duration_s"], "duration_s", positive=True)
    epoch, cap = request["mission"]["epoch_utc"], p["battery_capacity_wh"]
    power_scale = p["solar_constant_w_m2"]*p["panel_area_m2"]*p["panel_efficiency"]*p["panel_degradation_factor"]*p["power_conversion_efficiency"]
    budget, timeline, trace, diagnostics, violations = [], [], [], {}, []
    for satellite in request["mission"]["satellites"]:
        sat = satellite["satellite_id"]
        ephem = Ephemeris([r for r in inputs["ephemeris"] if r["satellite_id"] == sat], duration, p["ephemeris_max_gap_s"])
        events = _events(request, inputs, p, sat)
        stares = _stares(request, inputs, sat) if p["pointing_power_loss_model"] == "single_axis_yaw_frozen_stare" else []
        stare_start = {}
        mesh = _mesh(ephem, epoch, duration, events, p)
        energy = cap*p["initial_soc_fraction"]
        d = {k: 0.0 for k in ("generated_wh", "load_wh", "unserved_wh", "curtailed_wh", "charge_loss_wh", "discharge_loss_wh",
                               "imaging_wh", "maneuver_wh", "communication_wh", "auxiliary_wh", "baseline_wh", "peak_load_w",
                               "pointing_loss_wh")}
        d.update(initial_energy_wh=energy, minimum_soc_fraction=energy/cap, interval_start_s=0, interval_end_s=duration)
        if energy/cap < p["minimum_soc_fraction"]:
            violations.append(dict(satellite_id=sat, time_s=0, code="INITIAL_SOC_BELOW_MINIMUM", message="Initial SOC below reserve; no initial energy is fabricated."))

        def powers(t):
            guard, distance = _environment(ephem, epoch, t)
            generation = power_scale*(AU_M/distance)**2 if guard >= 0 else 0.0
            loads = {k: 0.0 for k in ("communication", "auxiliary", "imaging", "maneuver")}
            for start, end, watts, kind in events:
                if start <= t < end:
                    loads[kind] += watts
            ideal = generation
            if (p["pointing_power_loss_model"] == "zenith_fixed_panel" and generation > 0
                    and (loads["imaging"] > 0 or loads["maneuver"] > 0)):
                generation *= pointing_incidence(ephem.position(t), solar_vector(epoch, t))
            if p["pointing_power_loss_model"] == "single_axis_yaw_frozen_stare" and generation > 0:
                for start, end, lat, lon in stares:
                    if start <= t < end:
                        if (start, lat, lon) not in stare_start:
                            r0 = ephem.position(start)
                            site0 = facility_gcrs(lat, lon, epoch, start)
                            stare_start[(start, lat, lon)] = (
                                _unit(tuple(a-b for a, b in zip(site0, r0))),
                                _unit(tuple(a-b for a, b in zip(solar_vector(epoch, start), r0))))
                        u0, s0 = stare_start[(start, lat, lon)]
                        r = ephem.position(t)
                        u1 = _unit(tuple(a-b for a, b in zip(facility_gcrs(lat, lon, epoch, t), r)))
                        s1 = _unit(tuple(a-b for a, b in zip(solar_vector(epoch, t), r)))
                        generation *= frozen_panel_incidence(u0, u1, s0, s1)
                        break
            powers.loss = ideal-generation
            return generation, p["baseline_load_w"]+sum(loads.values()), loads, guard >= 0

        def append_output(t):
            gen, load, loads, _ = powers(t)
            if request["operation"] == "budget":
                budget.append(dict(satellite_id=sat, time_s=t, generation_w=gen,
                    baseline_load_w=p["baseline_load_w"]+loads["communication"]+loads["auxiliary"], soc_fraction=energy/cap,
                    usable_energy_wh=max(0.0, energy-cap*p["minimum_soc_fraction"])*p["discharge_efficiency"]))
            else:
                timeline.append(dict(satellite_id=sat, time_s=t, generation_w=gen, load_w=load,
                    soc_fraction=energy/cap, unserved_energy_wh=d["unserved_wh"]))

        append_output(0.0)
        unmet_started = peak_reported = False
        for start, end in zip(mesh, mesh[1:]):
            dt = end-start
            gen, load, loads, illuminated = powers((start+end)/2)
            d["pointing_loss_wh"] += powers.loss*dt/3600
            change = integrate_energy(energy, gen, load, dt, p)
            energy = change["energy_wh"]
            for key in ("generated_wh", "load_wh", "unserved_wh", "curtailed_wh", "charge_loss_wh", "discharge_loss_wh"):
                d[key] += change[key]
            for key, watts in loads.items():
                d[key+"_wh"] += watts*dt/3600
            d["baseline_wh"] += p["baseline_load_w"]*dt/3600
            d["peak_load_w"] = max(d["peak_load_w"], load)
            d["minimum_soc_fraction"] = min(d["minimum_soc_fraction"], energy/cap)
            if change["unserved_wh"] > 1e-10 and not unmet_started:
                violations.append(dict(satellite_id=sat, time_s=end, code="UNSERVED_ENERGY",
                    message=f"Reserve-protected bus demand unserved in [{start:.9f},{end:.9f}) s; first deficit step ends here."))
                unmet_started = True
            if "max_bus_load_w" in p and load > p["max_bus_load_w"] and not peak_reported:
                violations.append(dict(satellite_id=sat, time_s=start, code="BUS_LOAD_LIMIT",
                    message="Segment mean load exceeds assumed max_bus_load_w; transient electrical behaviour unverified."))
                peak_reported = True
            trace.append(dict(satellite_id=sat, time_s=end, interval_start_s=start, dt_s=dt,
                generation_w=gen, load_w=load, soc_fraction=energy/cap, illuminated=illuminated, **change))
            append_output(end)
        d["final_energy_wh"] = energy
        d["energy_balance_residual_wh"] = (d["initial_energy_wh"]+d["generated_wh"]-(d["load_wh"]-d["unserved_wh"])
            -d["curtailed_wh"]-d["charge_loss_wh"]-d["discharge_loss_wh"]-energy)
        diagnostics[sat] = d
    if request["operation"] == "budget":
        outputs = {"energy_budget": budget}
    else:
        outputs = {"power_timeline": timeline, "power_assessment": dict(
            feasible=not violations, requires_replan=bool(violations), violations=violations,
            note=f"Evaluated every mission satellite over [0,{duration:g}] s using full ephemeris. "
            "Feasible means reserve-protected Wh demand was served and any assumed segment bus limit passed. "
            "Timeline unserved_energy_wh is cumulative per satellite. Ideal Sun tracking (incidence 1), low-order Sun, "
            "spherical point-Sun eclipse; actual attitude/panel/self-shadow coupling, current peaks and voltage stability unverified. "
            + ("Additional option pointing_power_loss_model=zenith_fixed_panel: during imaging/maneuver the panel "
               "is taken as zenith-facing (incidence=cos(zenith,Sun)); outside them ideal tracking. "
               if p["pointing_power_loss_model"] == "zenith_fixed_panel" else "")
            + ("Additional option pointing_power_loss_model=single_axis_yaw_frozen_stare: 1-axis drive + yaw "
               "steering tracks the Sun except during stares, when the drive stops and the panel turns with the "
               "body (minimum-rotation free roll toward the site). "
               if p["pointing_power_loss_model"] == "single_axis_yaw_frozen_stare" else "")
            + (f"Maneuver Wh recomputed with maneuver_energy_model={p['maneuver_energy_model']} "
               "from RW-0.06 datasheet peak power. " if p["maneuver_energy_model"] != "adcs_estimate" else "") +
            ("Pass loads before each imaging pass: " + ", ".join(
                f"{x['name']} {x['power_w']:g} W from {x['lead_s']:g} s before the first observation"
                for x in p["pass_auxiliary_loads"]) + ". " if p["pass_auxiliary_loads"] else "") +
            "Maneuver Wh is incremental above baseline, uniformly spread immediately before next observation; "
            "initial acquisition uses explicit parameters (zero if omitted). Component ratings are scenario assumptions.")}
    return dict(outputs=outputs, diagnostics=diagnostics, trace=trace)


def run_model(request, inputs):
    return simulate(request, inputs)["outputs"]
