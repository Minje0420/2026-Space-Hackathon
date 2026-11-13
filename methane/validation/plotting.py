"""Separate numerical SVG diagnostics; unknown reference cells stay unknown."""
from html import escape
from pathlib import Path


def panels(inputs, outputs, baseline, prepared, destination):
    metadata = inputs["grid_metadata"]
    values = {(p["row"], p["column"]): p["enhancement_ppm_m"] for p in inputs["enhancement_grid"]}
    prediction = {(p["row"], p["column"]): p["is_plume"] for p in outputs["plume_mask"]}
    raw = {(p["row"], p["column"]): p["is_plume"] for p in baseline}
    truth = {(p["row"], p["column"]): p["is_plume"] for p in inputs.get("reference_mask", [])}
    proxy = {(p["row"], p["column"]): p["is_plume"] for p in prepared.get("positive_reference_mask", [])}
    finite = sorted(v for v in values.values() if v is not None)
    low, high = (finite[int(.01*(len(finite)-1))], finite[int(.99*(len(finite)-1))]) if finite else (0, 1)
    high = max(low+1e-9, high)
    cell = max(1, min(5, 600/max(metadata["rows"], metadata["columns"])))
    w, h = metadata["columns"]*cell, metadata["rows"]*cell
    width, height = 2*w+100, 3*h+190
    pieces = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>', '<style>text{font:12px sans-serif}</style>',
        f'<text x="15" y="18">{escape(metadata["scene_id"])} | ppm*m | {escape(metadata["crs"])}</text>']
    titles = [f"Enhancement [{low:.1f},{high:.1f}] ppm*m", "Reviewed truth / proxy positive support",
              "Statistical detector", "Frozen raw-threshold baseline", "Errors only where truth is complete", "Valid enhancement / unknown reference"]
    for i, title in enumerate(titles):
        x, y = 15+(i%2)*(w+50), 50+(i//2)*(h+45)
        pieces.append(f'<text x="{x}" y="{y-8}">{escape(title)}</text>')
        for key, value in values.items():
            color = "#aaa"
            if value is not None:
                if i == 0:
                    t = max(0, min(1, (value-low)/(high-low)))
                    color = f"rgb({int(t*240)},{int(185-90*t)},{int(230-200*t)})"
                elif i == 1:
                    color = "#174aa8" if truth.get(key, proxy.get(key, False)) else "#eee" if key in truth else "#ccc"
                elif i in (2, 3):
                    color = "#174aa8" if (prediction if i == 2 else raw)[key] else "#eee"
                elif i == 4:
                    t, p = truth.get(key), prediction[key]
                    color = "#ccc" if t is None else "#2a7" if t and p else "#e33" if p else "#36e" if t else "#eee"
                else:
                    color = "#eee" if key in truth else "#ccc"
            row, col = key
            pieces.append(f'<rect x="{x+col*cell}" y="{y+row*cell}" width="{cell}" height="{cell}" fill="{color}"/>')
    pieces += [f'<text x="15" y="{height-20}">Gray: NoData/unknown; proxy support is not field truth. Errors: TP green, FP red, FN blue.</text>', '</svg>']
    Path(destination).write_text("\n".join(pieces), encoding="utf-8")
