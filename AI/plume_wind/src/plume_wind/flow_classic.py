"""Classical motion estimators implemented with NumPy/SciPy only.

pyramid_lk: dense coarse-to-fine Lucas-Kanade (Gaussian-windowed normal equations, iterative
warping). phase_correlation: one global shift for the scene.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage


def robust_sigma(image: np.ndarray) -> float:
    """Noise estimate from the median absolute deviation of horizontal pixel differences."""
    d = np.diff(np.asarray(image, dtype=np.float64), axis=1)
    return float(1.4826 * np.median(np.abs(d - np.median(d))) / np.sqrt(2.0))


def warp(image: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Sample image at (row + v, col + u)."""
    rows, cols = np.meshgrid(np.arange(image.shape[0], dtype=np.float64),
                             np.arange(image.shape[1], dtype=np.float64), indexing="ij")
    return ndimage.map_coordinates(image, [rows + v, cols + u], order=1, mode="nearest")


def _lk_step(i1, i2w, window_sigma, reg):
    gy1, gx1 = np.gradient(i1)
    gy2, gx2 = np.gradient(i2w)
    ix = 0.5 * (gx1 + gx2)
    iy = 0.5 * (gy1 + gy2)
    it = i2w - i1

    def g(a):
        return ndimage.gaussian_filter(a, window_sigma, mode="nearest")

    a11, a12, a22 = g(ix * ix), g(ix * iy), g(iy * iy)
    b1, b2 = -g(ix * it), -g(iy * it)
    det = (a11 + reg) * (a22 + reg) - a12 * a12
    du = ((a22 + reg) * b1 - a12 * b2) / det
    dv = ((a11 + reg) * b2 - a12 * b1) / det
    tr = a11 + a22
    eig_min = 0.5 * (tr - np.sqrt(np.maximum(tr * tr - 4 * (a11 * a22 - a12 * a12), 0.0)))
    return du, dv, eig_min


def pyramid_lk(i1, i2, levels=4, window_sigma=3.0, iterations=4, presmooth_sigma=1.0,
               noise_sigma=None, reg_scale=1.0, median_size=3, init=None):
    """Dense flow from i1 to i2. Returns (flow[2,H,W], texture[H,W]).

    texture is the smaller eigenvalue of the windowed structure tensor divided by the noise
    variance; it is small where the image has no trackable pattern (flat or aperture problem).
    """
    i1 = np.asarray(i1, dtype=np.float64)
    i2 = np.asarray(i2, dtype=np.float64)
    if noise_sigma is None:
        noise_sigma = 0.5 * (robust_sigma(i1) + robust_sigma(i2))
    noise_sigma = max(float(noise_sigma), 1e-9)
    pyr = [(ndimage.gaussian_filter(i1, presmooth_sigma), ndimage.gaussian_filter(i2, presmooth_sigma))]
    for _ in range(levels - 1):
        a, b = pyr[-1]
        if min(a.shape) < 32:
            break
        pyr.append((ndimage.gaussian_filter(a, 1.0)[::2, ::2], ndimage.gaussian_filter(b, 1.0)[::2, ::2]))
    u = v = None
    texture = None
    for level in range(len(pyr) - 1, -1, -1):
        a, b = pyr[level]
        if u is None:
            scale = 2.0 ** level
            u = np.full_like(a, 0.0 if init is None else init[0] / scale)
            v = np.full_like(a, 0.0 if init is None else init[1] / scale)
        else:
            zoom = (a.shape[0] / u.shape[0], a.shape[1] / u.shape[1])
            u = ndimage.zoom(u, zoom, order=1) * zoom[1]
            v = ndimage.zoom(v, zoom, order=1) * zoom[0]
        # the gradient noise variance shrinks with every smoothing level; regularise against it
        reg = reg_scale * 0.05 * noise_sigma ** 2 / (4.0 ** level)
        for _ in range(iterations):
            du, dv, eig = _lk_step(a, warp(b, u, v), window_sigma, reg)
            u = u + np.clip(du, -1.5, 1.5)
            v = v + np.clip(dv, -1.5, 1.5)
            if median_size > 1:
                u = ndimage.median_filter(u, median_size, mode="nearest")
                v = ndimage.median_filter(v, median_size, mode="nearest")
        if level == 0:
            texture = eig / (noise_sigma ** 2)
    return np.stack([u, v]).astype(np.float32), texture.astype(np.float32)


