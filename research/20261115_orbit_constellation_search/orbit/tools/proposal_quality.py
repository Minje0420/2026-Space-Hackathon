"""Descriptive stare quality for every satellite access; no feasibility cut.

Only orbit state/rotation callbacks and mission settings are consumed.  This
module imports no ADCS, power, scheduling, methane, or orbit/src code.  Neither
the descriptive 0.8 deg/s nor 80 s is used as a pass/fail condition.
"""
from __future__ import annotations

from collections.abc import Mapping
import math

import numpy as np
from scipy.optimize import brentq, minimize_scalar


WGS84_A_M = 6378137.0
WGS84_F = 1.0 / 298.257223563
MU_M3_S2 = 3.986004418e14
EARTH_ROTATION_RAD_S = 7.2921150e-5


def _ground(facility):
    lat = np.deg2rad(float(facility['latitude_deg']))
    lon = np.deg2rad(float(facility['longitude_deg']))
    height = float(facility.get('altitude_m', 0.0))
    e2 = WGS84_F * (2.0 - WGS84_F)
    radius = WGS84_A_M / np.sqrt(1.0 - e2 * np.sin(lat)**2)
    return np.array([(radius + height) * np.cos(lat) * np.cos(lon),
                     (radius + height) * np.cos(lat) * np.sin(lon),
                     (radius * (1.0 - e2) + height) * np.sin(lat)])


def _unit(vector):
    vector = np.asarray(vector, dtype=float)
    return vector / np.linalg.norm(vector, axis=-1, keepdims=True)


def _angle_deg(left, right):
    left, right = np.asarray(left), np.asarray(right)
    return np.rad2deg(np.arctan2(np.linalg.norm(np.cross(left, right), axis=-1),
                                np.sum(left * right, axis=-1)))


def tracking_geometry(states_gcrs, rotation_gcrs_to_itrs,
                      rotation_derivative, ground_itrs):
    """Analytic LOS and fixed-north body rates, radians per SI second.

    z is satellite->target.  Fixed-north x projects the GCRS +Z axis on the
    plane perpendicular to z; y=z cross x.  For a rotation-minimizing frame,
    the instantaneous body-rate magnitude equals |zdot|.  The Frobenius norm
    expression below obtains total body rate for the fixed-north frame.
    """
    state = np.asarray(states_gcrs, dtype=float)
    rotation = np.asarray(rotation_gcrs_to_itrs, dtype=float)
    rotation_dot = np.asarray(rotation_derivative, dtype=float)
    ground = np.asarray(ground_itrs, dtype=float)
    ground_gcrs = np.einsum('...ji,j->...i', rotation, ground)
    ground_velocity = np.einsum('...ji,j->...i', rotation_dot, ground)
    relative = ground_gcrs - state[..., :3]
    relative_velocity = ground_velocity - state[..., 3:]
    distance = np.linalg.norm(relative, axis=-1, keepdims=True)
    z = relative / distance
    z_dot = (relative_velocity - z * np.sum(z * relative_velocity, axis=-1, keepdims=True)) / distance
    pole = np.array([0., 0., 1.])
    cosine = np.sum(z * pole, axis=-1, keepdims=True)
    projected = pole - cosine * z
    projected_norm = np.linalg.norm(projected, axis=-1, keepdims=True)
    if np.any(projected_norm < 1e-10):
        raise ValueError('Fixed-north roll reference is singular for LOS parallel to GCRS north pole')
    x = projected / projected_norm
    projected_dot = -(np.sum(z_dot * pole, axis=-1, keepdims=True) * z + cosine * z_dot)
    x_dot = (projected_dot - x * np.sum(x * projected_dot, axis=-1, keepdims=True)) / projected_norm
    y = np.cross(z, x)
    y_dot = np.cross(z_dot, x) + np.cross(z, x_dot)
    los_rate = np.linalg.norm(z_dot, axis=-1)
    fixed_body_rate = np.sqrt((np.sum(x_dot * x_dot, axis=-1)
                               + np.sum(y_dot * y_dot, axis=-1)
                               + np.sum(z_dot * z_dot, axis=-1)) / 2.0)
    off_nadir = _angle_deg(-state[..., :3], relative)
    satellite_itrs = np.einsum('...ij,...j->...i', rotation, state[..., :3])
    target_to_satellite_itrs = satellite_itrs - ground
    return {'off_nadir_deg': off_nadir, 'los_rate_rad_s': los_rate,
            'fixed_north_body_rate_rad_s': fixed_body_rate,
            'min_rotation_body_rate_rad_s': los_rate,
            'target_to_satellite_itrs': target_to_satellite_itrs,
            'target_to_satellite_gcrs': -relative}


def _rotation_derivative_callable(rotation_at):
    derivative = getattr(rotation_at, 'derivative', None)
    if derivative is not None:
        return derivative()
    return lambda seconds: rotation_at(seconds, 1)


