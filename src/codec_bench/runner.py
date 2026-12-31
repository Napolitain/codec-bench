"""Serial measurement and atomic checkpoints. A completed point is independent of its neighbours."""

import gzip
import hashlib
import json
import os
import shutil
import tempfile
import time
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path

from filelock import FileLock

from . import traces
from .encoders import (
    BT709,
    COMPARISON_PROFILES,
    PROFILE_PROTOCOL,
    RTC_RATES,
    TEN_BIT,
    TEN_BIT_PROTOCOL,
    Tools,
    execute,
    host,
    inspect_stream,
    recipes,
    verify_pixel_format,
)
from .latency import CONTRACT, paced_encode
from .metrics import model_digests, score, ten_bit
from .reported import executable, report
from .rtc_probe import observed_settings
from .sources import (
    FULL,
    FULL_10BIT,
    RATES,
    SEEDS,
    SMOKE,
    SMOKE_10BIT,
    reference,
    reference_hashes,
)

PROTOCOL = "sdr1080-v3"
LEGACY_PROTOCOL = "sdr1080-v2"


def digest(path: Path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=4, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)


def provenance(tools):
    result = {}
    for name, path in asdict(tools).items():
        output = execute([path, "--version" if name == "vmaf" else "-version"])
        info = (output.stdout or output.stderr).strip().splitlines()
        result[name] = {"version": info[0], "binary_sha256": digest(executable(Path(path)))}
        if name == "ffmpeg":
            result[name]["build"] = info[1:]
    if result["ffmpeg"]["binary_sha256"] == result["vmaf"]["binary_sha256"]:
        raise ValueError("FFmpeg and VMAF resolve to the same launcher, not to their programs")
    result["models"] = model_digests()
    return result


def select_encoders(preset_set, patterns):
    """Resolve shell-style patterns to the profile's recipe IDs."""
    names = [r.id for r in recipes(preset_set=preset_set)]
    unmatched = [p for p in patterns if not any(fnmatchcase(n, p) for n in names)]
    if unmatched:
        raise ValueError(f"No encoder matches {', '.join(unmatched)}. Choose from {names}")
    return {n for n in names if not patterns or any(fnmatchcase(n, p) for p in patterns)}


def probe(tools, source, suite, directory, preset_set="all", observed=None, selected=None):
    installed = execute([tools.ffmpeg, "-hide_banner", "-encoders"]).stdout
    names = {fields[1] for line in installed.splitlines() if len(fields := line.split()) >= 2}
    available, unavailable = [], {}
    for recipe in recipes(preset_set=preset_set):
        if selected is not None and recipe.id not in selected:
            unavailable[recipe.id] = "Not selected for this run"
            continue
        if recipe.name not in names:
            unavailable[recipe.id] = "Encoder absent from FFmpeg build"
            continue
        try:
            result = execute(
                recipe.command(
                    tools.ffmpeg,
                    source,
                    suite,
                    2,
                    directory / "probe.mkv",
                    probe=True,
                    loglevel="debug" if preset_set == "realtime" else "error",
                )
            )
            recipe.verify_probe(result.stderr)
            if suite.depth > 8:
                verify_pixel_format(tools.ffprobe, directory / "probe.mkv", suite)
            if observed is not None:
                record = {"reported": report(tools, recipe, source, suite, directory)}
                if preset_set == "realtime":
                    record["probe_2mbps"] = observed_settings(recipe, result.stderr)
                observed[recipe.id] = record
            available.append(recipe)
        except (ValueError, RuntimeError) as error:
            unavailable[recipe.id] = str(error).replace(str(directory), "<workspace>")[-700:]
    return available, unavailable


def announce(available, unavailable, selected):
    missing = {name: unavailable[name] for name in sorted(selected & unavailable.keys())}
    if not available:
        raise ValueError(f"No working video encoders: {missing}")
    print("Available: " + ", ".join(r.id for r in available), flush=True)
    if missing:
        print("Unavailable: " + ", ".join(missing), flush=True)


