import json
import shutil
from dataclasses import asdict
from pathlib import Path

import pytest

from codec_bench import analysis, cli, encoders, metrics, results, runner, site, sources


@pytest.fixture
def bundle(tmp_path):
    recipe = next(encoders.recipes())
    run = {
        "schema": 1,
        "protocol": runner.PROTOCOL,
        "profile": "full",
        "suite": asdict(sources.FULL),
        "references": json.loads(sources.GOLDEN.read_text())["full"],
        "rates": list(sources.RATES),
        "repetitions": 3,
        "host": {"cpu": "Unit CPU", "graphics": "Unit GPU", "nvidia": ""},
        "unavailable": {},
        "encoders": {recipe.id: asdict(recipe)},
        "tools": {
            **{
                key: {"version": "unit test tool 1.0", "binary_sha256": "c" * 64}
                for key in ("ffmpeg", "ffprobe", "vmaf")
            },
            "models": {
                m: runner.digest(metrics.MODELS / m) for m in (metrics.MODEL0, metrics.MODEL1)
            },
        },
    }
    directory, run = runner.begin(tmp_path, run, False)
    for scene in sources.SEEDS:
        for rate in sources.RATES:
            scores = dict.fromkeys(metrics.NAMES, rate / 20)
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
            runner.checkpoint(
                directory,
                point,
                {
                    "frames": {k: [v] * 240 for k, v in scores.items()},
                    "worst": {k: {"start": 0, "frames": 30, "mean": v} for k, v in scores.items()},
                },
            )
            run["points"].append(point)
    run["complete"] = True
    runner.save(directory / "run.json", run)
    return directory


def test_public_bundle_and_edits(bundle):
    run = results.validate(bundle)
    assert len(run["points"]) == 18
    assert cli.main(["validate", str(bundle)]) == 0
    assert analysis.comparisons(run) == {}
    second = "libx264-slow"
    run["encoders"][second] = {**run["encoders"]["libx264-medium"], "preset": "slow"}
    run["points"] += [{**p, "encoder": second, "bytes": p["bytes"] * 0.8} for p in run["points"]]
    bd = analysis.comparisons(run)
    assert bd["terrain/libx264-slow/libx264-medium"]["psnr_y"]["percent"] == pytest.approx(-20)
    assert "cambi" not in bd["terrain/libx264-slow/libx264-medium"]
    trace = next((bundle / "traces").glob("*.gz"))
    trace.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="hash"):
        results.validate(bundle)


@pytest.mark.parametrize(
    "change,reason",
    [
        (lambda r: r.update(profile="smoke"), "smoke"),
        (lambda r: r["references"].update(mandelbrot="0" * 64), "hashes"),
        (lambda r: r["points"].pop(), "matrix"),
        (lambda r: r["points"][0].update(seconds=[0, 2, 3]), "timings"),
        (lambda r: r["points"][0]["metrics"].update(vmaf_v1=101), "metrics"),
        (lambda r: r["points"][0].update(id="../run"), "point"),
        (lambda r: r["points"][0].update(keyframes=[False, 60, 120, 180]), "keyframes"),
        (lambda r: r["points"][0].update(keyframes=[0, 60, 120.25, 180.25]), "keyframes"),
        (lambda r: r["tools"]["vmaf"].update(binary_sha256="unspecified"), "vmaf provenance"),
        (lambda r: r["tools"]["ffprobe"].update(version=" "), "ffprobe provenance"),
        (lambda r: r["encoders"]["libx264-medium"].update(codec="av1"), "Encoder settings"),
        (lambda r: r["encoders"]["libx264-medium"].update(options=["-preset", "slow"]), "settings"),
    ],
)
def test_reject_invalid_run(bundle, change, reason):
    file = bundle / "run.json"
    run = json.loads(file.read_text())
    change(run)
    runner.save(file, run)
    with pytest.raises(ValueError, match=reason):
        results.validate(bundle)


def test_publish_only_result_and_reuse_pr(bundle, monkeypatch):
    touched = []
    prurl = "https://example.org/pull/17"

    def fake_gh(args, cwd=None):
        touched.append(args)
        if args[:2] == ["api", "user"]:
            return "contributor"
        if args[:2] == ["pr", "list"]:
            return "[]"
        if args[:2] == ["repo", "clone"]:
            Path(args[3]).mkdir()
        if args[:2] == ["pr", "create"]:
            assert cwd is not None
            assert (Path(cwd) / "results" / bundle.name / "run.json").is_file()
            body = Path(args[args.index("--body-file") + 1]).read_text()
            assert all(label in body for label in ("What:", "Why:", "How:", "Result:"))
            return prurl
        return ""

    monkeypatch.setattr(results, "gh", fake_gh)
    monkeypatch.setattr(results, "git", lambda args, cwd: touched.append(args))
    assert results.submit(bundle) == prurl
    assert any(args[:2] == ["repo", "fork"] for args in touched)
    assert ["add", "--", f"results/{bundle.name}"] in touched
    monkeypatch.setattr(
        results,
        "gh",
        lambda args, cwd=None: (
            "user"
            if args[0] == "api"
            else json.dumps(
                [{"headRepositoryOwner": {"login": "USER"}, "state": "OPEN", "url": prurl}]
            )
        ),
    )
    assert results.submit(bundle) == prurl


