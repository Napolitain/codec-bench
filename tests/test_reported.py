import json
import shutil

import pytest

from codec_bench import encoders, reported, runner, sources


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
