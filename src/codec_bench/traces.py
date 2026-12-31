"""Compact frame traces: one gzip-compressed protobuf file per curve.

A measuring run checkpoints exact JSON per point. `pack` replaces it once the run is complete.
"""

import gzip
import hashlib
import io
import itertools
import math

from .metrics import NAMES, worst_window
from .traces_pb2 import Curve

VERSION = 1
FORMAT = f"curve-pb-v{VERSION}"
LIMIT = 600_000


def decimals(metric):
    """SSIM differences near 1 matter, so it keeps every digit the tools print."""
    if "ssim" in metric:
        return 6
    return 2 if metric.startswith("psnr") else 3


def rounding(metric):
    """Largest rounding error of one score. FFmpeg's PSNR and SSIM logs are stored exactly."""
    return 0.0 if metric.startswith(("psnr", "ssim")) else 0.5 / 10 ** decimals(metric)


def deltas(values):
    return [b - a for a, b in itertools.pairwise([0, *values])]


def add_series(point, metric, scores, fps):
    scale = 10 ** decimals(metric)
    codes, infinite = [], []
    for index, score in enumerate(scores):
        if score is None:
            infinite.append(index)
            codes.append(codes[-1] if codes else 0)
        else:
            codes.append(round(score * scale))
    # Compute the window from the stored scores, so that a reader can reproduce it.
    stored = [math.inf if s is None else c / scale for s, c in zip(scores, codes, strict=True)]
    worst = worst_window(stored, fps, metric == "cambi")
    point.series.add(
        metric=metric,
        decimals=decimals(metric),
        deltas=deltas(codes),
        infinite=infinite,
        worst_start=worst["start"],
        worst_frames=worst["frames"],
        worst_mean=worst["mean"],
    )


def encode(details, fps):
    """Encode the detail of each target bitrate."""
    curve = Curve(version=VERSION)
    for rate, detail in sorted(details.items()):
        point = curve.points.add(target_mbps=rate)
        for metric in NAMES:
            add_series(point, metric, detail["frames"][metric], fps)
        if paced := detail.get("paced"):
            point.paced.submitted_ns_deltas.extend(deltas(paced["submitted_ns"]))
            point.paced.packet_ns_deltas.extend(deltas(paced["packet_ns"]))
            point.paced.packet_bytes.extend(paced["packet_bytes"])
            if paced["child_cpu_seconds"] is not None:
                point.paced.child_cpu_seconds = paced["child_cpu_seconds"]
    return gzip.compress(curve.SerializeToString(), 9, mtime=0)


def decode_series(series):
    if series.decimals != decimals(series.metric):
        raise ValueError("Unexpected trace precision")
    scores = [code / 10**series.decimals for code in itertools.accumulate(series.deltas)]
    for index in series.infinite:
        if index >= len(scores):
            raise ValueError("Invalid infinite frame index")
        scores[index] = None
    window = {
        "start": series.worst_start,
        "frames": series.worst_frames,
        "mean": series.worst_mean if series.HasField("worst_mean") else None,
    }
    return scores, window


def decode_point(point):
    if len({s.metric for s in point.series}) != len(point.series):
        raise ValueError("Duplicate trace metric")
    pairs = {s.metric: decode_series(s) for s in point.series}
    detail = {
        "worst": {metric: window for metric, (_, window) in pairs.items()},
        "frames": {metric: scores for metric, (scores, _) in pairs.items()},
    }
    if point.HasField("paced"):
        paced = point.paced
        detail["paced"] = {
            "submitted_ns": list(itertools.accumulate(paced.submitted_ns_deltas)),
            "packet_ns": list(itertools.accumulate(paced.packet_ns_deltas)),
            "packet_bytes": list(paced.packet_bytes),
            "child_cpu_seconds": paced.child_cpu_seconds
            if paced.HasField("child_cpu_seconds")
            else None,
        }
    return detail


def decode(data):
    """Return the detail of each target bitrate from an untrusted file."""
    try:
        with gzip.open(io.BytesIO(data)) as stream:
            raw = stream.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("Expanded trace exceeds size limit")
        curve = Curve.FromString(raw)
    # EOFError, BadGzipFile, zlib.error and DecodeError share no narrower base class.
    except Exception as error:
        raise ValueError(f"Unreadable trace: {error}") from error
    if curve.version != VERSION:
        raise ValueError(f"Unsupported trace version {curve.version}")
    curve.DiscardUnknownFields()
    if curve.ByteSize() != len(raw):
        raise ValueError("Trace contains unknown data")
    rates = [point.target_mbps for point in curve.points]
    if rates != sorted(set(rates)):
        raise ValueError("Trace bitrates are not distinct and ascending")
    return {point.target_mbps: decode_point(point) for point in curve.points}


def filename(curve):
    return curve + ".pb.gz"


def pack(directory, run, read):
    """Write one file per curve and move the hashes from the points to the run manifest."""
    curves = {}
    for point in run["points"]:
        detail = read(directory / "traces" / (point["id"] + ".json.gz"), point["trace_sha256"])
        curves.setdefault(f"{point['scene']}_{point['encoder']}", {})[point["target_mbps"]] = detail
    hashes = {}
    for curve, details in curves.items():
        data = encode(details, run["suite"]["fps"])
        target = directory / "traces" / filename(curve)
        temp = target.with_suffix(".tmp")
        temp.write_bytes(data)
        temp.replace(target)
        hashes[curve] = hashlib.sha256(data).hexdigest()
    for point in run["points"]:
        del point["trace_sha256"]
    run["traces"] = {"format": FORMAT, "sha256": hashes}


def remove_checkpoints(directory, run):
    for point in run["points"]:
        (directory / "traces" / (point["id"] + ".json.gz")).unlink(missing_ok=True)
