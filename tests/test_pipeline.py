import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, Mock, call

import numpy as np
import pytest

from codec_bench import cli, diagnostics, encoders, metrics, runner, sources


@pytest.fixture
def native():
    try:
        return encoders.Tools.discover()
    except ValueError:
        pytest.skip("Native smoke requires the Nix or Scoop toolchain")


def test_native_encoder_checkpoint(tmp_path, native, monkeypatch):
    def smoke_reference(folder, scene, suite):
        assert (scene, suite) == ("mandelbrot", sources.SMOKE)
        return sources.reference(folder, scene, suite)

    monkeypatch.setattr(runner, "reference", smoke_reference)
    software = next(encoders.recipes())
    missing = encoders.Encoder("av1", "unavailable_test", "test", ())
    monkeypatch.setattr(runner, "recipes", lambda **_: [software, missing])
    directory = runner.benchmark(tmp_path, smoke=True, keep_streams=True)
    run = json.loads((directory / "run.json").read_text())
    assert run["complete"] and len(run["points"]) == 1
    assert missing.id in run["unavailable"]
    point = run["points"][0]
    assert (
        runner.digest(tmp_path / "streams" / run["id"] / (point["id"] + ".mkv"))
        == point["stream_sha256"]
    )
    assert point["bytes"] > 0 and point["keyframes"] == [0]
    assert set(point["metrics"]) == set(metrics.NAMES)
    assert 0 < point["metrics"]["vmaf_v1"] <= 100
    trace = directory / "traces" / f"mandelbrot_{software.id}.pb.gz"
    original = runner.digest(trace)
    monkeypatch.setattr(runner, "measure", lambda *args: pytest.fail("completed point repeated"))
    assert runner.benchmark(tmp_path, smoke=True) == directory
    assert runner.digest(trace) == original


def test_native_controls(tmp_path, native, monkeypatch):
    monkeypatch.setattr(diagnostics, "CONTROL", sources.SMOKE)
    data = diagnostics.diagnostics(tmp_path)
    v = data["measurements"]
    assert v["identity"]["psnr_all"] is None
    assert v["chroma shift"]["psnr_y"] is None
    assert v["chroma shift"]["psnr_u"] == pytest.approx(30.069, abs=0.001)
    assert v["chroma flicker"]["psnr_u"] == v["chroma shift"]["psnr_u"]
    assert v["chroma shift"]["vmaf_neg"] == v["identity"]["vmaf_neg"]
    assert v["chroma shift"]["ssim_all"] < v["identity"]["ssim_all"]


def test_lossless_container_round_trip(tmp_path, native):
    sample = sources.reference(tmp_path, "mandelbrot", sources.SMOKE)
    runner.verify_alignment(native, sample, tmp_path)
    traces, pooled = metrics.fidelity(native, sample, tmp_path / "lossless.mkv", tmp_path, 30)
    for name, series in traces.items():
        expected = 1 if name.startswith("ssim_") else float("inf")
        assert series == [expected] * sources.SMOKE.frames
        assert pooled[name] == expected


def test_xpsnr_source_weights(tmp_path, native):
    suite = sources.SMOKE
    source = sources.reference(tmp_path, "mandelbrot", suite)
    blurred = tmp_path / "blurred.y4m"
    with blurred.open("wb") as stream:
        stream.write(suite.header)
        for index, frame in enumerate(sources.frames("mandelbrot", suite)):
            stream.write(b"FRAME\n" + diagnostics.variants(frame, suite, index)[1])

    def standalone(first, second):
        output = encoders.execute(
            [
                native.ffmpeg,
                "-i",
                str(first),
                "-i",
                str(second),
                "-lavfi",
                "xpsnr",
                "-f",
                "null",
                "-",
            ]
        )
        return metrics.values(next(s for s in output.stderr.splitlines() if " XPSNR  y:" in s))

    reference_first = standalone(source, blurred)
    assert abs(reference_first["y"] - standalone(blurred, source)["y"]) > 0.01
    _, measured = metrics.fidelity(native, source, blurred, tmp_path, suite.fps)
    for plane in metrics.PLANES:
        assert measured["xpsnr_" + plane] == reference_first[plane]


