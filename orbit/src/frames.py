"""IAU 2006/2000A GCRS/ITRS rotations, with explicitly offline IERS EOP.

This is an ERFA celestial-to-terrestrial transformation, not a GMST-only
rotation.  Missing EOP dates use the nearest bundled table endpoint; metadata
reports that approximation.  No network downloads or atmosphere/refraction.
"""
from importlib.metadata import version
from pathlib import Path
import hashlib

import erfa
import numpy as np
from astropy import units as u
from astropy.coordinates import EarthLocation, get_sun
from astropy.time import Time, TimeDelta
from astropy.utils import iers

iers.conf.auto_download = False
iers.conf.auto_max_age = None
iers.conf.iers_degraded_accuracy = "warn"


class FrameContext:
    """Reusable epoch and IERS table; vector methods preserve scalar shape."""

    def __init__(self, epoch_utc):
        self.epoch = Time(epoch_utc, scale="utc")
        self.eop = iers.IERS_Auto.open()
        self._statuses = set()
        self._sample_mjd_min = float("inf")
        self._sample_mjd_max = float("-inf")

    def times(self, seconds):
        # Physical elapsed SI seconds, rather than adding UTC decimal days.
        return self.epoch + TimeDelta(np.asarray(seconds, dtype=float), format="sec")

    def rotation(self, seconds):
        """GCRS Cartesian positions -> ITRS (no velocity operation)."""
        t = self.times(seconds)
        dut1, stat1 = self.eop.ut1_utc(t, return_status=True)
        xp, yp, stat2 = self.eop.pm_xy(t, return_status=True)
        self._statuses.update(np.asarray(stat1).reshape(-1).tolist())
        self._statuses.update(np.asarray(stat2).reshape(-1).tolist())
        self._sample_mjd_min = min(self._sample_mjd_min, float(np.min(t.utc.mjd)))
        self._sample_mjd_max = max(self._sample_mjd_max, float(np.max(t.utc.mjd)))
        # Explicitly use the table interpolation/endpoints, avoiding hidden
        # Time's IERS lookup or a different IERS data source.
        t.delta_ut1_utc = dut1.to_value(u.s)
        return erfa.c2t06a(t.tt.jd1, t.tt.jd2, t.ut1.jd1, t.ut1.jd2,
                          xp.to_value(u.rad), yp.to_value(u.rad))

    def sun_gcrs(self, seconds):
        """Geocentric apparent Sun vector, metres, Astropy built-in ERFA epv00."""
        return np.moveaxis(get_sun(self.times(seconds)).cartesian.xyz.to_value(u.m), 0, -1)

    def sun_itrs(self, seconds):
        return np.einsum("...ij,...j->...i", self.rotation(seconds), self.sun_gcrs(seconds))

    @staticmethod
    def ground(facility):
        """WGS84 ellipsoidal Cartesian location and geodetic outward normal."""
        lat, lon = np.deg2rad([facility["latitude_deg"], facility["longitude_deg"]])
        loc = EarthLocation.from_geodetic(facility["longitude_deg"] * u.deg,
                                         facility["latitude_deg"] * u.deg,
                                         facility["altitude_m"] * u.m,
                                         ellipsoid="WGS84")
        xyz = np.array([q.to_value(u.m) for q in loc.geocentric])
        up = np.array([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])
        return xyz, up

    def metadata(self):
        mjds = np.asarray(self.eop["MJD"].to_value(u.day), dtype=float)
        return {
            "frame_model": "ERFA c2t06a: IAU 2006 precession / 2000A nutation, UT1 Earth rotation, polar motion",
            "time": "UTC epoch + elapsed SI seconds; TT precession/nutation; UT1 rotation; ERFA leap seconds",
            "sun": "Astropy get_sun / ERFA epv00 built-in geocentric GCRS, no refraction",
            "astropy": version("astropy"),
            "pyerfa": version("pyerfa"),
            "astropy_iers_data": version("astropy-iers-data"),
            "iers_table": type(self.eop).__name__,
            "iers_source": str(self.eop.meta.get("data_url", self.eop.meta.get("data_path", "bundled IERS-A"))),
            "iers_bundled_file_sha256": hashlib.sha256(Path(iers.IERS_A_FILE).read_bytes()).hexdigest(),
            "leap_seconds_bundled_file_sha256": hashlib.sha256(Path(iers.IERS_LEAP_SECOND_FILE).read_bytes()).hexdigest(),
            "iers_mjd_range": [float(mjds.min()), float(mjds.max())],
            "requested_mjd_range": ([self._sample_mjd_min, self._sample_mjd_max]
                                    if np.isfinite(self._sample_mjd_min) else None),
            "iers_status_codes_used": sorted(int(x) for x in self._statuses),
            "eop_endpoint_approximation_used": bool(any(x < 0 for x in self._statuses)),
            "eop_policy": "offline bundled IERS-A; outside range: nearest UT1-UTC and polar-motion endpoint (not precision EOP)",
            "ground": "ITRS WGS84 ellipsoid, geodetic altitude and surface normal",
        }
