"""Validate, publish and index measured data without re-running contributors' encoders."""

import gzip
import json
import math
import re
import shutil
import tempfile
from dataclasses import asdict
from pathlib import Path

from .encoders import execute
from .metrics import MODEL0, MODEL1, MODELS, NAMES
from .runner import LEGACY_PROTOCOL, PROTOCOL, digest
from .sources import FULL, GOLDEN, RATES, SEEDS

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


def check_detail(trace, frames):
    require(set(trace["frames"]) == set(NAMES) == set(trace["worst"]), "Trace metrics differ")
    for key, series in trace["frames"].items():
        require(
            len(series) == frames and all(metric_value(key, x) for x in series),
            "Invalid frame trace",
        )
        worst = trace["worst"][key]
        require(
            worst["frames"] == FULL.fps
            and 0 <= worst["start"] <= frames - FULL.fps
            and metric_value(key, worst["mean"]),
            "Invalid worst window",
        )


def check_point(p, directory):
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
        and keys[0] == 0
        and keys[-1] < FULL.frames
        and all(0 < b - a <= 60 for a, b in zip(keys, [*keys[1:], FULL.frames], strict=True)),
        "Invalid keyframes",
    )
    require(re.fullmatch(r"[a-f0-9]{64}", p["stream_sha256"]), "Invalid stream hash")
    trace = directory / "traces" / (p["id"] + ".json.gz")
    require(
        not trace.is_symlink() and digest(trace) == p["trace_sha256"], "Frame trace hash differs"
    )
    check_detail(read_detail(trace), FULL.frames)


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
        (run["schema"], run["suite"]) == (1, asdict(FULL))
        and run["protocol"] in (PROTOCOL, LEGACY_PROTOCOL),
        "Protocol differs",
    )
    require(run["rates"] == list(RATES) and run["repetitions"] == 3, "Run settings differ")
    golden = json.loads(GOLDEN.read_text())["full"]
    scenes = set(run["references"])
    require(scenes and scenes <= set(SEEDS) if pilot else scenes == set(SEEDS), "Unexpected scenes")
    require(all(run["references"][s] == golden[s] for s in scenes), "Reference hashes differ")
    require(
        run["tools"]["models"] == {m: digest(MODELS / m) for m in (MODEL0, MODEL1)},
        "Scoring models differ",
    )
    encoders = run["encoders"]
    require(
        0 < len(encoders) <= 64 and all(SAFE.fullmatch(e) for e in encoders), "Invalid encoder IDs"
    )
    expected = {f"{s}_{e}_{r}M" for s in scenes for e in encoders for r in RATES}
    require(len(run["points"]) == len(expected), "Incomplete measurement matrix")
    for p in run["points"]:
        name = f"{p['scene']}_{p['encoder']}_{p['target_mbps']}M"
        require(name == p["id"] and name in expected, "Duplicate or unexpected point")
        expected.remove(name)
        check_point(p, directory)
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
    body = (
        f"What: Add offline 1080p30 run {run['id']}.\n\n"
        "Why: Compare measured hardware and software curves.\n\n"
        f"How: Run {run['protocol']} with three timed encodes and reference-based scoring.\n\n"
        f"Result: Validated {len(run['points'])} points and their frame traces. "
        "Device probe outcomes are in run.json."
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
        if login.casefold() != owner.casefold():
            gh(["repo", "fork", REPO, "--clone=false", "--remote=false"])
        remote = f"https://github.com/{login}/codec-bench.git"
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
