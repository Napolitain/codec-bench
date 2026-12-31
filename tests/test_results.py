import json
import math
import os
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path

import pytest

from codec_bench import analysis, cli, encoders, metrics, results, runner, site, sources, status


def test_published_svt_repetitions_match_their_frame_evidence():
    folder = Path(__file__).resolve().parents[1] / "diagnostics/svt-av1-repeatability"
    study = json.loads((folder / "study.json").read_text(encoding="utf-8"))
    observations = study["observations"]
    assert study["complete"] and study["suite"] == asdict(sources.FULL)
    assert study["reference_sha256"] == json.loads(sources.GOLDEN.read_text())["full"]["mandelbrot"]
    assert len(observations) == 15
    assert {(p["target_mbps"], p["repetition"]) for p in observations} == {
        (rate, repeat) for rate in (1, 3, 8) for repeat in range(1, 6)
    }
    duration = study["suite"]["frames"] / study["suite"]["fps"]
    for point in observations:
        trace = folder / "traces" / f"{point['target_mbps']}M-repeat-{point['repetition']}.json.gz"
        assert point["trace_bytes"] == trace.stat().st_size
        assert point["trace_sha256"] == runner.digest(trace)
        assert point["achieved_mbps"] == pytest.approx(point["bytes"] * 8 / duration / 1e6)
        results.check_detail(results.read_detail(trace), study["suite"]["frames"], point["metrics"])


@pytest.fixture
def bundle(tmp_path, request):
    encoder = getattr(request, "param", "libx264-medium")
    recipe = next(r for r in encoders.recipes() if r.id == encoder)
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
            "models": metrics.model_digests(),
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


@pytest.mark.parametrize("keep", [False, True])
def test_fill_offline_gaps_from_verified_evidence(bundle, tmp_path, keep):
    old = results.validate(bundle)
    point = old["points"][0]
    point["timing_source_run"] = "20261201T000000Z-12345678"
    archive = tmp_path / "streams" / old["id"] / (point["id"] + ".mkv")
    archive.parent.mkdir(parents=True)
    archive.write_bytes(b"original scored file")
    point["stream_sha256"] = runner.digest(archive)
    runner.save(bundle / "run.json", old)
    old = results.validate(bundle)
    dest = tmp_path / "20261203T000000Z-a1b2c3d4"
    dest.mkdir()
    run = {**old, **runner.profile_metadata("offline"), "id": dest.name, "points": []}
    with pytest.raises(ValueError, match="host, tools"):
        runner.carry_points(tmp_path, bundle, old, dest, {**run, "tools": {}}, keep)
    with pytest.raises(ValueError, match="v3"):
        runner.carry_points(
            tmp_path, bundle, {**old, "protocol": runner.LEGACY_PROTOCOL}, dest, run, keep
        )
    changed = {
        point["encoder"]: {**old["encoders"][point["encoder"]], "options": ["-preset", "slow"]}
    }
    assert runner.carry_points(tmp_path, bundle, old, dest, {**run, "encoders": changed}, keep) == 0
    archive.write_bytes(b"replaced")
    with pytest.raises(ValueError, match="hash differs"):
        runner.carry_points(tmp_path, bundle, old, dest, run, keep)
    assert not run["points"]
    archive.write_bytes(b"original scored file")
    wanted = [point] if keep else old["points"]
    assert runner.carry_points(tmp_path, bundle, old, dest, run, keep) == len(wanted)
    assert runner.carry_points(tmp_path, bundle, old, dest, run, keep) == 0
    assert run["points"] == [{**p, "measurement_source_run": old["id"]} for p in wanted]
    assert json.loads((dest / "run.json").read_text())["points"] == run["points"]
    assert (tmp_path / "streams" / run["id"] / archive.name).is_file() == keep
    assert runner.digest(dest / "traces" / (point["id"] + ".json.gz")) == point["trace_sha256"]


@pytest.mark.parametrize("options", [{"preset_set": "realtime"}, {"smoke": True}, {"fresh": True}])
def test_offline_archive_cannot_seed_other_measurements(tmp_path, options):
    with pytest.raises(ValueError, match="full, resumable offline run"):
        runner.benchmark(tmp_path, reuse=(tmp_path, {}), **options)


