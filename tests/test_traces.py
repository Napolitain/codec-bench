import copy
import gzip
import json
import math
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from codec_bench import cli, encoders, metrics, results, runner, site, sources, traces
from codec_bench.traces_pb2 import Curve

FPS = 4


def series(name):
    top = 1 if "ssim" in name else 100
    score = st.floats(0, top)
    return st.lists(st.none() | score if "psnr" in name else score, min_size=8, max_size=8)


details = st.fixed_dictionaries(
    {"frames": st.fixed_dictionaries({n: series(n) for n in metrics.NAMES})}
)


def flat(value=0.5, frames=8):
    return {"frames": {name: [value] * frames for name in metrics.NAMES}}


@given(details, details)
def test_scores_survive_within_the_stated_rounding(first, second):
    decoded = traces.decode(traces.encode({8: second, 2: first}, FPS))
    assert list(decoded) == [2, 8]
    for original, stored in ((first, decoded[2]), (second, decoded[8])):
        for name, scores in original["frames"].items():
            limit = 0.5 / 10 ** traces.decimals(name) + 1e-12
            for before, after in zip(scores, stored["frames"][name], strict=True):
                assert (before is None) == (after is None)
                assert before is None or abs(before - after) <= limit
            values = [math.inf if x is None else x for x in stored["frames"][name]]
            assert stored["worst"][name] == metrics.worst_window(values, FPS, name == "cambi")
    # A decoded trace is already rounded, so encoding it again changes nothing.
    assert traces.encode(decoded, FPS) == traces.encode({8: second, 2: first}, FPS)


def test_tool_precision_and_near_perfect_ssim_are_kept():
    detail = flat()
    detail["frames"].update(psnr_y=[41.37] * 8, ssim_all=[0.999999] * 8, xpsnr_y=[None] * 8)
    stored = traces.decode(traces.encode({1: detail}, FPS))[1]
    assert stored["frames"]["psnr_y"] == [41.37] * 8
    assert stored["frames"]["ssim_all"] == [0.999999] * 8
    assert stored["frames"]["xpsnr_y"] == [None] * 8
    assert stored["worst"]["xpsnr_y"]["mean"] is None
    assert [traces.rounding(n) for n in ("psnr_y", "ssim_y", "xpsnr_y")] == [0, 0, 0.0005]


@pytest.mark.parametrize("cpu", [None, 0.0, 1.25])
def test_paced_evidence_is_exact(cpu):
    paced = {
        "submitted_ns": [0, 33_333_333, 8_000_000_001],
        "packet_ns": [5, 40_000_000, 9_000_000_007],
        "packet_bytes": [70_000, 1, 300],
        "child_cpu_seconds": cpu,
    }
    decoded = traces.decode(traces.encode({2: {**flat(), "paced": paced}}, FPS))
    assert decoded[2]["paced"] == paced


def altered(change):
    curve = Curve.FromString(gzip.decompress(traces.encode({1: flat(), 2: flat()}, FPS)))
    change(curve)
    return gzip.compress(curve.SerializeToString())


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda c: setattr(c, "version", 2), "version 2"),
        (lambda c: setattr(c.points[0], "target_mbps", 2), "bitrates"),
        (lambda c: setattr(c.points[0].series[0], "decimals", 1), "precision"),
        (lambda c: c.points[0].series[0].infinite.append(8), "infinite"),
        (lambda c: c.points[0].series.append(c.points[0].series[0]), "Duplicate"),
    ],
)
def test_reject_altered_curves(change, reason):
    with pytest.raises(ValueError, match=reason):
        traces.decode(altered(change))


def test_reject_unreadable_oversized_and_unknown_data():
    data = traces.encode({1: flat()}, FPS)
    raw = gzip.decompress(data)
    for broken in (b"", b"text", data[:-12], gzip.compress(raw[:-3])):
        with pytest.raises(ValueError, match=r"Unreadable|version 0"):
            traces.decode(broken)
    with pytest.raises(ValueError, match="size limit"):
        traces.decode(gzip.compress(bytes(traces.LIMIT + 1)))
    # Field 15 is not in the schema.
    with pytest.raises(ValueError, match="unknown data"):
        traces.decode(gzip.compress(raw + b"\x7a\x03abc"))


