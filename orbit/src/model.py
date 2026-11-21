"""Continuous geometric LEO access; the shared runner owns serialization.

No weather, pointing dynamics, scheduling, or methane detection is inferred.
"""
from functools import lru_cache
import numpy as np
from scipy.optimize import brentq, minimize_scalar
from scipy.interpolate import CubicSpline
from .dynamics import Propagator


def sample_times(duration, step):
    if not np.isfinite(step) or step <= 0:
        raise ValueError('Time step must be finite and positive')
    return np.unique(np.r_[np.arange(0., duration, step), float(duration)])


def continuous_windows(times, margins, evaluate, tolerance=0.001):
    """Refine boundaries and recover grazing passes between negative samples.

    LEO event grid <=120s assumes one local access maximum per bracket.
    Zero-duration tangencies are excluded. Internal boundaries use the feasible
    side of the root bracket. Mission edges clip [start,end).
    """
    times, margins = np.asarray(times), np.asarray(margins)
    candidates = list(zip(times.tolist(), margins.tolist()))
    for i in range(len(times)):
        left, right = max(0,i-1), min(len(times)-1,i+1)
        if -0.5 <= margins[i] < 0 and margins[i] >= margins[left] and margins[i] >= margins[right]:
            peak = minimize_scalar(lambda t: -evaluate(t), bounds=(times[left], times[right]),
                                   method='bounded', options={'xatol': tolerance/4})
            if -peak.fun > 0:
                candidates.append((float(peak.x), float(-peak.fun)))
    candidates.sort()
    intervals = []
    start = float(times[0]) if candidates[0][1] >= 0 else None
    for (a, fa), (b, fb) in zip(candidates, candidates[1:]):
        if (fa >= 0) != (fb >= 0):
            root = float(brentq(evaluate, a, b, xtol=tolerance/8))
            if evaluate(root) < 0:
                outside, inside = root, b if fb >= 0 else a
                while abs(inside - outside) > tolerance / 8:
                    midpoint = (inside + outside) / 2
                    if midpoint in (inside, outside):
                        break
                    if evaluate(midpoint) >= 0:
                        inside = midpoint
                    else:
                        outside = midpoint
                root = inside
            if fb >= 0:
                start = root
            elif start is not None:
                if root-start > tolerance:
                    intervals.append((start, root))
                start = None
    if start is not None and times[-1]-start > tolerance:
        intervals.append((start, float(times[-1])))
    return intervals


