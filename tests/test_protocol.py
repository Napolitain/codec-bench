import json
import math
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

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
    baseline = set(encoders.recipes(preset_set="baseline"))
    supplemental = set(encoders.recipes(preset_set="supplemental"))
    assert {e.id for e in supplemental} == {
        "libx264-fast",
        "libx264-veryslow",
        "libx265-fast",
        "libx265-veryslow",
        "libsvtav1-8",
        "libsvtav1-10",
        "libsvtav1-rtc-10",
        "libsvtav1-rtc-12",
        "libaom-av1-realtime-8",
        "libsvtav1-2",
    }
    assert {e.id for e in baseline if e.name.startswith("lib")} == {
        "libx264-medium",
        "libx264-slow",
        "libx265-medium",
        "libx265-slow",
        "libsvtav1-6",
        "libsvtav1-4",
    }
    assert baseline.isdisjoint(supplemental) and baseline | supplemental == set(recipes)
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


@pytest.mark.parametrize(
    ("metric", "ceiling"), [("ssim_all", 1), ("vmaf_v1", 100), ("psnr_y", None)]
)
def test_bd_rate_against_analytic_partial_overlap(metric, ceiling):
    base, candidate = "libx264-medium", "h264_nvenc-p6"
    run = {"points": [], "encoders": {name: {"codec": "h264"} for name in (base, candidate)}}
    # log(payload) is affine on the intended quality axis. The exact integral of
    # the log-rate difference is its midpoint value over the common range [4, 10].
    for name, coords, slope, scale in (
        (base, [1, 4, 7, 10], 0.16, 1),
        (candidate, [4, 6, 10, 13], 0.25, 0.8),
    ):
        for x in reversed(coords):
            score = ceiling * (1 - 10 ** (-x / 10)) if ceiling else x
            run["points"].append(
                {
                    "scene": "terrain",
                    "encoder": name,
                    "bytes": round(1_000_000 * scale * math.exp(slope * x)),
                    "metrics": {metric: score},
                }
            )
    bd = analysis.comparisons(run)[f"terrain/{candidate}/{base}"][metric]
    assert bd["coverage"] == pytest.approx(0.5)
    assert bd["percent"] == pytest.approx(100 * (0.8 * math.exp(0.09 * 7) - 1), abs=0.0002)


def test_touching_quality_intervals_have_no_area():
    a = [(1, 10), (2, 20), (3, 30), (4, 40)]
    b = [(1, 40), (2, 50), (3, 60), (4, 70)]
    assert analysis.bd_rate(a, b) == {"reason": "No shared quality interval"}


@pytest.mark.parametrize(
    ("candidate", "reason"),
    [
        ([(1, 10), (2, 20), (2, 30), (4, 40)], "tie or reversal"),
        ([(1, 10), (2, 20), (3, 20), (4, 40)], "tie or reversal"),
        ([(0, 10), (2, 20), (3, 30), (4, 40)], "Outside metric domain"),
        ([(1, 10), (2, 100), (3, 30), (4, 40)], "Outside metric domain"),
        ([(1, 10), (2, 20), (3, 30), (4, 100)], "Fewer than four"),
        ([(1, 10), (2, 20), (3, None), (4, 40)], "missing value"),
    ],
)
def test_bd_rate_explains_unusable_measurements(candidate, reason):
    expected = [(1, 10), (2, 20), (3, 30), (4, 40)]
    result = analysis.bd_rate(expected, candidate, 100)
    assert "percent" not in result
    assert reason in result["reason"]


def test_executable_override_selects_the_requested_tool(monkeypatch):
    available = {"custom-scorer": "/tools/vendor/vmaf", "vmaf": "/tools/system/vmaf"}
    monkeypatch.setattr(encoders.shutil, "which", available.get)
    monkeypatch.setenv("CODEC_BENCH_VMAF", "custom-scorer")
    assert encoders.binary("vmaf") == "/tools/vendor/vmaf"
    monkeypatch.setenv("CODEC_BENCH_VMAF", "missing-scorer")
    with pytest.raises(ValueError, match="Missing vmaf"):
        encoders.binary("vmaf")
    monkeypatch.delenv("CODEC_BENCH_VMAF")
    assert encoders.binary("vmaf") == "/tools/system/vmaf"


