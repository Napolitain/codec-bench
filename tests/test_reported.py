import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from codec_bench import encoders, reported, results, runner, sources


def test_launcher_resolves_to_its_program(tmp_path):
    launcher = tmp_path / "codec-bench-ffmpeg.exe"
    assert reported.executable(launcher) == launcher
    program = tmp_path / "ffmpeg.exe"
    program.write_bytes(b"program")
    shim = launcher.with_suffix(".shim")
    shim.write_text(f'path = "{program}"\n', encoding="utf-8")
    assert reported.executable(launcher) == program
    program.unlink()
    with pytest.raises(ValueError, match="does not name"):
        reported.executable(launcher)
    shim.write_text("args = -x\n", encoding="utf-8")
    with pytest.raises(ValueError, match="does not name"):
        reported.executable(launcher)


def test_shared_launcher_hash_is_rejected(tmp_path, monkeypatch):
    launcher = tmp_path / "launcher"
    launcher.write_bytes(b"launcher")
    output = type("Result", (), {"stdout": "tool 1.0\nbuild", "stderr": ""})
    monkeypatch.setattr(runner, "execute", lambda _: output)
    with pytest.raises(ValueError, match="same launcher"):
        runner.provenance(encoders.Tools(*[str(launcher)] * 3))


def test_settings_keep_configuration_and_drop_addresses_and_statistics():
    log = "\n".join(
        (
            "[matroska @ 0x12] unrelated",
            "[libx264 @ 0x7aB] 264 - core 165 - options: threads=15",
            "[libx264 @ 0x7aB] frame=   0 QP=20",
            "[libx264 @ 0x7aB] kb/s:3095.58",
        )
    )
    assert reported.settings("libx264", log) == ["[libx264] 264 - core 165 - options: threads=15"]
    aom = "[libaom-av1 @ 0x1] 3.15.1\n  g_threads:                    10\n  Duration: N/A"
    assert reported.settings("libaom-av1", aom)[1].split() == ["g_threads:", "10"]
    assert len(reported.settings("libaom-av1", aom)) == 2
    sei = b"\x00x265 (build 216) - 4.2:[x] - options: frame-threads=3 wpp\x80\x00"
    assert reported.settings("libx265", "", sei)[-1].endswith("frame-threads=3 wpp")


QSV_LOG = """\
[QSV @ 0x6124f40c0280] Use Intel(R) oneVPL to create MFX session, API version is 2.16, \
the required implementation version is 1.3
[QSV @ 0x6124f40c0280] Initialize MFX session: implementation version is 2.13
[matroska @ 0x1] unrelated
[hevc_qsv @ 0x7f01] Using the variable bitrate (VBR) ratecontrol method
[hevc_qsv @ 0x7f01] GopPicSize: 60; GopRefDist: 4; GopOptFlag:; IdrInterval: 1
[hevc_qsv @ 0x7f01] TargetUsage: 3; RateControlMethod: VBR
"""
AMF_LOG = """\
[AMF @ 0x5c40] AMF initialisation succeeded via D3D11.
[AMF @ 0x5c40] 2027-01-01 10:00:00.000 4A10 [AMFEncoderHEVC] Debug: SubmitInput()
[hevc_amf @ 0x7f02] rate control mode is vbr_peak but max_rate is not set, \
default max_rate will be applied.
"""


@pytest.mark.parametrize(
    ("name", "log", "library", "lines"),
    [
        ("hevc_qsv-slow", QSV_LOG, "MFX session: implementation version is 2.13", 5),
        ("hevc_amf-quality", AMF_LOG, "", 2),
    ],
)
def test_gpu_runtime_logs(tmp_path, monkeypatch, name, log, library, lines):
    """The logs follow FFmpeg 9.0.2's format strings; no such GPU has run them yet."""

    def encode(args):
        Path(args[-1]).write_bytes(b"")
        return SimpleNamespace(stderr=log)

    monkeypatch.setattr(reported, "execute", encode)
    tools = encoders.Tools("ffmpeg", "ffprobe", "vmaf")
    recipe = next(r for r in encoders.recipes(preset_set="offline") if r.id == name)
    record = reported.report(tools, recipe, tmp_path / "ref", sources.SMOKE, tmp_path)
    assert record["library"] == library
    assert len(record["settings"]) == lines
    assert not any("0x" in line or "SubmitInput" in line for line in record["settings"])
    results.check_reported(record)


def test_resume_ignores_log_wording_but_not_the_library(tmp_path):
    def start(library, line):
        record = {"reported": {"library": library, "command": [], "settings": [line]}}
        return runner.begin(tmp_path, {"encoders": {"x": record}, "unavailable": {}}, False)[0]

    first = start("x265 4.2", "a")
    assert start("x265 4.2", "b") == first
    assert start("x265 4.3", "a") != first


@pytest.mark.parametrize(
    ("preset_set", "name", "threads"),
    [
        ("offline", "libx264-fast", " threads="),
        ("offline", "libx265-fast", "frame-threads="),
        ("offline", "libsvtav1-8", "Level of Parallelism"),
        ("offline", "libaom-av1-good-6", "g_threads"),
        ("offline-10bit", "libvvenc-faster", "NumThreads"),
    ],
)
def test_native_encoders_report_library_and_threads(tmp_path, preset_set, name, threads):
    if not all(shutil.which(x) for x in ("ffmpeg", "ffprobe", "vmaf")):
        pytest.skip("native tools are not installed")
    tools = encoders.Tools.discover()
    suite = runner.suite_for(preset_set, smoke=True)
    source = sources.reference(tmp_path, "mandelbrot", suite)
    recipe = next(r for r in encoders.recipes(preset_set=preset_set) if r.id == name)
    record = reported.report(tools, recipe, source, suite, tmp_path)
    assert record["library"]
    assert any(threads in line for line in record["settings"])
    assert not any("0x7" in line or str(tmp_path) in line for line in record["settings"])
    assert record["command"][-1] == "OUTPUT" and recipe.name in record["command"]
    json.dumps(record)
