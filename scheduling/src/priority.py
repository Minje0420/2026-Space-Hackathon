"""Ground priority score: expected detectable methane emission (team decision 2026-11-16).

    S = Q x D(Q, off-nadir) x P x A        [kg/h]

  Q  emission rate: weighted mean of past satellite detections, weight exp(-age/decay). No record -> prior_q.
  D  detectable fraction: min(1, Q / detection limit). Limit = 100 kg/h at nadir (proposal p.22, 25 m pixel),
     scaled with pixel size 25 m / cos^1.5(off-nadir) (about 31 m at 30 deg, proposal p.23 "30-35 m").
  P  probability it leaks now: (weighted detections + prior_p x prior_weight) / (weighted looks + prior_weight).
     1 while a repair is reported but not yet confirmed (any look then gives a verdict).
  A  observation gap: min(a_max, time since our last look / mean revisit). Never looked at -> a_max.
     mean revisit = number of targets / inspections per day (proposal p.22).

Same arithmetic as adcs/src/priority.py (on-board copy, 2026-11-16) and the team document
"매립지 표적 목록과 우선순위 점수식". Times are mission seconds (negative = before the epoch).

Facility record (parameters.facility_priorities.<facility_id>):
  detections            [[time_s, kg_per_h], ...]  satellite detections (ours and external)
  observations_s        [time_s, ...]              every look, detections included (optional; defaults
                                                   to the detection times when only detections are public)
  last_observed_by_us_s time_s                     our last look (optional)
  repair_pending        bool                       repair reported, not yet confirmed (optional)
  cloudy_looks_s        [time_s, ...]              looks judged cloud-covered by OmniCloudMask (optional,
                                                   kept for the record only: they change neither P nor A)
"""
import math

DEFAULTS = {
    "decay_days": 365.0,           # evidence relevance: landfill plumes persist months-years (Cusworth 2024: 60%)
    "prior_p": 0.52,               # Cusworth et al. 2024: 52% of surveyed US landfills > 100 kg/h
    "prior_weight": 2.0,           # prior counts as two looks (team to confirm)
    "prior_q_kg_h": 100.0,         # no record: detection-limit level
    "detect_limit_nadir_kg_h": 100.0,
    "gsd_nadir_m": 25.0,
    "inspections_per_day": 6.0,    # proposal p.22: 8-10 clear, 4-8 with cloud
    "a_max": 3.0,
    "active_leak_days": 730.0,     # latest look a detection within this -> active leak -> 40 s quantification
}
FIELDS = {"detections", "observations_s", "last_observed_by_us_s", "repair_pending", "cloudy_looks_s"}


def settings(overrides=None, n_targets=1):
    cfg = dict(DEFAULTS)
    overrides = overrides or {}
    unknown = set(overrides) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"priority_settings has unknown fields: {sorted(unknown)}")
    for k, v in overrides.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            raise ValueError(f"priority_settings.{k} must be a positive number")
        cfg[k] = float(v)
    if cfg["prior_p"] > 1:
        raise ValueError("priority_settings.prior_p must be <= 1")
    cfg["revisit_s"] = max(1, n_targets) / cfg["inspections_per_day"] * 86400.0
    return cfg


def gsd_m(off_nadir_deg, cfg):
    c = max(math.cos(math.radians(off_nadir_deg)), 0.2)
    return cfg["gsd_nadir_m"] / c ** 1.5


def detect_limit_kg_h(off_nadir_deg, cfg):
    """Detection limit taken proportional to pixel size (assumption, methane team to confirm)."""
    return cfg["detect_limit_nadir_kg_h"] * gsd_m(off_nadir_deg, cfg) / cfg["gsd_nadir_m"]


