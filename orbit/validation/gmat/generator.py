"""Create auditable GMAT scripts with explicit force and report settings.

The generator does not invoke GMAT and does not imply external validation.
GMAT must actually execute the script and produce all expected reports.
"""
from pathlib import Path
import math

from src.dynamics import Propagator, J2, MU, R_EARTH
from .physics import REPORT_FRAME, comparison_conventions, gcrs_to_gmat_icrf, tai_mod_julian, write_frozen_cip_kernel
from .io import digest


def _quoted(path):
    value = str(Path(path).resolve()).replace("\\", "/")
    if "'" in value or "\n" in value or "\r" in value:
        raise ValueError("GMAT file paths cannot contain quotes or newlines")
    return "'" + value + "'"


def write_gravity_file(path, force_model="j2"):
    """COF: fully normalized C20=-J2/sqrt(5), SI GM and radius header.

    COF POTFIELD header stores SI values; GMAT's harmonic loader converts them
    to km. Explicit zero C21,S21,C22,S22 exclude tesseral terms.
    """
    path = Path(path)
    c20 = -J2 / math.sqrt(5) if force_model == "j2" else 0.0
    path.write_text(
        "COMMENT   1\n"
        "Current orbit WGS84 geometric J2 only; explicitly not JGM2 or EGM2008\n"
        f"POTFIELD  2  0  1 {MU:.14e} {R_EARTH:.14e} 1.00000000000000e+00\n"
        f"RECOEF    2  0   {c20:.14e}\n"
        "END\n", encoding="ascii")
    return path