def test_build_static_release(bundle, tmp_path, monkeypatch):
    monkeypatch.setattr(site, "chart_assets", lambda dest, cache: (dest / "chart.js").touch())
    root = tmp_path / "public"
    shutil.copytree(bundle, root / "results" / bundle.name)
    (root / "diagnostics").mkdir()
    runner.save(root / "diagnostics/controls.json", {"measurements": {}})
    output = tmp_path / "site"
    site.build(root / "results", output, tmp_path)
    assert json.loads((output / "catalog.json").read_text())[0]["id"] == bundle.name
    assert (output / "controls.json").is_file()
    for scene in sources.SEEDS:
        assert (output / "previews" / f"{scene}.webp").read_bytes()[8:12] == b"WEBP"
    assert (output / "runs" / bundle.name / "comparisons.json").is_file()


def test_pilot_requires_complete_curves_and_cannot_be_submitted(bundle):
    manifest = bundle / "run.json"
    run = json.loads(manifest.read_text())
    run.update(profile="pilot", references={"terrain": run["references"]["terrain"]})
    for point in run["points"].copy():
        if point["scene"] != "terrain":
            (bundle / "traces" / (point["id"] + ".json.gz")).unlink()
            run["points"].remove(point)
    runner.save(manifest, run)
    assert len(results.validate(bundle, pilot=True)["points"]) == 6
    with pytest.raises(ValueError, match="smoke"):
        results.validate(bundle)
    run["points"].pop()
    runner.save(manifest, run)
    with pytest.raises(ValueError, match="matrix"):
        results.validate(bundle, pilot=True)


def test_numeric_scores_and_roundoff():
    for invalid in (False, True, "0.9", float("nan"), float("inf"), float("-inf")):
        assert not results.is_number(invalid)
        assert not results.metric_value("ssim_y", invalid)
    assert results.metric_value("ms_ssim", 1.0000000018715753)
    assert not results.metric_value("ssim_y", 1.0001)
    assert not results.metric_value("ms_ssim", 1.001)
    assert results.metric_value("psnr_y", None)
    assert not results.metric_value("vmaf_v1", None)


def test_pooled_decibels_and_exact_frames():
    scores = [20.0, 40.0, float("inf")]
    assert results.agrees_with_pool("psnr_y", scores, 24.727998809)
    assert results.agrees_with_pool("xpsnr_y", scores, 28.714571391)
    assert not results.agrees_with_pool("psnr_y", scores, 30.0)
    assert not results.agrees_with_pool("xpsnr_y", scores, 24.727998809)
    assert results.agrees_with_pool("psnr_y", [float("inf")] * 30, None)
    assert not results.agrees_with_pool("psnr_y", scores, None)


def test_detect_edited_summary_and_trace(bundle):
    file = bundle / "run.json"
    run = json.loads(file.read_text())
    point = run["points"][0]
    trace = results.read_detail(bundle / "traces" / (point["id"] + ".json.gz"))
    point["metrics"]["vmaf_v1"] = 70.0
    with pytest.raises(ValueError, match="Pooled vmaf_v1 differs"):
        results.check_point(point, bundle)
    point["metrics"]["vmaf_v1"] = trace["frames"]["vmaf_v1"][0]
    trace["worst"]["vmaf_v1"]["start"] = 1
    runner.checkpoint(bundle, point, trace)
    with pytest.raises(ValueError, match="Invalid worst window"):
        results.check_point(point, bundle)


def test_portable_gpu_recipe_evidence():
    # A contribution may come from a render node or GPU index absent on the publishing host.
    for recipe in encoders.recipes(amd_nodes=["/dev/dri/renderD134"], nvenc_gpu="2"):
        record = json.loads(json.dumps(asdict(recipe)))
        results.check_encoder(recipe.id, record)
        if recipe.name.endswith("_videotoolbox"):
            record["options"][1] = "1"
            with pytest.raises(ValueError, match="settings"):
                results.check_encoder(recipe.id, record)
        if recipe.name.endswith("_vaapi"):
            record["device"][1] = "/dev/null"
            with pytest.raises(ValueError, match="VAAPI node"):
                results.check_encoder(recipe.id, record)
