"""Reaction-wheel null-space speed management and a simple wheel friction model.

Proposal 3(1): the 4th wheel's redundant direction (null space of A) changes
wheel speeds without any body torque.  It is used to keep every wheel away
from zero speed, where bearing friction changes sign and causes torque jumps.

Pyramid (54.7 deg) null vector: n = (+1, -1, +1, -1)/2.  Writing the wheel
momentum as h = p + c n (p: minimum-norm part fixed by the body momentum,
c: free null-space coordinate), wheel i keeps the sign s_i = sign(n_i) and
|h_i| >= h_bias whenever  c >= 2 (h_bias - min_i s_i p_i).
The manager drives c toward that target with a null-space torque only, so the
satellite body does not feel it.  It never pushes a wheel past margin*limit.

Friction (optional, for studies): Coulomb + viscous drag on each wheel,
smoothed at zero speed, NOT compensated by the controller (torque-mode wheel,
worst case).  With the wheels biased (+,-,+,-) the Coulomb part is itself a
null-space torque and cancels in the body.
"""
import math

import numpy as np


def null_vector(A):
    """Unit null-space vector of a 3x4 wheel matrix, sign fixed so the first entry is positive."""
    _, _, vt = np.linalg.svd(A)
    n = vt[-1]
    return n/np.linalg.norm(n)*(1 if n[0] >= 0 else -1)


class NullspaceManager:
    def __init__(self, config, h_bias_nms=0.04, gain_per_s=0.5, max_torque_nm=0.02, margin=0.9):
        if config.A.shape[1] != 4:
            raise ValueError('null-space management needs 4 wheels')
        self.n = null_vector(config.A)
        self.s = np.sign(self.n)
        self.h_bias, self.k, self.u_max, self.margin = float(h_bias_nms), float(gain_per_s), float(max_torque_nm), float(margin)

    def target(self, config, h):
        c = float(self.n@h)
        p = h-c*self.n
        need = (self.h_bias-np.min(self.s*p))/np.min(np.abs(self.n))
        # largest c that keeps every wheel within margin*limit
        lim = self.margin*config.h_limit
        cmax = np.min((lim-self.s*p)/np.abs(self.n))
        return min(max(need, 0.0), cmax), c

    def __call__(self, config, state, u, dt):
        tgt, c = self.target(config, state.h)
        un = float(np.clip(self.k*(tgt-c), -self.u_max, self.u_max))
        out = u+un*self.n
        lo = np.maximum(-config.u_limit, (-config.h_limit-state.h)/dt)
        hi = np.minimum(config.u_limit, (config.h_limit-state.h)/dt)
        return np.clip(out, lo, hi)


class WheelFriction:
    """Per-wheel friction torque [N m] acting on the wheel (and, reacted, on the body)."""

    def __init__(self, coulomb_nm=5e-4, viscous_nm_per_rad_s=1e-7, smooth_rad_s=2.0):
        self.c, self.b, self.ws = float(coulomb_nm), float(viscous_nm_per_rad_s), float(smooth_rad_s)

    def __call__(self, config, state):
        w = state.h/config.Js
        return -self.c*np.tanh(w/self.ws)-self.b*w


def zero_crossings(h, js, threshold_rad_s=2.0):
    """Number of times each wheel passes through |speed| < threshold (from outside)."""
    w = np.abs(np.asarray(h)/js)
    inside = w < threshold_rad_s
    return [int(np.sum(inside[1:, i] & ~inside[:-1, i])+inside[0, i]) for i in range(w.shape[1])]
