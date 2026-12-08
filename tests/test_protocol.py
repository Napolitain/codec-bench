import json
import math
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from codec_bench import analysis, encoders, metrics, sources
from codec_bench.diagnostics import variants


@pytest.mark.parametrize("scene", sources.SEEDS)
def test_reference_samples_round_trip(tmp_path, scene):
    path = sources.reference(tmp_path, scene, sources.SMOKE)
    expected = json.loads(sources.GOLDEN.read_text())["smoke"][scene]
    assert sources.verify(path, sources.SMOKE, expected)
    before = path.stat().st_mtime_ns
    assert sources.reference(tmp_path, scene, sources.SMOKE).stat().st_mtime_ns == before
    data = path.read_bytes()
    length = sources.SMOKE.width * sources.SMOKE.height * 3 // 2
    offset = len(sources.SMOKE.header) + 6
    assert data[offset : offset + length] != data[-length:]
    for invalid in (b"", sources.SMOKE.header + b"BAD", data[:-1], data + b"x"):
        path.write_bytes(invalid)
        assert not sources.verify(path, sources.SMOKE, expected)
    sources.reference(tmp_path, scene, sources.SMOKE)
    assert path.read_bytes() == data


def test_controls_separate_color_and_time():
    s = sources.SMOKE
    frame = next(sources.frames("gradients", s))
    base, blur, steady, even, band = variants(frame, s, 0)
    odd = variants(frame, s, 1)[3]
    y = s.width * s.height
    assert base == frame and steady == even and steady != odd
    for other in (steady, odd):
        assert other[:y] == frame[:y]
        delta = np.frombuffer(other[y : y + y // 4], dtype="u1").astype(int) - np.frombuffer(
            frame[y : y + y // 4], dtype="u1"
        )
        assert np.mean(delta**2) == 64
    assert blur[y:] == frame[y:] and blur[:y] != frame[:y]
    assert band[y:] == frame[y:] and len(set(band[:y])) < len(set(frame[:y]))


@given(st.floats(min_value=0.2, max_value=3, allow_nan=False, allow_infinity=False))
def test_bd_rate_scale_and_swap(factor):
    anchor = [(1, 30), (2, 43), (4, 67), (8, 85), (12, 89)]
    cand = [(r * factor, q) for r, q in anchor]
    for ceiling in (None, 100):
        assert analysis.bd_rate(anchor, cand, ceiling)["percent"] == pytest.approx(
            (factor - 1) * 100, abs=1e-9
        )
        assert analysis.bd_rate(cand, anchor, ceiling)["percent"] == pytest.approx(
            (1 / factor - 1) * 100, abs=1e-9
        )


def test_reference_pchip_and_eligibility():
    # FAU-LMS bjontegaard 1.3.0, published x265 example, method="pchip".
    a = list(
        zip([9487.76, 4593.60, 2486.44, 1358.24], [40.037, 38.615, 36.845, 34.851], strict=True)
    )
    b = list(zip([9787.80, 4469, 2451.52, 1356.24], [40.121, 38.651, 36.970, 34.987], strict=True))
    assert analysis.bd_rate(a, b)["percent"] == pytest.approx(-4.417485350589045, abs=1e-9)
    assert analysis.bd_rate(a, a)["coverage"] == 1
    c = [(1, 20), (2, 40), (4, 60), (8, 80)]
    assert analysis.bd_rate(c, [*c, (10, 100), (11, 100)], 100)["range"] == [20, 80]
    for invalid in (
        [],
        [(1, 10)] * 4,
        [(1, 1), (2, 2), (3, 5), (4, 4)],
        [*c[:-1], (8, None)],
        [(0, 20), *c[1:]],
        [(1, 81), (2, 90), (4, 95), (8, 99)],
        [*c[:-1], (8, 101)],
    ):
        assert "reason" in analysis.bd_rate(c, invalid, 100)
    assert analysis.bd_rate(c, [(1, 79), (2, 82), (4, 85), (8, 86)])["coverage"] < 0.75


def test_metric_parsing_and_pooling():
    assert metrics.values("n:   17 XPSNR y: 19.1 XPSNR u: inf") == {
        "n": 17,
        "y": 19.1,
        "u": math.inf,
    }
    assert metrics.worst_window([8, 2, 4, 9], 2, False) == {"start": 1, "frames": 2, "mean": 3}
    assert metrics.worst_window([1, 5, 7], 2, True)["mean"] == 6
    assert metrics.worst_window([math.inf], 30, False)["mean"] is None
    with pytest.raises(ValueError):
        metrics.finite(math.nan)


def test_adapter_arguments(monkeypatch):
    monkeypatch.setattr(encoders, "amd_devices", lambda: ["/dev/dri/renderD129"])
    recipes = list(encoders.recipes())
    assert len({e.id for e in recipes}) == len(recipes)
    assert len([e for e in recipes if e.name.startswith("lib")]) == 6
    assert len([e for e in recipes if e.name.endswith("nvenc")]) == 3
    for e in recipes:
        args = e.command("ffmpeg", Path("reference"), sources.FULL, 3, Path("out"), True)
        assert args[args.index("-frames:v") + 1] == "12"
        assert "60" in args and "3M" in args and "bt709" in args
        if e.name.endswith("videotoolbox"):
            assert e.codec != "av1" and args[args.index("-allow_sw") + 1] == "0"
        if e.name.endswith("vaapi"):
            assert "hwupload" in args[args.index("-vf") + 1]


@pytest.mark.parametrize(
    ("score", "ceiling", "expected"),
    [(0.99, 1, 20), (90, 100, 10), (99.9, 100, 30), (39.4, None, 39.4)],
)
def test_quality_axis_units(score, ceiling, expected):
    assert analysis.quality(score, ceiling) == pytest.approx(expected)
