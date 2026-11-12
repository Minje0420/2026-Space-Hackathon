"""Deterministic scheduling under the conservative 1.1.0 model.

Produces future candidate schedules, not flight approval. No file writes.
See docs/IMPLEMENTATION.md for resource, tracking and acquisition assumptions.
"""
from collections import defaultdict
from dataclasses import dataclass
import math

from _interface.errors import InterfaceError
from _interface.semantics import validate_relations
from _interface.validation import validate_artifact


def _require(condition, message):
    if not condition:
        raise InterfaceError("SCHEDULING_PARAMETER_INVALID", message)


def _number(value, name, minimum=0, positive=False):
    _require(isinstance(value, (int, float)) and not isinstance(value, bool)
             and math.isfinite(value), f"{name} must be a finite number")
    _require(value > minimum if positive else value >= minimum,
             f"{name} must be {'>' if positive else '>='} {minimum}")
    return float(value)


@dataclass(frozen=True)
class Candidate:
    window_id: str
    satellite_id: str
    facility_id: str
    start: float
    end: float
    duration: float
    mode: str
    energy: float
    reward: float
    basis: str


@dataclass(frozen=True)
class State:
    # Each path entry is (candidate index, start_s, end_s).
    path: tuple = ()
    mask: int = 0
    finish: float = 0
    energy: float = 0
    reward: float = 0