def test_matroska_psnr_against_decoded_samples(tmp_path, native):
    suite = sources.SMOKE
    source = sources.reference(tmp_path, "mandelbrot", suite)
    movie = tmp_path / "test.mkv"
    recipe = next(encoders.recipes())
    encoders.execute(recipe.command(native.ffmpeg, source, suite, 1, movie))
    encoders.inspect_stream(native.ffprobe, movie, suite, recipe.codec)
    raw = tmp_path / "decoded.yuv"
    encoders.execute(
        [native.ffmpeg, "-i", str(movie), "-fps_mode", "passthrough", "-f", "rawvideo", str(raw)]
    )
    decoded = np.fromfile(raw, dtype="u1").reshape(suite.frames, -1)
    reference = np.frombuffer(b"".join(sources.frames("mandelbrot", suite)), dtype="u1")
    errors = decoded.astype(float) - reference.reshape(suite.frames, -1)
    luma = errors[:, : suite.width * suite.height]
    traces, pooled = metrics.fidelity(native, source, movie, tmp_path, suite.fps)
    expected = 10 * np.log10(255**2 / np.mean(luma**2, axis=1))
    assert traces["psnr_y"] == pytest.approx(expected.tolist(), abs=0.0051)
    assert pooled["psnr_y"] == pytest.approx(10 * np.log10(255**2 / np.mean(luma**2)), abs=1e-6)
    # Check the separate VMAF input path against all original decoded Y, Cb and Cr samples.
    for picture, samples in ((movie, decoded), (source, reference.reshape(suite.frames, -1))):
        expanded = tmp_path / "expanded.y4m"
        metrics.ten_bit(native.ffmpeg, picture, expanded)
        with expanded.open("rb") as stream:
            assert b"C420p10" in stream.readline()
            for frame in samples:
                assert stream.readline().strip() == b"FRAME"
                actual = np.frombuffer(stream.read(frame.size * 2), dtype="<u2")
                np.testing.assert_array_equal(actual, frame.astype(np.uint16) * 4)
            assert not stream.read(1)


def test_failed_point_retries(tmp_path, monkeypatch):
    r = next(encoders.recipes())
    name = runner.identifier("terrain", r, 1)
    run = {"points": [], "errors": {}, "repetitions": 1}
    sources_map = {"terrain": tmp_path / "ref"}
    monkeypatch.setattr(runner, "ten_bit", lambda *args: None)

    def fail(*args):
        raise RuntimeError("Encoder interrupted")

    monkeypatch.setattr(runner, "measure", fail)
    args = (
        SimpleNamespace(ffmpeg="ffmpeg"),
        sources_map,
        sources.SMOKE,
        [r],
        [1],
        tmp_path,
        run,
        tmp_path,
    )
    runner.matrix(*args)
    assert not run["complete"] and run["errors"] == {name: "Encoder interrupted"}
    monkeypatch.setattr(runner, "measure", lambda *a: ({"id": name}, {"frames": {}}))
    runner.matrix(*args)
    assert run["complete"] and not run["errors"]
    assert (tmp_path / "traces" / (name + ".json.gz")).is_file()


def test_full_run_selects_all_sources_rates_and_repetitions(tmp_path, monkeypatch):
    # Exercise the full orchestration independently of the time spent by native encoders.
    recipe = next(encoders.recipes())
    tools = encoders.Tools("ffmpeg", "ffprobe", "vmaf")
    monkeypatch.setattr(runner.Tools, "discover", lambda: tools)
    monkeypatch.setattr(runner, "host", lambda: {"cpu": "test"})
    monkeypatch.setattr(runner, "provenance", lambda _: {})
    generate = Mock(side_effect=lambda folder, scene, suite: folder / f"{scene}-{suite.width}.y4m")
    monkeypatch.setattr(runner, "reference", generate)
    monkeypatch.setattr(runner, "probe", lambda *_: ([recipe], {}))
    alignment = Mock()
    monkeypatch.setattr(runner, "verify_alignment", alignment)
    monkeypatch.setattr(runner, "ten_bit", lambda *_: None)
    measured = []

    def measure(_tools, encoder, scene, rate, source, ref10, scratch, suite, repetitions):
        assert suite == sources.FULL and repetitions == 3
        assert source == tmp_path / "references" / f"{scene}-1920.y4m"
        measured.append((scene, rate))
        point = {
            "id": runner.identifier(scene, encoder, rate),
            "scene": scene,
            "encoder": encoder.id,
            "target_mbps": rate,
        }
        return point, {"frames": {name: [0.5] * suite.frames for name in metrics.NAMES}}

    monkeypatch.setattr(runner, "measure", measure)
    directory = runner.benchmark(tmp_path)
    run = json.loads((directory / "run.json").read_text())
    assert run["profile"] == "full" and run["complete"]
    assert run["comparison_profile"] == "offline" and run["protocol"] == encoders.PROFILE_PROTOCOL
    assert run["rates"] == [1, 2, 3, 5, 8, 12] and run["repetitions"] == 3
    expected = {(s, r) for s in ("mandelbrot", "terrain", "gradients") for r in run["rates"]}
    assert len(measured) == 18 and set(measured) == expected
    names = {f"{scene}_{recipe.id}.pb.gz" for scene in sources.SEEDS}
    assert {file.name for file in (directory / "traces").iterdir()} == names
    assert json.loads((tmp_path / "latest.json").read_text())["id"] == run["id"]
    alignment.assert_called_once_with(
        tools, tmp_path / "references/mandelbrot-320.y4m", ANY, sources.SMOKE
    )
    assert runner.benchmark(tmp_path) == directory
    assert len(measured) == 18


