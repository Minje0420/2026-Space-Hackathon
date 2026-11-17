"""ADCS component load and slew energy (component spec 2026-11-15, 500 km, 1.1 deg/s).

Average loads come from the spec table (public datasheets where available,
otherwise marked as estimates). Slew energy is recomputed from the reaction
wheel datasheet peak power instead of the ADCS nominal 0.047 Wh example.
Concept-design numbers only; manufacturer confirmation is still required.
"""
import math

# name, quantity, average W per unit (low, high), peak W per unit, source
# Updated 2026-11-16 to the ADCS team's parts (adcs/docs/ADCS_POWER.md): MEMS gyro always on,
# FOG only around imaging passes (7 W x 6-8 % duty), RW4-0.4 wheels (datasheet power TBD,
# estimated from sibling models). GNSS stays from the component spec (not in the ADCS list).
COMPONENTS = (
    ("star_tracker", 2, (1.0, 1.0), 1.0, "Rocket Lab ST-16RT2: max 1 W each (ADCS_POWER.md uses the max)"),
    ("reaction_wheel", 4, (0.5, 1.0), None,
     "Rocket Lab RW4-0.4: datasheet TBD; RW3-0.06 0.5 W @0.06 Nms, RW4-1.0 1.4 W @0.2 Nms (ADCS_POWER.md)"),
    ("mems_gyro", 1, (1.5, 1.5), 2.0, "Safran STIM300: 1.5 W typical, 2 W max"),
    ("fog_gyro_duty_average", 1, (0.4, 0.6), 7.0, "Astrix NS 7 W, on 15-20 min per pass, 6-8 % duty"),
    ("magnetorquer_and_sensors", 1, (0.4, 0.4), 0.4, "magnetorquers ~0.1 W average + magnetometer/sun sensors 0.3 W (estimate)"),
    ("gnss", 1, (1.0, 1.0), 1.0, "component spec 2026-11-15 estimate"),
)

RW_TORQUE_MAX_NM = 0.020      # at 0.12 Nms, 28 V
RW_MOMENTUM_PEAK_NMS = 0.18
RW_MOMENTUM_NOMINAL_NMS = 0.06
RW_PEAK_POWER_W = 60.0


def adcs_load_summary(budget_w=9.5, components=COMPONENTS):   # budget 8 -> 9.5 W (team decision 2026-11-17)
    """Average ADCS load range and the spec rule: above budget -> move GNSS to the bus."""
    low = sum(q*a[0] for _, q, a, _, _ in components)
    high = sum(q*a[1] for _, q, a, _, _ in components)
    gnss = sum(q*a[1] for n, q, a, _, _ in components if n == "gnss")
    if high <= budget_w + 1e-12:
        action, adcs_w, bus_extra_w = "fits_budget", budget_w, 0.0
    elif high - gnss <= budget_w + 1e-12:
        action, adcs_w, bus_extra_w = "move_gnss_to_bus", budget_w, gnss
    else:
        action, adcs_w, bus_extra_w = "raise_adcs_budget", high, 0.0
    return {"average_low_w": low, "average_high_w": high, "budget_w": budget_w,
            "margin_w": budget_w - high, "action": action,
            "adcs_budget_w_used": adcs_w, "extra_bus_load_w": bus_extra_w}


def slew_energy_wh(duration_s, peak_torque_nm, *, wheels=4, pyramid_beta_deg=54.7356,
                   bias_momentum_nms=RW_MOMENTUM_NOMINAL_NMS, peak_momentum_nms=0.0,
                   model="datasheet_scaled"):
    """Incremental electrical energy above steady wheel power for one slew.

    datasheet_peak   : every wheel at datasheet peak power for the whole slew (upper bound).
    datasheet_scaled : peak power scaled by per-wheel torque / max torque and by
                       wheel momentum / peak momentum (power ~ torque x speed).
    Bang-bang slews apply |torque| for the whole duration.
    """
    if duration_s <= 0:
        return 0.0
    if model == "datasheet_peak":
        return wheels*RW_PEAK_POWER_W*duration_s/3600.0
    if model != "datasheet_scaled":
        raise ValueError("model must be datasheet_peak or datasheet_scaled")
    # Body torque about one axis shared by 4 pyramid wheels: tau_i = tau / (4 cos beta).
    per_wheel = peak_torque_nm/(wheels*math.cos(math.radians(pyramid_beta_deg)))
    torque_ratio = min(1.0, per_wheel/RW_TORQUE_MAX_NM)
    momentum_ratio = min(1.0, (bias_momentum_nms + peak_momentum_nms)/RW_MOMENTUM_PEAK_NMS)
    return wheels*RW_PEAK_POWER_W*torque_ratio*momentum_ratio*duration_s/3600.0


def bang_bang_duration_s(angle_deg, inertia_kgm2, torque_nm):
    """Rest-to-rest slew time at constant torque: t = 2 sqrt(theta I / T)."""
    return 2.0*math.sqrt(math.radians(angle_deg)*inertia_kgm2/torque_nm)