def _sample_times(start, end, step):
    return np.unique(np.r_[np.arange(start, end, step, dtype=float), float(end)])


def _refined_peak(times, values, evaluate):
    index = int(np.argmax(values))
    left, right = float(times[max(index - 1, 0)]), float(times[min(index + 1, len(times) - 1)])
    maximum = float(values[index])
    if right > left:
        optimized = minimize_scalar(lambda t: -float(evaluate(t)), bounds=(left, right), method='bounded',
                                    options={'xatol': 1e-5})
        if optimized.success:
            maximum = max(maximum, float(-optimized.fun))
    return maximum


def quality_rows(windows, request, trajectory_eval, rotation_at,
                 sample_step_s=0.5, safety_factor=1.15):
    """Return one descriptive quality row per unfiltered satellite access.

    ``trajectory_eval(satellite_id, seconds)`` yields GCRS m/m/s (...,6).
    ``rotation_at(seconds)`` yields GCRS->ITRS matrices and must support
    ``.derivative()`` or ``rotation_at(seconds, 1)``.  No duration/rate tier
    removes a window.  All spans are explicitly labelled by comparison frame.
    """
    if not np.isfinite(sample_step_s) or sample_step_s <= 0:
        raise ValueError('Positive finite quality sample step required')
    if not np.isfinite(safety_factor) or safety_factor <= 0:
        raise ValueError('Positive finite reporting multiplier required')
    mission = request['mission'] if 'mission' in request else request
    facilities = {f['facility_id']: f for f in mission['facilities']}
    grounds = {key: _ground(facility) for key, facility in facilities.items()}
    rotation_dot_at = _rotation_derivative_callable(rotation_at)
    result = []
    for window in windows:
        sid, fid = window['satellite_id'], window['facility_id']
        start, end = float(window['start_s']), float(window['end_s'])
        if not np.isfinite(start + end) or end <= start:
            raise ValueError('Quality requires a positive-duration finite access')
        ground = grounds[fid]
        def evaluate(seconds):
            return tracking_geometry(trajectory_eval(sid, seconds), rotation_at(seconds),
                                     rotation_dot_at(seconds), ground)
        times = _sample_times(start, end, float(sample_step_s))
        data = evaluate(times)
        minimum = float(np.min(data['off_nadir_deg']))
        optimized = minimize_scalar(lambda t: float(evaluate(t)['off_nadir_deg']), bounds=(start, end),
                                    method='bounded', options={'xatol': 1e-5})
        if optimized.success:
            minimum = min(minimum, float(optimized.fun))
        peak_los = _refined_peak(times, data['los_rate_rad_s'], lambda t: evaluate(t)['los_rate_rad_s'])
        peak_fixed = _refined_peak(times, data['fixed_north_body_rate_rad_s'],
                                   lambda t: evaluate(t)['fixed_north_body_rate_rad_s'])
        span_itrs = float(_angle_deg(data['target_to_satellite_itrs'][0], data['target_to_satellite_itrs'][-1]))
        span_gcrs = float(_angle_deg(data['target_to_satellite_gcrs'][0], data['target_to_satellite_gcrs'][-1]))
        peak_los_deg = float(np.rad2deg(peak_los))
        peak_fixed_deg = float(np.rad2deg(peak_fixed))
        result.append({'window_id': window['window_id'], 'satellite_id': sid, 'facility_id': fid,
                       'start_s': start, 'end_s': end, 'dwell_s': end - start,
                       'min_off_nadir_deg': minimum,
                       'angular_span_deg': span_itrs,
                       'angular_span_target_itrs_deg': span_itrs,
                       'angular_span_gcrs_deg': span_gcrs,
                       'peak_los_rate_deg_s': peak_los_deg,
                       'peak_los_rate_safety_deg_s': peak_los_deg * float(safety_factor),
                       'peak_fixed_north_body_rate_deg_s': peak_fixed_deg,
                       'peak_fixed_north_body_rate_safety_deg_s': peak_fixed_deg * float(safety_factor),
                       'peak_min_rotation_body_rate_deg_s': peak_los_deg,
                       'peak_min_rotation_body_rate_safety_deg_s': peak_los_deg * float(safety_factor)})
    return result