def test_reference_mismatch(tmp_path, monkeypatch):
    wrong = tmp_path / "wrong.json"
    runner.save(wrong, {"smoke": {"mandelbrot": "f" * 64}})
    monkeypatch.setattr(sources, "GOLDEN", wrong)
    with pytest.raises(ValueError, match="published hash"):
        sources.reference(tmp_path, "mandelbrot", sources.SMOKE)
    assert not list(tmp_path.glob("*.y4m"))


def test_bad_alignment(monkeypatch, tmp_path):
    stream = {
        "width": 320,
        "height": 180,
        "pix_fmt": "yuv420p",
        "codec_name": "h264",
        "color_range": "tv",
        "color_space": "bt709",
        "color_transfer": "bt709",
        "color_primaries": "bt709",
    }
    frames = [
        {"type": "frame", "key_frame": int(i == 0), "best_effort_timestamp_time": str(i / 30)}
        for i in range(12)
    ]
    data = {"streams": [stream], "packets_and_frames": [*frames, {"type": "packet", "size": "70"}]}
    monkeypatch.setattr(encoders, "execute", lambda *a: SimpleNamespace(stdout=json.dumps(data)))
    args = ("probe", tmp_path / "x", sources.SMOKE, "h264")
    assert encoders.inspect_stream(*args) == (70, [0])
    # What ffprobe reports when AMD hardware codes 1080 lines as 1082 and crops the rest.
    stream["height"] += 2
    with pytest.raises(ValueError, match="format"):
        encoders.inspect_stream(*args)
    cropping = {"side_data_type": "Frame Cropping", "crop_top": 0, "crop_bottom": 2}
    stream["side_data_list"] = [{"side_data_type": "CPB properties"}, cropping]
    assert encoders.inspect_stream(*args) == (70, [0])
    cropping["crop_bottom"] = 8
    with pytest.raises(ValueError, match="format"):
        encoders.inspect_stream(*args)
    stream["height"] -= 2
    del stream["side_data_list"]
    frames[0]["key_frame"] = 0
    with pytest.raises(ValueError, match="keyframe"):
        encoders.inspect_stream(*args)
    frames[5]["best_effort_timestamp_time"] = "0"
    with pytest.raises(ValueError, match="timestamps"):
        encoders.inspect_stream(*args)
    stream["color_space"] = "bt601"
    with pytest.raises(ValueError, match="format"):
        encoders.inspect_stream(*args)


def test_probe_outcomes(monkeypatch, tmp_path):
    a, b = list(encoders.recipes())[:2]
    monkeypatch.setattr(runner, "recipes", lambda **_: [a, b])

    def reject(args):
        if "-encoders" in args:
            return SimpleNamespace(stdout=" V....D libx264 Encoder")
        raise RuntimeError("No device present")

    monkeypatch.setattr(runner, "execute", reject)
    ok, bad = runner.probe(
        SimpleNamespace(ffmpeg="ffmpeg"), tmp_path / "ref", sources.SMOKE, tmp_path
    )
    assert ok == [] and set(bad) == {a.id, b.id}
    assert "device" in bad[a.id]


