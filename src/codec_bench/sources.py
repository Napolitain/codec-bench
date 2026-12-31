"""Versioned, integer-only SDR sources. The hash covers Y, Cb, Cr samples in frame order."""

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from filelock import FileLock

SEEDS = {"mandelbrot": 701, "terrain": 491, "gradients": 173}
GOLDEN = Path(__file__).with_name("references.json")


@dataclass(frozen=True)
class Suite:
    width: int = 1920
    height: int = 1080
    frames: int = 240
    fps: int = 30

    @property
    def depth(self) -> int:
        return getattr(self, "bit_depth", 8)

    @property
    def step(self) -> int:
        """Code values per 8-bit level."""
        return 1 << (self.depth - 8)

    @property
    def sample_type(self) -> str:
        return "<u2" if self.depth > 8 else "u1"

    @property
    def pixel_format(self) -> str:
        return "yuv420p10le" if self.depth == 10 else "yuv420p"

    @property
    def frame_bytes(self) -> int:
        return self.width * self.height * 3 // 2 * (2 if self.depth > 8 else 1)

    @property
    def header(self) -> bytes:
        chroma = "420p10 XYSCSS=420P10" if self.depth == 10 else "420mpeg2"
        return (
            f"YUV4MPEG2 W{self.width} H{self.height} F{self.fps}:1 Ip A1:1 C{chroma} "
            "XCOLORRANGE=LIMITED\n"
        ).encode()


@dataclass(frozen=True)
class TenBitSuite(Suite):
    # Only 10-bit manifests record the depth, so published 8-bit ones stay unchanged.
    bit_depth: int = 10


FULL = Suite()
SMOKE = Suite(320, 180, 12)
FULL_10BIT = TenBitSuite()
SMOKE_10BIT = TenBitSuite(320, 180, 12)
REFERENCE_SETS = {
    FULL: "full",
    SMOKE: "smoke",
    FULL_10BIT: "full-10bit",
    SMOKE_10BIT: "smoke-10bit",
}
RATES = (1, 2, 3, 5, 8, 12)


@lru_cache(maxsize=2)
def fractal(width: int, height: int):
    scale = 1 << 17
    x = np.arange(width, dtype=np.int64)[None, :] * (3 * scale) // width - 2 * scale
    y = (2 * np.arange(height, dtype=np.int64)[:, None] - height) * 3 * scale // (2 * width)
    real = np.zeros((height, width), dtype=np.int64)
    imag = real.copy()
    count = real.copy()
    for _ in range(84):
        active = real * real + imag * imag < 4 * scale * scale
        rr = (real * real - imag * imag) // scale + x
        imag = np.where(active, 2 * real * imag // scale + y, 0)
        # An escaped point stays outside the bailout radius.
        real = np.where(active, rr, 3 * scale)
        count += active
    return count.astype(np.int32)


def mandelbrot(x, y, t, suite, seed):
    zoom = 512 - 290 * t // max(1, suite.frames - 1)
    cx, cy = suite.width * 5 // 12, suite.height * 2 // 5
    xx = cx + (x - cx) * zoom // 512
    yy = cy + (y - cy) * zoom // 512
    field = fractal(suite.width, suite.height)[yy, xx]
    s = suite.step
    # At higher depths a shallow ramp adds steps smaller than one 8-bit level.
    shade = (s - 1) * 4 * x // suite.width
    return (
        np.minimum(s * (16 + (field * 11 + seed) % 220) + shade, 235 * s),
        s * (72 + field * 9 % 116) + shade,
        s * (72 + field * 5 % 116) + shade,
    )


def noise(x, y, seed):
    h = (x * 73856093) ^ (y * 19349663) ^ seed
    return (h ^ (h >> 13)) & 255


def terrain(x, y, t, suite, seed):
    xx = x + 3 * t
    yy = y + t
    value = np.zeros((suite.height, suite.width), dtype=np.int32)
    for cell, weight in ((128, 4), (32, 3), (8, 2), (2, 1)):
        gx, fx = np.divmod(xx, cell)
        gy, fy = np.divmod(yy, cell)

        top = noise(gx, gy, seed) * (cell - fx) + noise(gx + 1, gy, seed) * fx
        bottom = noise(gx, gy + 1, seed) * (cell - fx) + noise(gx + 1, gy + 1, seed) * fx
        value += weight * (suite.step * (top * (cell - fy) + bottom * fy) // (cell * cell))
    level = value // 10
    s = suite.step
    return 16 * s + level * 219 // 255, 70 * s + level // 3, 172 * s - level // 3


def gradients(x, y, t, suite, seed):
    s = suite.step
    ramp = (3 * x * 160 * s // suite.width + y * 160 * s // suite.height) // 4
    pos = (t * 5 + seed) % suite.width
    disk = (x - pos) ** 2 + (y - suite.height // 2) ** 2 < (suite.height // 7) ** 2
    bars = ((x + 2 * t) % 93 < 3) & (y > suite.height * 3 // 4)
    return (
        np.where(disk, 212 * s, np.where(bars, 30 * s, 32 * s + ramp)),
        np.where(disk, 64 * s, 128 * s + ramp // 8),
        np.where(disk, 200 * s, 128 * s - ramp // 7),
    )


GENERATORS = {"mandelbrot": mandelbrot, "terrain": terrain, "gradients": gradients}


def frames(scene: str, suite: Suite):
    x = np.arange(suite.width, dtype=np.int32)[None, :]
    y = np.arange(suite.height, dtype=np.int32)[:, None]
    for t in range(suite.frames):
        luma, cb, cr = GENERATORS[scene](x, y, t, suite, SEEDS[scene])
        planes = [luma.astype(suite.sample_type).tobytes()]
        for plane in (cb, cr):
            sampled = (
                plane[::2, ::2] + plane[1::2, ::2] + plane[::2, 1::2] + plane[1::2, 1::2] + 2
            ) // 4
            planes.append(sampled.astype(suite.sample_type).tobytes())
        yield b"".join(planes)


def write_reference(path: Path, scene: str, suite: Suite) -> str:
    digest = hashlib.sha256()
    with path.open("wb") as output:
        output.write(suite.header)
        for frame in frames(scene, suite):
            output.write(b"FRAME\n")
            output.write(frame)
            digest.update(frame)
    return digest.hexdigest()


def verify(path: Path, suite: Suite, expected: str) -> bool:
    if not path.is_file():
        return False
    digest = hashlib.sha256()
    with path.open("rb") as source:
        if source.readline(256) != suite.header:
            return False
        for _ in range(suite.frames):
            if source.read(6) != b"FRAME\n":
                return False
            digest.update(source.read(suite.frame_bytes))
        return not source.read(1) and digest.hexdigest() == expected


def reference_hashes(suite: Suite) -> dict[str, str]:
    return json.loads(GOLDEN.read_text())[REFERENCE_SETS[suite]]


def reference(directory: Path, scene: str, suite: Suite) -> Path:
    expected = reference_hashes(suite)[scene]
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{scene}-{expected[:12]}.y4m"
    with FileLock(str(path) + ".lock"):
        if not verify(path, suite, expected):
            temp = path.with_suffix(".partial")
            if write_reference(temp, scene, suite) != expected:
                raise ValueError(f"Reference samples differ from the published hash for {scene}")
            temp.replace(path)
    return path
