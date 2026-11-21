"""Second access implementation for proposal check stage F.

This module imports no orbit/src code.  It uses Astropy's public coordinate
transformation graph and observer AltAz Sun calculation, atan2 off-nadir, and
the closest point of a line segment to the WGS84 ellipsoid.  Propagated state
input is shared deliberately: this tests access geometry, not propagation.

Astropy and the original code both ultimately contain ERFA/IAU routines and
can use the same bundled IERS values.  This is independent application code
and a different coordinate/Sun API path, not an independent ephemeris or EOP
measurement.  No refraction is applied.
"""
from __future__ import annotations

import csv
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
from typing import Callable, Mapping

import numpy as np
from astropy import units as u
from astropy.coordinates import (AltAz, CartesianRepresentation, EarthLocation,
                                 GCRS, ITRS, get_body, solar_system_ephemeris)
from astropy.time import Time, TimeDelta
from astropy.utils import iers
from scipy.interpolate import CubicHermiteSpline, CubicSpline
from scipy.optimize import brentq, minimize_scalar


WGS84_A_M = 6378137.0
WGS84_F = 1.0 / 298.257223563
WGS84_B_M = WGS84_A_M * (1.0 - WGS84_F)


def _grid(start: float, end: float, step: float) -> np.ndarray:
    if not np.isfinite(step) or step <= 0 or not end > start:
        raise ValueError('Positive duration and finite positive step required')
    return np.unique(np.r_[np.arange(start, end, step, dtype=float), float(end)])


def _times(epoch: Time, seconds) -> Time:
    return epoch + TimeDelta(np.asarray(seconds, dtype=float), format='sec')


