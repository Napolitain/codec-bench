"""Score aligned 8-bit samples with FFmpeg and an exact 10-bit expansion for VMAF."""

import hashlib
import json
import math
import re
from pathlib import Path

from .encoders import BT709, Tools, execute

MODELS = Path(__file__).with_name("models")
MODEL0 = "vmaf_v0.6.1neg.json"
MODEL1 = "vmaf_v1.0.16_3d0h.json"
VMAF_KEYS = {
    "vmaf_neg": "vmaf_neg",
    "vmaf_v1": "vmaf_v1",
    "ms_ssim": "float_ms_ssim",
    "cambi": "cambi_full_reference",
}
PLANES = ("y", "u", "v")
NAMES = (
    *VMAF_KEYS,
    *(f"psnr_{p}" for p in (*PLANES, "all")),
    *(f"ssim_{p}" for p in (*PLANES, "all")),
    *(f"xpsnr_{p}" for p in PLANES),
)
FIELDS = re.compile(r"([A-Za-z_]+):\s*(-?[\d.]+|inf)\b")


def model_bytes(name):
    """Read a scoring model with LF endings, whatever the checkout's Git settings."""
    return (MODELS / name).read_bytes().replace(b"\r\n", b"\n")


def model_digests(newline=b"\n"):
    return {
        name: hashlib.sha256(model_bytes(name).replace(b"\n", newline)).hexdigest()
        for name in (MODEL0, MODEL1)
    }


def values(line):
    return {k.lower(): float(v) for k, v in FIELDS.findall(line)}


def ten_bit(exe, source, dest):
    execute(
        [
            exe,
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-i",
            str(source),
            "-an",
            "-vf",
            BT709,
            "-fps_mode",
            "passthrough",
            "-pix_fmt",
            "yuv420p10le",
            "-strict",
            "-1",
            str(dest),
        ]
    )


def perceptual(tools, ref10, distorted, directory, bit_depth=8):
    candidate = directory / "distorted.y4m"
    ten_bit(tools.ffmpeg, distorted, candidate)
    for name in (MODEL0, MODEL1):
        (directory / name).write_bytes(model_bytes(name))
    execute(
        [
            tools.vmaf,
            "--reference",
            str(ref10),
            "--distorted",
            str(candidate),
            "--model",
            f"path={MODEL0}:name=vmaf_neg",
            "--model",
            f"path={MODEL1}:name=vmaf_v1:cambi.enc_bitdepth={bit_depth}",
            "--feature",
            "float_ms_ssim",
            "--feature",
            f"cambi=full_ref=true:enc_bitdepth={bit_depth}",
            "--threads",
            "6",
            "--quiet",
            "--json",
            "--output",
            "vmaf.json",
        ],
        cwd=directory,
    )
    data = json.loads((directory / "vmaf.json").read_text())
    return (
        {k: [f["metrics"][v] for f in data["frames"]] for k, v in VMAF_KEYS.items()},
        {k: data["pooled_metrics"][v]["mean"] for k, v in VMAF_KEYS.items()},
    )


def frame_clock(fps):
    # Matroska rounds 30 fps timestamps to milliseconds. Framesync selects the
    # preceding reference on a rounded-down timestamp unless both clocks agree.
    return f"{BT709},settb=1/{fps},setpts=N"


def fidelity(tools, source, distorted, directory, fps):
    align = frame_clock(fps)
    # XPSNR derives perceptual weights from its first input (the source).
    graph = (
        f"[0:v]{align},split=3[a][b][c];[1:v]{align},split=3[d][e][f];"
        "[a][d]psnr=f=p.log[p];[b][e]ssim=f=s.log[s];[f][c]xpsnr=f=x.log[x]"
    )
    output = execute(
        [
            tools.ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-nostats",
            "-noauto_conversion_filters",
            "-i",
            str(distorted),
            "-i",
            str(source),
            "-filter_complex",
            graph,
            "-map",
            "[p]",
            "-map",
            "[s]",
            "-map",
            "[x]",
            "-f",
            "null",
            "-",
        ],
        cwd=directory,
    )
    traces, pooled = {}, {}
    for metric, file, marker in (
        ("psnr", "p.log", " PSNR y:"),
        ("ssim", "s.log", " SSIM Y:"),
        ("xpsnr", "x.log", " XPSNR  y:"),
    ):
        rows = [
            values(line)
            for line in (directory / file).read_text().splitlines()
            if line.startswith("n:")
        ]
        summary = values(next(line for line in output.stderr.splitlines() if marker in line))
        for p in PLANES if metric == "xpsnr" else (*PLANES, "all"):
            key = f"{metric}_{p}"
            col = "psnr_" + ("avg" if p == "all" else p) if metric == "psnr" else p
            traces[key] = [r[col] for r in rows]
            pooled[key] = summary["average" if metric == "psnr" and p == "all" else p]
    return traces, pooled


def finite(value):
    # Exact matches have infinite PSNR. JSON null represents +infinity for dB metrics.
    if math.isinf(value) and value > 0:
        return None
    if not math.isfinite(value):
        raise ValueError("Unexpected nonfinite metric")
    return value


def worst_window(series, fps, higher_is_worse):
    length = min(fps, len(series))
    windows = [sum(series[i : i + length]) / length for i in range(len(series) - length + 1)]
    worst = (max if higher_is_worse else min)(windows)
    return {"start": windows.index(worst), "frames": length, "mean": finite(worst)}


def score(tools: Tools, source, ref10, distorted, directory, suite):
    traces, pooled = perceptual(tools, ref10, distorted, directory, suite.depth)
    other, means = fidelity(tools, source, distorted, directory, suite.fps)
    traces.update(other)
    pooled.update(means)
    if any(len(v) != suite.frames for v in traces.values()):
        raise ValueError("Metric frame count mismatch")
    windows = {k: worst_window(v, suite.fps, k == "cambi") for k, v in traces.items()}
    return (
        {k: finite(v) for k, v in pooled.items()},
        windows,
        {k: [finite(x) for x in v] for k, v in traces.items()},
    )