def test_published_offline_source_must_name_a_different_run(bundle):
    run = results.validate(bundle)
    run["points"][0]["measurement_source_run"] = "20261201T000000Z-12345678"
    runner.save(bundle / "run.json", run)
    with pytest.raises(ValueError, match="measurement source"):
        results.validate(bundle)
    run.update(runner.profile_metadata("offline"))
    runner.save(bundle / "run.json", run)
    results.validate(bundle)
    run["points"][0]["measurement_source_run"] = run["id"]
    runner.save(bundle / "run.json", run)
    with pytest.raises(ValueError, match="measurement source"):
        results.validate(bundle)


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
        (lambda r: r.update(id="20000101T000000Z-00000000"), "run ID"),
        (lambda r: r.update(profile="smoke"), "smoke"),
        (lambda r: r.update(complete=False), "Incomplete"),
        (lambda r: r.update(errors={"terrain": "interrupted"}), "Incomplete"),
        (lambda r: r.update(protocol="sdr1080-v1"), "Protocol"),
        (lambda r: r.update(schema=True), "Protocol"),
        (lambda r: r["suite"].update(fps=60), "Protocol"),
        (lambda r: r.update(repetitions=1), "settings"),
        (lambda r: r["rates"].__setitem__(0, True), "settings"),
        (lambda r: r["rates"].pop(), "settings"),
        (lambda r: r["references"].pop("terrain"), "scenes"),
        (lambda r: r["references"].update(mandelbrot="0" * 64), "hashes"),
        (lambda r: r["tools"]["models"].update({metrics.MODEL1: "0" * 64}), "models"),
        (lambda r: r["points"].pop(), "matrix"),
        (lambda r: r["points"][0].update(seconds=[0, 2, 3]), "timings"),
        (lambda r: r["points"][0].update(bytes=0), "size"),
        (lambda r: r["points"][0].update(bytes=1.5), "size"),
        (lambda r: r["points"][0]["metrics"].update(vmaf_v1=101), "metrics"),
        (lambda r: r["points"][0].update(id="../run"), "point"),
        (lambda r: r["points"][0].update(target_mbps="1"), "point"),
        (lambda r: r["host"].update(cpu=None), "CPU"),
        (lambda r: r["host"].update(nvidia=42), "host"),
        (lambda r: r["host"].update(render_nodes={"/dev/dri/renderD128": None}), "render"),
        (lambda r: r["points"][0].update(keyframes=[False, 60, 120, 180]), "keyframes"),
        (lambda r: r["points"][0].update(keyframes=[0, 60, 120.25, 180.25]), "keyframes"),
        (lambda r: r["points"][0].update(keyframes=[0, 60, 60, 120, 180]), "keyframes"),
        (lambda r: r["points"][0].update(keyframes=[0, 61, 120, 180]), "keyframes"),
        (lambda r: r["points"][0].update(keyframes=[0, 60, 120, 179]), "keyframes"),
        (lambda r: r["points"][0].update(stream_sha256=""), "stream hash"),
        (lambda r: r["encoders"].clear(), "encoder IDs"),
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


def test_accept_models_recorded_from_a_crlf_checkout(bundle):
    file = bundle / "run.json"
    run = json.loads(file.read_text())
    windows = metrics.model_digests(b"\r\n")
    assert windows != run["tools"]["models"]
    run["tools"]["models"] = windows
    runner.save(file, run)
    assert results.validate(bundle)["tools"]["models"] == windows


@pytest.mark.parametrize("change", [{}, {"settings": "threads=4"}, {"library": 4}, {"x": 1}])
def test_reported_settings_are_optional_and_checked(bundle, change):
    file = bundle / "run.json"
    run = json.loads(file.read_text())
    record = {"library": "core 165", "command": ["ffmpeg"], "settings": ["threads=4"]}
    run["encoders"]["libx264-medium"]["reported"] = record | change
    runner.save(file, run)
    if not change:
        assert results.validate(bundle)
        return
    with pytest.raises(ValueError, match="reported encoder settings"):
        results.validate(bundle)


