"""Continuous WGS84 height bounds for the saved C1 Hermite representation.

The force law is not used. Bounds concern the represented curve and frozen
coordinate spline, not true GMAT/real-orbit error or hardware capability.
"""
from pathlib import Path
import argparse
import hashlib
import json
import sys

import numpy as np
import erfa

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT)); sys.path.insert(0, str(ORBIT/'tools'))
from proposal_engine import HermiteTrajectory, frame_interpolators

A_WGS84 = 6378137.
# b^2/a = 6335439.327...m for WGS84. This lower value is conservative.
MIN_CURVATURE_RADIUS_M = 6335438.
ROUNDING_RESERVE_M = .01


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def _norm(value):
    return np.linalg.norm(value, axis=-1)


def interval_height_bounds(left, right, state_left, state_right, rotation):
    """Local Bernstein/chain-rule bound; no force-specific acceleration guess."""
    left, right = np.atleast_1d(left).astype(float), np.atleast_1d(right).astype(float)
    y0, y1 = np.atleast_2d(state_left), np.atleast_2d(state_right)
    h = right-left
    if np.any(h <= 0) or y0.shape != (len(left), 6) or y1.shape != y0.shape or not np.isfinite(np.r_[y0.ravel(), y1.ravel(), left, right]).all():
        raise ValueError('Finite positive Hermite intervals required')
    if hasattr(rotation, 'x'):
        i0 = np.searchsorted(rotation.x, left, side='right')-1
        i1 = np.searchsorted(rotation.x, np.nextafter(right, left), side='right')-1
        if np.any(i0 != i1):
            raise ValueError('Split intervals at every rotation spline knot')
    r0, v0, r1, v1 = y0[:, :3], y0[:, 3:], y1[:, :3], y1[:, 3:]
    dt = h[:, None]
    dr = (r1-r0)/dt
    velocities = np.stack((v0, 3*dr-v0-v1, v1), axis=1)
    speed = np.max(_norm(velocities), axis=1)*(1+1e-12)+1e-9
    positions = np.stack((r0, r0+dt*v0/3, r1-dt*v1/3, r1), axis=1)
    radius_max = np.max(_norm(positions), axis=1)*(1+1e-12)+1e-6
    radius_min = np.minimum(_norm(r0), _norm(r1))*(1-1e-12)-speed*h/2-1e-6
    a0, a1 = (6*dr-4*v0-2*v1)/dt, (-6*dr+2*v0+4*v1)/dt
    error = 256*np.finfo(float).eps*(6*_norm(dr)+6*_norm(v0)+6*_norm(v1))/h+1e-7
    acceleration = np.maximum(_norm(a0), _norm(a1))*(1+1e-12)+error
    R0, R1 = rotation(left), rotation(right)
    D0, D1 = rotation(left, 1), rotation(right, 1)
    E0, E1 = rotation(left, 2), rotation(right, 2)
    derivative_controls = np.stack((D0, D0+h[:, None, None]*E0/2, D1), axis=1)
    D = np.max(np.linalg.norm(derivative_controls, axis=(-2, -1)), axis=1)*(1+1e-12)+1e-14
    E = np.maximum(np.linalg.norm(E0, axis=(-2, -1)), np.linalg.norm(E1, axis=(-2, -1)))*(1+1e-12)+1e-16
    eye = np.eye(3)
    gram0, gram1 = np.swapaxes(R0, -1, -2)@R0-eye, np.swapaxes(R1, -1, -2)@R1-eye
    delta = np.maximum(np.linalg.norm(gram0, axis=(-2, -1)), np.linalg.norm(gram1, axis=(-2, -1)))+1e-12
    Rmax = np.sqrt(1+delta)+D*h/2
    Rmin = np.sqrt(np.maximum(0., 1-delta))-D*h/2
    lower_norm_itrs = Rmin*radius_min-ROUNDING_RESERVE_M
    outside = lower_norm_itrs > A_WGS84
    lower_height = lower_norm_itrs-A_WGS84
    speed_itrs = Rmax*speed+D*radius_max
    acceleration_itrs = Rmax*acceleration+2*D*speed+E*radius_max
    B = acceleration_itrs + speed_itrs**2/(MIN_CURVATURE_RADIUS_M+np.maximum(0., lower_height))
    B = np.where(outside, B*(1+1e-11)+1e-6, np.inf)
    p0, p1 = np.einsum('nij,nj->ni', R0, r0), np.einsum('nij,nj->ni', R1, r1)
    h0, h1 = erfa.gc2gd(1, p0)[2], erfa.gc2gd(1, p1)[2]
    deviation = B*h*h/8+ROUNDING_RESERVE_M
    return {'lower_m': np.minimum(h0, h1)-deviation, 'upper_m': np.maximum(h0, h1)+deviation,
        'height0_m': h0, 'height1_m': h1, 'height_second_derivative_bound_m_s2': B,
        'outside_ellipsoid_domain_certified': outside}


