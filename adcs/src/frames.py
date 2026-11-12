"""Independent ADCS Earth orientation, aligned with contract GCRS/ITRS.

IAU 2006/2000A via ERFA, offline bundled IERS-A UT1 and polar motion.
No other discipline implementation is imported. EOP endpoint use is disclosed.
"""
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path
import hashlib

import erfa
import numpy as np
from astropy import units as u
from astropy.coordinates import EarthLocation
from astropy.time import Time, TimeDelta
from astropy.utils import iers
from scipy.interpolate import CubicSpline

iers.conf.auto_download = False
iers.conf.auto_max_age = None
iers.conf.iers_degraded_accuracy = 'warn'


class FrameContext:
    def __init__(self, epoch_utc):
        self.epoch = Time(epoch_utc, scale='utc')
        self.eop = iers.IERS_Auto.open()
        self.statuses = set()

    def times(self, seconds):
        return self.epoch + TimeDelta(np.asarray(seconds, dtype=float), format='sec')

    def rotation(self, seconds):
        """GCRS positions to ITRS; transpose for ITRS to GCRS."""
        t = self.times(seconds)
        dut1, s1 = self.eop.ut1_utc(t, return_status=True)
        xp, yp, s2 = self.eop.pm_xy(t, return_status=True)
        self.statuses.update(np.asarray(s1).reshape(-1).tolist())
        self.statuses.update(np.asarray(s2).reshape(-1).tolist())
        t.delta_ut1_utc = dut1.to_value(u.s)
        return erfa.c2t06a(t.tt.jd1,t.tt.jd2,t.ut1.jd1,t.ut1.jd2,
                          xp.to_value(u.rad),yp.to_value(u.rad))

    @staticmethod
    def ground_itrs(facility):
        loc = EarthLocation.from_geodetic(facility['longitude_deg']*u.deg,
              facility['latitude_deg']*u.deg,facility['altitude_m']*u.m,ellipsoid='WGS84')
        return np.array([q.to_value(u.m) for q in loc.geocentric])

    def ground_gcrs(self, facility, seconds):
        return np.einsum('...ji,j->...i',self.rotation(seconds),self.ground_itrs(facility))

    def ground_spline(self, facility, start, end, step=60.):
        if not np.isfinite(step) or not 0 < step <= 60:
            raise ValueError('frame_interpolation_step_s must be in (0,60]')
        if not start < end:
            raise ValueError('Ground interpolation needs positive time span')
        times = np.unique(np.r_[np.arange(start,end,step),float(end)])
        # CubicSpline degenerates to a line/parabola with 2/3 knots. Short
        # reference spans need four points too, otherwise even a <=60s knot
        # interval can have metre-level rotational chord error.
        if len(times)<4:
            times=np.linspace(start,end,4)
        return CubicSpline(times,self.ground_gcrs(facility,times),axis=0,extrapolate=False)

    def metadata(self):
        return {'earth_rotation_model':'iau2006_2000a',
          'frame_model':'ERFA c2t06a: IAU 2006 precession/2000A nutation, UT1 rotation, xp/yp polar motion',
          'time':'UTC epoch + elapsed SI seconds; TT precession/nutation; UT1 rotation',
          'iers_table':type(self.eop).__name__,
          'iers_mjd_range':[float(np.min(self.eop['MJD'].to_value(u.day))),float(np.max(self.eop['MJD'].to_value(u.day)))],
          'iers_status_codes_used':sorted(int(v) for v in self.statuses),
          'eop_endpoint_approximation_used':any(v<0 for v in self.statuses),
          'eop_policy':'Offline bundled IERS-A; outside range nearest UT1-UTC/xp/yp endpoint; not precision EOP',
          'iers_bundled_file_sha256':hashlib.sha256(Path(iers.IERS_A_FILE).read_bytes()).hexdigest(),
          'leap_seconds_bundled_file_sha256':hashlib.sha256(Path(iers.IERS_LEAP_SECOND_FILE).read_bytes()).hexdigest(),
          'astropy':version('astropy'),'pyerfa':version('pyerfa'),
          'astropy_iers_data':version('astropy-iers-data'),
          'ground':'ITRS WGS84 ellipsoidal location; no terrain or refraction; IAU model without observed dX/dY'}


@lru_cache(maxsize=8)
def frame_context(epoch):
    return FrameContext(epoch)
