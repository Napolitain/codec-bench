"""Entry points for collecting, inspecting and publishing a benchmark."""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from filelock import Timeout

from .control import control
from .diagnostics import diagnostics
from .encoders import (
    COMPARISON_PROFILES,
    PRESET_SETS,
    TEN_BIT,
    Tools,
    execute,
    inspect_stream,
    recipes,
)
from .metrics import frame_clock
from .results import read_detail, run_method, submit, validate
from .runner import benchmark, suite_for
from .site import build
from .sources import SEEDS, reference
from .status import status
from .traces import decode


def replay(cache, manifest, point_id, anchor):
    """Regenerate a synchronized local three-way comparison using recorded settings."""
    profile = json.loads(manifest.read_text(encoding="utf-8"))["profile"]
    run = validate(manifest.parent, pilot=profile == "pilot")
    point = next((p for p in run["points"] if p["id"] == point_id), None)
    if not point or anchor not in run["encoders"]:
        raise ValueError("Select a measured point and software baseline from run.json")
    tools = Tools.discover()
    method = run_method(run)
    suite = suite_for(method)
    source = reference(cache / "references", point["scene"], suite)
    dest = cache / f"{point_id}-vs-{anchor}.mkv"
    with tempfile.TemporaryDirectory(dir=cache) as work:
        args = [tools.ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(source)]
        for label in (anchor, point["encoder"]):
            # Execute only this host's built-in recipes, never commands read from a result file.

            matched = next(
                (r for r in recipes(preset_set=method) if r.id == label),
                None,
            )
            if not matched:
                raise ValueError(f"Encoder unavailable on this host: {label}")
            path = Path(work) / (label + ".mkv")
            execute(matched.command(tools.ffmpeg, source, suite, point["target_mbps"], path))
            inspect_stream(tools.ffprobe, path, suite, matched.codec)
            args.extend(["-i", str(path)])
        graph = ";".join(f"[{i}:v]{frame_clock(suite.fps)}[v{i}]" for i in range(3))
        graph += ";[v0][v1][v2]hstack=inputs=3"
        execute([*args, "-filter_complex", graph, "-c:v", "ffv1", str(dest)])
    print(f"{dest} (left to right: reference, {anchor}, {point['encoder']})")


def parser():
    p = argparse.ArgumentParser(prog="codec-bench", description=__doc__)
    p.add_argument(
        "--cache", type=Path, default=Path(os.environ.get("CODEC_BENCH_CACHE", ".codec-bench"))
    )
    sub = p.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate", help="Generate and verify canonical Y4M references")
    gen.add_argument("--smoke", action="store_true")
    gen.add_argument("--ten-bit", action="store_const", const=TEN_BIT, help="Use the 10-bit suite")
    run = sub.add_parser("run", help="Probe encoders, measure and checkpoint each completed point")
    run.add_argument("--smoke", action="store_true")
    method = run.add_mutually_exclusive_group()
    method.add_argument(
        "--comparison-profile",
        choices=COMPARISON_PROFILES,
        help="Offline quality/throughput (default) or a paced real-time comparison",
    )
    method.add_argument(
        "--ten-bit",
        action="store_const",
        const=TEN_BIT,
        help="Offline comparison on the 10-bit suite, including VVC",
    )
    run.add_argument(
        "--rtc-rates",
        type=int,
        nargs="+",
        metavar="MBPS",
        help="Select 1-3 ascending real-time targets (default 2 5 8 Mbps)",
    )
    method.add_argument(
        "--preset-set",
        choices=PRESET_SETS,
        help=argparse.SUPPRESS,
    )
    run.add_argument(
        "--keep-streams",
        action="store_true",
        help="Keep scored video files locally for repeatable analysis",
    )
    run.add_argument(
        "--encoders",
        nargs="+",
        default=(),
        metavar="PATTERN",
        help="Measure only matching encoders, e.g. 'libx264-*' '*_videotoolbox-*'",
    )
    run.add_argument("--fresh", action="store_true", help="Start a new independent run")
    run.add_argument(
        "--reuse-offline",
        type=Path,
        metavar="V3_RUN",
        help="Fill an offline run from verified v3 evidence and measure the missing points",
    )
    sub.add_parser("status", help="Show published encoders and gaps for this machine")
    sub.add_parser("check", help="Compare an x264 control encode with a published run")
    pub = sub.add_parser("submit", help="Open a GitHub results pull request")
    pub.add_argument("directory", nargs="?", type=Path)
    check = sub.add_parser("validate", help="Validate public measurement bundles")
    check.add_argument("directory", nargs="*", type=Path)
    trace = sub.add_parser("trace", help="Print a frame trace file as JSON")
    trace.add_argument("file", type=Path)
    site = sub.add_parser("site", help="Build the static Pages artifact")
    site.add_argument("--results", type=Path, default=Path("results"))
    site.add_argument("--output", type=Path, default=Path("_site"))
    diag = sub.add_parser("diagnose", help="Measure known distortions")
    diag.add_argument("--cvvdp", help="Path to the optional ColorVideoVDP executable")
    compare = sub.add_parser(
        "replay", help="Regenerate synchronized reference, baseline and candidate"
    )
    compare.add_argument("manifest", type=Path)
    compare.add_argument("point_id")
    compare.add_argument("anchor")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    cache = args.cache.resolve()
    try:
        dispatch(args, cache)
    except (OSError, ValueError, RuntimeError, KeyError, Timeout) as error:
        print(f"codec-bench: {error}", file=sys.stderr)
        return 1
    return 0


def generate(cache, smoke, method):
    for scene in SEEDS:
        print(reference(cache / "references", scene, suite_for(method, smoke)))


def check_bundles(directories):
    for item in directories or sorted(Path("results").glob("*/run.json")):
        validate(item if item.is_dir() else item.parent)


def show_trace(path):
    packed = path.name.endswith(".pb.gz")
    print(json.dumps(decode(path.read_bytes()) if packed else read_detail(path)))


def inspect(args):
    if args.command == "trace":
        show_trace(args.file)
    else:
        check_bundles(args.directory)


def collect(args, cache):
    benchmark(
        cache,
        args.smoke,
        args.fresh,
        args.keep_streams,
        args.ten_bit or args.comparison_profile or args.preset_set or "offline",
        args.rtc_rates,
        reuse=(args.reuse_offline, validate(args.reuse_offline)) if args.reuse_offline else None,
        encoders=args.encoders,
    )


def dispatch(args, cache):
    match args.command:
        case "generate":
            generate(cache, args.smoke, args.ten_bit)
        case "run":
            collect(args, cache)
        case "status":
            status(Path())
        case "check":
            control(cache, Path("results"))
        case "submit":
            directory = (
                args.directory
                or cache / "runs" / json.loads((cache / "latest.json").read_text())["id"]
            )
            print(submit(directory))
        case "validate" | "trace":
            inspect(args)
        case "site":
            build(args.results, args.output, cache)
        case "diagnose":
            diagnostics(cache, str(Path(args.cvvdp).resolve()) if args.cvvdp else None)
        case "replay":
            replay(cache, args.manifest, args.point_id, args.anchor)
