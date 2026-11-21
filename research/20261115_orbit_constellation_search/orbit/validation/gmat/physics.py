"""Explicit unit/time/frame conventions for the GMAT comparison.

Input and ReportFile use an Earth-centred CoordinateSystem with ICRF axes.
GMAT performs its own ICRF/FK5 conversion internally.  This deliberately avoids
identifying its default EarthMJ2000Eq (FK5) axes with the model's GCRS axes.
No output fitted rotation, translation, epoch shift, or state adjustment is used.
"""
from decimal import Decimal
from pathlib import Path

import erfa
import numpy as np
from astropy.time import Time

from src.dynamics import J2, MU, R_EARTH

REPORT_FRAME = "EarthGCRS"
GMAT_JD_OFFSET = 2430000


def tai_mod_julian(epoch_utc):
    """GMAT TAI modified JD = JD(TAI)-2430000.0, not ordinary MJD.

    Preserve Astropy's two-part JD when formatting the script. GMAT converts
    this TAI epoch to its internal A1 time. ElapsedSecs are physical SI seconds;
    no UTC decimal-day subtraction is used, including at leap seconds.
    """
    t = Time(epoch_utc, scale="utc").tai
    return str(Decimal(str(t.jd1 - GMAT_JD_OFFSET)) + Decimal(str(t.jd2)))


def gcrs_to_gmat_icrf(state):
    """Earth-centred parallel ICRS axes: m,m/s -> km,km/s.

    Both models here use nonrelativistic Earth-centred Cartesian dynamics.
    This is an axes identification for that scope, not a barycentric-origin
    transform or a relativistic GCRS/BCRS conversion.
    """
    state = np.asarray(state, dtype=float)
    if state.shape[-1] != 6 or not np.all(np.isfinite(state)):
        raise ValueError("expected finite Cartesian state (...,6)")
    return state / 1000.0


def gmat_icrf_to_gcrs(state, *, frame=REPORT_FRAME, units="km,km/s"):
    if frame != REPORT_FRAME or units != "km,km/s":
        raise ValueError("GMAT report must use EarthGCRS (Origin=Earth, Axes=ICRF), km,km/s")
    state = np.asarray(state, dtype=float)
    if state.shape[-1] != 6 or not np.all(np.isfinite(state)):
        raise ValueError("expected finite Cartesian state (...,6)")
    return state * 1000.0


def write_frozen_cip_kernel(path, epoch_utc):
    """NAIF fixed TK frame, body z-axis = the unchanged model's epoch CIP.

    The matrix maps the custom body axes to SPICE J2000 (ICRF) axes. NAIF
    text-kernel matrices use column-major storage. The x/y orientation has no
    effect on an axisymmetric degree-2/order-0 field. No fitted rotation is used.
    """
    epoch=Time(epoch_utc,scale="utc").tt
    pole=erfa.c2i06a(epoch.jd1,epoch.jd2)[2]
    x=np.array([1.,0.,0.])-pole*pole[0]
    x/=np.linalg.norm(x)
    y=np.cross(pole,x)
    matrix=np.column_stack((x,y,pole))
    rows=[" ".join(f"{v:.17g}" for v in matrix[:,i]) for i in range(3)]
    Path(path).write_text("KPL/FK\n\n\\begindata\n"
                         "FRAME_ORBIT_FROZEN_CIP = 1890031\n"
                         "FRAME_1890031_NAME = 'ORBIT_FROZEN_CIP'\n"
                         "FRAME_1890031_CLASS = 4\n"
                         "FRAME_1890031_CLASS_ID = 1890031\n"
                         "FRAME_1890031_CENTER = 399\n"
                         "TKFRAME_1890031_SPEC = 'MATRIX'\n"
                         "TKFRAME_1890031_RELATIVE = 'J2000'\n"
                         "TKFRAME_1890031_MATRIX = (\n"+"\n".join(rows)+"\n)\n\\begintext\n",
                         encoding="ascii")
    return {"pole_gcrs":pole.tolist(),"body_to_icrf_matrix":matrix.tolist(),
            "storage":"NAIF text-kernel column-major", "frame_id":1890031,
            "frame_name":"ORBIT_FROZEN_CIP", "relative":"SPICE J2000 (ICRF)",
            "axis_source":"erfa.c2i06a(epoch.tt.jd1, epoch.tt.jd2)[2], identical to src.dynamics.Propagator.pole"}


