"""Score five fresh SVT-AV1 encodes at each of three Mandelbrot rate targets."""

import argparse
import json
import tempfile
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from filelock import FileLock

from codec_bench.encoders import Tools, execute, host, inspect_stream, recipes
from codec_bench.metrics import score, ten_bit
from codec_bench.results import check_detail
from codec_bench.runner import PROTOCOL, checkpoint, provenance, save, verify_alignment
from codec_bench.sources import FULL, GOLDEN, SEEDS, SMOKE, reference

TARGETS = (1, 3, 8)
REPETITIONS = 5
SCENE = "mandelbrot"


def observe(tools, recipe, source, ref10, scratch, output, repetition, rate):
    candidate = scratch / "candidate.mkv"
    command = recipe.command(tools.ffmpeg, source, FULL, rate, candidate)
    start = perf_counter()
    execute(command)
    encode_seconds = perf_counter() - start
    size, keyframes = inspect_stream(tools.ffprobe, candidate, FULL, recipe.codec)
    start = perf_counter()
    pooled, worst, frames = score(tools, source, ref10, candidate, scratch, FULL)
    score_seconds = perf_counter() - start
    detail = {"worst": worst, "frames": frames}
    check_detail(detail, FULL.frames, pooled)
    point = {
        "id": f"{rate}M-repeat-{repetition}",
        "repetition": repetition,
        "target_mbps": rate,
        "bytes": size,
        "achieved_mbps": size * 8 * FULL.fps / FULL.frames / 1_000_000,
        "keyframes": keyframes,
        "encode_seconds": encode_seconds,
        "score_seconds": score_seconds,
        "metrics": pooled,
    }
    checkpoint(output, point, detail)
    point["trace_bytes"] = (output / "traces" / (point["id"] + ".json.gz")).stat().st_size
    return point


def run(cache, output):
    tools = Tools.discover()
    recipe = next(r for r in recipes(amd_nodes=[]) if r.id == "libsvtav1-6")
    source = reference(cache / "references", SCENE, FULL)
    sample = reference(cache / "references", SCENE, SMOKE)
    with (
        FileLock(str(cache / "benchmark.lock"), timeout=0),
        tempfile.TemporaryDirectory(dir=cache) as temp,
    ):
        scratch = Path(temp)
        output.mkdir(parents=True, exist_ok=False)
        report = {
            "protocol": PROTOCOL,
            "started_utc": datetime.now(UTC).isoformat(),
            "suite": asdict(FULL),
            "scene": SCENE,
            "seed": SEEDS[SCENE],
            "reference_sha256": json.loads(GOLDEN.read_text())["full"][SCENE],
            "host": host(),
            "tools": provenance(tools),
            "encoder": asdict(recipe),
            "targets_mbps": TARGETS,
            "repetitions_per_target": REPETITIONS,
            "complete": False,
            "observations": [],
        }
        save(output / "study.json", report)
        verify_alignment(tools, sample, scratch)
        ref10 = scratch / "reference10.y4m"
        ten_bit(tools.ffmpeg, source, ref10)
        execute(recipe.command(tools.ffmpeg, source, FULL, 2, scratch / "probe.mkv", probe=True))
        for index in range(REPETITIONS):
            # Rotate which target goes first to distribute run-order effects.
            offset = index % len(TARGETS)
            for rate in TARGETS[offset:] + TARGETS[:offset]:
                point = observe(tools, recipe, source, ref10, scratch, output, index + 1, rate)
                report["observations"].append(point)
                save(output / "study.json", report)
                print(f"{point['id']}: {point['achieved_mbps']:.3f} Mbps", flush=True)
        report["complete"] = True
        save(output / "study.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for the report and frame traces")
    parser.add_argument("--cache", type=Path, default=Path(".codec-bench"))
    args = parser.parse_args()
    run(args.cache.resolve(), args.output.resolve())
