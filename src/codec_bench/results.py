"""Validate, publish and index measured data without re-running contributors' encoders."""

import gzip
import json
import math
import re
import shutil
import tempfile
from dataclasses import asdict
from itertools import pairwise
from pathlib import Path
from statistics import fmean

from .encoders import (
    COMPARISON_PROFILES,
    PRESET_SETS,
    PROFILE_PROTOCOL,
    TEN_BIT,
    TEN_BIT_PROTOCOL,
    Encoder,
    execute,
    recipes,
)
from .latency import CONTRACT, summary
from .metrics import NAMES, model_digests, worst_window
from .rtc_probe import validate_settings
from .runner import LEGACY_PROTOCOL, PROTOCOL, digest, profile_metadata, select_rates, suite_for
from .sources import FULL, SEEDS, reference_hashes

REPO = "Napolitain/codec-bench"
RUN_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}")
SAFE = re.compile(r"[A-Za-z0-9_-]{1,80}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def is_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def metric_value(name, value):
    if value is None:
        return "psnr" in name
    if not is_number(value):
        return False
    if name == "ms_ssim":
        # libvmaf's floating-point MS-SSIM can overshoot unity on near-perfect frames.
        return -1 <= value <= 1 + 1e-6
    if "ssim" in name:
        return -1 <= value <= 1
    if "vmaf" in name:
        return 0 <= value <= 100
    return value >= 0


def read_detail(path):
    require(path.stat().st_size < 500_000, "Trace exceeds size limit")
    with gzip.open(path, "rb") as data:
        raw = data.read(600_001)
    require(len(raw) <= 600_000, "Expanded trace exceeds size limit")
    return json.loads(raw)


def agrees_with_pool(key, samples, reported, suite=FULL):
    value = math.inf if reported is None else reported
    if "psnr" not in key:
        return math.isclose(value, fmean(samples), rel_tol=0, abs_tol=1.1e-6)
    weighted = key.startswith("xpsnr_")
    factor = 20 if weighted else 10
    error = fmean(10 ** (-score / factor) for score in samples)
    pooled = -factor * math.log10(error) if error else math.inf
    # FFmpeg prints 2 decimals per PSNR frame and 4 per XPSNR frame and summary.
    tolerance = 0.00011 if weighted else 0.00501
    if weighted:
        pixels = suite.width * suite.height // (1 if key.endswith("_y") else 4)
        # FFmpeg falls back to mean dB for sub-unit mean root-weighted SSE.
        # Near that threshold, either formula is consistent with rounded frame logs.
        root_sse = error * ((1 << suite.depth) - 1) * math.sqrt(pixels)
        if root_sse <= 1.00001 and math.isclose(
            value, fmean(samples), rel_tol=0, abs_tol=tolerance
        ):
            return True
        if root_sse < 0.99999:
            return False
    return math.isclose(value, pooled, rel_tol=0, abs_tol=tolerance)


def check_detail(trace, frames, pooled, suite=FULL):
    require(set(trace["frames"]) == set(NAMES) == set(trace["worst"]), "Trace metrics differ")
    for key, series in trace["frames"].items():
        require(
            len(series) == frames and all(metric_value(key, x) for x in series),
            "Invalid frame trace",
        )
        samples = [math.inf if x is None else x for x in series]
        expected = worst_window(samples, suite.fps, key == "cambi")
        window = trace["worst"][key]
        avg = window["mean"]
        same_mean = (avg is None and expected["mean"] is None) or (
            is_number(avg)
            and expected["mean"] is not None
            and math.isclose(avg, expected["mean"], rel_tol=0, abs_tol=1e-10)
        )
        require(
            type(window["start"]) is int
            and window["start"] == expected["start"]
            and type(window["frames"]) is int
            and window["frames"] == expected["frames"]
            and same_mean,
            f"Invalid worst window for {key}",
        )
        require(
            agrees_with_pool(key, samples, pooled[key], suite), f"Pooled {key} differs from frames"
        )


def check_point(p, directory, realtime=False, suite=FULL):
    require(
        set(p["metrics"]) == set(NAMES)
        and all(metric_value(k, v) for k, v in p["metrics"].items()),
        "Invalid pooled metrics",
    )
    require(type(p["bytes"]) is int and p["bytes"] > 0, "Invalid measured size")
    require(
        len(p["seconds"]) == 3 and all(is_number(x) and x > 0 for x in p["seconds"]),
        "Invalid timings",
    )
    keys = p["keyframes"]
    require(
        keys
        and all(type(index) is int for index in keys)
        and keys[0] == 0
        and all(0 < b - a <= 2 * suite.fps for a, b in pairwise([*keys, suite.frames])),
        "Invalid keyframes",
    )
    require(re.fullmatch(r"[a-f0-9]{64}", p["stream_sha256"]), "Invalid stream hash")
    trace = directory / "traces" / (p["id"] + ".json.gz")
    require(
        not trace.is_symlink() and digest(trace) == p["trace_sha256"], "Frame trace hash differs"
    )
    detail = read_detail(trace)
    check_detail(detail, suite.frames, p["metrics"], suite)
    require(
        ("paced" in p) == realtime and ("paced" in detail) == realtime, "Unexpected paced evidence"
    )
    if realtime:
        require(keys == list(range(0, FULL.frames, FULL.fps * 2)), "Unexpected real-time GOP")
        require(
            p["paced"] == summary(detail["paced"], FULL, p["target_mbps"]), "Paced summary differs"
        )


def check_encoder(label, record, preset_set="all"):
    require(isinstance(record, dict), "Invalid encoder record")
    options = record.get("options")
    device = record.get("device")
    require(
        isinstance(options, list)
        and isinstance(device, list)
        and all(isinstance(x, str) for x in [*options, *device]),
        "Invalid encoder arguments",
    )
    gpu = options[1] if options[:1] == ["-gpu"] and len(options) > 1 else "0"
    nodes = device[1:] if device[:1] == ["-vaapi_device"] else []
    require(all(re.fullmatch(r"/dev/dri/renderD[0-9]+", n) for n in nodes), "Invalid VAAPI node")
    actual = Encoder(
        record.get("codec"), record.get("name"), record.get("preset"), tuple(options), tuple(device)
    )
    require(
        label == actual.id
        and actual in recipes(amd_nodes=nodes, nvenc_gpu=gpu, preset_set=preset_set),
        "Encoder settings differ from the protocol",
    )
    if "reported" in record:
        check_reported(record["reported"])
    if preset_set == "realtime":
        validate_settings(actual, record.get("probe_2mbps"))


def check_reported(reported):
    require(
        isinstance(reported, dict)
        and reported.keys() == {"library", "command", "settings"}
        and isinstance(reported["library"], str)
        and all(
            isinstance(reported[key], list)
            and len(reported[key]) <= 400
            and all(isinstance(x, str) and len(x) <= 8000 for x in reported[key])
            for key in ("command", "settings")
        ),
        "Invalid reported encoder settings",
    )


def check_toolchain(tools):
    for name in ("ffmpeg", "ffprobe", "vmaf"):
        record = tools.get(name)
        require(isinstance(record, dict), f"Missing {name} provenance")
        version = record.get("version")
        binary_hash = record.get("binary_sha256")
        require(
            isinstance(version, str)
            and version.strip()
            and isinstance(binary_hash, str)
            and re.fullmatch(r"[a-f0-9]{64}", binary_hash),
            f"Invalid {name} provenance",
        )
    # Windows checkouts used to convert the models to CRLF. The JSON content is the same,
    # so runs recorded with those hashes stay valid.
    require(
        tools["models"] in (model_digests(), model_digests(b"\r\n")),
        "Scoring models differ",
    )


def check_host(host):
    require(isinstance(host, dict), "Invalid host metadata")
    cpu = host.get("cpu")
    require(isinstance(cpu, str) and cpu.strip(), "Missing host CPU model")
    require(
        all(isinstance(host.get(key, ""), str) for key in ("os", "arch", "graphics", "nvidia")),
        "Invalid host inventory",
    )
    nodes = host.get("render_nodes", {})
    require(
        isinstance(nodes, dict) and all(isinstance(label, str) for label in nodes.values()),
        "Invalid render node inventory",
    )


def measurement_curves(run, pilot):
    scenes = run["references"]
    encoders = run["encoders"]
    if "scene_encoders" not in run:
        return [(scene, encoder) for scene in scenes for encoder in encoders]
    layout = run["scene_encoders"]
    require(
        pilot and isinstance(layout, dict) and layout.keys() == scenes.keys(),
        "Invalid pilot scenes",
    )
    curves = []
    for scene, names in layout.items():
        require(
            isinstance(names, list)
            and names
            and all(isinstance(e, str) and e in encoders for e in names),
            "Invalid pilot encoders",
        )
        require(len(names) == len(set(names)), "Duplicate pilot encoder")
        curves.extend((scene, e) for e in names)
    require({e for _, e in curves} == set(encoders), "Missing pilot encoder")
    return curves


def run_method(run):
    if run["protocol"] == TEN_BIT_PROTOCOL:
        expected = profile_metadata(TEN_BIT)
        require(
            all(run.get(key) == value for key, value in expected.items())
            and "preset_set" not in run
            and "latency_contract" not in run,
            "Invalid 10-bit comparison profile",
        )
        return TEN_BIT
    if run["protocol"] == PROFILE_PROTOCOL:
        method = run.get("comparison_profile")
        require(
            method in COMPARISON_PROFILES and "preset_set" not in run, "Invalid comparison profile"
        )
        require(
            run.get("latency_contract") == (CONTRACT if method == "realtime" else None),
            "Unexpected latency contract",
        )
        return method
    require(
        "comparison_profile" not in run and "latency_contract" not in run,
        "Unexpected legacy comparison profile",
    )
    method = run.get("preset_set", "baseline")
    require(method in PRESET_SETS, "Unknown preset set")
    require(run["protocol"] == PROTOCOL or method == "baseline", "Unexpected legacy preset set")
    return method


def validate(directory: Path, *, pilot=False):
    file = directory / "run.json"
    require(file.stat().st_size < 2_000_000 and not file.is_symlink(), "Invalid run manifest")
    run = json.loads(file.read_text(encoding="utf-8"))
    require(RUN_ID.fullmatch(directory.name) and run["id"] == directory.name, "Invalid run ID")
    require(
        run["complete"] is True
        and not run["errors"]
        and run["profile"] == ("pilot" if pilot else "full"),
        "Incomplete or smoke run",
    )
    require(
        run["schema"] == 1
        and is_number(run["schema"])
        and run["protocol"] in (TEN_BIT_PROTOCOL, PROFILE_PROTOCOL, PROTOCOL, LEGACY_PROTOCOL),
        "Protocol differs",
    )
    method = run_method(run)
    suite = suite_for(method)
    require(run["suite"] == asdict(suite), "Protocol differs")
    rates = select_rates(method, run["rates"] if method == "realtime" else None)
    require(
        run["rates"] == list(rates)
        and all(is_number(rate) for rate in run["rates"])
        and run["repetitions"] == 3,
        "Run settings differ",
    )
    golden = reference_hashes(suite)
    scenes = set(run["references"])
    require(scenes and scenes <= set(SEEDS) if pilot else scenes == set(SEEDS), "Unexpected scenes")
    require(all(run["references"][s] == golden[s] for s in scenes), "Reference hashes differ")
    check_host(run.get("host"))
    check_toolchain(run["tools"])
    encoders = run["encoders"]
    require(
        0 < len(encoders) <= 64 and all(SAFE.fullmatch(e) for e in encoders), "Invalid encoder IDs"
    )
    for label, record in encoders.items():
        check_encoder(label, record, method)
    expected = {
        f"{s}_{e}_{r}M": (s, e, r) for s, e in measurement_curves(run, pilot) for r in rates
    }
    require(len(run["points"]) == len(expected), "Incomplete measurement matrix")
    for p in run["points"]:
        if "measurement_source_run" in p:
            source = p["measurement_source_run"]
            require(
                method == "offline"
                and isinstance(source, str)
                and RUN_ID.fullmatch(source)
                and source != run["id"],
                "Invalid offline measurement source",
            )
        require(
            isinstance(p["id"], str)
            and type(p["target_mbps"]) is int
            and expected.pop(p["id"], None) == (p["scene"], p["encoder"], p["target_mbps"]),
            "Duplicate or unexpected point",
        )
        check_point(p, directory, method == "realtime", suite)
    allowed = {
        file,
        directory / "traces",
        *(directory / "traces" / (p["id"] + ".json.gz") for p in run["points"]),
    }
    require(
        set(directory.rglob("*")) == allowed and not (directory / "traces").is_symlink(),
        "Unexpected result files",
    )
    return run


def git(args, cwd):
    return execute(["git", *args], cwd=cwd).stdout.strip()


def gh(args, cwd=None):
    return execute(["gh", *args], cwd=cwd).stdout.strip()


def submit(directory):
    run = validate(directory)
    branch = "results/" + run["id"]
    login = gh(["api", "user", "--jq", ".login"])
    previous = json.loads(
        gh(
            [
                "pr",
                "list",
                "-R",
                REPO,
                "--state",
                "all",
                "--head",
                branch,
                "--json",
                "url,headRepositoryOwner,state",
            ]
        )
    )
    for pr in previous:
        if (
            pr["headRepositoryOwner"]["login"].casefold() == login.casefold()
            and pr["state"] != "CLOSED"
        ):
            return pr["url"]
    title = f"feat(results): add {run['host']['cpu']} benchmark {run['id']}"
    method = run.get("comparison_profile", "legacy throughput")
    reused = sum("measurement_source_run" in p for p in run["points"])
    body = (
        f"What: Add {method} 1080p30 run {run['id']}.\n\n"
        "Why: Compare measured hardware and software curves.\n\n"
        f"How: Run {run['protocol']} with three timed encodes and reference-based scoring.\n\n"
        f"Result: Validated {len(run['points'])} points and their frame traces. "
        "Device probe outcomes are in run.json."
    )
    if reused:
        body += (
            f" Counts by origin are {len(run['points']) - reused} newly measured and "
            f"{reused} carried forward from v3. Each carried point records its source run ID."
        )
    with tempfile.TemporaryDirectory() as temp:
        clone = Path(temp) / "repo"
        gh(["repo", "clone", REPO, str(clone), "--", "--depth", "1"])
        target = clone / "results" / directory.name
        if target.exists():
            require(
                digest(target / "run.json") == digest(directory / "run.json"),
                "Conflicting published run ID",
            )
            return f"https://github.com/{REPO}/tree/main/results/{directory.name}"
        git(["switch", "-c", branch], clone)
        shutil.copytree(directory, target)
        pilot_path = Path("pilots") / directory.name
        if (clone / pilot_path).is_dir():
            git(["rm", "-r", "--", pilot_path.as_posix()], clone)
        git(["add", "--", f"results/{directory.name}"], clone)
        git(["commit", "-m", title, "-m", body], clone)
        owner = REPO.split("/")[0]
        remote = "origin"
        if login.casefold() != owner.casefold():
            gh(["repo", "fork", REPO, "--clone=false", "--remote=false"])
            remote = "contributor"
            git(["remote", "add", remote, f"https://github.com/{login}/codec-bench.git"], clone)
            git(
                ["fetch", "--no-tags", "--depth=1", remote, "HEAD:refs/remotes/contributor/HEAD"],
                clone,
            )
        publish_branch(clone, remote, branch, directory.name)
        text_file = Path(temp) / "body.txt"
        text_file.write_text(body, encoding="utf-8")
        return gh(
            [
                "pr",
                "create",
                "-R",
                REPO,
                "--base",
                "main",
                "--head",
                f"{login}:{branch}",
                "--title",
                title,
                "--body-file",
                str(text_file),
            ],
            clone,
        )


def publish_branch(clone, remote, branch, run_id):
    auth = ["-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential"]
    if git([*auth, "ls-remote", "--heads", remote, branch], clone):
        git([*auth, "fetch", "--depth=1", remote, branch], clone)
        git(["diff", "--exit-code", "HEAD", "FETCH_HEAD", "--", f"results/{run_id}"], clone)
    else:
        git([*auth, "push", remote, branch], clone)
