"""Publish a complete set of curves from a running measurement bundle."""

import argparse
import json
import shutil
import tempfile
from collections import defaultdict
from pathlib import Path

from codec_bench.results import RUN_ID, validate
from codec_bench.runner import save


def completed_curves(run):
    rates = defaultdict(list)
    for point in run["points"]:
        rates[point["scene"], point["encoder"]].append(point["target_mbps"])
    return {
        scene: names
        for scene in run["references"]
        if (names := [e for e in run["encoders"] if sorted(rates[scene, e]) == run["rates"]])
    }


def extract(source, output, scene=None, encoders=()):
    run = json.loads((source / "run.json").read_text())
    if run["profile"] != "full" or not RUN_ID.fullmatch(run["id"]):
        raise ValueError("Select a canonical full run")
    layout = {scene: list(encoders)} if scene else completed_curves(run)
    selected = {(s, encoder) for s, names in layout.items() for encoder in names}
    points = [p for p in run["points"] if (p["scene"], p["encoder"]) in selected]
    run.update(
        profile="pilot",
        complete=True,
        errors={},
        points=points,
        references={s: run["references"][s] for s in layout},
        encoders={e: run["encoders"][e] for names in layout.values() for e in names},
        scene_encoders=layout,
    )
    output.mkdir(parents=True, exist_ok=True)
    dest = output / run["id"]
    with tempfile.TemporaryDirectory(dir=output) as temp:
        pilot = Path(temp) / run["id"]
        (pilot / "traces").mkdir(parents=True)
        save(pilot / "run.json", run)
        for p in points:
            name = p["id"] + ".json.gz"
            shutil.copyfile(source / "traces" / name, pilot / "traces" / name)
        validate(pilot, pilot=True)
        pilot.rename(dest)
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("scene", nargs="?")
    parser.add_argument("encoders", nargs="*")
    parser.add_argument("--output", type=Path, default=Path("pilots"))
    args = parser.parse_args()
    print(extract(args.source, args.output, args.scene, args.encoders))
