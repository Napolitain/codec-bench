"""Carry v2 points into v3 only when the exact originally timed stream is available."""

import argparse
import json
import shutil
import tempfile
from pathlib import Path

from filelock import FileLock

from codec_bench.encoders import Tools, host, inspect_stream
from codec_bench.metrics import fidelity, finite, worst_window
from codec_bench.results import read_detail, validate
from codec_bench.runner import (
    LEGACY_PROTOCOL,
    PROTOCOL,
    begin,
    checkpoint,
    digest,
    provenance,
    save,
)
from codec_bench.sources import FULL, reference


def rescore(tools, source, video, point, trace, scratch):
    if digest(video) != point["stream_sha256"]:
        raise ValueError(f"Original timed stream hash differs for {point['id']}")
    series, pooled = fidelity(tools, source, video, scratch, FULL.fps)
    for name, values in series.items():
        frames = [finite(v) for v in values]
        mean = finite(pooled[name])
        if not name.startswith("xpsnr_"):
            if frames != trace["frames"][name] or mean != point["metrics"][name]:
                raise ValueError(f"Unchanged metric {name} differs for {point['id']}")
            continue
        point["metrics"][name] = mean
        trace["frames"][name] = frames
        trace["worst"][name] = worst_window(values, FULL.fps, False)


def promote(cache, original):
    legacy = validate(original)
    tools = Tools.discover()
    if legacy["protocol"] != LEGACY_PROTOCOL or legacy["tools"] != provenance(tools):
        raise ValueError("Select a v2 bundle and its original toolchain")
    if legacy["host"] != host():
        raise ValueError("Resume this timing run on its original host")
    info = {k: v for k, v in legacy.items() if k not in ("id", "points", "errors", "complete")}
    info["protocol"] = PROTOCOL
    updated = 0
    with (
        FileLock(str(cache / "benchmark.lock"), timeout=0),
        tempfile.TemporaryDirectory(dir=cache) as temp,
    ):
        directory, run = begin(cache, info, False)
        existing = {p["id"] for p in run["points"]}
        references = {}
        dest = cache / "streams" / directory.name
        dest.mkdir(parents=True, exist_ok=True)
        for point in legacy["points"]:
            video = cache / "streams" / original.name / (point["id"] + ".mkv")
            if point["id"] in existing or not video.is_file():
                continue
            scene = point["scene"]
            if scene not in references:
                references[scene] = reference(cache / "references", scene, FULL)
            codec = legacy["encoders"][point["encoder"]]["codec"]
            if inspect_stream(tools.ffprobe, video, FULL, codec) != (
                point["bytes"],
                point["keyframes"],
            ):
                raise ValueError(f"Payload or keyframes differ for {point['id']}")
            trace = read_detail(original / "traces" / (point["id"] + ".json.gz"))
            rescore(tools, references[scene], video, point, trace, Path(temp))
            point["timing_source_run"] = legacy["id"]
            checkpoint(directory, point, trace)
            stage = dest / (video.name + ".tmp")
            shutil.copyfile(video, stage)
            stage.replace(dest / video.name)
            run["points"].append(point)
            run["errors"].pop(point["id"], None)
            save(directory / "run.json", run)
            updated += 1
        print(json.dumps({"v3_run": directory.name, "newly_rescored": updated}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("--cache", type=Path, default=Path(".codec-bench"))
    args = parser.parse_args()
    promote(args.cache.resolve(), args.original.resolve())