def test_realtime_av1_recipe_settings():
    supplemental = {r.id: r for r in encoders.recipes(preset_set="supplemental")}
    aom = supplemental["libaom-av1-realtime-8"]
    for rate in sources.RATES:
        cmd = aom.command("ffmpeg", Path("source"), sources.FULL, rate, Path("output"))
        for option in ("-minrate", "-maxrate", "-bufsize", "-b:v"):
            assert cmd[cmd.index(option) + 1] == f"{rate}M"
        assert cmd[cmd.index("-lag-in-frames") + 1] == "0"
        assert cmd[cmd.index("-usage") + 1] == "realtime"
        assert cmd[cmd.index("-cpu-used") + 1] == "8"
    for preset in ("10", "12"):
        recipe = supplemental[f"libsvtav1-rtc-{preset}"]
        log = (
            f"preset / tune / pred struct : {preset} / PSNR / low delay\n"
            "BRC mode / target bitrate (kbps) : CBR / 2000"
        )
        recipe.verify_probe(log)
        for wrong in (
            log.replace("low delay", "random access"),
            log.replace("CBR", "VBR"),
            log.replace(f": {preset} /", ": 9 /"),
        ):
            with pytest.raises(RuntimeError, match="SVT probe"):
                recipe.verify_probe(wrong)


@pytest.mark.parametrize("scene", sources.SEEDS)
def test_ten_bit_references_use_native_precision(tmp_path, scene):
    suite = sources.SMOKE_10BIT
    path = sources.reference(tmp_path, scene, suite)
    data = path.read_bytes()
    assert data.startswith(suite.header) and b"C420p10" in suite.header
    assert len(data) == len(suite.header) + suite.frames * (6 + 320 * 180 * 3)
    start = len(suite.header) + 6
    frame = np.frombuffer(data[start : start + suite.frame_bytes], "<u2")
    luma = frame[: 320 * 180]
    assert luma.min() >= 64 and luma.max() <= 940
    # Codes between 8-bit levels show that this is not an expanded 8-bit clip.
    assert (frame % 4 != 0).mean() > 0.5
    eight = np.frombuffer(next(sources.frames(scene, sources.SMOKE)), "u1")
    assert np.abs(frame / 4 - eight).max() <= 4


def test_only_ten_bit_manifests_record_a_bit_depth():
    assert "bit_depth" not in asdict(sources.FULL)
    assert asdict(sources.FULL_10BIT) == {**asdict(sources.FULL), "bit_depth": 10}


def test_ten_bit_recipes_request_ten_bit_output():
    recipes = list(
        encoders.recipes(
            amd_nodes=["/dev/dri/renderD128"], nvenc_gpu="0", preset_set=encoders.TEN_BIT
        )
    )
    assert len({r.id for r in recipes}) == len(recipes)
    assert {r.codec for r in recipes} == {"hevc", "av1", "vvc"}
    assert {r.preset for r in recipes if r.codec == "vvc"} == {"faster", "fast", "medium"}
    for recipe in recipes:
        args = recipe.command("ffmpeg", Path("ref"), sources.FULL_10BIT, 5, Path("out"))
        assert "nv12" not in " ".join(args)
        if recipe.name.endswith("_vaapi"):
            assert "format=p010,hwupload" in args[args.index("-vf") + 1]
        else:
            expected = "yuv420p10le" if recipe.name.startswith("lib") else "p010le"
            assert args[args.index("-pix_fmt") + 1] == expected
        if recipe.codec == "hevc" and not recipe.name.startswith("lib"):
            assert args[args.index("-profile:v") + 1] == "main10"


def test_silent_bit_depth_reduction_is_rejected(monkeypatch):
    actual = Mock(return_value=SimpleNamespace(stdout="yuv420p\n"))
    monkeypatch.setattr(encoders, "execute", actual)
    encoders.verify_pixel_format("ffprobe", Path("probe.mkv"), sources.SMOKE)
    with pytest.raises(ValueError, match="yuv420p instead of yuv420p10le"):
        encoders.verify_pixel_format("ffprobe", Path("probe.mkv"), sources.SMOKE_10BIT)
