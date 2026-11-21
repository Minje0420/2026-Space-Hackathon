"""Operational GPU mass candidates. No truth or metadata noise enters inference.

East/north velocity is in m/s; source is row/column; maps are signed ppm*m.
Every geometrically usable case returns a signed estimate. Invalid velocity,
nonfinite input, or fewer than three usable transects returns NaN; no confidence
or emission-range abstention is imposed. Candidate choice belongs to calibration.
"""
from __future__ import annotations
import math
import torch
from torch.nn import functional as F

PPM_M_TO_KG_M2 = 6.784e-7


def _quantile(x, q, mask):
    """Per-case masked linear quantile, with an explicit empty-region NaN."""
    x = x.flatten(1)
    mask = mask.expand_as(x) if mask.shape == x.shape else mask.reshape(x.shape)
    n = mask.sum(1)
    a = torch.sort(torch.where(mask, x, torch.inf), 1).values
    loc = (n - 1).clamp_min(0).to(x.dtype) * q
    lo, hi = loc.floor().long(), loc.ceil().long()
    p, r = a.gather(1, lo[:, None])[:, 0], a.gather(1, hi[:, None])[:, 0]
    # Avoid inf*0 at integer quantile positions.
    v = p + (r - p) * (loc - lo)
    v = torch.where(lo == hi, p, v)
    return torch.where(n > 0, v, torch.nan)


def _average(frames, times, gsd, bulk):
    """Back-sample f(t) at x+v*(t-tmid) to align material to the middle."""
    b, c, h, w = frames.shape
    yy, xx = torch.meshgrid(torch.arange(h, device=frames.device, dtype=frames.dtype),
                            torch.arange(w, device=frames.device, dtype=frames.dtype), indexing='ij')
    delta = times - times[:, 1:2]
    dx = bulk[:, 0:1] * delta / gsd[:, None]
    dy = -bulk[:, 1:2] * delta / gsd[:, None]
    x = xx[None, None] + dx[:, :, None, None]
    y = yy[None, None] + dy[:, :, None, None]
    valid = (x >= 0) & (x <= w - 1) & (y >= 0) & (y <= h - 1)
    grid = torch.stack([x * (2 / (w - 1)) - 1, y * (2 / (h - 1)) - 1], -1)
    warped = F.grid_sample(frames.reshape(b*c, 1, h, w), grid.reshape(b*c, h, w, 2),
                           mode='bilinear', padding_mode='zeros', align_corners=True).reshape_as(frames)
    return (warped * valid).sum(1) / valid.sum(1).clamp_min(1), valid.sum(1)


def _background(frames, outside, yy, xx):
    """Per-frame intercept median, arithmetic mean, and ordinary least-squares plane.

    The mean and plane remove positive local expectation introduced by clipped
    background products. The median is retained as a robust comparison. Plane
    fitting uses only upwind/side pixels outside the largest candidate sector.
    """
    b, c, h, w = frames.shape
    m = outside[:, None].expand_as(frames)
    flat = frames.reshape(b*c, h*w)
    median = _quantile(flat, .5, m.reshape(b*c, h*w)).reshape(b, c)
    count = outside.sum((-2, -1)).clamp_min(1)
    mean = (frames * m).sum((-2, -1)) / count[:, None]
    # Normalized coordinates prevent a large condition number at128 pixels.
    design = torch.stack([torch.ones_like(xx), xx / max(w, 1), yy / max(h, 1)], -1)
    weights = outside.to(frames.dtype)
    normal = torch.einsum('bhwi,bhwj,bhw->bij', design, design, weights)
    target = torch.einsum('bhwi,bchw,bhw->bci', design, frames, weights)
    ridge = torch.eye(3, device=frames.device, dtype=frames.dtype)[None] * 1e-5
    coef = torch.linalg.solve(normal + ridge, target.transpose(1, 2)).transpose(1, 2)
    plane = torch.einsum('bci,bhwi->bchw', coef, design)
    return {'median': frames-median[:, :, None, None],
            'mean': frames-mean[:, :, None, None], 'plane': frames-plane}, median, mean, coef