@pytest.fixture
def complete(tmp_path):
    """A complete checkpointed run whose scores have more digits than the packed format."""
    recipe = next(r for r in encoders.recipes(preset_set="offline") if r.id == "libx264-medium")
    tool = {"version": "tool 1.0", "binary_sha256": "c" * 64}
    meta = {
        "schema": 1,
        **runner.profile_metadata("offline"),
        "profile": "full",
        "suite": asdict(sources.FULL),
        "references": sources.reference_hashes(sources.FULL),
        "rates": list(sources.RATES),
        "repetitions": 3,
        "host": {"cpu": "Unit CPU"},
        "unavailable": {},
        "encoders": {recipe.id: asdict(recipe)},
        "tools": {**dict.fromkeys(("ffmpeg", "ffprobe", "vmaf"), tool)},
    }
    meta["tools"]["models"] = metrics.model_digests()
    directory, run = runner.begin(tmp_path, meta, False)
    for scene in sources.SEEDS:
        for rate in sources.RATES:
            scores = {n: 0.987654 if "ssim" in n else 12.34 for n in metrics.NAMES}
            scores["vmaf_v1"] = 12.345678
            point = {
                "id": runner.identifier(scene, recipe, rate),
                "scene": scene,
                "encoder": recipe.id,
                "target_mbps": rate,
                "bytes": rate * 1_000_000,
                "seconds": [1, 2, 3],
                "keyframes": [0, 60, 120, 180],
                "metrics": scores,
                "stream_sha256": "a" * 64,
            }
            frames = {name: [score] * 240 for name, score in scores.items()}
            windows = {n: {"start": 0, "frames": 30, "mean": s} for n, s in scores.items()}
            for name, scored in frames.items():
                windows[name] = metrics.worst_window(scored, 30, name == "cambi")
            runner.checkpoint(directory, point, {"frames": frames, "worst": windows})
            run["points"].append(point)
    run["complete"] = True
    runner.save(directory / "run.json", run)
    return directory


def load(directory):
    return json.loads((directory / "run.json").read_text())


def test_complete_run_is_packed_and_stays_valid(complete, capsys):
    before = results.validate(complete)
    run = copy.deepcopy(before)
    runner.finalize(complete, run)
    files = sorted((complete / "traces").iterdir())
    assert [f.name for f in files] == [f"{s}_libx264-medium.pb.gz" for s in sorted(sources.SEEDS)]
    after = results.validate(complete)
    assert after == run == load(complete)
    for old, new in zip(before["points"], after["points"], strict=True):
        assert {k: v for k, v in old.items() if k != "trace_sha256"} == new
    content = [f.read_bytes() for f in files]
    runner.finalize(complete, run)
    assert [f.read_bytes() for f in files] == content
    assert cli.main(["trace", str(files[0])]) == 0
    assert list(json.loads(capsys.readouterr().out)) == [str(r) for r in sources.RATES]


def test_interrupted_packing_can_be_repeated(complete, monkeypatch):
    save = runner.save

    def interrupted(*_):
        raise OSError("disk full")

    monkeypatch.setattr(runner, "save", interrupted)
    with pytest.raises(OSError, match="disk full"):
        runner.finalize(complete, load(complete))
    assert "traces" not in load(complete)
    monkeypatch.setattr(runner, "save", save)
    monkeypatch.setattr(traces, "remove_checkpoints", interrupted)
    with pytest.raises(OSError, match="disk full"):
        runner.finalize(complete, load(complete))
    monkeypatch.undo()
    runner.finalize(complete, load(complete))
    assert results.validate(complete)["traces"]["format"] == traces.FORMAT


