import json
from types import SimpleNamespace

import pytest

from codec_bench import cli, diagnostics, encoders, metrics, runner, sources


@pytest.fixture
def native():
    try:
        return encoders.Tools.discover()
    except ValueError:
        pytest.skip("Native smoke requires the Nix or Scoop toolchain")


def test_native_encoder_checkpoint(tmp_path, native, monkeypatch):
    software = next(encoders.recipes())
    missing = encoders.Encoder("av1", "unavailable_test", "test", ())
    monkeypatch.setattr(runner, "recipes", lambda: [software, missing])
    directory = runner.benchmark(tmp_path, smoke=True)
    run = json.loads((directory / "run.json").read_text())
    assert run["complete"] and len(run["points"]) == 1
    assert missing.id in run["unavailable"]
    point = run["points"][0]
    assert point["bytes"] > 0 and point["keyframes"] == [0]
    assert set(point["metrics"]) == set(metrics.NAMES)
    assert 0 < point["metrics"]["vmaf_v1"] <= 100
    original = runner.digest(directory / "traces" / (point["id"] + ".json.gz"))
    monkeypatch.setattr(runner, "measure", lambda *args: pytest.fail("completed point repeated"))
    assert runner.benchmark(tmp_path, smoke=True) == directory
    assert runner.digest(directory / "traces" / (point["id"] + ".json.gz")) == original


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
    monkeypatch.setattr(runner, "recipes", lambda: [a, b])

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
    calls = []
    for handler in ("benchmark", "submit", "validate", "build", "diagnostics", "replay"):
        monkeypatch.setattr(cli, handler, lambda *args: calls.append(args) or "ok")
    monkeypatch.setattr(cli, "reference", lambda *args: tmp_path / "ref")
    runner.save(tmp_path / "latest.json", {"id": "latest"})
    for tail in (
        ["generate", "--smoke"],
        ["run", "--fresh"],
        ["submit"],
        ["validate", str(tmp_path)],
        ["site"],
        ["diagnose", "--cvvdp", "tool"],
        ["replay", "run.json", "point", "anchor"],
    ):
        assert cli.main(["--cache", str(tmp_path), *tail]) == 0
    assert len(calls) == 6

    def broken(*a):
        raise ValueError("Invalid run")

    monkeypatch.setattr(cli, "benchmark", broken)
    assert cli.main(["run"]) == 1
