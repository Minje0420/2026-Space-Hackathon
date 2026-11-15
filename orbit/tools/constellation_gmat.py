"""New-run GMAT experiments; frozen predecessor physics is imported from this copy only.

Native ReportFile states serve access/control experiments. CCSDS-OEM output at a
fixed cadence serves long coasts without restarting integration for output.
"""
from pathlib import Path
from copy import deepcopy
import argparse
import gzip
import hashlib
import json
import math
import os
import re
import sys
import time


def configure_environment(root):
    root = Path(root).resolve()
    for key, relative in {'PYTHONPYCACHEPREFIX': 'cache/pycache', 'NUMBA_CACHE_DIR': 'cache/numba',
                          'MPLCONFIGDIR': 'control/mpl', 'XDG_CACHE_HOME': 'cache/user',
                          'XDG_CONFIG_HOME': 'control/user_config', 'TMPDIR': 'tmp', 'TMP': 'tmp',
                          'TEMP': 'tmp'}.items():
        (root / relative).mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(root / relative)
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    os.environ['PYTHONNOUSERSITE'] = '1'
    for key in ['OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS']:
        os.environ[key] = '1'


if '--root' in sys.argv:
    configure_environment(sys.argv[sys.argv.index('--root') + 1])

import numpy as np
from astropy.time import Time, TimeDelta
from scipy.interpolate import BarycentricInterpolator

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
sys.path.insert(0, str(ORBIT / 'tools'))
from proposal_gmat_forces import generate_full_force_script, run_generated, sha256, save_json, tai_mod_julian

MU = 3.986004415e14
G0 = 9.80665
DAY = 86400.0