def test_model_digests_ignore_checkout_line_endings(tmp_path, monkeypatch):
    expected = metrics.model_digests()
    for name in expected:
        (tmp_path / name).write_bytes(metrics.model_bytes(name).replace(b"\n", b"\r\n"))
    monkeypatch.setattr(metrics, "MODELS", tmp_path)
    assert metrics.model_digests() == expected


@pytest.mark.parametrize("bundle", ["h264_nvenc-p6"], indirect=True)
def test_point_id_must_identify_its_scene_and_encoder(bundle):
    path = bundle / "run.json"
    run = json.loads(path.read_text())
    p = run["points"][0]
    # Moving "h264" across the separator leaves the printable ID identical.
    p["scene"] += "_h264"
    p["encoder"] = "nvenc-p6"
    assert p["id"] == f"{p['scene']}_{p['encoder']}_{p['target_mbps']}M"
    runner.save(path, run)
    with pytest.raises(ValueError, match="point"):
        results.validate(bundle)


def test_keyframes_can_be_adjacent_and_include_the_final_frame(bundle):
    path = bundle / "run.json"
    run = json.loads(path.read_text())
    run["points"][0]["keyframes"] = [0, 1, 61, 121, 181, 239]
    runner.save(path, run)
    assert results.validate(bundle)["points"][0]["keyframes"] == [0, 1, 61, 121, 181, 239]


def test_legacy_numeric_ladder_and_cpu_only_inventory_remain_readable(bundle):
    path = bundle / "run.json"
    run = json.loads(path.read_text())
    run.update(rates=list(map(float, run["rates"])), host={"cpu": "Unit CPU"})
    runner.save(path, run)
    assert results.validate(bundle)["host"] == {"cpu": "Unit CPU"}


@pytest.mark.parametrize("login,remote", [("contributor", "contributor"), ("napolitain", "origin")])
def test_publish_only_result_and_reuse_pr(bundle, monkeypatch, login, remote):
    touched = []
    prurl = "https://example.org/pull/17"
    run = results.validate(bundle)
    run.update(runner.profile_metadata("offline"))
    run["points"][0]["measurement_source_run"] = "20261201T000000Z-12345678"
    runner.save(bundle / "run.json", run)

    def fake_gh(args, cwd=None):
        touched.append(args)
        if args[:2] == ["api", "user"]:
            return login
        if args[:2] == ["pr", "list"]:
            return "[]"
        if args[:2] == ["repo", "clone"]:
            Path(args[3]).mkdir()
        if args[:2] == ["pr", "create"]:
            assert cwd is not None
            assert (Path(cwd) / "results" / bundle.name / "run.json").is_file()
            body = Path(args[args.index("--body-file") + 1]).read_text()
            assert all(label in body for label in ("What:", "Why:", "How:", "Result:"))
            assert "17 newly measured and 1 carried forward from v3" in body
            return prurl
        return ""

    monkeypatch.setattr(results, "gh", fake_gh)
    monkeypatch.setattr(results, "git", lambda args, cwd: touched.append(args))
    assert results.submit(bundle) == prurl
    assert any(args[:2] == ["repo", "fork"] for args in touched) == (remote != "origin")
    assert any(args[-3:] == ["push", remote, "results/" + bundle.name] for args in touched)
    if remote == "contributor":
        assert [
            "fetch",
            "--no-tags",
            "--depth=1",
            remote,
            "HEAD:refs/remotes/contributor/HEAD",
        ] in touched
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


def test_publishing_retries_compare_only_the_submitted_bundle(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    clone, remote = tmp_path / "local", tmp_path / "remote.git"
    run_id = "20000101T000000Z-00000000"
    branch = f"results/{run_id}"

    def git(cwd, *args):
        return subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
        ).stdout.strip()

    git(tmp_path, "init", "--bare", str(remote))
    git(tmp_path, "init", "-b", branch, str(clone))
    git(clone, "config", "user.name", "Codec Bench test")
    git(clone, "config", "user.email", "test@example.invalid")
    manifest = clone / "results" / run_id / "run.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"value":1}\n')
    git(clone, "add", "results")
    git(clone, "commit", "-m", "first contribution")
    original = git(clone, "rev-parse", "HEAD")
    results.publish_branch(clone, str(remote), branch, run_id)
    assert git(remote, "rev-parse", branch) == original

    (clone / "README.md").write_text("Unrelated change\n")
    git(clone, "add", "README.md")
    git(clone, "commit", "-m", "unrelated update")
    results.publish_branch(clone, str(remote), branch, run_id)
    assert git(remote, "rev-parse", branch) == original

    manifest.write_text('{"value":2}\n')
    git(clone, "commit", "-am", "changed result")
    with pytest.raises(RuntimeError):
        results.publish_branch(clone, str(remote), branch, run_id)
    assert git(remote, "rev-parse", branch) == original


