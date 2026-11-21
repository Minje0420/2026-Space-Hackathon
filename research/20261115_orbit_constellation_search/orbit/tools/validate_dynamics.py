"""Independent force/integrator checks; no changes to the interface manifest.

The reference is a separately coded fixed-step RK4 integrator, not GMAT and not
an independent gravity model. A step-halving result accompanies every comparison.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import time

import erfa
import numpy as np
from astropy import units as u
from astropy.coordinates import CartesianRepresentation, GCRS, ITRS, EarthLocation
from astropy.time import Time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.dynamics import Propagator, MU, R_EARTH, J2, orbital_period
from src.frames import FrameContext


def reference_pole(epoch):
    """IAU 2006/2000A epoch CIP, independently obtained from ERFA."""
    tt = Time(epoch, scale="utc").tt
    return np.asarray(erfa.c2i06a(tt.jd1, tt.jd2))


def reference_acceleration(position, pole):
    """Cartesian central + axisymmetric J2; no production force code used."""
    radius = float(np.linalg.norm(position))
    projection = float(position @ pole)
    return (-MU * position / radius**3
            + 1.5 * J2 * MU * R_EARTH**2 / radius**5
            * ((5 * (projection/radius)**2 - 1) * position
               - 2 * projection * pole))


def reference_rk4(initial, duration, step, pole):
    """Independent classical RK4 with an exact final partial step."""
    state = np.array(initial, dtype=float).copy()
    elapsed = 0.0

    def derivative(value):
        return np.concatenate((value[3:], reference_acceleration(value[:3], pole)))

    while elapsed < duration:
        dt = min(step, duration-elapsed)
        k1 = derivative(state)
        k2 = derivative(state + dt*k1/2)
        k3 = derivative(state + dt*k2/2)
        k4 = derivative(state + dt*k3)
        state += dt * (k1 + 2*k2 + 2*k3 + k4) / 6
        elapsed += dt
    return state


def _relative_range(values):
    return float(np.ptp(values)/abs(values[0]))


def scientific_report(duration_s=86400.0, reference_step_s=4.0):
    started = time.perf_counter()
    request = json.loads((ROOT/"examples/request.json").read_text(encoding="utf-8-sig"))
    mission = deepcopy(request["mission"])
    # An epoch inside the bundled EOP range isolates frame algorithm accuracy
    # from extrapolated EOP uncertainty. Study epochs are documented separately.
    mission["epoch_utc"] = "2025-01-01T00:00:00Z"
    mission["duration_s"] = float(duration_s)
    mission["satellites"] = mission["satellites"][:1]
    sat = mission["satellites"][0]
    params = {"rtol": 1e-11, "atol": 1e-5, "max_step_s": 120.0}
    two = Propagator(mission, {**params, "force_model": "two_body"})
    j2 = Propagator(mission, {**params, "force_model": "j2"})
    times = np.linspace(0, duration_s, 1441)
    states_two = two.state(sat, times)
    states_j2 = j2.state(sat, times)
    period = float(orbital_period(sat["altitude_m"]))
    initial = two.state(sat, 0.0)
    # Period may exceed a deliberately short request; this validator uses >=1 orbit.
    closure = two.state(sat, period) - initial
    energy_two = np.sum(states_two[:,3:]**2, axis=1)/2 - MU/np.linalg.norm(states_two[:,:3], axis=1)
    h_two = np.cross(states_two[:,:3], states_two[:,3:])
    basis = reference_pole(mission["epoch_utc"])
    pole = basis[2]
    radii = np.linalg.norm(states_j2[:,:3], axis=1)
    q = states_j2[:,:3] @ pole / radii
    energy_j2 = (np.sum(states_j2[:,3:]**2, axis=1)/2 - MU/radii
                 + MU*J2*R_EARTH**2/radii**3 * (3*q*q-1)/2)
    h_j2 = np.cross(states_j2[:,:3], states_j2[:,3:])
    h_pole = h_j2 @ pole
    h_epoch = h_j2 @ basis.T
    # Node n = k cross h = [-hy,hx,0]; atan2(nx component y, x).
    raan = np.unwrap(np.arctan2(h_epoch[:,0], -h_epoch[:,1]))
    fitted_node_rate = np.polyfit(times, raan, 1)[0]
    h0 = h_epoch[0]
    effective_cos_i = h0[2]/np.linalg.norm(h0)
    expected_rate = -1.5*J2*np.sqrt(MU/(R_EARTH+sat["altitude_m"])**3)*(R_EARTH/(R_EARTH+sat["altitude_m"]))**2*effective_cos_i
    reference_initial = j2.state(sat, 0.0)
    coarse = reference_rk4(reference_initial, duration_s, reference_step_s, pole)
    fine = reference_rk4(reference_initial, duration_s, reference_step_s/2, pole)
    final = states_j2[-1]

    context = FrameContext(mission["epoch_utc"])
    frame_times = np.array([0.0, 1234.5, min(10000.0,duration_s)])
    probe = np.array([7000000.0, -2000000.0, 3000000.0])
    rotation = context.rotation(frame_times)
    predicted = np.einsum("nij,j->ni", rotation, probe)
    obstimes = Time(mission["epoch_utc"],scale="utc") + frame_times*u.s
    astropy_positions = GCRS(CartesianRepresentation(np.tile(probe,(len(frame_times),1)).T*u.m),obstime=obstimes).transform_to(ITRS(obstime=obstimes)).cartesian.xyz.to_value(u.m).T
    orthogonal = rotation @ np.swapaxes(rotation, -1,-2)
    facility = mission["facilities"][0]
    xyz, normal = context.ground(facility)
    expected_ground = EarthLocation.from_geodetic(facility["longitude_deg"]*u.deg,facility["latitude_deg"]*u.deg,facility["altitude_m"]*u.m)
    expected_xyz = np.array([v.to_value(u.m) for v in expected_ground.geocentric])
    # A tilted ellipsoid normal is intentionally distinct from radial position.
    result = {
        "epoch_utc": mission["epoch_utc"], "duration_s": float(duration_s),
        "parameters": params, "constants": {"mu_m3_s2":MU,"equatorial_radius_m":R_EARTH,"J2":J2},
        "initial_state_gcrs_m_m_s": reference_initial.tolist(),
        "two_body": {"period_s":period,"period_closure_position_m":float(np.linalg.norm(closure[:3])),
                     "period_closure_velocity_m_s":float(np.linalg.norm(closure[3:])),
                     "energy_relative_range":_relative_range(energy_two),
                     "angular_momentum_vector_relative_max":float(np.max(np.linalg.norm(h_two-h_two[0],axis=1))/np.linalg.norm(h_two[0]))},
        "j2": {"total_energy_relative_range":_relative_range(energy_j2),
               "axial_angular_momentum_relative_range":_relative_range(h_pole),
               "fitted_raan_rate_deg_day":float(np.rad2deg(fitted_node_rate)*86400),
               "first_order_raan_rate_deg_day":float(np.rad2deg(expected_rate)*86400),
               "raan_rate_relative_difference":float(abs(fitted_node_rate-expected_rate)/abs(expected_rate)),
               "j2_minus_two_body_final_position_m":float(np.linalg.norm(states_j2[-1,:3]-states_two[-1,:3]))},
        "independent_rk4": {"step_s":float(reference_step_s), "fine_step_s":float(reference_step_s/2),
                            "coarse_vs_dop853_position_m":float(np.linalg.norm(coarse[:3]-final[:3])),
                            "fine_vs_dop853_position_m":float(np.linalg.norm(fine[:3]-final[:3])),
                            "fine_vs_dop853_velocity_m_s":float(np.linalg.norm(fine[3:]-final[3:])),
                            "step_halving_position_difference_m":float(np.linalg.norm(coarse[:3]-fine[:3])),
                            "scope":"Separately coded force and RK4 integration; shares constants and initial state, not independent gravity/EOP truth."},
        "frames": {"astropy_gcrs_itrs_max_position_difference_m":float(np.max(np.linalg.norm(predicted-astropy_positions,axis=1))),
                   "rotation_orthogonality_max":float(np.max(np.abs(orthogonal-np.eye(3)))),
                   "wgs84_ground_difference_m":float(np.linalg.norm(xyz-expected_xyz)),
                   "ground_normal_norm":float(np.linalg.norm(normal)),
                   "metadata":context.metadata()},
        "gmat": {"available_on_path":bool(shutil.which("GMAT") or shutil.which("gmat") or shutil.which("GmatConsole")),
                 "comparison_performed":False,
                 "limitation":"GMAT cross-check not performed; independent RK4 comparison used instead."},
        "traces": {"time_s":times.tolist(),
                   "two_body_energy_relative_error":((energy_two-energy_two[0])/abs(energy_two[0])).tolist(),
                   "j2_total_energy_relative_error":((energy_j2-energy_j2[0])/abs(energy_j2[0])).tolist(),
                   "two_body_h_vector_relative_error":(np.linalg.norm(h_two-h_two[0],axis=1)/np.linalg.norm(h_two[0])).tolist(),
                   "j2_axial_h_relative_error":((h_pole-h_pole[0])/abs(h_pole[0])).tolist(),
                   "j2_raan_change_deg":np.rad2deg(raan-raan[0]).tolist(),
                   "first_order_raan_change_deg":np.rad2deg(expected_rate*times).tolist(),
                   "j2_minus_two_body_position_m":np.linalg.norm(states_j2[:,:3]-states_two[:,:3],axis=1).tolist()},
        "elapsed_s":time.perf_counter()-started,
    }
    return result


def plot_report(report, output):
    os.environ["MPLCONFIGDIR"]=str(output/".matplotlib")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    traces = report["traces"]
    hours = np.array(traces["time_s"])/3600
    fig, axes = plt.subplots(2,2,figsize=(11,7),layout="constrained")
    ax = axes[0,0]
    ax.plot(hours,traces["two_body_energy_relative_error"],label="Two body")
    ax.plot(hours,traces["j2_total_energy_relative_error"],label="J2 total potential")
    ax.set_ylabel("Relative energy change"); ax.legend()
    ax = axes[0,1]
    ax.plot(hours,traces["two_body_h_vector_relative_error"],label="Two-body vector")
    ax.plot(hours,traces["j2_axial_h_relative_error"],label="J2 axial component")
    ax.set_ylabel("Relative angular momentum change"); ax.legend()
    ax = axes[1,0]
    ax.plot(hours,traces["j2_raan_change_deg"],label="Numerical J2")
    ax.plot(hours,traces["first_order_raan_change_deg"],"--",label="First-order secular")
    ax.set_ylabel("RAAN change (deg, epoch-CIP basis)"); ax.legend()
    ax = axes[1,1]
    ax.plot(hours,np.array(traces["j2_minus_two_body_position_m"])/1000)
    ax.set_ylabel("J2 minus two-body separation (km)")
    for ax in axes.flat:
        ax.set_xlabel("Elapsed hours"); ax.grid(alpha=.25)
    fig.suptitle("500 km / 40 deg: conservation and J2 influence")
    fig.savefig(output/"dynamics_validation.png",dpi=170)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=None,help="New output directory, never overwritten")
    parser.add_argument("--duration-s",type=float,default=86400.)
    parser.add_argument("--reference-step-s",type=float,default=4.)
    args = parser.parse_args()
    if args.duration_s < 6000 or args.reference_step_s <= 0:
        parser.error("duration must be >=6000 s; reference step must be positive")
    output = args.output or ROOT/"outputs"/("dynamics_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ"))
    output = output.resolve()
    if not output.is_relative_to(ROOT):
        parser.error("Outputs must remain within orbit")
    output.mkdir(parents=True,exist_ok=False)
    report = scientific_report(args.duration_s,args.reference_step_s)
    (output/"dynamics_validation.json").write_text(json.dumps(report,indent=2,allow_nan=False,default=str)+"\n",encoding="utf-8")
    plot_report(report,output)
    print(json.dumps({"output":str(output),"two_body":report["two_body"],"j2":report["j2"],"independent_rk4":report["independent_rk4"],"elapsed_s":report["elapsed_s"]},indent=2))


if __name__ == "__main__":
    main()