def canonical(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def verify_gates(root):
    root = Path(root).resolve()
    if root.name != '20261115_orbit_constellation_search':
        raise ValueError('Only the authorized new experiment root may be written')
    for name in ['CONSTELLATION_DEFINITIONS', 'UPKEEP_METHOD']:
        path = root / 'control' / (name + '.json')
        expected = (path.with_suffix('.sha256')).read_text().split()[0]
        if sha256(path) != expected:
            raise ValueError('Frozen definition hash mismatch: ' + name)
    unit = json.loads((root / 'control/unit_tests_initial.json').read_text())
    anchors = json.loads((root / 'regression/ANCHORS_PASSED.json').read_text())
    if unit['exit_code'] != 0 or unit['tests'] != 90 or not anchors['passed']:
        raise ValueError('Initial90 tests and regression anchors must pass')
    return root


def state_diagnostics(states):
    y = np.asarray(states, dtype=float)
    radius = np.linalg.norm(y[..., :3], axis=-1)
    a = 1.0 / (2.0 / radius - np.sum(y[..., 3:] ** 2, axis=-1) / MU)
    h = np.cross(y[..., :3], y[..., 3:])
    node = np.rad2deg(np.arctan2(h[..., 0], -h[..., 1])) % 360.0
    return a, node


def angle_error_deg(actual, desired):
    return (np.asarray(actual) - np.asarray(desired) + 180.0) % 360.0 - 180.0


def plane_velocity_correction(state, desired_node_deg):
    """Closest plane through current r with selected node; use near latitude extremum.

    Energy and radial velocity are preserved. This is an explicit direct plane
    correction, not an optimized differential-precession station-keeping law.
    """
    state = np.asarray(state, float)
    r, v = state[:3], state[3:]
    rh = r / np.linalg.norm(r)
    omega = math.radians(float(desired_node_deg))
    node = np.array([math.cos(omega), math.sin(omega), 0.0])
    hnew = np.cross(node, r)
    if np.linalg.norm(hnew) < 1e-4 * np.linalg.norm(r):
        raise ValueError('Plane correction ill-conditioned near equatorial node; wait for latitude extremum')
    hnew /= np.linalg.norm(hnew)
    hold = np.cross(r, v)
    if np.dot(hnew, hold) < 0:
        hnew = -hnew
    radial = float(np.dot(v, rh))
    transverse = math.sqrt(max(0.0, float(np.dot(v, v)) - radial ** 2))
    new_v = radial * rh + transverse * np.cross(hnew, rh)
    return new_v - v


def energy_velocity_correction(state, delta_mean_a_m):
    state = np.asarray(state, float)
    a, _ = state_diagnostics(state)
    desired = float(a) + float(delta_mean_a_m)
    radius = np.linalg.norm(state[:3])
    new_speed2 = MU * (2.0 / radius - 1.0 / desired)
    if desired <= 0 or new_speed2 <= 0:
        raise ValueError('Invalid energy correction')
    return state[3:] * (math.sqrt(new_speed2) / np.linalg.norm(state[3:]) - 1.0)


def propellant_budget(delta_v_year_m_s, initial_wet_mass_kg=50.0, years=5.0):
    if not math.isfinite(delta_v_year_m_s) or delta_v_year_m_s < 0:
        raise ValueError('Nonnegative finite delta-v required')
    return {str(isp): initial_wet_mass_kg * -math.expm1(-years * delta_v_year_m_s / (G0 * isp))
            for isp in [60, 220, 1000]}


def add_elapsed_epoch(epoch_utc, seconds):
    epoch = Time(epoch_utc, scale='utc') + TimeDelta(float(seconds), format='sec')
    epoch.precision = 9
    return epoch.utc.isot + 'Z'


def _quote(path):
    value = Path(path).resolve().as_posix()
    if any(c in value for c in ["'", '\n', '\r']):
        raise ValueError('Unsafe GMAT path')
    return "'" + value + "'"


def generate_case(mission, initial_states, output_dir, gmat_root, *, area_m2=.25, flux_sfu=150,
                  output_mode='native', output_step_s=300, impulses_m_s=None,
                  stop_mode='duration', event_satellite=None, drag_enabled=True,
                  accuracy=1e-12, max_step_s=30, parent=None):
    """Extend generated inputs only; never edit the frozen generator or force law."""
    if output_mode not in ['native', 'oem', 'dual']:
        raise ValueError('Unknown output mode')
    if stop_mode not in ['duration', 'reentry', 'z_extremum']:
        raise ValueError('Unknown stop mode')
    sats = mission['satellites']
    if stop_mode == 'reentry' and len(sats) != 1:
        raise ValueError('Each reentry coast must propagate one satellite to its own terminal event')
    names = {s['satellite_id']: 'Probe' + str(i) for i, s in enumerate(sats, 1)}
    impulses_m_s = impulses_m_s or {}
    for sid, vector in impulses_m_s.items():
        value = np.asarray(vector, float)
        if sid not in names or value.shape != (3,) or not np.all(np.isfinite(value)) or np.linalg.norm(value) > 1000:
            raise ValueError('Invalid GCRS impulse in m/s')
    output_dir = Path(output_dir).resolve()
    meta = generate_full_force_script(mission, initial_states, output_dir, gmat_root,
                                      drag_area_m2=area_m2, solar_flux=flux_sfu,
                                      max_step_s=max_step_s, drag_enabled=drag_enabled, accuracy=accuracy)
    script = Path(meta['script_path'])
    text = script.read_text()
    resources, commands, oem_reports, terminal_reports, terminal_commands = [], [], {}, {}, []
    native_reports = deepcopy(meta['reports'])
    native_columns = deepcopy(meta['report_columns'])
    for i, sat in enumerate(sats, 1):
        sid, probe, report = sat['satellite_id'], 'Probe' + str(i), 'States' + str(i)
        terminal = 'Terminal' + str(i)
        terminal_path = output_dir / ('terminal_' + str(i) + '.txt')
        terminal_columns = meta['report_columns'][sid] + [probe + '.Earth.Altitude', probe + '.TotalMass']
        terminal_reports[sid] = {'path': str(terminal_path), 'columns': terminal_columns}
        resources += [f'Create ReportFile {terminal};', f'GMAT {terminal}.Filename = {_quote(terminal_path)};',
                      f'GMAT {terminal}.WriteReport = false;', f'GMAT {terminal}.WriteHeaders = true;',
                      f'GMAT {terminal}.Precision = 17;', f'GMAT {terminal}.ColumnWidth = 28;']
        terminal_commands.append(f"Report {terminal} {' '.join(terminal_columns)};")
        native_columns[sid].append(probe + '.TotalMass')
        pattern = rf'^GMAT {report}\.Add = .*;$'
        replacement = f"GMAT {report}.Add = {{{', '.join(native_columns[sid])}}};"
        text, count = re.subn(pattern, replacement, text, flags=re.M)
        if count != 1:
            raise ValueError('Frozen report layout unexpectedly changed')
        if output_mode in ['oem', 'dual']:
            filename = output_dir / ('states_' + str(i) + '.oem')
            oem_reports[sid] = str(filename)
            eph = 'OEM' + str(i)
            resources += [f'Create EphemerisFile {eph};', f'GMAT {eph}.Spacecraft = {probe};',
                          f'GMAT {eph}.Filename = {_quote(filename)};', f"GMAT {eph}.FileFormat = 'CCSDS-OEM';",
                          f'GMAT {eph}.CoordinateSystem = EarthGCRS;', f'GMAT {eph}.EpochFormat = UTCGregorian;',
                          f'GMAT {eph}.InitialEpoch = InitialSpacecraftEpoch;',
                          f'GMAT {eph}.FinalEpoch = FinalSpacecraftEpoch;',
                          f'GMAT {eph}.StepSize = {float(output_step_s):.17g};',
                          f'GMAT {eph}.Interpolator = Lagrange;', f'GMAT {eph}.InterpolationOrder = 7;',
                          f'GMAT {eph}.WriteEphemeris = true;']
            if output_mode == 'oem':
                resources.append(f'GMAT {report}.WriteReport = false;')
        if sid in impulses_m_s:
            burn = 'Kick' + str(i)
            reference = 'FrameTarget' + str(i)
            desired = np.asarray(initial_states[sid], float).copy()
            desired[3:] += np.asarray(impulses_m_s[sid], float)
            # The R2026a configured-ICRF burn path calls ToBaseSystem, whereas
            # spacecraft state storage is MJ2000Eq. Use the documented local
            # MJ2000Eq path and GMAT's own state converter, never a fitted matrix.
            # This unpropagated object is a coordinate reference, not a satellite
            # in the constellation or any access/force integration.
            resources += [f'Create Spacecraft {reference};', f'GMAT {reference}.DateFormat = TAIModJulian;',
                          f"GMAT {reference}.Epoch = '{tai_mod_julian(mission['epoch_utc'])}';",
                          f'GMAT {reference}.CoordinateSystem = EarthGCRS;',
                          f'GMAT {reference}.DisplayStateType = Cartesian;']
            resources += [f'GMAT {reference}.{c} = {x/1000.:.17g};'
                          for c, x in zip(['X', 'Y', 'Z', 'VX', 'VY', 'VZ'], desired)]
            resources += [f'Create ImpulsiveBurn {burn};', f'GMAT {burn}.CoordinateSystem = Local;',
                          f'GMAT {burn}.Origin = Earth;', f'GMAT {burn}.Axes = MJ2000Eq;',
                          f'GMAT {burn}.DecrementMass = false;']
            commands += [f'GMAT {burn}.Element{j} = {reference}.EarthMJ2000Eq.{c} - {probe}.EarthMJ2000Eq.{c};'
                         for j, c in enumerate(['VX', 'VY', 'VZ'], 1)]
            commands.append(f'Maneuver {burn}({probe});')
    if text.count('BeginMissionSequence;') != 1:
        raise ValueError('Unexpected mission-sequence layout')
    text = text.replace('BeginMissionSequence;', '\n'.join(resources) + '\nBeginMissionSequence;\n' + '\n'.join(commands))
    duration = float(mission['duration_s'])
    conditions = [f'Probe1.ElapsedSecs = {duration:.17g}']
    if stop_mode == 'reentry':
        conditions.append('Probe1.Earth.Altitude = 120')
    elif stop_mode == 'z_extremum':
        if event_satellite not in names:
            raise ValueError('A valid event satellite is required')
        conditions.append(names[event_satellite] + '.EarthGCRS.VZ = 0')
    text, count = re.subn(r'^Propagate Integrator\(.*\) \{.*\};$',
                         f"Propagate Integrator({', '.join(names.values())}) {{{', '.join(conditions)}}};", text, flags=re.M)
    if count != 1:
        raise ValueError('Unexpected frozen propagate-command layout')
    text += '\n' + '\n'.join(terminal_commands) + '\n'
    script.write_text(text, encoding='ascii')
    meta.update(experiment_schema_version='1.0', output_mode=output_mode,
                native_reports=native_reports, native_columns=native_columns, oem_reports=oem_reports,
                terminal_reports=terminal_reports,
                output_step_s=float(output_step_s), stop_mode=stop_mode, event_satellite=event_satellite,
                impulses_gcrs_m_s={k: list(map(float, v)) for k, v in impulses_m_s.items()},
                impulse_command_axes='Local MJ2000Eq with GMAT native conversion from desired Earth-ICRF post-burn state; no fitted correction',
                parent=parent, source_sha256=sha256(__file__), frozen_generator_sha256=sha256(ORBIT / 'tools/proposal_gmat_forces.py'),
                expected_post_burn_states={sid: list(np.asarray(y) + np.r_[np.zeros(3), impulses_m_s.get(sid, [0., 0., 0.])])
                                           for sid, y in initial_states.items()})
    meta['force_model']['station_keeping'] = bool(impulses_m_s)
    meta['force_model']['mass_accounting'] = 'constant50kg; DecrementMass=false; ideal fuel budgets are separate'
    save_json(output_dir / 'configuration.json', meta)
    return meta


def _read_text(path):
    path = Path(path)
    if path.exists():
        return path.read_text(encoding='utf-8-sig')
    zipped = path.with_suffix(path.suffix + '.gz')
    with gzip.open(zipped, 'rt', encoding='utf-8-sig') as stream:
        return stream.read()


def generate_lifetime_case(mission, initial_states, output_dir, gmat_root, *, output_mode='daily_terminal',
                           stop_mode='reentry', native_dense_days=365, **configuration):
    """No-thrust native integration with daily explicit records and exact120km stop.

    The first year retains native<=30s states for optional engineering/access
    analysis. After that the daily records are lifetime evidence, never a
    geometric interpolation trajectory. Output checkpoints keep all forces and
    states in one GMAT process and do not impose a one-day integration step.
    """
    if len(mission['satellites']) != 1 or stop_mode != 'reentry' or configuration.get('impulses_m_s'):
        raise ValueError('A lifetime run is one independently stopping unthrusted satellite')
    meta = generate_case(mission, initial_states, output_dir, gmat_root, output_mode='native',
                         stop_mode='reentry', **configuration)
    path = Path(meta['script_path'])
    text = path.read_text()
    duration = float(mission['duration_s'])
    dense_limit = min(float(native_dense_days) * DAY, duration)
    sid = mission['satellites'][0]['satellite_id']
    daily_path = Path(output_dir) / 'lifetime_daily.txt'
    columns = meta['terminal_reports'][sid]['columns']
    resources = ['Create Variable CoastContinue CoastInterval CoastRemaining;',
                 'Create ReportFile LifetimeDaily;', f'GMAT LifetimeDaily.Filename = {_quote(daily_path)};',
                 'GMAT LifetimeDaily.WriteReport = false;', 'GMAT LifetimeDaily.WriteHeaders = true;',
                 'GMAT LifetimeDaily.Precision = 17;', 'GMAT LifetimeDaily.ColumnWidth = 28;']
    if dense_limit <= 0:
        resources.append('GMAT States1.WriteReport = false;')
    text = text.replace('BeginMissionSequence;', '\n'.join(resources) + '\nBeginMissionSequence;')
    report = 'Report LifetimeDaily ' + ' '.join(columns) + ';'
    loop = ['GMAT CoastContinue = 1;', f'GMAT CoastInterval = {min(DAY, duration):.17g};', report,
            'While CoastContinue == 1',
            '   Propagate Integrator(Probe1) {Probe1.ElapsedSecs = CoastInterval, Probe1.Earth.Altitude = 120};',
            '   ' + report,
            '   If Probe1.Earth.Altitude < 120.001', '      GMAT CoastContinue = 0;', '   EndIf;',
            f'   If Probe1.ElapsedSecs >= {duration - .001:.17g}', '      GMAT CoastContinue = 0;', '   EndIf;',
            f'   If Probe1.ElapsedSecs >= {dense_limit - .001:.17g}', '      Toggle States1 Off;', '   EndIf;',
            f'   GMAT CoastRemaining = {duration:.17g} - Probe1.ElapsedSecs;',
            f'   GMAT CoastInterval = {DAY:.17g};',
            f'   If CoastRemaining < {DAY:.17g}', '      GMAT CoastInterval = CoastRemaining;', '   EndIf;',
            'EndWhile;']
    text, count = re.subn(r'^Propagate Integrator\(.*\) \{.*\};$', '\n'.join(loop), text, flags=re.M)
    if count != 1:
        raise ValueError('Lifetime command layout mismatch')
    path.write_text(text, encoding='ascii')
    meta.update(output_mode='daily_terminal', lifetime_daily_report={'path': str(daily_path), 'columns': columns},
                native_dense_limit_s=dense_limit, checkpoint_cadence_s=DAY,
                daily_output_scope='Exact GMAT daily states and terminal event; not an interpolated observation ephemeris.',
                continuous_state_scope='One GMAT process; native integrator maximum30s, with explicit daily output stop/restart checkpoints.')
    save_json(Path(output_dir) / 'configuration.json', meta)
    return meta


def parse_native(path, columns, max_step_s, *, expected_initial, burn_present=False, checkpoint_duplicates=False):
    lines = [line.split() for line in _read_text(path).splitlines() if line.strip()]
    if not lines or lines[0] != columns or len(columns) != 8:
        raise ValueError('Incorrect native report frame/header/mass column')
    rows = np.array([[float(x.replace('D', 'E')) for x in row] for row in lines[1:] if row != columns])
    if rows.ndim != 2 or rows.shape[1] != 8 or len(rows) < 2 or not np.all(np.isfinite(rows)):
        raise ValueError('Missing/corrupt native report')
    if not np.all(np.abs(rows[:, 7] - 50.) < 1e-8):
        raise ValueError('Constant50kg force/maintenance mass assumption violated')
    repeated = np.flatnonzero(np.diff(rows[:, 0]) <= 0)
    if len(repeated):
        for i in repeated:
            same_state = rows[i, 0] == rows[i + 1, 0] and np.max(np.abs(rows[i, 1:] - rows[i + 1, 1:])) < 1e-10
            initial_impulse = burn_present and abs(rows[i, 0]) <= 1e-7 and abs(rows[i + 1, 0]) <= 1e-7
            if not (initial_impulse or checkpoint_duplicates and same_state):
                raise ValueError('Nonmonotonic native state times')
        rows = rows[np.r_[np.diff(rows[:, 0]) > 0, True]]
    t, y = rows[:, 0], rows[:, 1:7] * 1000.
    if abs(t[0]) > 1e-6 or np.any(np.diff(t) <= 0) or np.max(np.diff(t)) > max_step_s + 1e-4:
        raise ValueError('Native state coverage/gaps are invalid')
    position_difference = float(np.linalg.norm(y[0, :3] - expected_initial[:3]))
    velocity_difference = float(np.linalg.norm(y[0, 3:] - expected_initial[3:]))
    if position_difference > .001 or velocity_difference > 1e-6:
        raise ValueError(f'Actual GMAT initial state/impulse mismatch: position={position_difference}m, velocity={velocity_difference}m/s')
    _check_earth_units(y)
    return t, y


def _check_earth_units(y):
    radius = np.linalg.norm(y[:, :3], axis=1)
    speed = np.linalg.norm(y[:, 3:], axis=1)
    if not np.all((radius > 6e6) & (radius < 1e8) & (speed > 4000) & (speed < 12000)):
        raise ValueError('Declared Earth-relative km/km-s units are inconsistent')


def parse_oem(path, epoch_utc, *, expected_initial, output_step_s=300):
    metadata, samples, in_meta = {}, [], False
    for raw in _read_text(path).splitlines():
        line = raw.strip()
        if line == 'META_START':
            in_meta = True
        elif line == 'META_STOP':
            in_meta = False
        elif in_meta and '=' in line:
            key, value = line.split('=', 1)
            metadata[key.strip()] = value.strip()
        elif re.match(r'^\d{4}-\d\d-\d\dT', line):
            parts = line.split()
            if len(parts) != 7:
                raise ValueError('Corrupt CCSDS-OEM state row')
            samples.append((parts[0], [float(x.replace('D', 'E')) * 1000. for x in parts[1:]]))
    if metadata.get('CENTER_NAME', '').lower() != 'earth' or metadata.get('REF_FRAME') != 'ICRF' or metadata.get('TIME_SYSTEM') != 'UTC':
        raise ValueError('OEM requires Earth origin, ICRF axes and UTC timestamps')
    if len(samples) < 2:
        raise ValueError('OEM state output missing')
    times = Time([x[0] for x in samples], format='isot', scale='utc')
    t = np.asarray((times.tai - Time(epoch_utc, scale='utc').tai).to_value('sec'), float)
    y = np.asarray([x[1] for x in samples], float)
    if not np.all(np.isfinite(y)) or abs(t[0]) > .001 or np.any(np.diff(t) <= 0) or np.max(np.diff(t)) > output_step_s + .001:
        raise ValueError('Nonfinite, incomplete or nonmonotonic OEM samples')
    if np.linalg.norm(y[0, :3] - expected_initial[:3]) > .001 or np.linalg.norm(y[0, 3:] - expected_initial[3:]) > 1e-6:
        raise ValueError('OEM initial state/frame mismatch')
    _check_earth_units(y)
    return t, y, metadata


class SparseTrajectory:
    """Local degree11 Lagrange interpolation; preflight against native states first."""
    def __init__(self, times, states):
        self.t, self.y = np.asarray(times, float), np.asarray(states, float)
        if len(self.t) < 12 or np.any(np.diff(self.t) <= 0):
            raise ValueError('At least12 strictly ordered samples required')

    def state(self, times):
        query = np.asarray(times, float)
        flat = query.reshape(-1)
        if np.any(flat < self.t[0] - 1e-6) or np.any(flat > self.t[-1] + 1e-6):
            raise ValueError('No trajectory extrapolation')
        indices = np.clip(np.searchsorted(self.t, flat) - 6, 0, len(self.t) - 12)
        answer = np.empty((len(flat), 6))
        for index in np.unique(indices):
            chosen = indices == index
            origin = self.t[index]
            interp = BarycentricInterpolator(self.t[index:index + 12] - origin, self.y[index:index + 12], axis=0, rng=0)
            answer[chosen] = interp(flat[chosen] - origin)
        return answer.reshape(query.shape + (6,))


def parse_case(meta):
    if meta['output_mode'] == 'daily_terminal':
        return parse_lifetime_case(meta), {}
    answer, oem = {}, {}
    for sid, expected in meta['expected_post_burn_states'].items():
        expected = np.asarray(expected, float)
        if meta['output_mode'] in ['native', 'dual']:
            t, y = parse_native(meta['native_reports'][sid], meta['native_columns'][sid], meta['max_step_s'],
                                expected_initial=expected, burn_present=bool(meta['impulses_gcrs_m_s']))
            answer[sid] = (t, y)
        if meta['output_mode'] in ['oem', 'dual']:
            t, y, header = parse_oem(meta['oem_reports'][sid], meta['epoch_utc'], expected_initial=expected,
                                     output_step_s=meta['output_step_s'])
            oem[sid] = (t, y)
            if meta['output_mode'] == 'oem':
                answer[sid] = (t, y)
        t, y = answer[sid]
        terminal_info = meta['terminal_reports'][sid]
        terminal_lines = [line.split() for line in _read_text(terminal_info['path']).splitlines() if line.strip()]
        if len(terminal_lines) != 2 or terminal_lines[0] != terminal_info['columns']:
            raise ValueError('Missing or corrupt explicit terminal report')
        terminal = np.array([float(x) for x in terminal_lines[1]])
        if terminal.shape != (9,) or not np.all(np.isfinite(terminal)) or abs(terminal[8] - 50.) > 1e-8:
            raise ValueError('Invalid terminal mass or state')
        if abs(terminal[0] - t[-1]) > .001 or np.linalg.norm(terminal[1:4] * 1000 - y[-1, :3]) > .01 or np.linalg.norm(terminal[4:7] * 1000 - y[-1, 3:]) > 1e-5:
            raise ValueError('Ephemeris and explicit terminal states disagree')
        if meta['stop_mode'] == 'duration' and abs(t[-1] - meta['duration_s']) > .001:
            raise ValueError('GMAT did not cover the configured full horizon')
        if t[-1] > meta['duration_s'] + .001:
            raise ValueError('GMAT exceeded the configured time limit')
        if meta['stop_mode'] == 'reentry' and t[-1] < meta['duration_s'] - .001 and abs(terminal[7] - 120.) > .001:
            raise ValueError('Early stop did not reach the declared120km native Earth altitude')
    if meta['stop_mode'] == 'z_extremum':
        t, y = answer[meta['event_satellite']]
        if abs(y[-1, 5]) > .001:
            raise ValueError('The declared z-velocity zero was not reached')
    return answer, oem


def parse_lifetime_case(meta):
    sid = next(iter(meta['expected_post_burn_states']))
    info = meta['lifetime_daily_report']
    lines = [line.split() for line in _read_text(info['path']).splitlines() if line.strip()]
    if not lines or lines[0] != info['columns']:
        raise ValueError('Missing or wrong lifetime daily report header')
    data = np.asarray([[float(x) for x in line] for line in lines[1:] if line != info['columns']])
    if data.ndim != 2 or data.shape[1] != 9 or len(data) < 2 or not np.all(np.isfinite(data)):
        raise ValueError('Corrupt daily lifetime output')
    t, y = data[:, 0], data[:, 1:7] * 1000.
    if abs(t[0]) > .001 or np.any(np.diff(t) <= 0) or np.max(np.diff(t)) > DAY + .001:
        raise ValueError('Lifetime daily checkpoints are missing or nonmonotonic')
    expected = np.asarray(meta['expected_post_burn_states'][sid])
    if np.linalg.norm(y[0, :3] - expected[:3]) > .001 or np.linalg.norm(y[0, 3:] - expected[3:]) > 1e-6:
        raise ValueError('Lifetime initial state mismatch')
    if not np.all(np.abs(data[:, 8] - 50.) < 1e-8):
        raise ValueError('Lifetime constant50kg assumption violated')
    _check_earth_units(y)
    terminal_info = meta['terminal_reports'][sid]
    terminal_lines = [line.split() for line in _read_text(terminal_info['path']).splitlines() if line.strip()]
    if len(terminal_lines) != 2 or terminal_lines[0] != terminal_info['columns']:
        raise ValueError('Missing explicit lifetime terminal event')
    terminal = np.asarray([float(x) for x in terminal_lines[1]])
    if np.max(np.abs(terminal - data[-1])) > 1e-7:
        raise ValueError('Daily final row and explicit terminal event differ')
    if t[-1] > meta['duration_s'] + .001:
        raise ValueError('Lifetime exceeded configured horizon')
    if t[-1] < meta['duration_s'] - .001 and abs(data[-1, 7] - 120.) > .001:
        raise ValueError('Early lifetime termination is not120km')
    if meta['native_dense_limit_s'] > 0:
        tn, yn = parse_native(meta['native_reports'][sid], meta['native_columns'][sid], meta['max_step_s'],
                              expected_initial=expected, checkpoint_duplicates=True)
        if abs(tn[-1] - min(t[-1], meta['native_dense_limit_s'])) > .001:
            raise ValueError('First-year native trajectory is incomplete')
    return {sid: (t, y)}


def run_case(root, mission, states, output_dir, *, timeout_s=7200, **configuration):
    root = verify_gates(root)
    configure_environment(root)
    output_dir = Path(output_dir).resolve()
    if not output_dir.is_relative_to(root) or output_dir == root:
        raise ValueError('Output must be inside the new authorized root')
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError('Choose a new output directory; do not duplicate or overwrite an existing run')
    parent = configuration.get('parent') or {}
    if 'source_case_path' in parent:
        source_case = Path(parent['source_case_path']).resolve()
        if not source_case.is_relative_to(root) or sha256(source_case) != parent.get('source_case_sha256'):
            raise ValueError('Parent case path/hash mismatch')
        previous = json.loads(source_case.read_text())
        if previous.get('run_id') != parent.get('source_run_id'):
            raise ValueError('Parent source_run_id does not match the actual case')
        for sid, state in states.items():
            if not np.array_equal(np.asarray(state), np.asarray(previous['terminal_states'][sid]['state_gcrs_m_m_s'])):
                raise ValueError('New input is not the declared parent terminal state')
    output_dir.mkdir(parents=True, exist_ok=True)
    case_id = output_dir.relative_to(root).as_posix()
    request = {'experiment_schema_version': '1.0', 'case_id': case_id, 'mission': mission,
               'initial_states': states, 'configuration': configuration}
    request = json.loads(json.dumps(request, default=lambda x: x.tolist() if isinstance(x, np.ndarray) else x))
    request['run_id'] = 'constellation-' + canonical(request)[:24]
    save_json(output_dir / 'request.json', request)
    runtime = root / 'gmat_runtime/GMAT/R2026a'
    factory = generate_lifetime_case if configuration.get('output_mode') == 'daily_terminal' else generate_case
    meta = factory(mission, states, output_dir, runtime, **configuration)
    meta.update(run_id=request['run_id'], case_id=case_id)
    save_json(output_dir / 'configuration.json', meta)
    frozen_inputs = {name: sha256(output_dir / name) for name in ['request.json', 'configuration.json', 'propagate.script']}
    record = run_generated(meta, runtime / 'bin/GmatConsole', timeout_s=timeout_s)
    if any(sha256(output_dir / name) != digest for name, digest in frozen_inputs.items()):
        raise ValueError('GMAT request, configuration or script changed during execution')
    # Compare against the immutable serialized input, avoiding any caller-owned
    # mutable array aliases while the external process was running.
    meta = json.loads((output_dir / 'configuration.json').read_text())
    reports, oem = parse_case(meta)
    result = {'status': 'passed', 'run_id': request['run_id'], 'case_id': case_id,
              'epoch_utc': mission['epoch_utc'], 'request_sha256': sha256(output_dir / 'request.json'),
              'request_canonical_sha256': canonical(request), 'execution': record,
              'configuration_sha256': sha256(output_dir / 'configuration.json'),
              'terminal_states': {sid: {'elapsed_s': float(t[-1]), 'state_gcrs_m_m_s': y[-1].tolist(),
                                       'samples': len(t)} for sid, (t, y) in reports.items()},
              'raw_outputs': [{'path': str(Path(p).relative_to(output_dir)), 'sha256': sha256(p)}
                              for p in list(meta['native_reports'].values()) + list(meta['oem_reports'].values())
                              + [v['path'] for v in meta['terminal_reports'].values()]
                              + ([meta['lifetime_daily_report']['path']] if meta['output_mode'] == 'daily_terminal' else []) if Path(p).exists()],
              'scope': 'Actual GMAT execution and parsed states, not mission performance certification'}
    save_json(output_dir / 'CASE_COMPLETED.json', result)
    return meta, reports, oem, result


def original_request(root, days=365):
    from proposal_check import make_request, get_sites
    sets, byid = get_sites(Path(root))
    selected = sets['K68_origin_lat0.0_lon0.0'] + sets['N8_sites']
    architecture = {'id': 'original', 'altitude_m': 500000., 'inclination_deg': 40.,
                    'raan_deg': [0., 120., 240.], 'u_deg': [0., 0., 0.]}
    facilities = [byid[k] if isinstance(k, str) else k for k in selected]
    request = make_request(Path(root), architecture, 'upkeep_original', days, facilities)
    from src.dynamics import circular_initial_state
    states = {sat['satellite_id']: circular_initial_state(sat).tolist() for sat in request['mission']['satellites']}
    return request, states


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--days', type=float, default=1)
    parser.add_argument('--mode', choices=['native', 'oem', 'dual', 'daily_terminal'], default='native')
    parser.add_argument('--one-satellite', action='store_true')
    parser.add_argument('--stop', choices=['duration', 'reentry'], default='duration')
    args = parser.parse_args()
    request, states = original_request(args.root, args.days)
    if args.one_satellite:
        request['mission']['satellites'] = request['mission']['satellites'][:1]
        states = {request['mission']['satellites'][0]['satellite_id']: next(iter(states.values()))}
    run_case(args.root, request['mission'], states, args.output, output_mode=args.mode, stop_mode=args.stop)


if __name__ == '__main__':
    main()
