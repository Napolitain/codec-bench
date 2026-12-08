import io
from pathlib import Path

import pytest

from codec_bench import encoders, latency, runner, sources


def test_method_matrices_and_encoder_settings():
    offline = {r.id: r for r in encoders.recipes(preset_set="offline")}
    for name in ("libx264-veryslow", "libsvtav1-2", "libsvtav1-10", "libaom-av1-good-6"):
        assert name in offline
    assert offline["libaom-av1-good-6"].options == ("-usage", "good", "-cpu-used", "6")
    rtc = {r.id: r for r in encoders.recipes(preset_set="realtime")}
    assert set(rtc) == {
        "libx264-zerolatency-fast",
        "libx264-zerolatency-medium",
        "libaom-av1-realtime-8",
        "libsvtav1-rtc-10",
        "libsvtav1-rtc-12",
    }
    assert rtc.keys().isdisjoint(offline)
    for recipe in rtc.values():
        args = recipe.command("ffmpeg", Path("ref"), sources.FULL, 5, Path("stream"))
        assert args[args.index("-g") + 1] == "60"
        assert args[args.index("-bf") + 1] == "0"
        assert args[args.index("-b:v") + 1] == "5M"
        if recipe.name == "libsvtav1":
            assert "lookahead=0" in args[args.index("-svtav1-params") + 1]
        else:
            assert all(
                args[args.index(o) + 1] == "5M" for o in ("-minrate", "-maxrate", "-bufsize")
            )
    assert runner.select_rates("realtime", None) == (2, 5, 8)
    assert runner.select_rates("realtime", [3]) == (3,)
    assert runner.select_rates("offline", None) == sources.RATES


@pytest.mark.parametrize(
    "method,rates",
    [
        ("realtime", [1, 2, 3, 5]),
        ("realtime", []),
        ("realtime", [5, 2]),
        ("realtime", [2, 2]),
        ("realtime", [4]),
        ("offline", [3]),
        ("all", [2]),
    ],
)
def test_reject_noncanonical_rate_selection(method, rates):
    with pytest.raises(ValueError, match="rates"):
        runner.select_rates(method, rates)


def test_paced_deadlines_include_late_submission_and_drain():
    suite = sources.Suite(4, 4, 4, 10)
    trace = {
        "submitted_ns": [10_000_000, 100_000_000, 305_000_000, 400_000_000],
        "packet_ns": [110_000_000, 150_000_000, 310_000_000, 490_000_000],
        "packet_bytes": [1000] * 4,
        "child_cpu_seconds": 0.1,
    }
    data = latency.summary(trace, suite, 1)
    assert data == pytest.approx(
        {
            "first_frame_ms": 100,
            "startup_ms": 110,
            "median_ms": 70,
            "median_input_late_ms": 55,
            "p95_ms": 100,
            "p99_ms": 100,
            "delivered_fps": 3 / 0.38,
            "deadline_misses": 3,
            "peak_backlog_frames": 2,
            "mbps": 0.08,
            "target_error_pct": -92,
            "cpu_ms_per_frame": 25,
        }
    )
    for key, values in (
        ("submitted_ns", [1] * 4),
        ("packet_ns", [11, 12, 10, 13]),
        ("packet_bytes", [1, 2, 0, 4]),
        ("packet_bytes", [1, 2]),
    ):
        with pytest.raises(ValueError, match="paced"):
            latency.summary({**trace, key: values}, suite, 1)


@pytest.mark.parametrize(
    "record",
    [
        b"#tb 0: 1/30\n0,0,1,1,4,0x0\n",
        b"#tb 0: 1/1000\n0,0,0,1,4,0x0\n",
        b"#tb 0: 1/30\n0,0,0,1,4,0x0\n0,0,0,1,4,0x0\n",
    ],
)
def test_reject_mismatched_paced_packets(record):
    with pytest.raises(ValueError, match="timestamp"):
        latency.read_packets(io.BytesIO(record), sources.SMOKE, 0)


def test_native_realtime_delivery(tmp_path):
    try:
        tools = encoders.Tools.discover()
    except ValueError:
        pytest.skip("Native paced test needs the benchmark environment")
    source = sources.reference(tmp_path, "mandelbrot", sources.SMOKE)
    recipe = next(encoders.recipes(preset_set="realtime"))
    stats, trace = latency.paced_encode(tools, recipe, source, sources.SMOKE, 2)
    assert len(trace["packet_ns"]) == sources.SMOKE.frames
    assert stats["startup_ms"] >= stats["first_frame_ms"] > 0
    assert stats["p99_ms"] >= stats["median_ms"] > 0
    assert 0 <= stats["deadline_misses"] <= sources.SMOKE.frames
    assert stats["mbps"] > 0 and stats["delivered_fps"] > 0


def test_real_time_probes_require_effective_settings():
    from codec_bench import rtc_probe

    recipes = {r.name: r for r in encoders.recipes(preset_set="realtime")}
    for recipe in recipes.values():
        with pytest.raises(ValueError, match="confirm"):
            rtc_probe.observed_settings(recipe, "")
        with pytest.raises(ValueError, match="rejected"):
            rtc_probe.observed_settings(recipe, "Error parsing option")
    aom = recipes["libaom-av1"]
    settings = rtc_probe.expected_settings(aom)
    log = "  rc_target_bitrate: 256\n" + "\n".join(f"  {k}:   {v}" for k, v in settings.items())
    assert rtc_probe.observed_settings(aom, log) == settings
    with pytest.raises(ValueError, match="confirm"):
        rtc_probe.observed_settings(aom, log + "\n  g_lag_in_frames: 16")
    x264 = recipes["libx264"]
    settings = rtc_probe.expected_settings(x264)
    log = (
        "Parsing a group of options: global .\nlibx264 options: "
        + " ".join(f"{k}={v}" for k, v in settings.items())
        + " threads=4"
    )
    assert rtc_probe.observed_settings(x264, log)["threads"] == "4"
    svt = recipes["libsvtav1"]
    log = (
        "pred struct : 12 / PSNR / low delay\n"
        "target bitrate (kbps) : CBR / 2000\n"
        "key-frame type : 60 / 4 / key frame\nLevel of Parallelism: 4"
    )
    assert rtc_probe.observed_settings(svt, log)["parallelism"] == "4"