def test_cli_entry_points(tmp_path, monkeypatch):
    handlers = Mock()
    for handler in (
        "reference",
        "benchmark",
        "control",
        "status",
        "submit",
        "validate",
        "build",
        "diagnostics",
        "replay",
    ):
        monkeypatch.setattr(cli, handler, getattr(handlers, handler))
    runner.save(tmp_path / "latest.json", {"id": "latest"})
    for tail in (
        ["generate", "--smoke"],
        ["generate", "--smoke", "--ten-bit"],
        ["run", "--fresh", "--keep-streams"],
        ["run", "--preset-set", "supplemental"],
        ["run", "--comparison-profile", "realtime", "--rtc-rates", "1", "8"],
        ["run", "--ten-bit"],
        ["run", "--reuse-offline", str(tmp_path)],
        ["run", "--encoders", "libx264-*", "*_nvenc-*"],
        ["status"],
        ["check"],
        ["submit"],
        ["validate", str(tmp_path)],
        ["site"],
        ["diagnose", "--cvvdp", "tool"],
        ["replay", "run.json", "point", "anchor"],
    ):
        assert cli.main(["--cache", str(tmp_path), *tail]) == 0
    cache = tmp_path.resolve()
    assert handlers.mock_calls == [
        *(
            call.reference(cache / "references", scene, suite)
            for suite in (sources.SMOKE, sources.SMOKE_10BIT)
            for scene in sources.SEEDS
        ),
        call.benchmark(cache, False, True, True, "offline", None, reuse=None, encoders=()),
        call.benchmark(cache, False, False, False, "supplemental", None, reuse=None, encoders=()),
        call.benchmark(cache, False, False, False, "realtime", [1, 8], reuse=None, encoders=()),
        call.benchmark(cache, False, False, False, "offline-10bit", None, reuse=None, encoders=()),
        call.validate(tmp_path),
        call.benchmark(
            cache,
            False,
            False,
            False,
            "offline",
            None,
            reuse=(tmp_path, handlers.validate.return_value),
            encoders=(),
        ),
        call.benchmark(
            cache,
            False,
            False,
            False,
            "offline",
            None,
            reuse=None,
            encoders=["libx264-*", "*_nvenc-*"],
        ),
        call.status(Path()),
        call.control(cache, Path("results")),
        call.submit(cache / "runs" / "latest"),
        call.validate(tmp_path),
        call.build(Path("results"), Path("_site"), cache),
        call.diagnostics(cache, str(Path("tool").resolve())),
        call.replay(cache, Path("run.json"), "point", "anchor"),
    ]

    def broken(*args, **kwargs):
        raise ValueError("Invalid run")

    monkeypatch.setattr(cli, "benchmark", broken)
    assert cli.main(["run"]) == 1


def test_encoder_patterns_select_recipes_of_the_profile():
    selected = runner.select_encoders("offline", ["libx264-*", "*_videotoolbox-*"])
    assert selected == {
        "libx264-fast",
        "libx264-medium",
        "libx264-slow",
        "libx264-veryslow",
        "h264_videotoolbox-offline",
        "hevc_videotoolbox-offline",
    }
    assert "libsvtav1-2" in runner.select_encoders("offline", ())
    with pytest.raises(ValueError, match=r"No encoder matches libsvtav1-rtc-\*"):
        runner.select_encoders("offline", ["libx264-*", "libsvtav1-rtc-*"])


def test_unselected_encoders_are_recorded_without_a_probe(tmp_path, monkeypatch, capsys):
    a, b = list(encoders.recipes())[:2]
    monkeypatch.setattr(runner, "recipes", lambda **_: [a, b])
    execute = Mock(return_value=SimpleNamespace(stdout=f" V....D {a.name} Encoder", stderr=""))
    monkeypatch.setattr(runner, "execute", execute)
    tools = SimpleNamespace(ffmpeg="ffmpeg")
    ok, skipped = runner.probe(
        tools, tmp_path / "ref", sources.SMOKE, tmp_path, "offline", None, {a.id}
    )
    assert ok == [a] and skipped == {b.id: "Not selected for this run"}
    assert execute.call_count == 2
    runner.announce(ok, skipped, {a.id})
    assert "Unavailable" not in capsys.readouterr().out
    with pytest.raises(ValueError, match="No device"):
        runner.announce([], {a.id: "No device"}, {a.id})


def test_ten_bit_psnr_against_decoded_samples(tmp_path, native):
    suite = sources.SMOKE_10BIT
    source = sources.reference(tmp_path, "terrain", suite)
    recipe = next(
        r for r in encoders.recipes(preset_set=encoders.TEN_BIT) if r.id == "libx265-fast"
    )
    movie = tmp_path / "encoded.mkv"
    encoders.execute(recipe.command(native.ffmpeg, source, suite, 2, movie))
    encoders.inspect_stream(native.ffprobe, movie, suite, recipe.codec)
    decoded = tmp_path / "decoded.yuv"
    raw = ("-fps_mode", "passthrough", "-f", "rawvideo", str(decoded))
    encoders.execute([native.ffmpeg, "-v", "error", "-i", str(movie), *raw])
    actual = np.fromfile(decoded, "<u2").reshape(suite.frames, -1)
    expected = np.stack([np.frombuffer(f, "<u2") for f in sources.frames("terrain", suite)])
    luma = suite.width * suite.height
    error = np.mean((actual[:, :luma].astype(float) - expected[:, :luma]) ** 2)
    _, pooled = metrics.fidelity(native, source, movie, tmp_path, suite.fps)
    assert pooled["psnr_y"] == pytest.approx(10 * np.log10(1023**2 / error), abs=1e-4)