def generate_script(request, output_dir, *, max_step_s=5.0, report_step_s=5.0,
                    axis_policy="native_earth", gmat_root=None):
    """Return generated file paths and declared conventions, without executing.

    ``request`` is the validated existing orbit request, including mission and
    parameters. Every report has seven columns: ElapsedSecs and six Cartesian
    components in the explicitly created EarthGCRS ICRF-axis coordinate system.
    """
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    script_path = output_dir / "propagate.script"
    gravity_path = output_dir / "orbit_j2.cof"
    if script_path.exists() or gravity_path.exists():
        raise FileExistsError("GMAT generated inputs already exist")
    mission = request["mission"]
    parameters = request.get("parameters", {})
    duration = float(mission["duration_s"])
    if not (math.isfinite(duration) and duration > 0 and math.isfinite(report_step_s)
            and report_step_s > 0 and math.isfinite(max_step_s) and max_step_s > 0):
        raise ValueError("duration and GMAT step sizes must be positive and finite")
    model = parameters.get("force_model", "j2")
    if model not in {"j2", "two_body"}:
        raise ValueError("external comparison supports only j2 and two_body")
    if mission.get("position_frame") != "GCRS":
        raise ValueError("external comparison requires declared GCRS mission")
    if axis_policy not in {"native_earth","frozen_cip"}:
        raise ValueError("axis_policy must be native_earth or frozen_cip")
    prop = Propagator(mission, parameters)
    write_gravity_file(gravity_path, model)
    central_body="FrozenEarth" if axis_policy=="frozen_cip" else "Earth"
    supporting_files=[]
    fixed_axis=None
    lines = ["% Generated external validation input; no tuned initial state or force correction.",
             f"GMAT Earth.Mu = {MU/1e9:.17g};",
             f"GMAT Earth.EquatorialRadius = {R_EARTH/1000:.17g};"]
    if axis_policy=="frozen_cip":
        gmat_root=Path(gmat_root).resolve() if gmat_root is not None else Path(__file__).resolve().parent/"vendor"
        spk=gmat_root/"data"/"planetary_ephem"/"spk"/"DE405AllPlanets.bsp"
        if not spk.is_file():
            raise FileNotFoundError("Frozen-CIP validation requires official GMAT DE405AllPlanets.bsp: "+str(spk))
        kernel=output_dir/"frozen_cip.tf"
        fixed_axis=write_frozen_cip_kernel(kernel,mission["epoch_utc"])
        supporting_files=[{"role":"fixed_axis_kernel","path":str(kernel),"sha256":digest(kernel)},
                          {"role":"Earth_NAIF399_position_kernel","path":str(spk),"sha256":digest(spk)}]
        lines.extend(["Create Planet FrozenEarth;",
                      "GMAT FrozenEarth.CentralBody = Sun;",
                      "GMAT FrozenEarth.NAIFId = 399;",
                      f"GMAT FrozenEarth.Mu = {MU/1e9:.17g};",
                      f"GMAT FrozenEarth.EquatorialRadius = {R_EARTH/1000:.17g};",
                      "GMAT FrozenEarth.Flattening = 0.0033528106647474805;",
                      "GMAT FrozenEarth.PosVelSource = SPICE;",
                      f"GMAT FrozenEarth.OrbitSpiceKernelName = {{{_quoted(spk)}}};",
                      "GMAT FrozenEarth.RotationDataSource = SPICE;",
                      "GMAT FrozenEarth.SpiceFrameId = 'ORBIT_FROZEN_CIP';",
                      f"GMAT FrozenEarth.FrameSpiceKernelName = {{{_quoted(kernel)}}};"])
    lines.extend([f"Create CoordinateSystem {REPORT_FRAME};",
                  f"GMAT {REPORT_FRAME}.Origin = {central_body};",
                  f"GMAT {REPORT_FRAME}.Axes = ICRF;"])
    reports, report_columns, objects, initials = {}, {}, [], {}
    for i, sat in enumerate(mission["satellites"]):
        name, report = f"Probe{i+1}", f"States{i+1}"
        objects.append(name)
        state = gcrs_to_gmat_icrf(prop.initial_state(sat))
        initials[sat["satellite_id"]] = {"gcrs_m_m_s": prop.initial_state(sat).tolist(),
                                         "gmat_icrf_km_km_s": state.tolist()}
        report_path = output_dir / f"states_{i+1}.txt"
        reports[sat["satellite_id"]] = str(report_path)
        columns = [name + ".ElapsedSecs"] + [f"{name}.{REPORT_FRAME}.{c}" for c in ("X", "Y", "Z", "VX", "VY", "VZ")]
        report_columns[sat["satellite_id"]] = columns
        lines.extend([f"Create Spacecraft {name};",
                      f"GMAT {name}.DateFormat = TAIModJulian;",
                      f"GMAT {name}.Epoch = '{tai_mod_julian(mission['epoch_utc'])}';",
                      f"GMAT {name}.CoordinateSystem = {REPORT_FRAME};",
                      f"GMAT {name}.DisplayStateType = Cartesian;"])
        lines.extend(f"GMAT {name}.{c} = {value:.17g};" for c, value in zip(("X", "Y", "Z", "VX", "VY", "VZ"), state))
        lines.extend([f"Create ReportFile {report};",
                      f"GMAT {report}.Filename = {_quoted(report_path)};",
                      f"GMAT {report}.Precision = 17;",
                      f"GMAT {report}.WriteHeaders = true;",
                      f"GMAT {report}.LeftJustify = On;",
                      f"GMAT {report}.ZeroFill = Off;",
                      f"GMAT {report}.ColumnWidth = 28;",
                      f"GMAT {report}.Add = {{{', '.join(columns)}}};"])
    lines.extend(["Create ForceModel Forces;",
                  f"GMAT Forces.CentralBody = {central_body};",
                  "GMAT Forces.Drag = None;",
                  "GMAT Forces.SRP = Off;",
                  "GMAT Forces.RelativisticCorrection = Off;",
                  "GMAT Forces.ErrorControl = RSSStep;"])
    if model == "two_body":
        lines.extend(["GMAT Forces.PrimaryBodies = {};", f"GMAT Forces.PointMasses = {{{central_body}}};"])
    else:
        lines.extend([f"GMAT Forces.PrimaryBodies = {{{central_body}}};",
                      "GMAT Forces.PointMasses = {};",
                      f"GMAT Forces.GravityField.{central_body}.Degree = 2;",
                      f"GMAT Forces.GravityField.{central_body}.Order = 0;",
                      f"GMAT Forces.GravityField.{central_body}.PotentialFile = {_quoted(gravity_path)};",
                      f"GMAT Forces.GravityField.{central_body}.TideModel = 'None';"])
    lines.extend(["Create Propagator Integrator;",
                  "GMAT Integrator.FM = Forces;",
                  "GMAT Integrator.Type = RungeKutta89;",
                  f"GMAT Integrator.InitialStepSize = {min(max_step_s, report_step_s):.17g};",
                  "GMAT Integrator.Accuracy = 1e-12;",
                  "GMAT Integrator.MinStep = 0.000001;",
                  f"GMAT Integrator.MaxStep = {max_step_s:.17g};",
                  "GMAT Integrator.MaxStepAttempts = 100;",
                  "GMAT Integrator.StopIfAccuracyIsViolated = true;",
                  "BeginMissionSequence;"])
    sat_names = ", ".join(objects)
    # One uninterrupted propagation is essential. Restarting the command at
    # every report sample quantizes its initial double-day epoch repeatedly,
    # producing metre-scale clock/state drift over 17,280 restarts in a day.
    # ReportFile subscribers emit actual accepted integrator times. The parser
    # checks monotonicity, horizon and maximum gap, not an invented regular grid.
    lines.append(f"Propagate Integrator({sat_names}) {{{objects[0]}.ElapsedSecs = {duration:.17g}}};")
    script_path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return {
        "script_path": str(script_path), "gravity_path": str(gravity_path),
        "reports": reports, "report_columns": report_columns,
        "report_frame": REPORT_FRAME, "report_units": "km,km/s",
        "report_time": "ElapsedSecs", "report_step_s": max_step_s,
        "report_sampling": "integrator_steps",
        "max_step_s": max_step_s, "integrator": "RungeKutta89", "accuracy": 1e-12,
        "expected_samples": None,
        "initial_states": initials,
        "axis_policy":axis_policy,"central_body":central_body,"fixed_axis":fixed_axis,
        "supporting_files":supporting_files,
        "conventions": comparison_conventions(mission["epoch_utc"], model,axis_policy),
    }
