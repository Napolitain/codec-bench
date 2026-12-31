"""Show which encoder curves are published for this and other machines."""

import json
from pathlib import Path

from .encoders import COMPARISON_PROFILES, TEN_BIT, TEN_BIT_PROTOCOL, host, recipes
from .sources import SEEDS

MACHINE = ("cpu", "os", "arch")


def machine(info):
    return tuple(info.get(key, "") for key in MACHINE)


def published(root: Path):
    """Map each machine and profile to its encoders and their published scenes."""
    found = {}
    for folder in ("results", "pilots"):
        for manifest in sorted((root / folder).glob("*/run.json")):
            run = json.loads(manifest.read_text(encoding="utf-8"))
            profile = run.get("comparison_profile")
            if profile not in COMPARISON_PROFILES:
                continue
            if run["protocol"] == TEN_BIT_PROTOCOL:
                profile = TEN_BIT
            curves = found.setdefault((machine(run["host"]), profile), {})
            for point in run["points"]:
                curves.setdefault(point["encoder"], set()).add(point["scene"])
    return found


def status(root: Path):
    found = published(root)
    print("Published machines")
    for (device, profile), curves in sorted(found.items()):
        print(f"  {' / '.join(device)}, {profile}: {len(curves)} encoders")
    here = machine(host())
    print(f"This machine: {' / '.join(here)}")
    for profile in (*COMPARISON_PROFILES, TEN_BIT):
        curves = found.get((here, profile), {})
        print(f"  {profile}")
        for recipe in recipes(preset_set=profile):
            scenes = curves.get(recipe.id, set())
            state = "published" if scenes == set(SEEDS) else f"{len(scenes)}/{len(SEEDS)} scenes"
            print(f"    {recipe.id:32} {state if scenes else 'not published'}")