def comparison_conventions(epoch_utc, force_model, axis_policy="native_earth"):
    if axis_policy not in {"native_earth","frozen_cip"}:
        raise ValueError("axis_policy must be native_earth or frozen_cip")
    epoch = Time(epoch_utc, scale="utc")
    pole = erfa.c2i06a(epoch.tt.jd1, epoch.tt.jd2)[2]
    return {
        "input_frame": "GCRS Earth-centred, ICRS-parallel axes",
        "gmat_frame_name": REPORT_FRAME,
        "gmat_frame_definition": {"Origin": "FrozenEarth" if axis_policy=="frozen_cip" else "Earth", "Axes": "ICRF"},
        "gmat_internal_frame": "MJ2000Eq/FK5; converted by GMAT CoordinateConverter and installed ICRF rotation data",
        "frame_conversion_scope": "Earth-centred nonrelativistic dynamics, parallel ICRS axes; no BCRS origin conversion or fitted correction",
        "input_units": "m,m/s",
        "gmat_units": "km,km/s",
        "length_scale": 1000.0,
        "epoch_utc": epoch_utc,
        "gmat_date_format": "TAIModJulian",
        "gmat_epoch": tai_mod_julian(epoch_utc),
        "gmat_julian_date_offset": GMAT_JD_OFFSET,
        "time": "UTC input -> Astropy TAI two-part JD -> GMAT TAI/A1; comparison by ElapsedSecs in SI seconds",
        "mu_m3_s2": MU,
        "mu_km3_s2": MU / 1e9,
        "equatorial_radius_m": R_EARTH,
        "equatorial_radius_km": R_EARTH / 1000.0,
        "j2": J2 if force_model == "j2" else 0.0,
        "j2_source": "current src.dynamics.J2: WGS84 normal-ellipsoid geometric J2geo, not EGM2008 J2dyn",
        "normalized_c20": float(-J2 / np.sqrt(5.0)) if force_model == "j2" else 0.0,
        "local_j2_axis_gcrs": pole.tolist(),
        "local_j2_axis_policy": "epoch IAU2006/2000A CIP held constant in GCRS",
        "axis_policy": axis_policy,
        "gmat_j2_axis_policy": ("custom FrozenEarth SPICE fixed TK frame; z equals model epoch CIP in ICRF/GCRS axes"
                                 if axis_policy=="frozen_cip" else
                                 "native Earth BodyFixed gravity axes, time-dependent GMAT precession/nutation, Earth rotation and polar motion"),
        "j2_axis_models_identical": force_model == "two_body" or axis_policy=="frozen_cip",
        "j2_axis_difference": ("No intended axis difference: fixed FK is generated directly from the model's epoch CIP before propagation, without outcome fitting. This validates the simplified frozen-axis model, not the physical time-varying Earth field."
                                if axis_policy=="frozen_cip" else
                                "For J2, native GMAT Earth axis evolves; current orbit model freezes epoch CIP. Numerical agreement does not prove axis model equivalence."),
        "custom_body_origin_scope": ("FrozenEarth is a custom central-body alias with Earth NAIF ID399 and DE405 SPK. Both input and output origins are FrozenEarth; no subtraction between GMAT default Earth/DE405 and custom-body SPK origins occurs. Only geocentric isolated-central-body relative states are compared."
                                     if axis_policy=="frozen_cip" else "GMAT native Earth origin"),
        "omitted_in_both": ["drag", "degree>2 harmonics", "tesseral terms", "Sun/Moon/other third-body gravity", "SRP", "relativity", "tides"],
        "observation_comparison_scope": "GMAT propagated states passed through the existing orbit observation geometry; propagation sensitivity only, not independent geometry verification",
    }