def _profile(image, normal_velocity, gsd, along, cross, length, width_base, width_slope):
    """One-pixel slabs, signed column times normal velocity; kg/h per slab."""
    b, h, w = image.shape
    start = 2.0
    sector = (along >= start) & (along < length) & (cross.abs() <= width_base + width_slope*along.clamp_min(0))
    slab = (along - start).floor().long()
    capacity = 2*(h+w)
    safe = slab.clamp(0, capacity-1).flatten(1)
    pixel = image * normal_velocity * gsd[:, None, None] * PPM_M_TO_KG_M2 * 3600
    profile = torch.zeros((b, capacity), device=image.device, dtype=image.dtype)
    profile.scatter_add_(1, safe, torch.where(sector, pixel, 0).flatten(1))
    counts = torch.zeros_like(profile)
    counts.scatter_add_(1, safe, sector.to(image.dtype).flatten(1))
    ids = torch.arange(capacity, device=image.device)[None]
    nslab = torch.floor(torch.as_tensor(length, device=image.device)-start).long()
    if nslab.ndim == 0:
        nslab = nslab.expand(b)
    good = (ids < nslab[:, None]) & (counts > 0)
    n = good.sum(1)
    mean = torch.where(good, profile, 0).sum(1)/n.clamp_min(1)
    median = _quantile(profile, .5, good)
    lo, hi = _quantile(profile, .15, good), _quantile(profile, .85, good)
    trimmed = good & (profile >= lo[:, None]) & (profile <= hi[:, None])
    trim = torch.where(trimmed, profile, 0).sum(1)/trimmed.sum(1).clamp_min(1)
    # All case-denominators remain unchanged; NaN reports are failures.
    have = n >= 3
    return {name: torch.where(have, value, torch.nan) for name, value in
            [('band', mean), ('median', median), ('trim', trim)]}, sector


def _shape_fit(image, along, cross, length, gsd, speed, slope):
    """Unit-emission Gaussian cross-plume shape; least-squares amplitude only.

    sigma_y in pixels =sqrt(1+(slope*x)^2). The known source fixes its centre.
    Unit template integrates to Q/(3600*u) across wind in physical metres.
    Signed fitting avoids the positive bias of clipping noisy pixels.
    """
    sigma = (1 + (slope*along.clamp_min(0)).square()).sqrt()
    support = (along >= 2) & (along < length) & (cross.abs() <= 4*sigma)
    density = torch.exp(-.5*(cross/sigma).square()) / (math.sqrt(2*math.pi)*sigma*gsd[:, None, None])
    template = density / (3600*PPM_M_TO_KG_M2*speed[:, None, None].clamp_min(1e-8))
    template = torch.where(support, template, 0)
    denom = template.square().sum((-2, -1))
    pred = (template*image).sum((-2, -1)) / denom.clamp_min(1e-20)
    return torch.where(denom > 0, pred, torch.nan)


