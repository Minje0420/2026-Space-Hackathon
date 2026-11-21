"""Simple mass-property estimate for the 50 kg precision satellite (ADCS assumption).

Body frame: +Z nadir (payload), -Z space; wings along +-Y, 1-axis drive about Y,
drive 0 deg = panel normal -Z (plate in the X-Y plane).

Assumptions (illustrative, replace with the structure team's mass budget):
  total 50 kg; body box X 0.5 x Y 0.5 x Z 0.6 m, mass spread uniformly
  (an upper bound: real hardware is somewhat concentrated toward the centre);
  each wing: panel 0.5 m (perp. to Y) x 0.35 m (along Y), 4 kg/m^2 rigid panel with
  cells = 0.70 kg + yoke 0.20 kg, inner edge 0.10 m from the +-Y face;
  each drive (SADA) 0.50 kg, point mass 0.05 m outside the +-Y face.

Usage (from adcs/):
    python scripts/mass_properties.py [--json out.json]
"""
import argparse
import json
import math

import numpy as np


def box(m, a, b, c):
    return np.diag([m*(b*b+c*c)/12, m*(a*a+c*c)/12, m*(a*a+b*b)/12])


def point(m, r):
    r = np.asarray(r, dtype=float)
    return m*(r@r*np.eye(3)-np.outer(r, r))


def plate(m, width, length, drive_deg, centre):
    """Thin plate: `width` along u = (cos a, 0, sin a) in the X-Z plane, `length` along Y."""
    a = math.radians(drive_deg)
    u = np.array([math.cos(a), 0.0, math.sin(a)]); y = np.array([0.0, 1.0, 0.0]); n = np.cross(u, y)
    R = np.column_stack([u, y, n])
    own = np.diag([m*length**2/12, m*width**2/12, m*(width**2+length**2)/12])
    return R@own@R.T+point(m, centre)


def inertia(drive_deg=0.0, total=50.0, body=(0.5, 0.5, 0.6), wing=(0.5, 0.35), panel_kg_m2=4.0,
            yoke_kg=0.2, root_gap=0.10, sada_kg=0.5, sada_out=0.05, body_scale=1.0):
    bx, by, bz = body
    w, L = wing
    m_wing = panel_kg_m2*w*L+yoke_kg
    m_body = total-2*(m_wing+sada_kg)
    J = body_scale*box(m_body, bx, by, bz)
    for s in (+1, -1):
        J = J+plate(m_wing, w, L, drive_deg, [0, s*(by/2+root_gap+L/2), 0])
        J = J+point(sada_kg, [0, s*(by/2+sada_out), 0])
    return J, {'m_body': m_body, 'm_wing': m_wing, 'm_sada': sada_kg}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--json')
    args = ap.parse_args(argv)
    J0, m = inertia(0.0)
    print('masses', {k: round(v, 3) for k, v in m.items()})
    print('J at drive 0 deg [kg m^2]:\n', np.round(J0, 4))
    var = []
    for d in range(-180, 181, 15):
        J, _ = inertia(d)
        var.append((d, np.diag(J), J[0, 2]))
    dmin = np.min([v[1] for v in var], axis=0); dmax = np.max([v[1] for v in var], axis=0)
    ixz = max(abs(v[2]) for v in var)
    print('diag range over drive angle:', np.round(dmin, 4), '->', np.round(dmax, 4), '| max |Ixz|', round(ixz, 4))
    Jc, _ = inertia(0.0, body_scale=0.8)
    print('if the body mass is 20% more centralised (body term x0.8):', np.round(np.diag(Jc), 3))
    if args.json:
        json.dump({'assumptions': __doc__.split('Assumptions')[1].split('Usage')[0].strip(), 'masses_kg': m,
                   'J_drive0_kg_m2': J0.tolist(), 'diag_range_over_drive': [dmin.tolist(), dmax.tolist()],
                   'max_abs_Ixz_over_drive': ixz, 'diag_if_body_centralised_x0p8': np.diag(Jc).tolist(),
                   'previous_assumption_diag': [2.0, 2.5, 3.0]}, open(args.json, 'w'), indent=2)


if __name__ == '__main__':
    main()