def certify_satellite(trajectory, rotation, sid, *, lower_limit=449999., upper_limit=550001., max_levels=16):
    values = trajectory.data[sid]; duration, step = trajectory.duration, trajectory.step
    if len(values) < 2 or not duration > 0 or not step > 0:
        raise ValueError('A nonempty represented trajectory interval is required')
    lower, upper, max_B, refined, uncertain = float('inf'), -float('inf'), 0., 0, 0
    for start in range(0, len(values)-1, 20000):
        indices = np.arange(start, min(start+20000, len(values)-1))
        left = indices*step; right = np.minimum((indices+1)*step, duration)
        bound = interval_height_bounds(left, right, values[indices], values[indices+1], rotation)
        B, h0, h1 = bound['height_second_derivative_bound_m_s2'], bound['height0_m'], bound['height1_m']
        if np.isfinite(B).any():
            max_B = max(max_B, float(np.max(B[np.isfinite(B)])))
        for level in range(max_levels+1):
            sample_bad = (h0 < lower_limit-ROUNDING_RESERVE_M) | (h1 < lower_limit-ROUNDING_RESERVE_M) | (h0 > upper_limit+ROUNDING_RESERVE_M) | (h1 > upper_limit+ROUNDING_RESERVE_M)
            if sample_bad.any():
                i = int(np.flatnonzero(sample_bad)[0])
                return {'status': 'failed', 'satellite_id': sid, 'witness_interval_s': [float(left[i]), float(right[i])],
                    'witness_endpoint_heights_m': [float(h0[i]), float(h1[i])], 'refined_evaluations': refined,
                    'reason': 'A represented-curve sample definitely violates the unchanged height guard.'}
            margin = B*(right-left)**2/8+ROUNDING_RESERVE_M
            lo, hi = np.minimum(h0, h1)-margin, np.maximum(h0, h1)+margin
            safe = (lo >= lower_limit) & (hi <= upper_limit)
            if safe.any():
                lower, upper = min(lower, float(np.min(lo[safe]))), max(upper, float(np.max(hi[safe])))
            pending = ~safe
            if not pending.any():
                break
            if level == max_levels or np.sum(pending) > 2000000:
                uncertain += int(np.sum(pending)); break
            left, right, h0, h1, B = left[pending], right[pending], h0[pending], h1[pending], B[pending]
            middle = (left+right)/2
            if np.any((middle <= left) | (middle >= right)):
                uncertain += len(middle); break
            states = trajectory.state(sid, middle)
            p = np.einsum('nij,nj->ni', rotation(middle), states[:, :3])
            hm = erfa.gc2gd(1, p)[2]; refined += len(middle)
            left, right, h0, h1, B = np.r_[left, middle], np.r_[middle, right], np.r_[h0, hm], np.r_[hm, h1], np.r_[B, B]
    return {'status': 'pending' if uncertain else 'passed', 'satellite_id': sid,
        'guard_minimum_m': lower if not uncertain else None, 'guard_maximum_m': upper if not uncertain else None,
        'maximum_local_height_second_derivative_bound_m_s2': max_B,
        'refined_evaluations': refined, 'unresolved_intervals': uncertain,
        'note': 'Local rather than global bounds preserve tiny actual terminal intervals without extrapolation or false resource failure.'}


def run(root, trajectory_folder, frame_folder, output):
    root, trajectory_folder, frame_folder, output = map(lambda path: Path(path).resolve(), (root, trajectory_folder, frame_folder, output))
    if root.name != '20261115_orbit_constellation_search' or not output.is_relative_to(root) or output.exists():
        raise ValueError('Use a new height-proof output inside the isolated root')
    method_path = root/'control/INTERPOLANT_HEIGHT_METHOD.json'
    method = load(method_path)
    if sha(method_path) != method_path.with_suffix('.sha256').read_text().split()[0] or method['source_sha256'] != sha(__file__):
        raise ValueError('Interpolant height proof method changed')
    metadata, validation = load(trajectory_folder/'metadata.json'), load(trajectory_folder/'INTERPOLATION_VALIDATION.json')
    if validation['status'] != 'passed' or validation['metadata_sha256'] != sha(trajectory_folder/'metadata.json'):
        raise ValueError('A passed native representation is required before a height proof')
    for part in metadata['parts']:
        if sha(trajectory_folder/(part['satellite_id']+'.npy')) != part['state_sha256']:
            raise ValueError('Represented states changed')
    frame_meta = load(frame_folder/'metadata.json')
    for name, digest in frame_meta['files'].items():
        if sha(frame_folder/name) != digest:
            raise ValueError('Represented coordinate spline input changed')
    if frame_meta['epoch_utc'] != metadata['epoch_utc'] or frame_meta['duration_s'] < metadata['duration_s']:
        raise ValueError('Frame epoch/horizon mismatch')
    trajectory, rotation = HermiteTrajectory(trajectory_folder), frame_interpolators(frame_folder)[0]
    results = [certify_satellite(trajectory, rotation, sid) for sid in metadata['satellites']]
    status = 'failed' if any(row['status'] == 'failed' for row in results) else 'pending' if any(row['status'] == 'pending' for row in results) else 'passed'
    result = {'status': status, 'source_sha256': sha(__file__), 'satellites': results,
        'method_sha256': sha(method_path),
        'criteria': {'height_lower_limit_m': 449999., 'height_upper_limit_m': 550001., 'floating_rounding_reserve_m': ROUNDING_RESERVE_M},
        'trajectory_metadata_sha256': sha(trajectory_folder/'metadata.json'),
        'interpolation_validation_sha256': sha(trajectory_folder/'INTERPOLATION_VALIDATION.json'),
        'frame_metadata_sha256': sha(frame_folder/'metadata.json'),
        'scope': 'Conservative continuous bound on the saved C1cubic Cartesian representation and coordinate spline. No force-specific acceleration assumption.',
        'limitations': ['Not a uniform error certificate against nativeGMAT or real orbit, and not spacecraft/hardware performance.',
            'The fixed .01m floating reserve and conservative arithmetic inflation tighten the unchanged1m-tolerant height guard.',
            'Original annual statistics, sampled-height reports and guard decisions are preserved; this is separate supplementary evidence.']}
    output.mkdir(parents=True); save(output/'HEIGHT_INTERPOLANT_CERTIFICATE.json', result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ['root', 'trajectory-folder', 'frame-folder', 'output']:
        parser.add_argument('--'+name, required=True)
    args = parser.parse_args(); result = run(args.root, args.trajectory_folder, args.frame_folder, args.output)
    print(json.dumps({'status': result['status']}))