def identifier(scene, recipe, rate):
    return f"{scene}_{recipe.id}_{rate}M"


def measure(tools, recipe, scene, rate, source, ref10, directory, suite, repetitions):
    candidate = directory / "scored.mkv"
    command = recipe.command(tools.ffmpeg, source, suite, rate, candidate)
    times = []
    for index in range(repetitions):
        args = [*command[:-1], str(candidate if index == 0 else directory / "repeat.mkv")]
        start = time.perf_counter()
        execute(args)
        times.append(time.perf_counter() - start)
    size, keys = inspect_stream(tools.ffprobe, candidate, suite, recipe.codec)
    pooled, windows, frames = score(tools, source, ref10, candidate, directory, suite)
    point = {
        "id": identifier(scene, recipe, rate),
        "scene": scene,
        "encoder": recipe.id,
        "target_mbps": rate,
        "bytes": size,
        "seconds": times,
        "keyframes": keys,
        "metrics": pooled,
        "stream_sha256": digest(candidate),
    }
    return point, {"worst": windows, "frames": frames}


def checkpoint(report_dir, point, detail):
    folder = report_dir / "traces"
    folder.mkdir(exist_ok=True)
    data = gzip.compress(
        json.dumps(detail, separators=(",", ":"), allow_nan=False).encode(), mtime=0
    )
    trace = folder / (point["id"] + ".json.gz")
    tmp = trace.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(trace)
    point["trace_sha256"] = hashlib.sha256(data).hexdigest()


