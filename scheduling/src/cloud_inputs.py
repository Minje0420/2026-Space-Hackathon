"""Turn a gridded cloud product into per-window cloud estimates.

Proposal p.18: just before a Korea pass the satellite receives GK2A (천리안위성
2A호) cloud information and drops cloudy targets. GK2A's official cloud
products are NetCDF swaths; extracting them is a ground-station task. This
module takes the extracted table (one row per grid cell and time) so the
scheduler can use it through the ``pre_pass_cloud_fraction`` parameter.

Input rows: time_s, latitude_deg, longitude_deg, cloud_fraction (0..1).
No network access, no file writes; standard library only.
"""
import math

EARTH_RADIUS_KM = 6371.0088


def _distance_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def window_cloud_from_grid(rows, facilities, windows, max_distance_km=10.0, max_age_s=3600.0):
    """Return {window_id: cloud_fraction} using, for each window, the latest grid
    time not after the window start (and not older than max_age_s), then the
    nearest cell within max_distance_km of the facility. Windows without such a
    cell are left out so the scheduler keeps its own estimate."""
    cells = []
    for r in rows:
        t, lat, lon, f = (float(r[k]) for k in ("time_s", "latitude_deg", "longitude_deg", "cloud_fraction"))
        if not all(math.isfinite(v) for v in (t, lat, lon, f)) or not 0 <= f <= 1:
            raise ValueError(f"invalid cloud row: {r}")
        cells.append((t, lat, lon, f))
    places = {f["facility_id"]: (float(f["latitude_deg"]), float(f["longitude_deg"])) for f in facilities}
    out = {}
    for w in windows:
        lat, lon = places[w["facility_id"]]
        start = float(w["start_s"])
        best = None
        for t, clat, clon, f in cells:
            if t > start or start - t > max_age_s:
                continue
            d = _distance_km(lat, lon, clat, clon)
            if d > max_distance_km:
                continue
            key = (-t, d)
            if best is None or key < best[0]:
                best = (key, f)
        if best is not None:
            out[w["window_id"]] = best[1]
    return out