class Planner:
    def __init__(self, request, inputs):
        self.request, self.inputs = request, inputs
        self.p, self.mission = request["parameters"], request["mission"]
        self.algorithm = self.p.get("algorithm", "transition_aware")
        _require(self.algorithm in {"fixed_order", "greedy", "transition_aware", "exact"},
                 "algorithm must be fixed_order, greedy, transition_aware or exact")
        self.now = _number(self.p.get("replan_time_s", 0), "replan_time_s")
        _require(self.now <= self.mission["duration_s"], "replan_time_s outside mission")
        self.settling = _number(self.p.get("extra_settling_s", 0), "extra_settling_s")
        self.reserve = _number(self.p.get("energy_reserve_wh", 0), "energy_reserve_wh")
        self.cloud_limit = _number(self.p.get("max_cloud_fraction", .5), "max_cloud_fraction")
        _require(self.cloud_limit <= 1, "max_cloud_fraction must be <= 1")
        self.beam_width = self._integer("beam_width", 128, 1, 4096)
        self.node_limit = self._integer("max_search_nodes", 100000, 1, 5000000)
        self.exact_limit = self._integer("exact_max_windows", 9, 1, 10)
        self.transitions = {(r["satellite_id"], r["from_window_id"], r["to_window_id"]): r
                            for r in inputs["maneuver_estimates"]}
        self.tracking = {r["window_id"]: r for r in inputs["tracking_capability"]}
        self.budgets = defaultdict(list)
        for r in inputs["energy_budget"]:
            self.budgets[r["satellite_id"]].append(r)
        self.capacity, self.coverage = {}, {}
        for sat, rows in self.budgets.items():
            # A single envelope: never sum successive samples of stored energy.
            self.capacity[sat] = max(0., min(r["usable_energy_wh"] for r in rows) - self.reserve)
            self.coverage[sat] = (min(r["time_s"] for r in rows), max(r["time_s"] for r in rows))
        self.weights = {"base": 1., "risk": 1., "age": 1., "repair": 5.}
        weights = self.p.get("priority_weights", {})
        _require(isinstance(weights, dict) and set(weights) <= set(self.weights),
                 "priority_weights has unknown fields")
        self.weights.update({k: _number(v, f"priority_weights.{k}") for k, v in weights.items()})
        self.age_scale = _number(self.p.get("age_scale_s", 86400), "age_scale_s", positive=True)
        self.facility_data = self.p.get("facility_priorities", {})
        self.overrides = self.p.get("window_parameters", {})
        _require(isinstance(self.facility_data, dict), "facility_priorities must be an object")
        _require(isinstance(self.overrides, dict), "window_parameters must be an object")
        facilities = {f["facility_id"] for f in self.mission["facilities"]}
        windows = {w["window_id"] for w in inputs["observation_windows"]}
        _require(set(self.facility_data) <= facilities, "Unknown facility_priorities identity")
        _require(set(self.overrides) <= windows, "Unknown window_parameters identity")
        self.failed = self._id_list("failed_window_ids", windows)
        self.unavailable = self._id_list("unavailable_window_ids", windows)
        # Runtime keys are artifact types, not request aliases.
        feedback = inputs.get("power_assessment")
        self.blocked_sats = set()
        satellites = {s["satellite_id"] for s in self.mission["satellites"]}
        if feedback:
            mentioned = {v["satellite_id"] for v in feedback["violations"]}
            _require(mentioned <= satellites, "power_assessment references unknown satellite")
            if feedback["feasible"] is False or feedback["requires_replan"]:
                self.blocked_sats = mentioned or satellites
        self.rejections, self.candidates = {}, defaultdict(list)
        self.search_info = {}
        for w in sorted(inputs["observation_windows"], key=lambda w: w["window_id"]):
            c = self._candidate(w)
            if c is not None:
                self.candidates[c.satellite_id].append(c)

    def _integer(self, name, default, low, high):
        v = _number(self.p.get(name, default), name)
        _require(v.is_integer() and low <= v <= high, f"{name} must be integer {low}..{high}")
        return int(v)

    def _id_list(self, name, allowed):
        value = self.p.get(name, [])
        _require(isinstance(value, list) and all(isinstance(x, str) for x in value), f"{name} must be string list")
        _require(set(value) <= allowed, f"{name} references unknown window")
        return set(value)

    def _priority(self, facility):
        data = self.facility_data.get(facility, {})
        fields = {"base_priority", "risk_score", "last_observed_s", "repair_confirmation"}
        _require(isinstance(data, dict) and set(data) <= fields, f"Invalid priority data for {facility}")
        base = _number(data.get("base_priority", 1), "base_priority")
        risk = _number(data.get("risk_score", 0), "risk_score")
        repair = data.get("repair_confirmation", False)
        _require(isinstance(repair, bool), "repair_confirmation must be boolean")
        age = 0.
        if "last_observed_s" in data:
            last = data["last_observed_s"]
            _require(isinstance(last, (int, float)) and not isinstance(last, bool) and math.isfinite(last),
                     "last_observed_s must be finite (negative pre-epoch values allowed)")
            _require(last <= self.now, "last_observed_s must not be in future at replan_time_s")
            age = (self.now - last) / self.age_scale
        missing = sorted(fields - set(data))
        reward = (self.weights["base"] * base + self.weights["risk"] * risk
                  + self.weights["age"] * age + self.weights["repair"] * repair)
        _require(math.isfinite(reward), "priority reward overflow")
        basis = f"base={base:g},risk={risk:g},age={age:g},repair={repair}"
        if missing:
            basis += "; synthetic_defaults=" + ",".join(missing)
        return reward, basis

    def _candidate(self, w):
        wid, sat = w["window_id"], w["satellite_id"]
        override = self.overrides.get(wid, {})
        _require(isinstance(override, dict) and set(override) <= {
            "mode", "requested_duration_s", "observation_extra_power_w"}, f"Invalid window_parameters.{wid}")
        mode = override.get("mode", self.p.get("observation_mode", "inspection"))
        _require(mode in {"inspection", "quantification"}, "Invalid observation mode")
        duration = _number(override.get("requested_duration_s", self.p.get("requested_duration_s",
                           self.mission["constraints"]["stare_duration_target_s"])),
                           "requested_duration_s", positive=True)
        power = _number(override.get("observation_extra_power_w", self.p.get("observation_extra_power_w", 20.)),
                        "observation_extra_power_w")
        reward, basis = self._priority(w["facility_id"])
        if "observation_extra_power_w" not in override and "observation_extra_power_w" not in self.p:
            basis += "; synthetic_observation_extra_power_w=20"
        if "mode" not in override and "observation_mode" not in self.p:
            basis += "; synthetic_mode=inspection"
        if "requested_duration_s" not in override and "requested_duration_s" not in self.p:
            basis += "; duration_from_mission_target"
        reason = None
        if sat in self.blocked_sats:
            reason = "power_feedback_requires_replan: satellite deferred pending fresh budget and power.verify"
        elif wid in self.failed:
            reason = "failed_window: event known at replanning time"
        elif wid in self.unavailable:
            reason = "unavailable_window: event known at replanning time"
        elif w["end_s"] <= self.now:
            reason = "elapsed_window: only a future candidate suffix is planned"
        elif w["cloud_fraction"] > self.cloud_limit:
            reason = "cloud_limit: available cloud estimate exceeds threshold"
        elif w["off_nadir_max_deg"] > self.mission["constraints"]["off_nadir_max_deg"]:
            reason = "off_nadir_limit"
        elif w["sun_elevation_min_deg"] < self.mission["constraints"]["min_sun_elevation_deg"]:
            reason = "sun_elevation_limit"
        elif wid not in self.tracking:
            reason = "missing_tracking_capability"
        elif duration > self.tracking[wid]["max_tracking_s"]:
            reason = "tracking_duration: requested duration exceeds tracking capability"
        elif max(w["start_s"], self.now) + duration > w["end_s"]:
            reason = "window_duration: full requested duration does not fit"
        elif sat not in self.coverage:
            reason = "missing_energy_budget"
        elif self.coverage[sat][1] - max(w["start_s"], self.now, self.coverage[sat][0]) < duration:
            reason = "energy_budget_coverage: no extrapolation allowed"
        if reason:
            self.rejections[wid] = ("deferred" if sat in self.blocked_sats else "rejected", reason)
            return None
        start = max(w["start_s"], self.now, self.coverage[sat][0])
        end = min(w["end_s"], self.coverage[sat][1])
        if start + duration > end:
            self.rejections[wid] = ("rejected", "energy_budget_coverage: requested duration does not fit")
            return None
        energy = power * duration / 3600.
        _require(math.isfinite(energy), "observation energy overflow")
        return Candidate(wid, sat, w["facility_id"], start, end, duration, mode, energy, reward, basis)

    def extend(self, state, index, candidates):
        c = candidates[index]
        maneuver, gap = 0., 0.
        if state.path:
            previous = candidates[state.path[-1][0]]
            cost = self.transitions.get((c.satellite_id, previous.window_id, c.window_id))
            if cost is None:
                return None, f"missing_maneuver:{previous.window_id}->{c.window_id} (unassessed/infeasible)"
            maneuver, gap = cost["energy_wh"], cost["duration_s"] + self.settling
        start = max(c.start, state.finish + gap)
        # Match the shared validator's strict subtraction check. A rounded sum
        # can otherwise leave a gap one ULP below the supplied maneuver time.
        if state.path and start - state.finish < gap:
            start = math.nextafter(start, math.inf)
        end = start + c.duration
        # Represent the nominal exposure with inward endpoint rounding only.
        # Charge the full nominal duration's energy. Do not silently clip a
        # request to fit tracking/window limits or below the clock resolution.
        if end - start > c.duration:
            end = math.nextafter(end, -math.inf)
        rounding_tolerance = min(4 * max(math.ulp(start), math.ulp(end)),
                                 c.duration * 1e-9, 1e-8)
        if end <= start or c.duration - (end - start) > rounding_tolerance:
            return None, "numerical_resolution: full requested duration cannot be represented safely"
        if end > c.end:
            return None, "window_or_transition_time: no full duration after maneuver and settling"
        energy = state.energy + maneuver + c.energy
        if energy > self.capacity[c.satellite_id]:
            return None, "energy_envelope: total bus extra Wh exceeds minimum sampled usable Wh minus reserve"
        return State(state.path + ((index, start, end),), state.mask | (1 << index),
                     end, energy, state.reward + c.reward), None

    @staticmethod
    def rank(state):
        return (-state.reward, -len(state.path), state.energy, state.finish, state.path)

    def _baseline(self, candidates, empty, algorithm):
        order = list(range(len(candidates)))
        if algorithm == "greedy":
            order.sort(key=lambda i: (-candidates[i].reward, candidates[i].start, candidates[i].window_id))
        state = empty
        for i in order:
            nxt, _ = self.extend(state, i, candidates)
            if nxt is not None:
                state = nxt
        return state

    def solve(self, sat, candidates):
        candidates.sort(key=lambda c: (c.start, c.end, c.window_id))
        empty = State(finish=self.now)
        if self.algorithm in {"fixed_order", "greedy"}:
            self.search_info[sat] = "baseline; optimality_not_claimed"
            return self._baseline(candidates, empty, self.algorithm)
        exact = self.algorithm == "exact"
        _require(not exact or len(candidates) <= self.exact_limit,
                 f"exact supports at most {self.exact_limit} eligible windows per satellite")
        frontier, best, nodes = [empty], empty, 0
        retained_strategy = "beam_search"
        if not exact:
            # Seed the incumbent with feasible baseline schedules under the same
            # constraints. Their two linear passes do not consume beam nodes.
            for strategy in ("fixed_order", "greedy"):
                baseline = self._baseline(candidates, empty, strategy)
                if self.rank(baseline) < self.rank(best):
                    best, retained_strategy = baseline, strategy
        limit_hit = False
        for _depth in range(len(candidates)):
            next_frontier = []
            for state in frontier:
                for i in range(len(candidates)):
                    if state.mask & (1 << i):
                        continue
                    if nodes >= self.node_limit:
                        limit_hit = True
                        break
                    nodes += 1
                    nxt, _ = self.extend(state, i, candidates)
                    if nxt is not None:
                        next_frontier.append(nxt)
                        if self.rank(nxt) < self.rank(best):
                            best = nxt
                            retained_strategy = "beam_search"
                if limit_hit:
                    break
            if limit_hit or not next_frontier:
                break
            next_frontier.sort(key=self.rank)
            frontier = next_frontier if exact else next_frontier[:self.beam_width]
        if exact and limit_hit:
            raise InterfaceError("SCHEDULING_SEARCH_LIMIT", "Exact search node budget exhausted; no optimality claim")
        self.search_info[sat] = ("optimal_within_documented_model" if exact else
                                 "beam_search; optimality_not_claimed") + f"; nodes={nodes}"
        if not exact:
            self.search_info[sat] += ("; baseline_guard=fixed_order,greedy; "
                                      f"retained_strategy={retained_strategy}")
        if limit_hit:
            self.search_info[sat] += "; node_limit_reached"
        return best

    def run(self):
        schedule, selected, contexts = [], {}, {}
        for sat in sorted(self.candidates):
            candidates = self.candidates[sat]
            state = self.solve(sat, candidates)
            contexts[sat] = (candidates, state)
            for index, start, end in state.path:
                c = candidates[index]
                schedule.append({"observation_id": "observation-" + c.window_id,
                                 "satellite_id": sat, "facility_id": c.facility_id,
                                 "window_id": c.window_id, "start_s": start, "end_s": end,
                                 "mode": c.mode, "priority_score": c.reward})
                selected[c.window_id] = c
        decisions = []
        for w in sorted(self.inputs["observation_windows"], key=lambda w: w["window_id"]):
            wid, sat = w["window_id"], w["satellite_id"]
            if wid in selected:
                decision, reason = "selected", ("candidate_requires_power_verify; initial_acquisition_unassessed; "
                    + selected[wid].basis + "; " + self.search_info[sat])
            elif wid in self.rejections:
                decision, reason = self.rejections[wid]
            else:
                candidates, state = contexts[sat]
                index = next(i for i, c in enumerate(candidates) if c.window_id == wid)
                _, failure = self.extend(state, index, candidates)
                missing = [f"{c.window_id}->{wid}" for c in candidates
                           if c.window_id != wid and (sat, c.window_id, wid) not in self.transitions]
                decision = "rejected"
                reason = "not_selected_by_objective_or_search; " + self.search_info[sat]
                if failure:
                    reason += "; append_to_final_schedule=" + failure
                if missing:
                    reason += "; unassessed_incoming_pairs=" + ",".join(missing)
            decisions.append({"window_id": wid, "decision": decision, "reason": reason})
        schedule.sort(key=lambda r: (r["satellite_id"], r["start_s"], r["window_id"]))
        return {"observation_schedule": schedule, "scheduling_decisions": {"decisions": decisions}}


def run_model(request, inputs):
    """Return declared artifacts without mutating inputs or saving files."""
    _require(request.get("schema_version") == "1.1.0", "schema_version must be 1.1.0")
    _require(request.get("module") == "scheduling" and request.get("operation") == "plan",
             "Expected scheduling.plan")
    for name in ("observation_windows", "maneuver_estimates", "tracking_capability", "energy_budget"):
        _require(name in inputs, f"Missing input artifact {name}")
        validate_artifact(inputs[name], name)
    if "power_assessment" in inputs:
        validate_artifact(inputs["power_assessment"], "power_assessment")
    validate_relations(request, inputs)
    outputs = Planner(request, inputs).run()
    validate_relations(request, {**inputs, **outputs})
    return outputs