@torch.no_grad()
def candidates(frames, times, gsd, source, velocity, probability=None, denoised=None, only_names=None):
    """Return candidate_name -> [B] kg/h, and operational noise diagnostics.

    The common noise estimate is a robust standard-deviation proxy of external
    frame differences; static background cancels. It is diagnostic and may drive
    a frozen calibration rule. Metadata sigma and clean maps are never accepted.
    A velocity field is reduced using finite nonzero vectors, weighted by M1
    probabilities when provided, otherwise by positive observed middle column.
    Transects retain the supplied field's normal velocity when it exists.
    only_names optionally limits candidate evaluation while preserving each
    requested estimator's arithmetic. Shared diagnostics remain unchanged.
    """
    if frames.ndim != 4 or frames.shape[1] != 3:
        raise ValueError('frames must be [B,3,H,W]')
    requested = None if only_names is None else set(only_names)
    dev, dtype = frames.device, torch.float32
    x = frames.to(dtype)
    b, _, h, w = x.shape
    tt = torch.as_tensor(times, device=dev, dtype=dtype).reshape(b, 3)
    g = torch.as_tensor(gsd, device=dev, dtype=dtype).reshape(b)
    src = torch.as_tensor(source, device=dev, dtype=dtype).reshape(b, 2)
    vel = torch.as_tensor(velocity, device=dev, dtype=dtype)
    p = None
    if probability is not None:
        p = probability.to(dtype)
        if p.ndim == 4:
            p = p[:, 1]
        p = p.clamp(0, 1)
    if vel.ndim == 4:
        valid = torch.isfinite(vel).all(1) & (vel.square().sum(1) > 1e-12)
        weight = p if p is not None else x[:, 1].clamp_min(0)
        weight = torch.where(valid, weight, 0)
        bulk = (vel.nan_to_num()*weight[:, None]).sum((-2, -1))/weight.sum((-2, -1)).clamp_min(1e-12)[:, None]
    elif vel.shape == (b, 2):
        bulk = vel
    else:
        raise ValueError('velocity must be [B,2] or [B,2,H,W] in east/north m/s')
    speed = bulk.norm(dim=1)
    axis = bulk / speed.clamp_min(1e-12)[:, None]
    yy0, xx0 = torch.meshgrid(torch.arange(h, device=dev, dtype=dtype),
                              torch.arange(w, device=dev, dtype=dtype), indexing='ij')
    yy, xx = yy0[None]-src[:, 0, None, None], xx0[None]-src[:, 1, None, None]
    along = xx*axis[:, 0, None, None]-yy*axis[:, 1, None, None]
    cross = xx*axis[:, 1, None, None]+yy*axis[:, 0, None, None]
    outside = ((along < -4) | ((cross.abs() > 8+.35*along.clamp_min(0)) & (along > 0)))
    # A generous domain has thousands of external pixels; fallback excludes6px.
    outside = torch.where((outside.sum((-2, -1)) >= 128)[:, None, None], outside, (xx.square()+yy.square() > 36))
    delta = (x[:, 2]-x[:, 0])/math.sqrt(2)
    med = _quantile(delta, .5, outside)
    noise = 1.482602218505602*_quantile((delta-med[:, None, None]).abs(), .5, outside)
    # Frozen real-background rule has variance fraction0.0876845. This correction
    # is a model assumption, and keeps the estimate near its total-noise scale.
    noise = noise/math.sqrt(1-.08768450826221467)
    corrections, median_bg, mean_bg, plane_coef = _background(x, outside, yy, xx)
    if vel.ndim == 4:
        normal_velocity = (vel.nan_to_num()*axis[:, :, None, None]).sum(1)
    else:
        normal_velocity = speed[:, None, None].expand(b, h, w)
    output = {}
    averages = {}
    for bg, corrected in corrections.items():
        warped, cover = _average(corrected, tt, g, bulk)
        averages[bg] = {'middle': corrected[:, 1], 'plain': corrected.mean(1), 'warp': warped}
        for temporal, image in averages[bg].items():
            for length in (8, 16, 32, 64):
                for base, slope, width in ((2., .12, 'narrow'), (4., .25, 'wide')):
                    name = f'flux_trim_L{length}_{width}_{temporal}_bg{bg}'
                    if requested is not None and name not in requested:
                        continue
                    result, _ = _profile(image, normal_velocity, g, along, cross, length, base, slope)
                    output[name] = result['trim']
    # Richer estimators on a representative wide, motion-aligned sector.
    image = averages['mean']['warp']
    for length in (16, 32, 64):
        name = f'ime_L{length}_wide_warp_bgmean'
        if requested is not None and name not in requested:
            continue
        sector = (along >= 0) & (along < length) & (cross.abs() <= 4+.25*along.clamp_min(0))
        mass = torch.where(sector, image, 0).sum((-2, -1))*PPM_M_TO_KG_M2*g.square()
        output[name] = speed*mass/(length*g)*3600
    for length in (8, 16, 32, 64):
        median_name = f'flux_median_L{length}_wide_warp_bgmean'
        band_name = f'band_L{length}_wide_warp_bgmean'
        if requested is None or median_name in requested or band_name in requested:
            result, sector = _profile(image, normal_velocity, g, along, cross, length, 4., .25)
            if requested is None or median_name in requested:
                output[median_name] = result['median']
            if requested is None or band_name in requested:
                output[band_name] = result['band']
        # Shape templates span three plausible cross-wind dispersion slopes.
        for slope in (.06, .12, .25):
            name = f'shape_L{length}_s{slope:.2f}_warp_bgmean'
            if requested is None or name in requested:
                output[name] = _shape_fit(image, along, cross, length, g, speed, slope)
    # Optional AI-soft weighting and existing denoiser are candidate inputs, never
    # labels. Their zero response is reported as a numerical zero, not abstained.
    if p is not None:
        for length in (16, 32):
            name = f'probability_flux_L{length}_warp_bgmean'
            if requested is not None and name not in requested:
                continue
            result, _ = _profile(image*p, normal_velocity, g, along, cross, length, 4., .25)
            output[name] = result['trim']
    dn_names = {f'denoised_flux_L{length}_warp_bgmean' for length in (16, 32)}
    if denoised is not None and (requested is None or requested & dn_names):
        dn = denoised.to(device=dev, dtype=dtype)
        corr, _, _, _ = _background(dn, outside, yy, xx)
        warped, _ = _average(corr['mean'], tt, g, bulk)
        for length in (16, 32):
            name = f'denoised_flux_L{length}_warp_bgmean'
            if requested is not None and name not in requested:
                continue
            result, _ = _profile(warped, normal_velocity, g, along, cross, length, 4., .25)
            output[name] = result['trim']
    if requested is not None and requested - output.keys():
        raise ValueError('Unknown or unavailable candidates: '+', '.join(sorted(requested-output.keys())))
    have = torch.isfinite(x).flatten(1).all(1) & torch.isfinite(bulk).all(1) & (speed > 0) & (g > 0)
    output = {name: torch.where(have & torch.isfinite(value), value, torch.nan) for name, value in output.items()}
    return output, {'noise_hat_ppm_m': noise, 'background_median': median_bg,
                    'background_mean': mean_bg, 'background_plane': plane_coef,
                    'external_pixels': outside.sum((-2, -1)), 'bulk_velocity': bulk,
                    'velocity_speed_mps': speed, 'candidate_count': len(output)}
