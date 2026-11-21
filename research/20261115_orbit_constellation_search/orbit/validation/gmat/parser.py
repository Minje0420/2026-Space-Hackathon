"""Parse actual GMAT ReportFile Cartesian states; reject ambiguous frames/units."""
from pathlib import Path
import numpy as np
from scipy.interpolate import CubicHermiteSpline,CubicSpline


def parse_report(path, *, columns, duration_s, sample_step_s, frame='GCRS', units='km,km/s', timestamp_tolerance_s=1e-5, uniform_grid=True):
    if frame != 'GCRS' or units != 'km,km/s':
        raise ValueError('Unsupported or mismatched report frame/units')
    lines = [line.strip() for line in Path(path).read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    if not lines or lines[0].split() != list(columns) or len(columns) != 7:
        raise ValueError('Missing/corrupt report header or unexpected coordinate columns: '+str(path))
    # GMAT Report may repeat its identical header on a later explicit command.
    # Accept that exact header only; unexpected frame/column text still fails.
    numeric_lines=[line for line in lines[1:] if line.split()!=list(columns)]
    try:
        data = np.array([[float(x.replace('D','E')) for x in line.split()] for line in numeric_lines], dtype=float)
    except (ValueError, TypeError) as exc:
        raise ValueError('Corrupt numeric GMAT report: '+str(path)) from exc
    if data.ndim != 2 or data.shape[1] != 7 or len(data) < 2 or not np.all(np.isfinite(data)):
        raise ValueError('Missing, ragged or nonfinite GMAT output')
    times, states = data[:,0], data[:,1:] * 1000.0
    if np.any(np.diff(times) <= 0):
        raise ValueError('GMAT timestamps must strictly increase')
    if abs(times[0]) > timestamp_tolerance_s or abs(times[-1]-duration_s) > timestamp_tolerance_s:
        raise ValueError('GMAT output does not cover requested epoch/horizon')
    if uniform_grid:
        expected = np.unique(np.r_[np.arange(0.,duration_s,sample_step_s),float(duration_s)])
        if len(times) != len(expected) or np.max(np.abs(times-expected)) > timestamp_tolerance_s:
            raise ValueError('Missing samples or mismatched GMAT time grid')
    elif np.max(np.diff(times))>sample_step_s+timestamp_tolerance_s:
        raise ValueError('Missing samples: GMAT report gap exceeds declared maximum step')
    # Retain actual printed elapsed times: compare the local state at these
    # times, rather than silently snapping GMAT output to a nominal grid.
    # Earth LEO validation only: catches the common m -> km conversion twice/never.
    radius = np.linalg.norm(states[:,:3],axis=1)
    speed = np.linalg.norm(states[:,3:],axis=1)
    if np.any((radius < 6e6)|(radius > 9e6)|(speed < 5000)|(speed > 10000)):
        raise ValueError('Cartesian scale inconsistent with supported Earth LEO km/km/s output')
    return times, states


class ReportTrajectory:
    """Position/velocity Hermite interpolation of GMAT's own output, no extrapolation."""
    def __init__(self, reports):
        self.splines = {sid: CubicHermiteSpline(t,y[:,:3],y[:,3:],axis=0,extrapolate=True)
                        for sid,(t,y) in reports.items()}
        # Velocity comes from GMAT's own velocity data. Differentiating position
        # interpolation would amplify double-day elapsed-time quantization.
        self.velocities={sid:CubicSpline(t,y[:,3:],axis=0,extrapolate=True) for sid,(t,y) in reports.items()}

    def state(self, satellite, times):
        sid = satellite if isinstance(satellite,str) else satellite['satellite_id']
        spline = self.splines[sid]
        times = np.asarray(times,dtype=float)
        # GMAT double-day epoch roundoff can leave the nominal final endpoint
        # short by <10 us. Permit only this checked endpoint quantization.
        if np.any(times < spline.x[0]-1e-5) or np.any(times > spline.x[-1]+1e-5):
            raise ValueError('External trajectory extrapolation forbidden')
        return np.concatenate((spline(times),self.velocities[sid](times)),axis=-1)