def test_build_static_release(bundle, tmp_path, monkeypatch):
    monkeypatch.setattr(site, "chart_assets", lambda dest, cache: (dest / "chart.js").touch())
    root = tmp_path / "public"
    shutil.copytree(bundle, root / "results" / bundle.name)
    current = root / "results" / "20261203T000000Z-a1b2c3d4"
    shutil.copytree(bundle, current)
    manifest = json.loads((current / "run.json").read_text())
    manifest.update(runner.profile_metadata("offline"), id=current.name)
    for point in manifest["points"]:
        if point["scene"] == "terrain" or point["target_mbps"] == 1:
            point["measurement_source_run"] = bundle.name
    runner.save(current / "run.json", manifest)
    (root / "diagnostics").mkdir()
    runner.save(root / "diagnostics/controls.json", {"measurements": {}})
    output = tmp_path / "site"
    site.build(root / "results", output, tmp_path)
    [entry] = json.loads((output / "catalog.json").read_text())
    assert (entry["id"], entry["protocol"], entry["comparison_profile"]) == (
        current.name,
        encoders.PROFILE_PROTOCOL,
        "offline",
    )
    assert entry["archived_curves"] == {"terrain/libx264-medium": bundle.name}
    assert (output / "runs" / bundle.name / "run.json").read_bytes() == (
        bundle / "run.json"
    ).read_bytes()
    assert entry["suite"] == manifest["suite"] and entry["references"] == manifest["references"]
    assert entry["count"] == 18
    assert entry["encoders"] == {"libx264-medium": {"codec": "h264", "device": "Unit CPU"}}
    assert (entry["cpu"], entry["graphics"], entry["os"], entry["arch"]) == (
        "Unit CPU",
        "Unit GPU",
        "",
        "",
    )
    assert (output / "controls.json").is_file()
    for scene in sources.SEEDS:
        assert (output / "previews" / f"{scene}.webp").read_bytes()[8:12] == b"WEBP"
    assert (output / "runs" / current.name / "comparisons.json").is_file()


def test_cached_mobile_scripts_cannot_bind_to_a_new_page(tmp_path):
    shutil.copytree(site.ASSETS, tmp_path, dirs_exist_ok=True)
    catalog = tmp_path / "catalog.json"
    for revision in ("first", "second"):
        runner.save(catalog, [revision])
        # Render from the authored HTML as build does on each deployment.
        shutil.copyfile(site.ASSETS / "index.html", tmp_path / "index.html")
        site.render_explorer(tmp_path)
        page = (tmp_path / "index.html").read_text(encoding="utf-8")
        assert '<script type="module" src="./app.js"' not in page
        assert '<script type="module">' in page and 'id="method"' in page
        assert 'el("method").onchange' in page
        for name in ("catalog.json", "catalog.mjs"):
            assert f'"./{name}?v={runner.digest(tmp_path / name)[:16]}"' in page
            assert f'"./{name}"' not in page


def test_contributed_gpu_and_host_identity_in_catalog(bundle):
    manifest = json.loads((bundle / "run.json").read_text())
    manifest["host"].update(os="Linux", arch="x86_64", nvidia="0, RTX A, driver\n1, RTX B, driver")
    recipe = next(r for r in encoders.recipes(nvenc_gpu="1") if r.name == "hevc_nvenc")
    manifest["encoders"][recipe.id] = asdict(recipe)
    entry = site.catalog_entry(manifest)
    assert (entry["os"], entry["arch"]) == ("Linux", "x86_64")
    assert entry["graphics"] == manifest["host"]["nvidia"]
    assert entry["encoders"][recipe.id] == {"codec": "hevc", "device": "RTX B"}
    manifest["host"] = {"cpu": "CPU only"}
    assert site.catalog_entry(manifest)["graphics"] == ""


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


