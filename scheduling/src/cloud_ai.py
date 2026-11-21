"""Cloud fraction around a target from a visible-camera image with OmniCloudMask (2026-11-16).

OmniCloudMask (MIT licence, DPIRD-DMA; Wright et al. 2025, Remote Sensing of Environment 322, 114694)
  input  (3, H, W) = Red, Green, NIR at 10-50 m; a camera without NIR passes zeros in the NIR slot
         (official usage guide: the model was trained for this case)
  output (1, H, W) uint8: 0 clear, 1 thick cloud, 2 thin cloud, 3 cloud shadow

Where the ground scheduler uses it
  1) after a pass: the frame the satellite took on each target is downlinked; a look whose cloud
     fraction is above the limit is NOT a clean look, so it must not lower P in the priority score
     (src/priority.py). scripts/landfill_targets.py --report applies this rule.
  2) before a pass (optional): a recent camera frame of a target can fill lookahead_cloud_fraction of
     its windows (scripts/apply_camera_clouds.py), next to the GK2A pre-pass value.

The on-board copy of the same judgement lives in adcs/src/cloud_ocm.py (each module ships on its own,
so the few helper lines are repeated). Weights must be stored beforehand (model_dir); the ground
station or the flight software never downloads them at run time.

Dependencies: the scheduling module itself needs only the standard library. Judging an image needs
numpy and omnicloudmask (pip install numpy omnicloudmask); they are imported only when used, so the
cloud rule in the score update (look_counts) and window_cloud_from_frames work without them.
"""
import math

CLEAR, THICK, THIN, SHADOW = 0, 1, 2, 3
DEFAULT_MAX_CLOUD = 0.5          # same limit as the scheduler's max_cloud_fraction


def to_ocm_input(red, green, nir=None):
    """(3, H, W) float32 = Red, Green, NIR; NIR = 0 when the camera has no NIR band."""
    import numpy as np
    r = np.asarray(red, dtype=np.float32)
    g = np.asarray(green, dtype=np.float32)
    if r.shape != g.shape or r.ndim != 2:
        raise ValueError("red and green must be 2-D arrays of the same shape")
    n = np.zeros_like(r) if nir is None else np.asarray(nir, dtype=np.float32)
    if n.shape != r.shape:
        raise ValueError("nir must have the same shape as red")
    return np.stack([r, g, n])


def downsample(img, src_gsd_m, dst_gsd_m):
    """Average-pool (C, H, W) to a coarser pixel; no change when dst <= src."""
    import numpy as np
    k = int(round(dst_gsd_m / src_gsd_m))
    if k <= 1:
        return np.asarray(img, dtype=np.float32), float(src_gsd_m)
    c, h, w = img.shape
    h2, w2 = h // k, w // k
    out = np.asarray(img[:, :h2 * k, :w2 * k], dtype=np.float32).reshape(c, h2, k, w2, k).mean(axis=(2, 4))
    return out, float(src_gsd_m) * k


def roi_fractions(mask, center_rc, gsd_m, half_width_m=6000.0):
    """Class fractions in the square around the target (default 12 km = SWIR field of view)."""
    import numpy as np
    m = np.asarray(mask)
    m = m[0] if m.ndim == 3 else m
    r = int(math.ceil(half_width_m / gsd_m))
    r0, c0 = center_rc
    win = m[max(0, r0 - r):r0 + r + 1, max(0, c0 - r):c0 + r + 1]
    if win.size == 0:
        return None
    return {"clear": float(np.mean(win == CLEAR)), "thick": float(np.mean(win == THICK)),
            "thin": float(np.mean(win == THIN)), "shadow": float(np.mean(win == SHADOW)), "pixels": int(win.size)}


def ocm_predictor(model_dir=None, device="cpu"):
    """omnicloudmask.predict_from_array with weights stored in model_dir (imported only when used)."""
    try:
        from omnicloudmask import predict_from_array
    except ImportError as exc:
        raise RuntimeError("OmniCloudMask is not installed: pip install omnicloudmask") from exc

    def predict(a):
        return predict_from_array(a, inference_device=device, destination_model_dir=model_dir)
    return predict


def judge(image, src_gsd_m, center_rc, *, predict_fn=None, judge_gsd_m=50.0, half_width_m=6000.0,
          count_shadow=False, model_dir=None):
    """Cloud fraction = (thick + thin [+ shadow]) share of the 12 km square around center_rc.

    image: (3, H, W) Red, Green, NIR (see to_ocm_input). center_rc: target pixel in the original image.
    The image is reduced to judge_gsd_m (50 m: ~0.2 s on one CPU core per 12 km tile, team measurement).
    """
    import numpy as np
    img = np.asarray(image, dtype=np.float32)
    if img.ndim != 3 or img.shape[0] != 3:
        raise ValueError("image must be (3, H, W): Red, Green, NIR")
    small, gsd = downsample(img, src_gsd_m, judge_gsd_m)
    k = gsd / float(src_gsd_m)
    rc = (int(center_rc[0] / k), int(center_rc[1] / k))
    predict = predict_fn or ocm_predictor(model_dir)
    f = roi_fractions(predict(small), rc, gsd, half_width_m)
    if f is None:
        return None
    f["cloud_fraction"] = f["thick"] + f["thin"] + (f["shadow"] if count_shadow else 0.0)
    f["judge_gsd_m"] = gsd
    return f


def look_counts(cloud_fraction, max_cloud=DEFAULT_MAX_CLOUD):
    """True when a look may update the score: no camera judgement (None) or cloud within the limit."""
    return cloud_fraction is None or float(cloud_fraction) <= max_cloud


def window_cloud_from_frames(frames, windows, max_age_s=600.0):
    """{window_id: cloud_fraction} from judged camera frames.

    frames: {facility_id: [(time_s, cloud_fraction), ...]}; windows: rows of observation_windows.csv.
    For each window the latest frame taken no later than the window start and at most max_age_s
    (team rule: 10 minutes) before it is used; otherwise the window gets no value (= unknown).
    """
    out = {}
    for w in windows:
        start = float(w["start_s"])
        ok = [(t, c) for t, c in frames.get(w["facility_id"], []) if t <= start and start - t <= max_age_s]
        if ok:
            out[w["window_id"]] = float(max(ok)[1])
    return out