def overhead_pass_derivation(altitude_m=500000.0, inclination_deg=40.0,
                             latitude_deg=36.0, off_nadir_max_deg=30.0):
    """Spherical circular overhead derivation, with a numerical rotating check.

    This illustrates the origin of descriptive dwell/rate values.  It is not
    the WGS84/J2 production model and it imposes neither 80 s nor 0.8 deg/s.
    """
    height = float(altitude_m)
    radius = WGS84_A_M + height
    inc, lat, theta = np.deg2rad([inclination_deg, latitude_deg, off_nadir_max_deg])
    if height <= 0 or abs(lat) > inc or abs(inc) >= np.pi / 2 or not 0 < theta < np.pi / 2:
        raise ValueError('Illustrative prograde circular overhead conditions invalid')
    orbit_rate = np.sqrt(MU_M3_S2 / radius**3)
    orbit_speed = np.sqrt(MU_M3_S2 / radius)
    earth_rate = EARTH_ROTATION_RAD_S
    psi = np.arcsin(radius / WGS84_A_M * np.sin(theta)) - theta
    direction = np.array([np.cos(lat), 0., np.sin(lat)])
    east = np.array([0., 1., 0.])
    north = np.array([-np.sin(lat), 0., np.cos(lat)])
    east_fraction = np.cos(inc) / np.cos(lat)
    along = east_fraction * east + np.sqrt(max(0., 1. - east_fraction**2)) * north
    def state_at(t):
        t = np.asarray(t, dtype=float)
        phase = orbit_rate * t
        return np.concatenate((radius * (np.cos(phase)[...,None] * direction + np.sin(phase)[...,None] * along),
                               radius * orbit_rate * (-np.sin(phase)[...,None] * direction + np.cos(phase)[...,None] * along)), axis=-1)
    def ground_at(t):
        t = np.asarray(t, dtype=float)
        phase = earth_rate * t
        return WGS84_A_M * np.stack((np.cos(lat)*np.cos(phase),np.cos(lat)*np.sin(phase),
                                     np.full_like(t,np.sin(lat))),axis=-1)
    def off_at(t):
        state=state_at(t)
        return float(_angle_deg(-state[:3],ground_at(t)-state[:3]))
    start = float(brentq(lambda t: off_at(t)-off_nadir_max_deg, -1000., 0., xtol=1e-9))
    end = float(brentq(lambda t: off_at(t)-off_nadir_max_deg, 0., 1000., xtol=1e-9))
    def los_rate(t):
        state=state_at(t);ground=ground_at(t)
        ground_dot=earth_rate*np.cross(np.array([0.,0.,1.]),ground)
        line=ground-state[:3];velocity=ground_dot-state[3:]
        line_unit=_unit(line)
        return np.linalg.norm((velocity-line_unit*np.dot(line_unit,velocity))/np.linalg.norm(line))
    optimized=minimize_scalar(lambda t:-los_rate(t),bounds=(start,end),method='bounded',options={'xatol':1e-8})
    numerical_peak=max(los_rate(start),los_rate(end),float(-optimized.fun))
    relative_central_rate = np.sqrt(orbit_rate**2 + earth_rate**2 * np.cos(lat)**2
                                    - 2*orbit_rate*earth_rate*np.cos(inc))
    ground_speed = earth_rate * WGS84_A_M * np.cos(lat)
    relative_speed = np.sqrt(orbit_speed**2 + ground_speed**2
                             - 2*orbit_speed*earth_rate*WGS84_A_M*np.cos(inc))
    return {
        'scope':'Spherical two-body circular overhead illustration; no J2, oblateness, atmosphere or finite exposure model',
        'altitude_m':height,'inclination_deg':float(inclination_deg),'latitude_deg':float(latitude_deg),
        'off_nadir_max_deg':float(off_nadir_max_deg),'mu_m3_s2':MU_M3_S2,'earth_radius_m':WGS84_A_M,
        'orbital_period_s':float(2*np.pi/orbit_rate),'orbit_speed_m_s':float(orbit_speed),
        'earth_rotation_rad_s':earth_rate,
        'maximum_ground_central_angle_deg':float(np.rad2deg(psi)),
        'formula_ground_angle':'psi=asin((R+h)/R*sin(theta))-theta',
        'formula_stationary_dwell':'2*psi/n',
        'stationary_earth_maximum_dwell_s':float(2*psi/orbit_rate),
        'formula_rotating_approx_dwell':'2*psi/sqrt(n^2+Omega^2*cos(latitude)^2-2*n*Omega*cos(inclination))',
        'rotating_earth_approx_dwell_s':float(2*psi/relative_central_rate),
        'rotating_earth_numerical_dwell_s':end-start,
        'rotating_dwell_approximation_error_s':float(2*psi/relative_central_rate)-(end-start),
        'stationary_earth_overhead_peak_rate_deg_s':float(np.rad2deg(orbit_speed/height)),
        'formula_inertial_overhead_peak_rate':'sqrt(v_orbit^2+v_ground^2-2*v_orbit*Omega*R*cos(i))/h',
        'rotating_earth_overhead_peak_formula_deg_s':float(np.rad2deg(relative_speed/height)),
        'rotating_earth_numerical_peak_rate_deg_s':float(np.rad2deg(numerical_peak)),
        'rate_formula_numerical_difference_deg_s':float(np.rad2deg(relative_speed/height-numerical_peak)),
        'note':'About 80 s and 0.8 deg/s describe geometry; neither value is used as a feasibility limit.'}