@pytest.mark.parametrize(
    ("metric", "lower", "upper"),
    [("ssim_u", -1, 1), ("ms_ssim", -1, 1 + 1e-6), ("vmaf_neg", 0, 100)],
)
def test_metric_domains_include_their_boundaries(metric, lower, upper):
    assert results.metric_value(metric, lower)
    assert results.metric_value(metric, upper)
    assert not results.metric_value(metric, lower - 1e-5)
    assert not results.metric_value(metric, upper + 1e-5)


def test_pooled_decibels_and_exact_frames():
    scores = [20.0, 40.0, float("inf")]
    assert results.agrees_with_pool("psnr_y", scores, 24.727998809)
    assert results.agrees_with_pool("xpsnr_y", scores, 28.714571391)
    assert not results.agrees_with_pool("psnr_y", scores, 30.0)
    assert not results.agrees_with_pool("xpsnr_y", scores, 24.727998809)
    assert results.agrees_with_pool("psnr_y", [float("inf")] * 30, None)
    assert not results.agrees_with_pool("psnr_y", scores, None)


def test_near_perfect_xpsnr_uses_the_resolution_of_each_plane():
    # At 1080p the mean root weighted SSE for these scores is 1.286 on
    # luma and 0.643 on 4:2:0 chroma. FFmpeg switches pooling at one.
    samples = [106.0, 114.0]
    for channel, expected, wrong in (
        ("y", 109.1098, 110.0),
        ("u", 110.0, 109.1098),
        ("v", 110.0, 109.1098),
    ):
        assert results.agrees_with_pool("xpsnr_" + channel, samples, expected)
        assert not results.agrees_with_pool("xpsnr_" + channel, samples, wrong)


def test_frame_evidence_for_banding_quality_and_perfect_reconstruction(bundle):
    run = json.loads((bundle / "run.json").read_text())
    point = run["points"][0]
    trace = results.read_detail(bundle / "traces" / (point["id"] + ".json.gz"))
    for key, start, mean in (("cambi", 30, 70), ("vmaf_v1", 0, 10)):
        trace["frames"][key] = [10] * 30 + [70] * 30 + [40] * 180
        trace["worst"][key] = {"start": start, "frames": 30, "mean": mean}
        point["metrics"][key] = 40
    trace["frames"]["psnr_y"] = [None] * 240
    trace["worst"]["psnr_y"] = {"start": 0, "frames": 30, "mean": None}
    point["metrics"]["psnr_y"] = None
    results.check_detail(trace, 240, point["metrics"])
    for metric, field, wrong in (
        ("cambi", "start", 0),
        ("vmaf_v1", "frames", 29),
        ("vmaf_v1", "mean", 10.5),
        ("vmaf_v1", "mean", None),
        ("psnr_y", "mean", 100.0),
    ):
        window = trace["worst"][metric]
        correct = window[field]
        window[field] = wrong
        with pytest.raises(ValueError, match="worst window"):
            results.check_detail(trace, 240, point["metrics"])
        window[field] = correct
    trace["frames"]["psnr_y"].pop()
    with pytest.raises(ValueError, match="frame trace"):
        results.check_detail(trace, 240, point["metrics"])


def test_detect_edited_summary_and_trace(bundle):
    file = bundle / "run.json"
    run = json.loads(file.read_text())
    point = run["points"][0]
    trace = results.read_detail(bundle / "traces" / (point["id"] + ".json.gz"))
    point["metrics"]["vmaf_v1"] = 70.0
    with pytest.raises(ValueError, match="Pooled vmaf_v1 differs"):
        results.check_point(point, trace)
    point["metrics"]["vmaf_v1"] = trace["frames"]["vmaf_v1"][0]
    trace["worst"]["vmaf_v1"]["start"] = 1
    runner.checkpoint(bundle, point, trace)
    runner.save(file, run)
    with pytest.raises(ValueError, match="Invalid worst window"):
        results.validate(bundle)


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