def test_changed_checkpoint_is_not_packed(complete):
    file = next((complete / "traces").iterdir())
    file.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Checkpoint hash"):
        runner.finalize(complete, load(complete))
    assert "traces" not in load(complete)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda r: r["traces"].update(format="curve-pb-v2"), "trace format"),
        (lambda r: r["traces"].update(extra=1), "trace format"),
        (lambda r: r["points"][0].update(trace_sha256="a" * 64), "trace format"),
        (lambda r: r["traces"]["sha256"].popitem(), "Trace curves"),
        (lambda r: r["traces"]["sha256"].update({"terrain_libx264-medium": "0" * 64}), "hash"),
        # Rounding allows 0.0005. A larger edit of the summary must still be found.
        (lambda r: r["points"][0]["metrics"].update(vmaf_v1=12.3467), "Pooled vmaf_v1"),
        (lambda r: r["points"][0]["metrics"].update(ssim_y=0.987656), "Pooled ssim_y"),
        (lambda r: r["points"][0]["metrics"].update(xpsnr_y=12.341), "Pooled xpsnr_y"),
    ],
)
def test_reject_inconsistent_packed_run(complete, change, reason):
    run = load(complete)
    runner.finalize(complete, run)
    change(run)
    runner.save(complete / "run.json", run)
    with pytest.raises(ValueError, match=reason):
        results.validate(complete)


def test_reject_leftover_file_and_missing_bitrate(complete):
    run = load(complete)
    runner.finalize(complete, run)
    extra = complete / "traces" / "terrain_libx264-medium_1M.json.gz"
    extra.write_bytes(b"")
    with pytest.raises(ValueError, match="Unexpected result files"):
        results.validate(complete)
    extra.unlink()
    file = complete / "traces" / "terrain_libx264-medium.pb.gz"
    details = traces.decode(file.read_bytes())
    details.pop(12)
    file.write_bytes(traces.encode(details, 30))
    run["traces"]["sha256"]["terrain_libx264-medium"] = runner.digest(file)
    runner.save(complete / "run.json", run)
    with pytest.raises(ValueError, match="Trace bitrates"):
        results.validate(complete)


def test_site_publishes_packed_traces(complete, tmp_path, monkeypatch):
    monkeypatch.setattr(site, "chart_assets", lambda dest, cache: (dest / "chart.js").touch())
    runner.finalize(complete, load(complete))
    shutil.copytree(complete, tmp_path / "public/results" / complete.name)
    site.build(tmp_path / "public/results", tmp_path / "site", tmp_path)
    served = tmp_path / "site/runs" / complete.name / "traces"
    assert len(list(served.glob("*.pb.gz"))) == 3
    assert "./traces.mjs?v=" in (tmp_path / "site/index.html").read_text(encoding="utf-8")


def test_explorer_reads_the_same_values_as_python(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Explorer reader tests require Node.js from the Nix development shell")
    detail = flat(0.123456)
    detail["frames"].update(
        psnr_y=[None, 41.37, 99.99, None, 0, 12.5, 7, None],
        vmaf_v1=[100, 0, 99.999, 3.21, 50, 0.001, 7, 8],
        xpsnr_y=[None] * 8,
    )
    detail["paced"] = {
        "submitted_ns": [0, 8_000_000_001],
        "packet_ns": [5, 9_000_000_007],
        "packet_bytes": [70_000, 1],
        "child_cpu_seconds": 1.5,
    }
    good, newer = tmp_path / "good.pb.gz", tmp_path / "newer.pb.gz"
    cut = tmp_path / "cut.pb.gz"
    good.write_bytes(traces.encode({2: detail, 12: flat()}, FPS))
    newer.write_bytes(altered(lambda c: setattr(c, "version", 2)))
    cut.write_bytes(gzip.compress(gzip.decompress(good.read_bytes())[:-3]))
    script = Path(__file__).with_name("decode_traces.mjs")
    output = subprocess.run(
        [node, script, good, newer, cut], capture_output=True, text=True, check=True
    ).stdout
    read, unsupported, truncated = json.loads(output)
    expected = {
        str(rate): {"frames": d["frames"], "worst": d["worst"]}
        for rate, d in traces.decode(good.read_bytes()).items()
    }
    assert read == expected
    assert "version 2" in unsupported and "trace" in truncated
