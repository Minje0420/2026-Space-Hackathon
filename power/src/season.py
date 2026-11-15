"""Beta angle, eclipse fraction and panel sizing over a year (proposal p.19).

Circular orbit with J2 nodal regression; Sun from the same low-order model as
power.model. Cylindrical Earth shadow for the eclipse fraction. Standard
library only; no file writes.
"""
from datetime import datetime, timedelta, timezone
import math

from .model import solar_vector

MU_KM3_S2, R_KM, J2 = 398600.4418, 6378.137, 1.08262668e-3


def nodal_rate_rad_s(altitude_km, inclination_deg):
    a = R_KM+altitude_km
    n = math.sqrt(MU_KM3_S2/a**3)
    return -1.5*n*J2*(R_KM/a)**2*math.cos(math.radians(inclination_deg))


def beta_deg(raan_rad, inclination_deg, sun):
    i = math.radians(inclination_deg)
    normal = (math.sin(i)*math.sin(raan_rad), -math.sin(i)*math.cos(raan_rad), math.cos(i))
    norm = math.sqrt(sum(x*x for x in sun))
    return math.degrees(math.asin(sum(a*b/norm for a, b in zip(normal, sun))))


def eclipse_fraction(altitude_km, beta):
    r = R_KM+altitude_km
    b = math.radians(abs(beta))
    if b >= math.asin(R_KM/r):
        return 0.0
    return math.acos(math.sqrt(altitude_km**2+2*R_KM*altitude_km)/(r*math.cos(b)))/math.pi


def required_sunlit_generation_w(load_w, eclipse, charge_eff, discharge_eff, margin):
    """Sunlit array power that serves the load directly and recharges the
    eclipse energy through the battery, times the design margin."""
    return margin*load_w*((1-eclipse)+eclipse/(charge_eff*discharge_eff))/(1-eclipse)


def season_table(epoch_utc, days, altitude_km, inclination_deg, raan0_deg):
    epoch = datetime.fromisoformat(epoch_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
    rate = nodal_rate_rad_s(altitude_km, inclination_deg)
    rows = []
    for day in range(days):
        t = day*86400.0
        raan = math.radians(raan0_deg)+rate*t
        sun = solar_vector(epoch.isoformat().replace("+00:00", "Z"), t)
        b = beta_deg(raan, inclination_deg, sun)
        rows.append({"date": (epoch+timedelta(days=day)).date().isoformat(), "day": day,
                     "raan_deg": math.degrees(raan) % 360, "beta_deg": b,
                     "eclipse_fraction": eclipse_fraction(altitude_km, b)})
    return rows