def test_incremental_pilot_exports_only_completed_scene_curves(bundle, tmp_path):
    import runpy

    extract = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/pilot.py"))["extract"]
    run = json.loads((bundle / "run.json").read_text())
    recipe = next(r for r in encoders.recipes() if r.id == "h264_videotoolbox-offline")
    run["encoders"][recipe.id] = asdict(recipe)
    for point in run["points"].copy():
        if point["scene"] == "terrain" or point["target_mbps"] == 1:
            point_id = runner.identifier(point["scene"], recipe, point["target_mbps"])
            shutil.copyfile(
                bundle / "traces" / (point["id"] + ".json.gz"),
                bundle / "traces" / (point_id + ".json.gz"),
            )
            run["points"].append({**point, "id": point_id, "encoder": recipe.id})
    run["complete"] = False
    runner.save(bundle / "run.json", run)
    dest = extract(bundle, tmp_path / "export")
    pilot = results.validate(dest, pilot=True)
    assert len(pilot["points"]) == 24
    assert site.catalog_entry(pilot)["scene_encoders"] == {
        s: ["libx264-medium", recipe.id] if s == "terrain" else ["libx264-medium"]
        for s in sources.SEEDS
    }
    pilot["scene_encoders"]["gradients"].append(recipe.id)
    runner.save(dest / "run.json", pilot)
    with pytest.raises(ValueError, match="matrix"):
        results.validate(dest, pilot=True)
    pilot["profile"] = "full"
    runner.save(dest / "run.json", pilot)
    with pytest.raises(ValueError, match="pilot scenes"):
        results.validate(dest)


@pytest.mark.parametrize("bundle", ["libsvtav1-8"], indirect=True)
def test_supplemental_bundle_declares_its_preset_set(bundle):
    manifest = bundle / "run.json"
    run = json.loads(manifest.read_text())
    with pytest.raises(ValueError, match="Encoder settings"):
        results.validate(bundle)
    for preset_set in ("supplemental", "all"):
        run["preset_set"] = preset_set
        runner.save(manifest, run)
        assert len(results.validate(bundle)["points"]) == 18