def read_checkpoint(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Checkpoint hash differs for {path.name}")
    return json.loads(gzip.decompress(data))


def finalize(directory, run):
    """Pack a complete run. Each step leaves a readable run if the next one is interrupted."""
    if "traces" not in run:
        traces.pack(directory, run, read_checkpoint)
        save(directory / "run.json", run)
    traces.remove_checkpoints(directory, run)


def without_log(encoder):
    """Identify an encoder by its recipe and library, not by the wording of its log."""
    record = {k: v for k, v in encoder.items() if k != "reported"}
    if "reported" in encoder:
        record["library"] = encoder["reported"]["library"]
    return record


def begin(cache, meta, fresh):
    identity = {k: v for k, v in meta.items() if k != "unavailable"}
    identity["encoders"] = {k: without_log(v) for k, v in meta["encoders"].items()}
    fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
    state = cache / ("current-" + fingerprint)
    if not fresh and state.is_file():
        directory = cache / "runs" / state.read_text().strip()
        return directory, json.loads((directory / "run.json").read_text())
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    directory = cache / "runs" / run_id
    directory.mkdir(parents=True)
    run = {**meta, "id": run_id, "points": [], "errors": {}, "complete": False}
    save(directory / "run.json", run)
    temp = state.with_suffix(".tmp")
    temp.write_text(run_id)
    temp.replace(state)
    return directory, run


def matrix(tools, sources, suite, available, rates, directory, run, scratch, streams=None):
    done = {p["id"] for p in run["points"]}
    total = len(sources) * len(available) * len(rates)
    for scene, source in sources.items():
        jobs = [
            (recipe, rate)
            for recipe in available
            for rate in rates
            if identifier(scene, recipe, rate) not in done
        ]
        if not jobs:
            continue
        ref10 = scratch / "reference10.y4m"
        ten_bit(tools.ffmpeg, source, ref10)
        for recipe, rate in jobs:
            point_id = identifier(scene, recipe, rate)
            print(f"[{len(run['points']) + 1}/{total}] {point_id}", flush=True)
            try:
                point, detail = measure(
                    tools, recipe, scene, rate, source, ref10, scratch, suite, run["repetitions"]
                )
                if run.get("comparison_profile") == "realtime":
                    point["paced"], detail["paced"] = paced_encode(
                        tools, recipe, source, suite, rate
                    )
                    if point["keyframes"] != list(range(0, suite.frames, 2 * suite.fps)):
                        raise ValueError("Real-time keyframes differ from the fixed GOP")
                checkpoint(directory, point, detail)
                if streams is not None:
                    (scratch / "scored.mkv").replace(streams / (point_id + ".mkv"))
                run["points"].append(point)
                run["errors"].pop(point_id, None)
            except (RuntimeError, ValueError) as error:
                run["errors"][point_id] = str(error).replace(str(scratch), "<scratch>")
                print(f"  failed: {run['errors'][point_id]}", flush=True)
            save(directory / "run.json", run)
    run["complete"] = len(run["points"]) == total and total > 0
    save(directory / "run.json", run)


def verify_alignment(tools, sample, scratch, suite=SMOKE):
    wrapped = scratch / "lossless.mkv"
    execute(
        [
            tools.ffmpeg,
            "-v",
            "error",
            "-y",
            "-i",
            str(sample),
            "-vf",
            BT709,
            "-c:v",
            "ffv1",
            str(wrapped),
        ]
    )
    ref10 = scratch / "sample10.y4m"
    ten_bit(tools.ffmpeg, sample, ref10)
    _, _, frames = score(tools, sample, ref10, wrapped, scratch, suite)
    for name, series in frames.items():
        if "psnr" in name and any(value is not None for value in series):
            raise ValueError(f"Lossless alignment check failed for {name}")
        if name.startswith("ssim_") and any(value != 1 for value in series):
            raise ValueError(f"Lossless alignment check failed for {name}")


def select_rates(preset_set, custom_rates):
    if custom_rates is None:
        return RTC_RATES if preset_set == "realtime" else RATES
    rates = tuple(custom_rates)
    if (
        preset_set != "realtime"
        or not 1 <= len(rates) <= 3
        or any(type(r) is not int or r not in RATES for r in rates)
        or tuple(sorted(set(rates))) != rates
    ):
        raise ValueError(
            "Real-time rates must be 1-3 distinct ascending targets from the standard ladder"
        )
    return rates


def suite_for(preset_set, smoke=False):
    if preset_set == TEN_BIT:
        return SMOKE_10BIT if smoke else FULL_10BIT
    return SMOKE if smoke else FULL


def profile_metadata(preset_set):
    if preset_set == TEN_BIT:
        return {"protocol": TEN_BIT_PROTOCOL, "comparison_profile": "offline"}
    if preset_set in COMPARISON_PROFILES:
        method = {"protocol": PROFILE_PROTOCOL, "comparison_profile": preset_set}
        if preset_set == "realtime":
            method["latency_contract"] = CONTRACT
        return method
    # Keep the exact identity of historical runs for checkpoint resume.
    return {"preset_set": preset_set} if preset_set != "baseline" else {}


def copy_verified(source, dest, expected):
    temp = dest.with_suffix(".tmp")
    shutil.copyfile(source, temp)
    if digest(temp) != expected:
        temp.unlink()
        raise ValueError(f"Archived evidence hash differs for {source.name}")
    temp.replace(dest)


def carry_points(cache, original, old, directory, run, keep_streams):
    if (old["protocol"], run["protocol"], run.get("comparison_profile")) != (
        "sdr1080-v3",
        "sdr1080-v4",
        "offline",
    ):
        raise ValueError("Only sdr1080-v3 measurements can seed the offline profile")
    keys = ("host", "tools", "suite", "references", "rates", "repetitions")
    # Runs archived before the logical CPU count was recorded remain reusable.
    current = {**run, "host": {k: v for k, v in run["host"].items() if k in old["host"]}}
    if any(old[key] != current[key] for key in keys):
        raise ValueError("Source measurements must match host, tools and measurement settings")
    recipes_by_id = {
        name: {k: v for k, v in record.items() if k != "reported"}
        for name, record in json.loads(json.dumps(run["encoders"])).items()
    }
    streams = cache / "streams"
    output = streams / directory.name
    if keep_streams:
        output.mkdir(parents=True, exist_ok=True)
    folder = directory / "traces"
    folder.mkdir(exist_ok=True)
    existing = {p["id"] for p in run["points"]}
    copied = 0
    for p in old["points"]:
        name = p["id"]
        encoder = p["encoder"]
        if name in existing or recipes_by_id.get(encoder) != old["encoders"][encoder]:
            continue
        video = streams / old["id"] / (name + ".mkv")
        if keep_streams and not video.is_file():
            continue
        trace = original / "traces" / (name + ".json.gz")
        if keep_streams:
            copy_verified(video, output / video.name, p["stream_sha256"])
        elif video.is_file() and digest(video) != p["stream_sha256"]:
            raise ValueError(f"Archived evidence hash differs for {video.name}")
        copy_verified(trace, folder / trace.name, p["trace_sha256"])
        run["points"].append({**p, "measurement_source_run": old["id"]})
        run["errors"].pop(name, None)
        save(directory / "run.json", run)
        copied += 1
    return copied


def benchmark(
    cache: Path,
    smoke=False,
    fresh=False,
    keep_streams=False,
    preset_set="offline",
    rtc_rates=None,
    *,
    reuse=None,
    encoders=(),
):
    if reuse is not None and (preset_set != "offline" or smoke or fresh):
        raise ValueError("Archived v3 measurements require a full, resumable offline run")
    rates = select_rates(preset_set, rtc_rates)
    selected = select_encoders(preset_set, encoders)
    suite = suite_for(preset_set, smoke)
    profile = "smoke" if smoke else "full"
    cache = cache.resolve()
    cache.mkdir(parents=True, exist_ok=True)
    tools = Tools.discover()
    scenes = ("mandelbrot",) if smoke else tuple(SEEDS)
    sources = {s: reference(cache / "references", s, suite) for s in scenes}
    with (
        FileLock(str(cache / "benchmark.lock"), timeout=0),
        tempfile.TemporaryDirectory(dir=cache) as temp,
    ):
        scratch = Path(temp)
        observed = {}
        available, skipped = probe(
            tools, next(iter(sources.values())), suite, scratch, preset_set, observed, selected
        )
        announce(available, skipped, selected)
        # Probe included an untimed encode on each backend.
        rates = (rates[0] if rtc_rates else 2,) if smoke else rates
        meta = {
            "schema": 1,
            "protocol": PROTOCOL,
            "profile": profile,
            "suite": asdict(suite),
            "host": host(),
            "tools": provenance(tools),
            "references": {s: reference_hashes(suite)[s] for s in scenes},
            "encoders": {r.id: asdict(r) for r in available},
            "unavailable": skipped,
            "rates": list(rates),
            "repetitions": 1 if smoke else 3,
        }
        if preset_set == "realtime":
            affinity = getattr(os, "sched_getaffinity", None)
            meta["host"]["cpu_affinity"] = sorted(affinity(0)) if affinity else None
        for name, record in observed.items():
            meta["encoders"][name].update(record)
        meta.update(profile_metadata(preset_set))
        directory, run = begin(cache, meta, fresh)
        if reuse is not None:
            original, old = reuse
            count = carry_points(cache, original, old, directory, run, keep_streams)
            print(f"Reused {count} archived points from {old['id']}", flush=True)
        if not smoke and not run["complete"]:
            small = suite_for(preset_set, smoke=True)
            sample = reference(cache / "references", "mandelbrot", small)
            verify_alignment(tools, sample, scratch, small)
        streams = cache / "streams" / run["id"] if keep_streams else None
        if streams is not None:
            streams.mkdir(parents=True, exist_ok=True)
        matrix(tools, sources, suite, available, rates, directory, run, scratch, streams)
        if not run["complete"]:
            raise ValueError(f"Run has failures. See {directory / 'run.json'}")
        finalize(directory, run)
        if not smoke:
            save(cache / "latest.json", {"id": run["id"]})
        print(directory / "run.json", flush=True)
        return directory
