"""Compare a fixed x264 control encode with published measurements from another host."""

import json
import tempfile
from pathlib import Path

from filelock import FileLock

from .encoders import Encoder, Tools
from .metrics import ten_bit
from .runner import measure
from .sources import FULL, SEEDS, reference

RUN = "20261209T003039Z-05ae2057"
RATE = 5
# x264 derives its default thread count from the CPU, and frame threading changes
# rate control. Forcing 34 threads reproduces the published i7-14700K points.
RECIPE = Encoder("h264", "libx264", "medium", ("-preset", "medium", "-threads", "34"))
# An Apple M4 differed by at most 0.05% in payload, 0.041 VMAF and 0.126 dB PSNR.
# With its default 15 threads the payload differed by 0.9-6.7%.
LIMITS = {"bytes": 0.5, "vmaf": 0.1, "ssim": 0.0001, "ms": 0.0001, "cambi": 0.01}
DECIBELS = 0.25


def limit(name):
    return LIMITS.get(name.split("_")[0], DECIBELS)


def gap(measured, published):
    if measured is None or published is None:
        # Null represents a perfect dB score.
        return 0.0 if measured is published else float("inf")
    return abs(measured - published)


def differences(point, published):
    """Return the payload difference in percent and each metric's absolute difference."""
    return {
        "bytes": 100 * abs(point["bytes"] / published["bytes"] - 1),
        **{name: gap(point["metrics"][name], v) for name, v in published["metrics"].items()},
    }


def report(point, published):
    """Print one scene's comparison and return whether every difference is within limits."""
    found = differences(point, published)
    outside = {name: value for name, value in found.items() if value > limit(name)}
    print(
        f"{'FAIL' if outside else 'ok':4} {point['id']}: payload {found['bytes']:.3f}%, "
        f"VMAF v1 {found['vmaf_v1']:.3f}, PSNR Y {found['psnr_y']:.3f} dB",
        flush=True,
    )
    for name, value in outside.items():
        print(f"     {name} differs by {value:.6g}, limit {limit(name)}", flush=True)
    return not outside


def control(cache: Path, results: Path):
    """Encode and score every scene once, then compare it with the published run."""
    run = json.loads((results / RUN / "run.json").read_text(encoding="utf-8"))
    published = {p["id"]: p for p in run["points"]}
    cache.mkdir(parents=True, exist_ok=True)
    tools = Tools.discover()
    with (
        FileLock(str(cache / "benchmark.lock"), timeout=0),
        tempfile.TemporaryDirectory(dir=cache) as temp,
    ):
        scratch = Path(temp)
        ref10 = scratch / "reference10.y4m"
        print(f"Comparing x264 with {run['host']['cpu']} run {RUN}", flush=True)
        matched = []
        for scene in SEEDS:
            source = reference(cache / "references", scene, FULL)
            ten_bit(tools.ffmpeg, source, ref10)
            point, _ = measure(tools, RECIPE, scene, RATE, source, ref10, scratch, FULL, 1)
            matched.append(report(point, published[point["id"]]))
    if not all(matched):
        raise ValueError(
            "Control encode differs from the published run. Compare FFmpeg and x264 versions"
        )