def test_validate_paced_trace_and_profile_provenance(bundle):
    from codec_bench import latency, rtc_probe

    manifest = bundle / "run.json"
    run = json.loads(manifest.read_bytes())
    run.update(runner.profile_metadata("realtime"), rates=[2])
    recipe = next(encoders.recipes(preset_set="realtime"))
    run["encoders"] = {
        recipe.id: {**asdict(recipe), "probe_2mbps": rtc_probe.expected_settings(recipe)}
    }
    points = []
    for point in run["points"]:
        old = bundle / "traces" / (point["id"] + ".json.gz")
        detail = results.read_detail(old)
        old.unlink()
        if point["target_mbps"] != 2:
            continue
        offsets = [i * latency.NS // sources.FULL.fps for i in range(sources.FULL.frames)]
        detail["paced"] = {
            "submitted_ns": offsets,
            "packet_ns": [n + 1000 for n in offsets],
            "packet_bytes": [123] * len(offsets),
            "child_cpu_seconds": None,
        }
        point.update(
            id=runner.identifier(point["scene"], recipe, 2),
            encoder=recipe.id,
            paced=latency.summary(detail["paced"], sources.FULL, 2),
        )
        runner.checkpoint(bundle, point, detail)
        points.append(point)
    run["points"] = points
    runner.save(manifest, run)
    assert results.validate(bundle)["rates"] == [2]
    assert site.catalog_entry(run)["comparison_profile"] == "realtime"
    points[0]["paced"]["deadline_misses"] = 7
    runner.save(manifest, run)
    with pytest.raises(ValueError, match="Paced summary"):
        results.validate(bundle)
    run["protocol"] = runner.PROTOCOL
    runner.save(manifest, run)
    with pytest.raises(ValueError, match="legacy comparison"):
        results.validate(bundle)


def test_separate_encoder_runs_from_one_machine_are_published_together(
    bundle, tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(site, "chart_assets", lambda dest, cache: (dest / "chart.js").touch())
    root = tmp_path / "public"
    svt = next(r for r in encoders.recipes(preset_set="offline") if r.id == "libsvtav1-2")
    names = ("20261203T000000Z-a1b2c3d4", "20261204T000000Z-a1b2c3d4")
    for name, recipe in zip(names, (None, svt), strict=True):
        folder = root / "results" / name
        shutil.copytree(bundle, folder)
        run = json.loads((folder / "run.json").read_text())
        run.update(runner.profile_metadata("offline"), id=name)
        if recipe:
            run["encoders"] = {recipe.id: asdict(recipe)}
            for point in run["points"]:
                trace = folder / "traces" / (point["id"] + ".json.gz")
                point["encoder"] = recipe.id
                point["id"] = runner.identifier(point["scene"], recipe, point["target_mbps"])
                trace.rename(folder / "traces" / (point["id"] + ".json.gz"))
        runner.save(folder / "run.json", run)
    site.build(root / "results", tmp_path / "site", tmp_path)
    catalog = json.loads((tmp_path / "site/catalog.json").read_text())
    assert [(e["id"], list(e["encoders"])) for e in catalog] == [
        (names[1], ["libsvtav1-2"]),
        (names[0], ["libx264-medium"]),
    ]

    monkeypatch.setattr(status, "host", lambda: {"cpu": "Unit CPU"})
    status.status(root)
    lines = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert ["libsvtav1-2", "published"] in lines
    assert ["libx264-medium", "published"] in lines
    assert ["libsvtav1-4", "not", "published"] in lines


def test_status_reports_curves_with_missing_scenes(bundle, tmp_path, monkeypatch, capsys):
    folder = tmp_path / "root/pilots" / bundle.name
    shutil.copytree(bundle, folder)
    run = json.loads((folder / "run.json").read_text())
    run.update(runner.profile_metadata("offline"))
    run["points"] = [p for p in run["points"] if p["scene"] == "terrain"]
    runner.save(folder / "run.json", run)
    monkeypatch.setattr(status, "host", lambda: run["host"])
    status.status(tmp_path / "root")
    assert "1/3 scenes" in capsys.readouterr().out


def test_ten_bit_bundle_uses_its_own_suite_and_recipes(bundle):
    file = bundle / "run.json"
    run = json.loads(file.read_text())
    recipe = next(r for r in encoders.recipes(preset_set=encoders.TEN_BIT) if r.codec == "vvc")
    run.update(
        runner.profile_metadata(encoders.TEN_BIT),
        suite=asdict(sources.FULL_10BIT),
        references=sources.reference_hashes(sources.FULL_10BIT),
        encoders={recipe.id: asdict(recipe)},
    )
    for point in run["points"]:
        old = bundle / "traces" / (point["id"] + ".json.gz")
        point["encoder"] = recipe.id
        point["id"] = runner.identifier(point["scene"], recipe, point["target_mbps"])
        old.rename(bundle / "traces" / (point["id"] + ".json.gz"))
    runner.save(file, run)
    assert results.run_method(results.validate(bundle)) == encoders.TEN_BIT
    entry = site.catalog_entry(run)
    assert entry["suite"]["bit_depth"] == 10
    assert entry["encoders"][recipe.id]["codec"] == "vvc"
    eight = sources.FULL
    for change in (
        {"suite": asdict(eight)},
        {"references": sources.reference_hashes(eight)},
        {"protocol": encoders.PROFILE_PROTOCOL},
        {"comparison_profile": "realtime"},
        {"preset_set": "all"},
    ):
        runner.save(file, {**run, **change})
        with pytest.raises(ValueError, match=r"Protocol|hashes|settings|profile"):
            results.validate(bundle)


def test_xpsnr_pool_threshold_scales_with_bit_depth():
    # These scores sit between the 8-bit and 10-bit sub-unit error thresholds.
    pixels = sources.FULL.width * sources.FULL.height
    level = 20 * math.log10(510 * math.sqrt(pixels))
    samples = [level - 1, level + 1]
    pooled = -20 * math.log10(sum(10 ** (-s / 20) for s in samples) / 2)
    assert results.agrees_with_pool("xpsnr_y", samples, pooled, sources.FULL_10BIT)
    assert not results.agrees_with_pool("xpsnr_y", samples, pooled, sources.FULL)
    assert results.agrees_with_pool("xpsnr_y", samples, level, sources.FULL)