def phase_correlation(i1, i2, max_shift=None):
    """Global (u, v) shift of i2 relative to i1 with sub-pixel parabolic refinement."""
    i1 = np.asarray(i1, dtype=np.float64)
    i2 = np.asarray(i2, dtype=np.float64)
    h, w = i1.shape
    win = np.outer(np.hanning(h), np.hanning(w))
    f1 = np.fft.rfft2((i1 - i1.mean()) * win)
    f2 = np.fft.rfft2((i2 - i2.mean()) * win)
    cross = np.conj(f1) * f2
    cross /= np.maximum(np.abs(cross), 1e-12)
    corr = np.fft.fftshift(np.fft.irfft2(cross, s=(h, w)))
    if max_shift is not None:
        rows, cols = np.ogrid[:h, :w]
        inside = (np.abs(rows - h // 2) <= max_shift) & (np.abs(cols - w // 2) <= max_shift)
        corr = np.where(inside, corr, -np.inf)
    r, c = np.unravel_index(int(np.argmax(corr)), corr.shape)

    def refine(m1, m0, p1):
        d = m1 - 2 * m0 + p1
        if not np.isfinite(d) or abs(d) < 1e-12:
            return 0.0
        return float(np.clip(0.5 * (m1 - p1) / d, -0.5, 0.5))

    dr = refine(corr[r - 1, c], corr[r, c], corr[r + 1, c]) if 0 < r < h - 1 else 0.0
    dc = refine(corr[r, c - 1], corr[r, c], corr[r, c + 1]) if 0 < c < w - 1 else 0.0
    return float(c - w // 2 + dc), float(r - h // 2 + dr)


def lk_refine(i1, i2, init_flow, iterations=4, window_sigma=2.5, presmooth_sigma=1.0, noise_sigma=None, max_update_px=2.0,
              texture_min=1.0):
    """Full-resolution Lucas-Kanade iterations started from a given dense flow.

    Used by the hybrid estimator: a learned model supplies the large displacement, and the
    brightness-constancy equations correct the remaining sub-pixel error. The total correction is
    limited to max_update_px, and applied only where the structure tensor shows trackable pattern,
    so a bad or noise-driven local solution cannot throw away the initial estimate.
    Returns (flow[2,H,W], texture[H,W])."""
    i1 = ndimage.gaussian_filter(np.asarray(i1, dtype=np.float64), presmooth_sigma)
    i2 = ndimage.gaussian_filter(np.asarray(i2, dtype=np.float64), presmooth_sigma)
    if noise_sigma is None:
        noise_sigma = 0.5 * (robust_sigma(i1) + robust_sigma(i2))
    noise_sigma = max(float(noise_sigma), 1e-9)
    u0, v0 = init_flow[0].astype(np.float64), init_flow[1].astype(np.float64)
    u, v = u0.copy(), v0.copy()
    eig = None
    for _ in range(iterations):
        du, dv, eig = _lk_step(i1, warp(i2, u, v), window_sigma, 0.05 * noise_sigma ** 2)
        u = u0 + np.clip(u + np.clip(du, -1.0, 1.0) - u0, -max_update_px, max_update_px)
        v = v0 + np.clip(v + np.clip(dv, -1.0, 1.0) - v0, -max_update_px, max_update_px)
    texture = eig / noise_sigma ** 2
    keep = texture > texture_min  # where the image has no trackable pattern the correction is noise: keep the start value
    return np.stack([np.where(keep, u, u0), np.where(keep, v, v0)]).astype(np.float32), texture.astype(np.float32)