def _check(data):
    if not isinstance(data, dict) or set(data) - FIELDS - {"leak_suspected"}:
        raise ValueError("facility record has unknown fields for expected_detectable_emission")
    cloudy = data.get("cloudy_looks_s", [])
    if not isinstance(cloudy, list) or not all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                                and math.isfinite(x) for x in cloudy):
        raise ValueError("cloudy_looks_s must be a list of finite times")
    dets = data.get("detections", [])
    if not isinstance(dets, list) or not all(
            isinstance(d, list) and len(d) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                                        and math.isfinite(x) for x in d) and d[1] >= 0
            for d in dets):
        raise ValueError("detections must be [[time_s, kg_per_h], ...] with kg_per_h >= 0")
    looks = data.get("observations_s", [d[0] for d in dets])
    if not isinstance(looks, list) or not all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                              and math.isfinite(x) for x in looks):
        raise ValueError("observations_s must be a list of finite times")
    if not isinstance(data.get("repair_pending", False), bool):
        raise ValueError("repair_pending must be boolean")
    last = data.get("last_observed_by_us_s")
    if last is not None and (isinstance(last, bool) or not isinstance(last, (int, float)) or not math.isfinite(last)):
        raise ValueError("last_observed_by_us_s must be finite")
    return dets, looks, last


def terms(data, now_s, cfg):
    """Return Q [kg/h], P, A for one facility at mission time now_s."""
    dets, looks, last = _check(data)
    tau = cfg["decay_days"] * 86400.0
    w = [(math.exp(-(now_s - t) / tau), q) for t, q in dets if t <= now_s]
    wsum = sum(x for x, _ in w)
    q = cfg["prior_q_kg_h"] if wsum <= 0 else sum(x * v for x, v in w) / wsum
    if data.get("repair_pending", False):
        p = 1.0
    else:
        looks_w = sum(math.exp(-(now_s - t) / tau) for t in looks if t <= now_s)
        p = (wsum + cfg["prior_p"] * cfg["prior_weight"]) / (looks_w + cfg["prior_weight"])
        p = min(1.0, p)
    if last is None:
        a = cfg["a_max"]
    else:
        if last > now_s:
            raise ValueError("last_observed_by_us_s must not be in the future at replan_time_s")
        a = min(cfg["a_max"], (now_s - last) / cfg["revisit_s"])
    return q, p, a


def observation_mode(data, now_s, cfg):
    """Team decision 2026-11-16: which stare a facility gets.

    quantification (40 s, frames 0/15/30 s + 10 s margin; wind speed for the emission rate) when
      a) a repair was reported and not yet confirmed (the reduction must be measured), or
      b) a leak is going on: the latest look at the facility (any satellite) was a detection,
         no more than active_leak_days ago (default 730 days: landfill plumes typically persist
         for months to years, Cusworth et al. 2024).
    inspection (Korean name since 2026-11-17: 신속 관측; 1 s, one photo: methane concentration only)
    for every other facility.
    Returns (mode, reason).
    """
    dets, looks, _ = _check(data)
    if data.get("repair_pending", False):
        return "quantification", "repair_pending"
    past_dets = [t for t, _ in dets if t <= now_s]
    past_looks = [t for t in looks if t <= now_s] + past_dets
    if past_dets:
        last_det, last_look = max(past_dets), max(past_looks)
        if last_det >= last_look and now_s - last_det <= cfg["active_leak_days"] * 86400.0:
            return "quantification", "active_leak"
    return "inspection", "routine"


def score(data, now_s, cfg, off_nadir_deg=0.0):
    q, p, a = terms(data, now_s, cfg)
    limit = detect_limit_kg_h(off_nadir_deg, cfg)
    d = min(1.0, q / limit)
    s = q * d * p * a
    basis = (f"expected_detectable_emission: Q={q:.1f}kg/h, D={d:.3f}(limit {limit:.0f}kg/h at "
             f"{off_nadir_deg:g}deg), P={p:.3f}, A={a:.3f}" + ("; repair_pending" if data.get("repair_pending") else ""))
    return s, basis


def record_look(data, time_s, detected_kg_h=None):
    """Ground table update after a pass report: one look, a detection or clean; a repair verdict is reached."""
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in data.items()}
    looks = out.get("observations_s", [d[0] for d in out.get("detections", [])])
    out["observations_s"] = list(looks) + [float(time_s)]
    if detected_kg_h is not None:
        out["detections"] = list(out.get("detections", [])) + [[float(time_s), float(detected_kg_h)]]
    out["last_observed_by_us_s"] = float(time_s)
    out["repair_pending"] = False
    return out
