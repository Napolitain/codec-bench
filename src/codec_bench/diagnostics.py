"""Known distortions distinguish metric sensitivity from encoder performance."""

from contextlib import ExitStack
from pathlib import Path

import numpy as np

from .encoders import Tools, execute
from .metrics import score, ten_bit
from .runner import provenance, save
from .sources import Suite, frames

CONTROL = Suite(frames=30)
CONTROL_NAMES = ("identity", "blur", "chroma shift", "chroma flicker", "banding")


def variants(frame, suite, index):
    ysize = suite.width * suite.height
    raw = np.frombuffer(frame, dtype=np.uint8)
    y = raw[:ysize].reshape(suite.height, suite.width).astype(np.uint16)
    padded = np.pad(y, 1, mode="edge")
    blurred = (
        padded[:-2, 1:-1] + padded[2:, 1:-1] + padded[1:-1, :-2] + padded[1:-1, 2:] + 4 * y + 4
    ) // 8
    cb = raw[ysize : ysize + ysize // 4].astype(np.int16)

    def shifted(offset):
        return (
            frame[:ysize]
            + (cb + offset).clip(16, 240).astype("u1").tobytes()
            + frame[ysize + ysize // 4 :]
        )

    banded = ((y - 16) // 2 * 2 + 16).astype("u1")
    return (
        frame,
        blurred.astype("u1").tobytes() + frame[ysize:],
        shifted(8),
        shifted(8 if index % 2 == 0 else -8),
        banded.tobytes() + frame[ysize:],
    )


def write_controls(directory):
    paths = {name: directory / (name.replace(" ", "-") + ".y4m") for name in CONTROL_NAMES}
    with ExitStack() as stack:
        files = [stack.enter_context(p.open("wb")) for p in paths.values()]
        for out in files:
            out.write(CONTROL.header)
        for i, frame in enumerate(frames("gradients", CONTROL)):
            for out, pixels in zip(files, variants(frame, CONTROL, i), strict=True):
                out.write(b"FRAME\n")
                out.write(pixels)
    return paths


def color_video(tools, executable, paths, directory):
    movie = {}
    for name in ("identity", "chroma shift", "chroma flicker"):
        target = paths[name].with_suffix(".mkv")
        execute(
            [
                tools.ffmpeg,
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                str(paths[name]),
                "-vf",
                "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
                "-c:v",
                "ffv1",
                str(target),
            ]
        )
        movie[name] = target
    scores = {}
    for name in movie:
        out = execute(
            [
                executable,
                "--test",
                str(movie[name]),
                "--ref",
                str(movie["identity"]),
                "--display",
                "standard_fhd",
                "--gpu",
                "-1",
                "--quiet",
            ],
            cwd=directory,
        )
        scores[name] = float(out.stdout.strip().splitlines()[-1])
    return {"display": "standard_fhd", "device": "CPU", "scores": scores}


def diagnostics(cache: Path, cvvdp=None):
    tools = Tools.discover()
    directory = (cache / "controls").resolve()
    directory.mkdir(parents=True, exist_ok=True)
    sources = write_controls(directory)
    ref = sources["identity"]
    ref10 = directory / "reference10.y4m"
    ten_bit(tools.ffmpeg, ref, ref10)
    measurements = {}
    for name, source in sources.items():
        measurements[name] = score(tools, ref, ref10, source, directory, CONTROL)[0]
    report = {
        "source": "gradients / first 30 frames at 1080p30",
        "tools": provenance(tools),
        "measurements": measurements,
    }
    if cvvdp:
        report["colorvideovdp"] = color_video(tools, cvvdp, sources, directory)
    save(directory / "controls.json", report)
    print(directory / "controls.json")
    return report
