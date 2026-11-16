"""Star tracker field of view vs. rotating solar-array wings (geometry only).

Body frame: +Z nadir (payload), -Z space; wings extend along +-Y from the
+-Y faces and rotate about an axis parallel to Y (drive range +-180 deg).
Trackers on the -Z face, boresight tilted toward +-Y by `tilt` deg.
For every drive angle the wing plate is sampled; the smallest angle between a
tracker boresight and any wing point is reported and compared with a keep-out
half-angle (FOV half-angle + margin, or the 34 deg baffle exclusion).

Usage (from adcs/):
    python scripts/check_tracker_wing_clearance.py --body 0.5 0.5 0.6 --wing 0.5 0.6 --hinge-z 0
"""
import argparse
import math

import numpy as np


def wing_points(side, body_y, hinge_x, hinge_z, width, length, drive_deg, n=25, root_gap=0.0):
    """Wing plate points (side=+1/-1) at a drive angle. 0 deg: normal -Z (plate in the X-Y plane)."""
    a = math.radians(drive_deg)
    u = np.array([math.cos(a), 0.0, math.sin(a)])         # in-plane direction perpendicular to Y
    s = np.linspace(-width/2, width/2, n)
    y = side*(body_y/2+root_gap+np.linspace(0, length, n))
    S, Y = np.meshgrid(s, y)
    return np.stack([hinge_x+S*u[0], Y, hinge_z+S*u[2]], axis=-1).reshape(-1, 3)


def clearance(args):
    bx, by, bz = args.body
    width, length = args.wing
    t = math.radians(args.tilt)
    trackers = [(np.array([args.tracker_x, side*args.tracker_y, -bz/2-args.pupil_height]),
                 np.array([0, side*math.sin(t), -math.cos(t)])) for side in (+1, -1)]
    worst = []
    for pos, bore in trackers:
        m = 180.0
        for drive in np.arange(-180, 181, 2):
            for side in (+1, -1):
                p = wing_points(side, by, args.hinge_x, args.hinge_z, width, length, drive, root_gap=args.root_gap)
                v = p-pos; v /= np.linalg.norm(v, axis=1)[:, None]
                m = min(m, float(np.degrees(np.arccos(np.clip(v@bore, -1, 1))).min()))
        worst.append(m)
    return worst


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--body', type=float, nargs=3, default=[0.5, 0.5, 0.6], help='body X Y Z size [m]')
    ap.add_argument('--wing', type=float, nargs=2, default=[0.5, 0.6], help='one wing: width (perp. to Y) and length (along Y) [m]')
    ap.add_argument('--hinge-z', type=float, default=0.0, help='drive axis height, body Z [m] (0 = mid-height, + = nadir side)')
    ap.add_argument('--hinge-x', type=float, default=0.0)
    ap.add_argument('--root-gap', type=float, default=0.0, help='drive + yoke: gap from the +-Y face to the panel inner edge [m]')
    ap.add_argument('--tilt', type=float, default=50.0)
    ap.add_argument('--tracker-x', type=float, default=0.0)
    ap.add_argument('--tracker-y', type=float, default=0.0, help='|Y| offset of each tracker from the -Z face centre [m]')
    ap.add_argument('--pupil-height', type=float, default=0.05, help='entrance pupil above the -Z face [m]')
    ap.add_argument('--fov-half', type=float, default=8.0, help='ST-16RT2 small baffle: 8 deg half-angle')
    ap.add_argument('--margin', type=float, default=10.0)
    ap.add_argument('--strict', type=float, default=34.0, help='baffle sun exclusion, used as the strict keep-out')
    ap.add_argument('--sweep-width', action='store_true', help='find the widest wing that keeps the keep-outs')
    args = ap.parse_args(argv)
    w = clearance(args)
    keep = args.fov_half+args.margin
    print(f"body {args.body} m, wing {args.wing} m, hinge z {args.hinge_z:+.2f} m, tilt {args.tilt:g} deg")
    print(f"  min angle tracker boresight -> wing over full drive range: {min(w):.1f} deg "
          f"| FOV+margin {keep:g} deg: {'OK' if min(w) >= keep else 'BLOCKED'} "
          f"| strict {args.strict:g} deg: {'OK' if min(w) >= args.strict else 'not met'}")
    if args.sweep_width:
        for target, name in ((keep, 'FOV+margin'), (args.strict, 'strict')):
            ok = None
            for width in np.arange(0.2, 2.01, 0.05):
                args.wing = [float(width), args.wing[1]]
                if min(clearance(args)) >= target:
                    ok = float(width)
                else:
                    break
            print(f"  widest wing for {name} ({target:g} deg): {ok if ok is None else round(ok, 2)} m")


if __name__ == '__main__':
    main()
