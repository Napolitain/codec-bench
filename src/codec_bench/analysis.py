"""Metric-specific Bjøntegaard delta rate on the common quality interval."""

import itertools
import math

from scipy.interpolate import PchipInterpolator

ANCHORS = {
    "h264": ("libx264-medium", "libx264-slow"),
    "hevc": ("libx265-medium", "libx265-slow"),
    "vvc": ("libvvenc-fast", "libvvenc-medium"),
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


def ceiling_for(metric):
    return 100 if metric.startswith("vmaf") else (1 if "ssim" in metric else None)


def curve_library(run):
    """Store each curve's antiderivative once for arbitrary pairings on static Pages."""
    grouped = {}
    for point in run["points"]:
        key = point["scene"] + "/" + point["encoder"]
        grouped.setdefault(key, []).append(point)
    library = {}
    for key, points in grouped.items():
        metrics = {}
        for metric in points[0]["metrics"]:
            if metric == "cambi":
                continue
            samples = [(p["bytes"], p["metrics"][metric]) for p in points]
            try:
                scores, interpolator = curve(samples, ceiling_for(metric))
            except ValueError as error:
                metrics[metric] = {"reason": str(error)}
                continue
            integral = interpolator.antiderivative()
            metrics[metric] = {
                "range": [scores[0], scores[-1]],
                "x": integral.x.tolist(),
                "coefficients": integral.c.T.tolist(),
            }
        library[key] = metrics
    return library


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

                pair[key] = bd_rate(rd(baseline, key), rd(points, key), ceiling_for(key))
            results[f"{scene}/{encoder}/{anchor}"] = pair
    return results