def _hash(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def wgs84_ground(facility: Mapping) -> np.ndarray:
    """Independent explicit WGS84 formula, rather than a shared ground helper."""
    lat = np.deg2rad(float(facility['latitude_deg']))
    lon = np.deg2rad(float(facility['longitude_deg']))
    height = float(facility.get('altitude_m', 0.0))
    if not np.isfinite(height) or height < 0:
        raise ValueError('This independent comparison supports nonnegative target altitude')
    e2 = WGS84_F * (2.0 - WGS84_F)
    normal_radius = WGS84_A_M / np.sqrt(1.0 - e2 * np.sin(lat)**2)
    return np.array([(normal_radius + height) * np.cos(lat) * np.cos(lon),
                     (normal_radius + height) * np.cos(lat) * np.sin(lon),
                     (normal_radius * (1.0 - e2) + height) * np.sin(lat)])


def astropy_rotation(epoch_utc: str, seconds) -> np.ndarray:
    """Evaluate GCRS->ITRS via the public transform graph on three basis vectors."""
    seconds = np.asarray(seconds, dtype=float)
    scalar = seconds.ndim == 0
    values = np.atleast_1d(seconds)
    obstime = _times(Time(epoch_utc, scale='utc'), values)
    columns = []
    for basis in np.eye(3):
        xyz = np.broadcast_to(basis[:, None], (3, len(values))) * u.m
        frame = GCRS(CartesianRepresentation(xyz), obstime=obstime)
        transformed = frame.transform_to(ITRS(obstime=obstime))
        columns.append(transformed.cartesian.xyz.to_value(u.m).T)
    result = np.stack(columns, axis=-1)
    return result[0] if scalar else result


def observer_sun_altitude(epoch_utc: str, seconds, facility: Mapping) -> np.ndarray:
    """Observer apparent Sun via get_body + AltAz; no shared Sun vector/projection."""
    obstime = _times(Time(epoch_utc, scale='utc'), seconds)
    location = EarthLocation.from_geodetic(lon=float(facility['longitude_deg']) * u.deg,
                                          lat=float(facility['latitude_deg']) * u.deg,
                                          height=float(facility.get('altitude_m', 0.0)) * u.m,
                                          ellipsoid='WGS84')
    with solar_system_ephemeris.set('builtin'):
        sun = get_body('sun', obstime, location=location)
    return sun.transform_to(AltAz(obstime=obstime, location=location, pressure=0.0 * u.hPa)).alt.to_value(u.deg)


def access_geometry(position_itrs, ground_itrs, sun_altitude_deg,
                    off_nadir_max_deg: float, min_sun_elevation_deg: float):
    """Return signed conjunction margin, atan2 off-nadir and clear-LOS flag.

    Off-nadir is measured from satellite geocentric nadir.  Occultation uses
    the closest point of target->satellite on a scaled unit sphere.  When its
    unconstrained minimum precedes the target, the ray points outwards and is
    clear.  Otherwise an interior ellipsoid point blocks the segment.
    """
    pos = np.asarray(position_itrs, dtype=float)
    ground = np.asarray(ground_itrs, dtype=float)
    nadir = -pos
    to_target = ground - pos
    numerator = np.linalg.norm(np.cross(nadir, to_target), axis=-1)
    denominator = np.sum(nadir * to_target, axis=-1)
    off = np.rad2deg(np.arctan2(numerator, denominator))
    axes = np.array([WGS84_A_M, WGS84_A_M, WGS84_B_M])
    scaled_ground = ground / axes
    segment = (pos - ground) / axes
    norm2 = np.sum(segment * segment, axis=-1)
    closest_parameter = -np.sum(segment * scaled_ground, axis=-1) / norm2
    clipped = np.clip(closest_parameter, 0.0, 1.0)
    closest = scaled_ground + clipped[..., None] * segment
    ellipsoid_clearance = np.sum(closest * closest, axis=-1) - 1.0
    limb_margin = np.where(closest_parameter <= 0.0, -closest_parameter, ellipsoid_clearance)
    # Equal-zero surface tangent is a boundary; avoid a spurious eclipse from
    # a few ulps in the explicit WGS84 surface coordinate.
    clear = limb_margin >= -1e-13
    margin = np.minimum(np.deg2rad(float(off_nadir_max_deg) - off),
                        np.deg2rad(np.asarray(sun_altitude_deg) - float(min_sun_elevation_deg)))
    margin = np.minimum(margin, limb_margin)
    return margin, off, clear


def _find_intervals(grid: np.ndarray, sampled: np.ndarray,
                    evaluate: Callable[[float], float], tolerance: float):
    """Independent event sweep, including negative-grid local maxima/grazes."""
    probes = {float(t): float(m) for t, m in zip(grid, sampled)}
    for i, value in enumerate(sampled):
        if value >= 0:
            continue
        left_i, right_i = max(i - 1, 0), min(i + 1, len(grid) - 1)
        if (sampled[left_i] <= value and sampled[right_i] <= value
                and right_i > left_i):
            peak = minimize_scalar(lambda t: -evaluate(float(t)), method='bounded',
                                   bounds=(float(grid[left_i]), float(grid[right_i])),
                                   options={'xatol': tolerance * 0.1})
            if peak.success and -peak.fun > 0:
                probes[float(peak.x)] = float(-peak.fun)
    ordered = sorted(probes.items())
    begin = float(grid[0]) if ordered[0][1] >= 0 else None
    result = []
    for (left, left_m), (right, right_m) in zip(ordered, ordered[1:]):
        if (left_m >= 0) == (right_m >= 0):
            continue
        crossing = float(brentq(evaluate, left, right, xtol=tolerance * 0.1))
        if right_m >= 0:
            begin = crossing
        elif begin is not None:
            if crossing - begin > tolerance:
                result.append((begin, crossing))
            begin = None
    if begin is not None and grid[-1] - begin > tolerance:
        result.append((begin, float(grid[-1])))
    return result


def independent_windows(epoch_utc: str, times_s, states_m,
                        facilities, constraints, trajectory_eval=None, *,
                        event_step_s: float = 60.0, frame_step_s: float = 30.0,
                        solar_step_s: float = 60.0, root_tolerance_s: float = 0.001):
    """Return ``(window_rows, metadata)`` for independent access checking.

    ``states_m`` is ``{satellite_id: N x 6 Cartesian GCRS states}`` at the
    monotonically increasing ``times_s``.  If ``trajectory_eval(sid, t)`` is
    supplied it is used only for propagation positions; otherwise positions
    use a Hermite interpolant of the supplied state samples.  Output times
    retain this epoch's seconds, including when the input begins after t=0.
    """
    iers.conf.auto_download = False
    iers.conf.auto_max_age = None
    iers.conf.iers_degraded_accuracy = 'warn'
    times = np.asarray(times_s, dtype=float)
    if times.ndim != 1 or len(times) < 2 or not np.all(np.isfinite(times)) or np.any(np.diff(times) <= 0):
        raise ValueError('Finite strictly increasing state times required')
    if not 0 < event_step_s <= 120 or not 0 < root_tolerance_s <= 0.1:
        raise ValueError('Unsupported event step/root tolerance')
    if not 0 < frame_step_s <= 60 or not 0 < solar_step_s <= 60:
        raise ValueError('Frame/Sun interpolation grid must be <=60 s')
    if not isinstance(states_m, Mapping) or not states_m:
        raise ValueError('states_m must map satellite_id to N x 6 state samples')
    splines = {}
    for sid, values in states_m.items():
        state = np.asarray(values, dtype=float)
        if state.shape != (len(times), 6) or not np.all(np.isfinite(state)):
            raise ValueError(f'Invalid Cartesian state array for {sid}')
        splines[sid] = CubicHermiteSpline(times, state[:, :3], state[:, 3:], axis=0, extrapolate=False)
    def position(sid, t):
        return (np.asarray(trajectory_eval(sid, t), dtype=float)[..., :3]
                if trajectory_eval is not None else splines[sid](t))
    grid = _grid(float(times[0]), float(times[-1]), float(event_step_s))
    frame_grid = _grid(float(times[0]), float(times[-1]), float(frame_step_s))
    rotations = astropy_rotation(epoch_utc, frame_grid)
    rotation = CubicSpline(frame_grid, rotations, axis=0, extrapolate=False)
    solar_grid = _grid(float(times[0]), float(times[-1]), float(solar_step_s))
    sun_altitudes = {}
    for facility in facilities:
        altitude = observer_sun_altitude(epoch_utc, solar_grid, facility)
        sun_altitudes[facility['facility_id']] = CubicSpline(solar_grid, altitude, extrapolate=False)
    rotated_grid = rotation(grid)
    off_limit = float(constraints['off_nadir_max_deg'])
    sun_limit = float(constraints['min_sun_elevation_deg'])
    rows = []
    for sid in states_m:
        pgrid = np.einsum('nij,nj->ni', rotated_grid, position(sid, grid))
        for facility in facilities:
            ground = wgs84_ground(facility)
            sun = sun_altitudes[facility['facility_id']]
            sampled = access_geometry(pgrid, ground, sun(grid), off_limit, sun_limit)[0]
            def geometry_at(t):
                pos = rotation(t) @ position(sid, t)
                return access_geometry(pos, ground, sun(t), off_limit, sun_limit)
            def margin_at(t):
                return float(geometry_at(t)[0])
            for start, end in _find_intervals(grid, sampled, margin_at, root_tolerance_s):
                probes = np.linspace(start, end, 9)
                off_values = [float(geometry_at(float(t))[1]) for t in probes]
                maximum = minimize_scalar(lambda t: -float(geometry_at(float(t))[1]),
                                          bounds=(start, end), method='bounded')
                max_off = max(off_values + [float(-maximum.fun)])
                min_sun = min(float(sun(t)) for t in probes)
                rows.append({'window_id': f'independent:{sid}:{facility["facility_id"]}:{len(rows)+1:06d}',
                             'satellite_id': sid, 'facility_id': facility['facility_id'],
                             'start_s': float(start), 'end_s': float(end),
                             'off_nadir_max_deg': float(max_off),
                             'sun_elevation_min_deg': float(min_sun), 'cloud_fraction': 0.0})
    rows.sort(key=lambda row: (row['start_s'], row['satellite_id'], row['facility_id']))
    metadata = {
        'implementation': 'independent application code; no orbit/src imports',
        'earth_frame': 'Astropy public GCRS Cartesian basis -> ITRS transform graph',
        'sun': "Astropy get_body('sun', observer location, builtin ephemeris) -> AltAz, pressure=0",
        'off_nadir': 'atan2(norm(cross(geocentric_nadir, target_LOS)), dot(nadir, LOS))',
        'occultation': 'closest point of the target-to-satellite segment in scaled WGS84 unit-sphere coordinates',
        'state_source': 'caller trajectory evaluator' if trajectory_eval is not None else 'cubic Hermite interpolation of supplied GCRS positions and velocities',
        'epoch_utc': epoch_utc, 'time_range_s': [float(times[0]), float(times[-1])],
        'event_step_s': event_step_s, 'frame_step_s': frame_step_s,
        'solar_step_s': solar_step_s, 'root_tolerance_s': root_tolerance_s,
        'constraints': {'off_nadir_max_deg': off_limit, 'min_sun_elevation_deg': sun_limit},
        'astropy': version('astropy'), 'scipy': version('scipy'),
        'pyerfa': version('pyerfa'), 'astropy_iers_data': version('astropy-iers-data'),
        'iers_sha256': _hash(iers.IERS_A_FILE),
        'leap_seconds_sha256': _hash(iers.IERS_LEAP_SECOND_FILE),
        'shared_backend_limit': 'Astropy transform graph and solar ephemeris still use ERFA/IAU and bundled IERS; not independent observational EOP/ephemeris truth',
        'clear_sky': 'assumption, not weather data',
        'independent_propagation': False,
        'references': ['https://docs.astropy.org/en/stable/coordinates/satellites.html',
                       'https://docs.astropy.org/en/stable/api/astropy.coordinates.get_body.html',
                       'https://docs.astropy.org/en/stable/api/astropy.coordinates.AltAz.html'],
        'reference_version_note': 'Public API documentation URL is the current official stable site; actual executed package versions are recorded separately above.'
    }
    return rows, metadata


def compare_window_sets(reference_rows, independent_rows, *, tolerance_s=1.0):
    """Pair chronological windows within each satellite/site; retain mismatches."""
    keys = sorted({(r['satellite_id'], r['facility_id']) for r in reference_rows + independent_rows})
    comparisons, mismatches = [], []
    for key in keys:
        groups = [sorted([r for r in rows if (r['satellite_id'], r['facility_id']) == key], key=lambda r: r['start_s'])
                  for rows in (reference_rows, independent_rows)]
        if len(groups[0]) != len(groups[1]):
            mismatches.append({'satellite_id': key[0], 'facility_id': key[1], 'reason': 'count_mismatch',
                               'reference_count': len(groups[0]), 'independent_count': len(groups[1]),
                               'reference_windows': groups[0], 'independent_windows': groups[1]})
            continue
        for left, right in zip(*groups):
            record = {'satellite_id': key[0], 'facility_id': key[1],
                      'reference_window_id': left.get('window_id'), 'independent_window_id': right.get('window_id'),
                      'reference_start_s': left['start_s'], 'independent_start_s': right['start_s'],
                      'reference_end_s': left['end_s'], 'independent_end_s': right['end_s'],
                      'start_difference_s': right['start_s'] - left['start_s'],
                      'end_difference_s': right['end_s'] - left['end_s']}
            comparisons.append(record)
            if max(abs(record['start_difference_s']), abs(record['end_difference_s'])) > tolerance_s:
                mismatches.append(dict(record, reason='boundary_mismatch'))
    maximum = max((abs(r[k]) for r in comparisons for k in ('start_difference_s', 'end_difference_s')), default=0.0)
    return {'status': 'passed' if not mismatches else 'failed',
            'reference_count': len(reference_rows), 'independent_count': len(independent_rows),
            'matched_pairs': len(comparisons), 'maximum_boundary_difference_s': maximum,
            'tolerance_s': float(tolerance_s), 'comparisons': comparisons, 'mismatches': mismatches}


def _read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def main():
    """NPZ + request CLI, independent of the orbit common runtime."""
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', required=True, help='JSON containing epoch_utc, facilities, constraints')
    parser.add_argument('--states', required=True, help='NPZ with time_s and Nx6 arrays named by satellite ID')
    parser.add_argument('--output', required=True)
    parser.add_argument('--reference-windows', help='Optional existing CSV to compare read-only')
    args = parser.parse_args()
    out = Path(args.output).resolve()
    if out.exists():
        raise FileExistsError('Choose a new independent-validation output directory')
    out.mkdir(parents=True)
    request = _read_json(args.request)
    with np.load(args.states, allow_pickle=False) as archive:
        times = archive['time_s']
        states = {k: archive[k] for k in archive.files if k != 'time_s'}
    rows, metadata = independent_windows(request['epoch_utc'], times, states,
                                         request['facilities'], request['constraints'])
    fieldnames = ['window_id', 'satellite_id', 'facility_id', 'start_s', 'end_s',
                  'off_nadir_max_deg', 'sun_elevation_min_deg', 'cloud_fraction']
    with (out/'independent_windows.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames); writer.writeheader(); writer.writerows(rows)
    (out/'metadata.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    if args.reference_windows:
        with Path(args.reference_windows).open(encoding='utf-8-sig', newline='') as stream:
            reference_rows = list(csv.DictReader(stream))
        for row in reference_rows:
            for key in ('start_s', 'end_s'):
                row[key] = float(row[key])
        comparison = compare_window_sets(reference_rows, rows)
        (out/'comparison.json').write_text(json.dumps(comparison, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        print(json.dumps({k: v for k, v in comparison.items() if k not in ('comparisons', 'mismatches')}))
        return 0 if comparison['status'] == 'passed' else 1
    print(json.dumps({'independent_windows': len(rows)}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
