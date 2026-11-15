"""MPPT controller (proposal p.19, Table 4: "MPPT").

Solar array: ideal single-diode model per cell with irradiance and temperature
dependence (series/shunt resistance neglected). Controller: perturb-and-observe
(P&O) on the array operating voltage, the standard hill-climbing MPPT.

All cell numbers are illustrative assumptions for a triple-junction space cell,
not a selected datasheet. Standard library only; no file writes.
"""
from dataclasses import dataclass
import math

K_B, Q_E = 1.380649e-23, 1.602176634e-19


@dataclass(frozen=True)
class CellParameters:
    isc_a: float = 0.50           # short-circuit current at 1361 W/m2, 28 C (assumed)
    voc_v: float = 2.70           # open-circuit voltage at 28 C (assumed)
    ideality: float = 3.6         # ~1.2 per junction x 3 junctions (assumed)
    disc_temp_coeff_a_per_c: float = 0.0003
    voc_temp_coeff_v_per_c: float = -0.0062
    reference_temp_c: float = 28.0
    reference_irradiance_w_m2: float = 1361.0


class PVString:
    """Series string of identical cells: I(V) = Iph - I0(exp(V/(N n Vt)) - 1)."""

    def __init__(self, cells_in_series=8, strings=2, cell=CellParameters()):
        if cells_in_series < 1 or strings < 1:
            raise ValueError("cells_in_series and strings must be >= 1")
        self.ns, self.np, self.cell = cells_in_series, strings, cell

    def _params(self, irradiance_w_m2, temp_c):
        c = self.cell
        g = max(0.0, irradiance_w_m2)/c.reference_irradiance_w_m2
        dt = temp_c-c.reference_temp_c
        iph = (c.isc_a+c.disc_temp_coeff_a_per_c*dt)*g
        voc = c.voc_v+c.voc_temp_coeff_v_per_c*dt
        vt = c.ideality*K_B*(temp_c+273.15)/Q_E
        if iph <= 0:
            return 0.0, 0.0, vt, 0.0
        i0 = iph/(math.exp(voc/vt)-1)
        voc_g = vt*math.log(iph/i0+1)
        return iph, i0, vt, voc_g

    def current(self, voltage, irradiance_w_m2, temp_c):
        iph, i0, vt, _ = self._params(irradiance_w_m2, temp_c)
        if iph <= 0:
            return 0.0
        v = voltage/self.ns
        return max(0.0, self.np*(iph-i0*(math.exp(min(v/vt, 700))-1)))

    def power(self, voltage, irradiance_w_m2, temp_c):
        return max(0.0, voltage)*self.current(voltage, irradiance_w_m2, temp_c)

    def open_circuit_voltage(self, irradiance_w_m2, temp_c):
        return self.ns*self._params(irradiance_w_m2, temp_c)[3]

    def maximum_power_point(self, irradiance_w_m2, temp_c):
        """True MPP by golden-section search (P(V) is unimodal for this model)."""
        hi = self.open_circuit_voltage(irradiance_w_m2, temp_c)
        if hi <= 0:
            return 0.0, 0.0
        a, b, r = 0.0, hi, (math.sqrt(5)-1)/2
        for _ in range(80):
            c1, c2 = b-r*(b-a), a+r*(b-a)
            if self.power(c1, irradiance_w_m2, temp_c) < self.power(c2, irradiance_w_m2, temp_c):
                a = c1
            else:
                b = c2
        v = (a+b)/2
        return v, self.power(v, irradiance_w_m2, temp_c)


class PerturbObserve:
    """Hill-climbing MPPT: step the voltage reference; keep direction if power rose."""

    def __init__(self, initial_voltage, step_v=0.05, min_v=0.0, max_v=1e9):
        if step_v <= 0:
            raise ValueError("step_v must be positive")
        self.v, self.step, self.direction = initial_voltage, step_v, 1.0
        self.min_v, self.max_v, self.last_p = min_v, max_v, None

    def update(self, measured_power):
        if self.last_p is not None and measured_power < self.last_p:
            self.direction = -self.direction
        self.last_p = measured_power
        self.v = min(self.max_v, max(self.min_v, self.v+self.direction*self.step))
        return self.v


def simulate_orbit(array, profile, step_v=0.05, fixed_voltage=None):
    """profile: iterable of (dt_s, irradiance_w_m2, temp_c).

    Returns energy from P&O MPPT, ideal MPP and (optionally) a fixed operating
    voltage (no MPPT), all in Wh, plus tracking efficiency."""
    profile = list(profile)
    v0 = 0.8*array.open_circuit_voltage(*profile[0][1:]) if profile else 0.0
    controller = PerturbObserve(v0, step_v, 0.0, 1.2*array.open_circuit_voltage(1361, -40))
    e_mppt = e_ideal = e_fixed = 0.0
    for dt, g, temp in profile:
        p = array.power(controller.v, g, temp)
        e_mppt += p*dt/3600
        e_ideal += array.maximum_power_point(g, temp)[1]*dt/3600
        if fixed_voltage is not None:
            e_fixed += array.power(fixed_voltage, g, temp)*dt/3600
        controller.update(p)
    result = {"mppt_wh": e_mppt, "ideal_mpp_wh": e_ideal,
              "tracking_efficiency": e_mppt/e_ideal if e_ideal > 0 else None}
    if fixed_voltage is not None:
        result.update(fixed_voltage_wh=e_fixed, fixed_vs_mppt_loss_fraction=1-e_fixed/e_mppt if e_mppt > 0 else None)
    return result


def leo_profile(period_s=5677.0, eclipse_fraction=0.38, dt_s=1.0, t_hot_c=80.0, t_cold_c=-20.0, tau_s=900.0):
    """Illustrative sunlit/eclipse irradiance with first-order panel temperature.
    Thermal numbers are assumptions, not a thermal model result."""
    n = int(period_s/dt_s)
    sunlit = int(n*(1-eclipse_fraction))
    temp, rows = t_cold_c, []
    for k in range(n):
        g = 1361.0 if k < sunlit else 0.0
        target = t_hot_c if g > 0 else t_cold_c
        temp += (target-temp)*(1-math.exp(-dt_s/tau_s))
        rows.append((dt_s, g, temp))
    return rows
