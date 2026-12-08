"""Metric-specific Bjøntegaard delta rate on the common quality interval."""

import itertools
import math

from scipy.interpolate import PchipInterpolator

ANCHORS = {
    "h264": ("libx264-medium", "libx264-slow"),
    "hevc": ("libx265-medium", "libx265-slow"),
    "av1": ("libsvtav1-6", "libsvtav1-4"),
}


def quality(value: float, ceiling):
    return -10 * math.log10(1 - value / ceiling) if ceiling else value


def curve(points, ceiling):
    ordered = sorted(points, key=lambda point: point[0])
    while ordered and ceiling and ordered[-1][1] == ceiling:
        ordered.pop()
    if len(ordered) < 4:
        raise ValueError("Fewer than four usable points")
    rates, scores = zip(*ordered, strict=True)
    if any(x is None or not math.isfinite(x) for x in scores):
        raise ValueError("Perfect or missing value in curve")
    if min(rates) <= 0 or (ceiling and max(scores) >= ceiling):
        raise ValueError("Outside metric domain")
    if any(b <= a or y <= x for (a, x), (b, y) in itertools.pairwise(ordered)):
        raise ValueError("Curve contains a tie or reversal")
    return scores, PchipInterpolator(
        [quality(q, ceiling) for q in scores], [math.log(r) for r in rates], extrapolate=False
    )


def bd_rate(anchor, candidate, ceiling=None):
    try:
        qa, fa = curve(anchor, ceiling)
        qb, fb = curve(candidate, ceiling)
    except ValueError as error:
        return {"reason": str(error)}
    low, high = max(qa[0], qb[0]), min(qa[-1], qb[-1])
    if low >= high:
        return {"reason": "No shared quality interval"}
    lo, hi = quality(low, ceiling), quality(high, ceiling)
    span = quality(max(qa[-1], qb[-1]), ceiling) - quality(min(qa[0], qb[0]), ceiling)
    difference = (fb.integrate(lo, hi) - fa.integrate(lo, hi)) / (hi - lo)
    return {
        "percent": 100 * math.expm1(float(difference)),
        "range": [low, high],
        "coverage": (hi - lo) / span,
    }


def comparisons(run):
    groups = {}
    for point in run["points"]:
        groups.setdefault((point["scene"], point["encoder"]), []).append(point)
    results = {}
    for (scene, encoder), points in groups.items():
        for anchor in ANCHORS[run["encoders"][encoder]["codec"]]:
            baseline = groups.get((scene, anchor))
            if not baseline or encoder == anchor:
                continue
            pair = {}
            for key in points[0]["metrics"]:
                if key == "cambi":
                    continue

                def rd(series, metric):
                    # All points span the same scene duration. The constant from payload
                    # bytes to Mbps cancels in the difference of the two log-rate curves.
                    return [(p["bytes"], p["metrics"][metric]) for p in series]

                cap = 100 if key.startswith("vmaf") else (1 if "ssim" in key else None)
                pair[key] = bd_rate(rd(baseline, key), rd(points, key), cap)
            results[f"{scene}/{encoder}/{anchor}"] = pair
    return results