class AccessAnalysis:
    def __init__(self, request):
        self.request, self.mission, self.parameters = request, request['mission'], request['parameters']
        self.duration = float(self.mission['duration_s'])
        self.step = float(self.parameters.get('event_step_s', 60.))
        self.tolerance = float(self.parameters.get('event_tolerance_s', 0.001))
        if not 0 < self.step <= 120 or not 0 < self.tolerance <= 0.1:
            raise ValueError('event_step_s must be in (0,120]; event_tolerance_s in (0,0.1]')
        if self.parameters.get('cloud_fraction', 0) != 0:
            raise ValueError('No weather data: only clear-sky cloud_fraction=0 is supported')
        if any(f['altitude_m'] < 0 for f in self.mission['facilities']):
            raise ValueError('Below-ellipsoid targets need terrain/occultation data; unsupported')
        self.propagator = Propagator(self.mission, self.parameters)
        self.frames = self.propagator.frames
        self._grounds = {f['facility_id']: self.frames.ground(f) for f in self.mission['facilities']}
        self.grid = sample_times(self.duration, self.step)
        frame_step = float(self.parameters.get('frame_interpolation_step_s',60.))
        if not 0 < frame_step <= 60:
            raise ValueError('frame_interpolation_step_s must be in (0,60]')
        frame_grid = sample_times(self.duration,frame_step)
        # Cubic matrix/Sun interpolation accelerates scalar event refinements.
        # <=60s knots; validated against direct ERFA transforms in tests/report.
        self.rotation_at = CubicSpline(frame_grid,self.frames.rotation(frame_grid),axis=0)
        self.sun_at = CubicSpline(frame_grid,self.frames.sun_itrs(frame_grid),axis=0)
        self.rotations = self.rotation_at(self.grid)
        self.suns = self.sun_at(self.grid)
        self.constraints = self.mission['constraints']

    def geometry(self, positions_itrs, sun_itrs, facility):
        ground, up = self._grounds[facility['facility_id']]
        pos = np.asarray(positions_itrs)
        los = ground-pos
        distance = np.linalg.norm(los, axis=-1)
        cosine_off = np.sum(los*(-pos), axis=-1)/(distance*np.linalg.norm(pos, axis=-1))
        # Exact straight-line WGS84 ellipsoid limb, including elevated targets.
        # The signed tangent discriminant has the same sign as clear LOS.
        scale = np.array([6378137.,6378137.,6356752.314245179])
        g = ground/scale
        d = (pos-ground)/scale
        limb_margin = (np.sum(d*g,axis=-1)/np.linalg.norm(d,axis=-1)
                       + np.sqrt(max(0.,float(g@g)-1.)))
        topocentric_sun = np.asarray(sun_itrs)-ground
        sun_sin = np.sum(topocentric_sun*up, axis=-1)/np.linalg.norm(topocentric_sun, axis=-1)
        off = np.rad2deg(np.arccos(np.clip(cosine_off, -1, 1)))
        sun_el = np.rad2deg(np.arcsin(np.clip(sun_sin, -1, 1)))
        off_limit = self.constraints['off_nadir_max_deg']
        sun_limit = self.constraints['min_sun_elevation_deg']
        margin = np.minimum.reduce([cosine_off-np.cos(np.deg2rad(off_limit)), limb_margin,
                                    sun_sin-np.sin(np.deg2rad(sun_limit))])
        # The exported angles must satisfy the same comparison as event roots.
        outside = (off > off_limit) | (sun_el < sun_limit)
        margin = np.where(outside, np.minimum(margin, -np.finfo(float).eps), margin)
        return margin, off, sun_el

    def windows(self):
        result = []
        for sat in self.mission['satellites']:
            state = self.propagator.state(sat, self.grid)
            pos = np.einsum('nij,nj->ni', self.rotations, state[:, :3])
            for facility in self.mission['facilities']:
                margins = self.geometry(pos, self.suns, facility)[0]

                @lru_cache(maxsize=8192)
                def at(t):
                    p = self.rotation_at(t) @ self.propagator.state(sat, t)[:3]
                    return self.geometry(p, self.sun_at(t), facility)

                intervals = continuous_windows(self.grid, margins, lambda t: float(at(t)[0]), self.tolerance)
                for start, end in intervals:
                    probes = np.linspace(start, end, 9)
                    gs = [at(float(t)) for t in probes]
                    # On a short LEO pass off-nadir has one minimum; sunlight
                    # varies smoothly. Include endpoints and bounded extrema.
                    mx = minimize_scalar(lambda t: -float(at(t)[1]), bounds=(start,end), method='bounded')
                    mn = minimize_scalar(lambda t: float(at(t)[2]), bounds=(start,end), method='bounded')
                    maxoff = max([float(g[1]) for g in gs]+[-float(mx.fun)])
                    minsun = min([float(g[2]) for g in gs]+[float(mn.fun)])
                    result.append({'window_id': f"{sat['satellite_id']}:{facility['facility_id']}:{len(result)+1:06d}",
                                   'satellite_id': sat['satellite_id'], 'facility_id': facility['facility_id'],
                                   'start_s': start, 'end_s': end, 'off_nadir_max_deg': maxoff,
                                   'sun_elevation_min_deg': minsun, 'cloud_fraction': 0.0})
        return sorted(result, key=lambda w: (w['start_s'],w['satellite_id'],w['facility_id']))

    def ephemeris(self):
        # ADCS currently accepts at most 5 s between Cartesian states. Research
        # requests may explicitly choose coarser exports, but those are not
        # downstream-ready without a new dense request and new provenance.
        times = sample_times(self.duration, float(self.parameters.get('ephemeris_step_s',5.)))
        rows = []
        names = ['x_m','y_m','z_m','vx_m_s','vy_m_s','vz_m_s']
        for sat in self.mission['satellites']:
            for t, state in zip(times,self.propagator.state(sat,times)):
                rows.append({'satellite_id':sat['satellite_id'],'time_s':float(t),'frame':'GCRS',
                             **dict(zip(names, map(float,state)))})
        return rows


def run_model(request, inputs):
    if request['operation'] != 'analyze' or inputs:
        raise ValueError('orbit supports analyze with mission settings and no file inputs')
    analysis = AccessAnalysis(request)
    return {'ephemeris': analysis.ephemeris(), 'observation_windows': analysis.windows()}
