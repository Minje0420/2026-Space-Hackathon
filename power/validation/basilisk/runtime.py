"""Execute an actual Basilisk EPS task graph using prescribed geometry and load.

This module never supplies a generated-power or stored-energy reference to
Basilisk. A Python input adapter supplies only position/velocity, Sun position,
attitude or ideal panel normal, and requested bus loads. The compiled eclipse,
SimpleSolarPanel, SimplePowerSink and SimpleBattery modules calculate their own
outputs in a SimulationBaseClass scheduler. Missing Basilisk raises ImportError;
it is not replaced by a Python model or an import-only success.

The runtime uses Basilisk's finite solar disk eclipse. A point-source request is
explicitly unsupported because the public eclipse module has no solar-radius
setting. Compare finite/point geometry separately from matched-forcing battery
policy calculations; do not label these physical models identical.
"""
from bisect import bisect_right
import csv
import importlib.metadata
import json
import math
from pathlib import Path
import platform


class RuntimeMappingError(ValueError):
    """The requested policy is outside the unmodified Basilisk module scope."""


def _finite(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise RuntimeMappingError(f"{label} must be finite")
    return float(value)


def reserve_mapping(parameters, mapping="reserve_window"):
    """Map nominal battery energies to Basilisk's zero-to-capacity joules.

    The reference initial energy must be inside the active reserve window. An
    initial energy below floor is *not* silently clipped up or represented as a
    negative BSK state; callers report that case not_run as a policy limitation.
    """
    capacity = _finite(parameters["battery_capacity_wh"], "battery_capacity_wh")
    initial = capacity * _finite(parameters["initial_soc_fraction"], "initial_soc_fraction")
    if capacity <= 0:
        raise RuntimeMappingError("Nominal capacity must be positive")
    if mapping == "reserve_window":
        floor = capacity * _finite(parameters["minimum_soc_fraction"], "minimum_soc_fraction")
        ceiling = capacity * _finite(parameters.get("maximum_soc_fraction", 1.0), "maximum_soc_fraction")
    elif mapping == "full_capacity":
        floor, ceiling = 0.0, capacity
        if parameters["minimum_soc_fraction"] != 0 or parameters.get("maximum_soc_fraction", 1) != 1:
            raise RuntimeMappingError("full_capacity comparison requires floor=0 and ceiling=1 explicitly")
    else:
        raise RuntimeMappingError("Unknown battery mapping")
    if not (0 <= floor < ceiling <= capacity):
        raise RuntimeMappingError("Invalid nominal reserve-window bounds")
    if not (floor <= initial <= ceiling):
        raise RuntimeMappingError("Initial energy outside reserve window is not representable by this BSK mapping")
    for key in ("charge_efficiency", "discharge_efficiency"):
        if not math.isclose(_finite(parameters[key], key), 1.0, rel_tol=0, abs_tol=1e-15):
            raise RuntimeMappingError("Unmodified SimpleBattery comparison requires both efficiencies exactly 1")
    return dict(nominal_capacity_wh=capacity, floor_wh=floor, ceiling_wh=ceiling,
                bsk_initial_j=(initial-floor)*3600, bsk_capacity_j=(ceiling-floor)*3600,
                initial_actual_wh=initial, policy=mapping)


class PrescribedEphemeris:
    """Hermite geometry interpolation; no power or battery computations."""
    def __init__(self, rows, satellite_id):
        self.rows = sorted((row for row in rows if row["satellite_id"] == satellite_id), key=lambda r: r["time_s"])
        self.times = [float(row["time_s"]) for row in self.rows]
        if len(self.rows) < 2 or any(b <= a for a, b in zip(self.times, self.times[1:])):
            raise RuntimeMappingError("Need unique increasing ephemeris rows for selected satellite")

    def state(self, time_s):
        if not self.times[0] <= time_s <= self.times[-1]:
            raise RuntimeMappingError("Ephemeris extrapolation is forbidden")
        index = min(len(self.rows)-2, max(0, bisect_right(self.times, time_s)-1))
        first, last = self.rows[index:index+2]
        dt = last["time_s"]-first["time_s"]
        u = (time_s-first["time_s"])/dt
        h = (2*u**3-3*u*u+1, u**3-2*u*u+u, -2*u**3+3*u*u, u**3-u*u)
        dh = ((6*u*u-6*u)/dt, 3*u*u-4*u+1, (-6*u*u+6*u)/dt, 3*u*u-2*u)
        position, velocity = [], []
        for axis in "xyz":
            values = (first[axis+"_m"], dt*first["v"+axis+"_m_s"], last[axis+"_m"], dt*last["v"+axis+"_m_s"])
            position.append(sum(a*b for a, b in zip(h, values)))
            # Differentiate the Hermite polynomial without another interpolator.
            velocity.append(dh[0]*values[0]+dh[1]*values[1]/dt+dh[2]*values[2]+dh[3]*values[3]/dt)
        return position, velocity


def attitude_at(samples, time_s, _times=None):
    """Shortest-arc quaternion SLERP in Hamilton wxyz body-to-GCRS convention."""
    times = _times if _times is not None else [float(row["time_s"]) for row in samples]
    if len(samples) < 2 or not times[0] <= time_s <= times[-1]:
        raise RuntimeMappingError("Attitude samples do not cover requested time")
    index = min(len(samples)-2, max(0, bisect_right(times, time_s)-1))
    a, b = samples[index:index+2]
    qa = [float(a[key]) for key in ("q_w", "q_x", "q_y", "q_z")]
    qb = [float(b[key]) for key in ("q_w", "q_x", "q_y", "q_z")]
    if any(abs(math.sqrt(sum(x*x for x in q))-1) > 1e-6 for q in (qa, qb)):
        raise RuntimeMappingError("Attitude quaternion is not unit length")
    dot = sum(x*y for x, y in zip(qa, qb))
    if dot < 0:
        qb, dot = [-v for v in qb], -dot
    u = (time_s-times[index])/(times[index+1]-times[index])
    if dot > 1-1e-10:
        q = [(1-u)*x+u*y for x, y in zip(qa, qb)]
    else:
        theta = math.acos(max(-1.0, min(1.0, dot)))
        q = [(math.sin((1-u)*theta)*x+math.sin(u*theta)*y)/math.sin(theta) for x, y in zip(qa, qb)]
    norm = math.sqrt(sum(x*x for x in q))
    return [v/norm for v in q]


def _mesh_nanos(context, duration, events):
    if context.get("mesh") is not None:
        values = [float(t) for t in context["mesh"]]
    else:
        step = _finite(context.get("step_s", 10), "step_s")
        if step <= 0:
            raise RuntimeMappingError("step_s must be positive")
        values = [0.0, duration, *(min(duration, k*step) for k in range(1, math.ceil(duration/step)))]
        for start, end, _, _ in events:
            values.extend((start, end))
    nanos = sorted({int(round(t*1e9)) for t in values})
    if not nanos or nanos[0] != 0 or nanos[-1] != int(round(duration*1e9)):
        raise RuntimeMappingError("Runtime mesh must cover exactly zero through the requested duration")
    return nanos


def run_runtime(context, output_dir):
    """Run one satellite; return raw external rows and scheduler evidence.

    Required context: request, inputs, satellite_id, events (incremental load
    start/end/W/category tuples), mesh or step_s. Optional attitude_samples and
    panel_normal_body support a separate prescribed-attitude experiment.
    Geometry is sampled at interval midpoints; BSK SimpleBattery integrates the
    externally calculated current net power for the actual scheduler interval.
    """
    import Basilisk
    from Basilisk.architecture import messaging, sysModel
    from Basilisk.simulation import eclipse, simpleSolarPanel, simplePowerSink, simpleBattery
    from Basilisk.utilities import SimulationBaseClass
    # Sharing Sun geometry is a controlled common forcing, not a power replay.
    from src.model import solar_vector

    request, inputs = context["request"], context["inputs"]
    parameters, mission = request["parameters"], request["mission"]
    satellite_id = context["satellite_id"]
    duration = float(mission["duration_s"])
    if context.get("eclipse_model", "finite_sun") != "finite_sun":
        raise RuntimeMappingError("Basilisk eclipse has a finite fixed solar disk; point_source is not an exact public mode")
    mapped = reserve_mapping(parameters, context.get("battery_mapping", "reserve_window"))
    events = list(context.get("events", []))
    mesh = _mesh_nanos(context, duration, events)
    ephemeris = PrescribedEphemeris(inputs["ephemeris"], satellite_id)
    attitude_mode = context.get("attitude_mode", "ideal")
    if attitude_mode not in ("ideal", "trace"):
        raise RuntimeMappingError("attitude_mode must be ideal or trace")
    if attitude_mode == "trace" and not context.get("attitude_samples"):
        raise RuntimeMappingError("trace experiment needs validated attitude_samples")
    attitude_times = [float(row["time_s"]) for row in context.get("attitude_samples", [])]
    if attitude_mode == "trace" and (len(attitude_times) < 2 or attitude_times[0] > 0
            or attitude_times[-1] < duration
            or any(b <= a for a, b in zip(attitude_times, attitude_times[1:]))):
        raise RuntimeMappingError("Attitude trace needs strictly increasing times covering the full horizon")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    simulation = SimulationBaseClass.SimBaseClass()
    task_name, process_name = "powerExternalTask", "powerExternalProcess"
    process = simulation.CreateNewProcess(process_name)
    task = simulation.CreateNewTask(task_name, mesh[1]-mesh[0])
    process.addTask(task)
    state_message = messaging.SCStatesMsg()
    sun_message = messaging.SpicePlanetStateMsg()
    earth_payload = messaging.SpicePlanetStateMsgPayload()
    earth_payload.PlanetName = "custom"
    earth_payload.PositionVector = [0.0, 0.0, 0.0]
    earth_message = messaging.SpicePlanetStateMsg().write(earth_payload)
    eclipse_module = eclipse.Eclipse()
    eclipse_module.ModelTag = "externalEclipse"
    eclipse_module.rEqCustom = float(context.get("earth_radius_m", 6378137.0))
    eclipse_module.addSpacecraftToModel(state_message)
    eclipse_module.addPlanetToModel(earth_message)
    eclipse_module.sunInMsg.subscribeTo(sun_message)
    panel = simpleSolarPanel.SimpleSolarPanel()
    panel.ModelTag = "externalSolarPanel"
    panel.stateInMsg.subscribeTo(state_message)
    panel.sunInMsg.subscribeTo(sun_message)
    panel.sunEclipseInMsg.subscribeTo(eclipse_module.eclipseOutMsgs[0])
    sink = simplePowerSink.SimplePowerSink()
    sink.ModelTag = "externalBusLoad"
    battery = simpleBattery.SimpleBattery()
    battery.ModelTag = "externalBattery"
    battery.storageCapacity = mapped["bsk_capacity_j"]
    battery.storedCharge_Init = mapped["bsk_initial_j"]
    battery.addPowerNodeToModel(panel.nodePowerOutMsg)
    battery.addPowerNodeToModel(sink.nodePowerOutMsg)
    area = float(parameters["panel_area_m2"])
    # BSK has one efficiency factor. These explicit constant factors are the
    # input scenario's effective coefficient, not a new BSK thermal/EOL model.
    efficiency = (float(parameters["panel_efficiency"])*float(parameters["panel_degradation_factor"])
                  *float(parameters["power_conversion_efficiency"])
                  *float(parameters.get("solar_constant_w_m2", 1361))/1361.0)
    # Reset runs before the driver's first UpdateState. Supply valid panel
    # parameters now; the existing driver still sets the actual tick geometry.
    initial_normal = list(context.get("panel_normal_body", [1.0, 0.0, 0.0])) if attitude_mode == "trace" else [1.0, 0.0, 0.0]
    panel.setPanelParameters(initial_normal, area, efficiency)
    raw_inputs = []

    class GeometryAndLoadDriver(sysModel.SysModel):
        def __init__(self):
            super().__init__()
            self.ModelTag = "prescribedGeometryAndLoadOnly"
            self.index = 0

        def Reset(self, current_nanos):
            self.index = 0

        def UpdateState(self, current_nanos):
            index = self.index
            if index >= len(mesh) or current_nanos != mesh[index]:
                raise RuntimeMappingError("Basilisk task did not execute the requested event mesh")
            sample_time = 0.0 if index == 0 else (mesh[index-1]+mesh[index])/2e9
            position, velocity = ephemeris.state(sample_time)
            sun = solar_vector(mission["epoch_utc"], sample_time)
            sc = messaging.SCStatesMsgPayload()
            sc.r_BN_N, sc.v_BN_N = position, velocity
            if attitude_mode == "ideal":
                direction = [s-r for s, r in zip(sun, position)]
                length = math.sqrt(sum(v*v for v in direction))
                normal = [v/length for v in direction]
                sc.sigma_BN = [0.0, 0.0, 0.0]
            else:
                q = attitude_at(context["attitude_samples"], sample_time, attitude_times)
                if q[0] < 0:
                    q = [-v for v in q]
                # Hamilton body->GCRS active quaternion corresponds to BSK's
                # passive C_BN coordinate rotation with the same EP components.
                sc.sigma_BN = [v/(1+q[0]) for v in q[1:]]
                normal = list(context.get("panel_normal_body", [1.0, 0.0, 0.0]))
            sun_payload = messaging.SpicePlanetStateMsgPayload()
            sun_payload.PositionVector = list(sun)
            state_message.write(sc, current_nanos, self.moduleID)
            sun_message.write(sun_payload, current_nanos, self.moduleID)
            load = float(parameters["baseline_load_w"])
            load += sum(float(power) for start, end, power, _ in events if start <= sample_time < end)
            sink.nodePowerOut = -load
            panel.setPanelParameters(normal, area, efficiency)
            raw_inputs.append(dict(time_s=current_nanos/1e9, sample_time_s=sample_time,
                requested_load_w=load, x_m=position[0], y_m=position[1], z_m=position[2],
                sun_x_m=sun[0], sun_y_m=sun[1], sun_z_m=sun[2],
                sigma_BN_x=sc.sigma_BN[0], sigma_BN_y=sc.sigma_BN[1], sigma_BN_z=sc.sigma_BN[2]))
            # Set the *next* interval while the current task is executing. The
            # scheduler adds TaskPeriod after all modules complete. Do not call
            # updatePeriod(), which re-aligns the next time to a uniform grid.
            if index+1 < len(mesh):
                task.TaskData.TaskPeriod = mesh[index+1]-mesh[index]
            self.index += 1

    driver = GeometryAndLoadDriver()
    simulation.AddModelToTask(task_name, driver, 1000)
    for module, priority in ((eclipse_module, 800), (panel, 700), (sink, 600), (battery, 500)):
        simulation.AddModelToTask(task_name, module, priority)
    recorders = dict(eclipse=eclipse_module.eclipseOutMsgs[0].recorder(),
                     panel=panel.nodePowerOutMsg.recorder(), sink=sink.nodePowerOutMsg.recorder(),
                     battery=battery.batPowerOutMsg.recorder())
    for index, recorder in enumerate(recorders.values()):
        simulation.AddModelToTask(task_name, recorder, 100-index)
    simulation.InitializeSimulation()
    simulation.ConfigureStopTime(mesh[-1])
    simulation.ExecuteSimulation()
    times = [int(v) for v in recorders["battery"].times()]
    if times != mesh or len(raw_inputs) != len(mesh):
        raise RuntimeMappingError("Runtime recorder times do not match requested mesh")
    rows, previous_j = [], mapped["bsk_initial_j"]
    cumulative_unserved = cumulative_curtailed = 0.0
    for index, time_ns in enumerate(times):
        dt = 0.0 if index == 0 else (time_ns-times[index-1])/1e9
        generation = float(recorders["panel"].netPower[index])
        load = -float(recorders["sink"].netPower[index])
        stored_j = float(recorders["battery"].storageLevel[index])
        net = float(recorders["battery"].currentNetPower[index])
        raw_change = net*dt
        # Accounting residual comes from actual module outputs. It diagnoses
        # rejected energy; it never replaces the SimpleBattery state.
        residual = (previous_j+raw_change-stored_j)/3600
        curtailed = max(0.0, residual)
        unserved = max(0.0, -residual)
        cumulative_unserved += unserved
        cumulative_curtailed += curtailed
        actual_wh = stored_j/3600+mapped["floor_wh"]
        row = dict(satellite_id=satellite_id, time_s=time_ns/1e9,
            interval_start_s=(time_ns/1e9-dt), dt_s=dt,
            sample_time_s=raw_inputs[index]["sample_time_s"],
            forcing_time_s=raw_inputs[index]["sample_time_s"], generation_w=generation,
            load_w=load, net_power_w=net, bsk_storage_j=stored_j,
            raw_storage_j=stored_j, raw_capacity_j=mapped["bsk_capacity_j"],
            energy_wh=actual_wh, soc_fraction=actual_wh/mapped["nominal_capacity_wh"],
            shadow_factor=float(recorders["eclipse"].shadowFactor[index]),
            generated_wh=generation*dt/3600, load_wh=load*dt/3600,
            unserved_wh=unserved, curtailed_wh=curtailed,
            unserved_energy_wh=cumulative_unserved, curtailed_energy_wh=cumulative_curtailed,
            charge_loss_wh=0.0, discharge_loss_wh=0.0)
        rows.append(row)
        previous_j = stored_j
    for filename, data in (("basilisk_raw_outputs.csv", rows), ("basilisk_geometry_load_inputs.csv", raw_inputs)):
        with (output_dir/filename).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(data[0]))
            writer.writeheader()
            writer.writerows(data)
    try:
        wheel_version = importlib.metadata.version("bsk")
    except importlib.metadata.PackageNotFoundError:
        wheel_version = "unknown"
    versions = dict(python=platform.python_version(),
                    basilisk=str(getattr(Basilisk, "__version__", wheel_version)), bsk_distribution=wheel_version)
    evidence = dict(engine="Basilisk SimulationBaseClass", full_runtime_executed=True,
        module_classes=[type(m).__module__+"."+type(m).__name__ for m in (eclipse_module, panel, sink, battery)],
        module_update_counts={m.ModelTag:int(m.CallCounts) for m in (driver, eclipse_module, panel, sink, battery)},
        scheduler_ticks=len(times), simulation_start_ns=times[0], simulation_end_ns=times[-1],
        geometry_source="Prescribed ephemeris Hermite positions and common low-order Sun vectors; no orbit certification",
        power_source="Compiled SimpleSolarPanel output, subscribed to compiled Eclipse output",
        storage_source="Compiled SimpleBattery storageLevel output; no reference-state replay",
        input_sampling="Interval midpoint geometry and requested loads; external module clocks are interval endpoints",
        eclipse_model="Unmodified Basilisk finite solar disk; custom spherical Earth radius",
        configured_earth_radius_m=float(context.get("earth_radius_m", 6378137.0)),
        configured_panel_area_m2=area, configured_effective_panel_efficiency=efficiency,
        battery_mapping=mapped, attitude_mode=attitude_mode,
        attitude_input_scope=("Ideal instantaneous panel normal aligned with the prescribed Sun" if attitude_mode == "ideal"
            else "Prescribed body-to-GCRS Hamilton quaternion SLERP; no ADCS controller or attitude dynamics validation"),
        efficiency_scope="Charge/discharge exactly one; panel coefficient folds declared constant PV/degradation/bus factors",
        raw_artifacts=["basilisk_raw_outputs.csv", "basilisk_geometry_load_inputs.csv"])
    (output_dir/"basilisk_runtime_evidence.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    return dict(rows=rows, tool_versions=versions, runtime_evidence=evidence)
