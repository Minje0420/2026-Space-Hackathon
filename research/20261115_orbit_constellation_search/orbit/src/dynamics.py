"""Circular osculating GCRS initial states; DOP853 two-body / Cartesian J2.

The J2 symmetry axis is the epoch celestial intermediate pole (CIP), frozen
over the mission.  This explicitly neglects pole evolution in the force model;
the GCRS/ITRS frame transformation itself uses the time-dependent IAU model.
No TLE synthesis, SGP4, drag, harmonics beyond J2, third bodies or relativity.
"""
import erfa
import numpy as np
from scipy.integrate import solve_ivp

from .frames import FrameContext

# WGS84 defining GM and semi-major axis; normal-ellipsoid geometric J2.
# This is J2geo, not a fitted EGM2008 geopotential coefficient (see REFERENCES).
MU = 3.986004418e14  # m^3 s^-2
R_EARTH = 6378137.0  # m
J2 = 1.082629821313e-3
TROPICAL_YEAR_S = 365.2421897 * 86400.0


def orbital_period(altitude_m):
    return 2 * np.pi * np.sqrt((R_EARTH + float(altitude_m))**3 / MU)


def sso_inclination_deg(altitude_m):
    """First-order circular J2 nodal-rate design, not osculating optimization."""
    a = R_EARTH + float(altitude_m)
    n = np.sqrt(MU / a**3)
    return float(np.rad2deg(np.arccos(-(2 * np.pi / TROPICAL_YEAR_S) /
                                     (1.5 * J2 * n * (R_EARTH / a)**2))))


def circular_initial_state(satellite):
    """Elements referenced to GCRS x/y plane and x axis at mission epoch."""
    a = R_EARTH + float(satellite["altitude_m"])
    inc, raan, arg = np.deg2rad([satellite["inclination_deg"], satellite["raan_deg"],
                               satellite["argument_of_latitude_deg"]])
    p = np.array([np.cos(raan), np.sin(raan), 0.0])
    q = np.array([-np.sin(raan)*np.cos(inc), np.cos(raan)*np.cos(inc), np.sin(inc)])
    return np.concatenate((a * (np.cos(arg)*p + np.sin(arg)*q),
                           np.sqrt(MU/a) * (-np.sin(arg)*p + np.cos(arg)*q)))


def analytic_circular_state(satellite, times):
    times = np.asarray(times, dtype=float)
    y0 = circular_initial_state(satellite)
    a = R_EARTH + float(satellite["altitude_m"])
    n = np.sqrt(MU/a**3)
    ct, st = np.cos(n*times)[..., None], np.sin(n*times)[..., None]
    return np.concatenate((ct*y0[:3] + st*y0[3:]/n,
                           -n*st*y0[:3] + ct*y0[3:]), axis=-1)


def acceleration(position, pole=None, force_model="j2"):
    r = np.asarray(position, dtype=float)
    r2 = float(r @ r)
    rn = np.sqrt(r2)
    result = -MU * r / rn**3
    if force_model == "j2":
        pole = np.array([0.0, 0.0, 1.0]) if pole is None else pole
        q = float(r @ pole)
        result += (1.5 * J2 * MU * R_EARTH**2 / rn**5) * ((5*q*q/r2 - 1)*r - 2*q*pole)
    elif force_model != "two_body":
        raise ValueError("force_model must be 'two_body' or 'j2'")
    return result


class Propagator:
    def __init__(self, mission, parameters=None):
        self.mission = mission
        self.parameters = parameters or {}
        self.duration_s = float(mission["duration_s"])
        self.force_model = self.parameters.get("force_model", "j2")
        if self.force_model not in {"two_body", "j2"}:
            raise ValueError("force_model must be 'two_body' or 'j2'")
        self.rtol = float(self.parameters.get("rtol", 1e-10))
        self.atol = float(self.parameters.get("atol", 1e-5))
        self.max_step_s = float(self.parameters.get("max_step_s", 120.0))
        if not 0 < self.rtol < 1 or self.atol <= 0 or self.max_step_s <= 0:
            raise ValueError("invalid positive integration tolerances or step")
        self.frames = FrameContext(mission["epoch_utc"])
        epoch = self.frames.epoch.tt
        self.pole = erfa.c2i06a(epoch.jd1, epoch.jd2)[2].copy()
        self.solutions = {}
        self._satellites = {x["satellite_id"]: x for x in mission["satellites"]}

    def initial_state(self, satellite):
        satellite = self._satellites[satellite] if isinstance(satellite, str) else satellite
        return circular_initial_state(satellite)

    def _solution(self, satellite):
        satellite = self._satellites[satellite] if isinstance(satellite, str) else satellite
        key = satellite["satellite_id"]
        if key not in self.solutions:
            def rhs(t, state):
                return np.concatenate((state[3:], acceleration(state[:3], self.pole, self.force_model)))
            sol = solve_ivp(rhs, (0.0, self.duration_s), self.initial_state(satellite),
                            method="DOP853", rtol=self.rtol, atol=self.atol,
                            max_step=self.max_step_s, dense_output=True)
            if not sol.success:
                raise RuntimeError(f"{key}: propagation failed: {sol.message}")
            self.solutions[key] = sol
        return self.solutions[key]

    def state(self, satellite, times):
        times = np.asarray(times, dtype=float)
        if not np.all(np.isfinite(times)) or np.any(times < 0) or np.any(times > self.duration_s):
            raise ValueError("propagation times must lie in [0, mission.duration_s]")
        return np.moveaxis(self._solution(satellite).sol(times), 0, -1)

    def metadata(self):
        return {
            "force_model": self.force_model,
            "integrator": "scipy.solve_ivp DOP853, dense output",
            "rtol": self.rtol, "atol": self.atol, "max_step_s": self.max_step_s,
            "mu_m3_s2": MU, "equatorial_radius_m": R_EARTH, "j2": J2,
            "j2_source": "NGA WGS84 Table 3.5 geometric normal-ellipsoid J2geo; simplified Earth, not measured EGM2008 J2dyn",
            "initial_elements": "circular osculating; a=WGS84 equatorial radius+altitude; i/RAAN/u referred to GCRS axes",
            "j2_axis": "frozen mission-epoch IAU 2006/2000A celestial intermediate pole in GCRS",
            "j2_axis_gcrs": self.pole.tolist(),
            "omitted_forces": "drag, J3+, tesseral, Sun/Moon gravity, SRP, relativity; secular pole change",
            "evaluations": {k: int(v.nfev) for k, v in self.solutions.items()},
        }
