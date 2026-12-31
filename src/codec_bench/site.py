"""Create a self-contained Pages artifact, including an integrity-checked Chart.js bundle."""

import base64
import hashlib
import io
import json
import re
import shutil
import ssl
import tarfile
import urllib.request
from pathlib import Path

from .analysis import comparisons, curve_library
from .encoders import COMPARISON_PROFILES
from .results import validate
from .runner import digest, save

ASSETS = Path(__file__).with_name("web")
CHART_URL = "https://registry.npmjs.org/chart.js/-/chart.js-4.6.3.tgz"
CHART_SHA = (
    "KbF9XJ3USE/eqhh5yNJh5fNIu/yDtVabYaNk2SueG86wpmN4XPAp+EAiOsTMQWdvnhUEDfvqd3RJuM37cWEKXg=="
)


def chart_assets(dest, cache):
    pkg = cache / "chart-4.6.3.tgz"
    cache.mkdir(parents=True, exist_ok=True)
    if not pkg.exists():
        trust = ssl.create_default_context()
        system_bundle = Path("/etc/ssl/certs/ca-bundle.crt")
        if not trust.get_ca_certs() and system_bundle.is_file():
            trust.load_verify_locations(cafile=str(system_bundle))
        with urllib.request.urlopen(CHART_URL, timeout=60, context=trust) as response:
            pkg.write_bytes(response.read())
    archive = pkg.read_bytes()
    if base64.b64encode(hashlib.sha512(archive).digest()).decode() != CHART_SHA:
        raise ValueError("Chart.js archive failed SHA-512 verification")
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for name, out in (("dist/chart.umd.js", "chart.js"), ("LICENSE.md", "chart-LICENSE.md")):
            source = tar.extractfile("package/" + name)
            if source is None:
                raise ValueError("Chart.js archive member missing")
            (dest / out).write_bytes(source.read())


def display_name(line):
    model = re.sub(r"^.*?controller(?: \[[0-9a-f]+\])?:\s*", "", line, flags=re.IGNORECASE)
    return model.split(" / ")[0]


def backend_device(host, recipe):
    kind = recipe["name"].rsplit("_", 1)[-1]
    if kind == "vaapi" and recipe["device"]:
        exact = host.get("render_nodes", {}).get(recipe["device"][-1])
        if exact:
            return display_name(exact)
    vendor = {
        "qsv": r"Intel",
        "vaapi": r"AMD|Radeon|Advanced Micro",
        "amf": r"AMD|Radeon|Advanced Micro",
    }.get(kind)
    if vendor:
        matches = [
            s for s in host.get("graphics", "").splitlines() if re.search(vendor, s, re.IGNORECASE)
        ]
        if len(matches) == 1:
            return display_name(matches[0])
    return f"{kind.upper()} on {host['cpu']}"


def device_label(host, recipe):
    cpu = host["cpu"]
    name = recipe["name"]
    if name.startswith("lib"):
        return cpu
    if name.endswith("_nvenc"):
        options = recipe["options"]
        selected = options[options.index("-gpu") + 1] if "-gpu" in options else "0"
        for line in host.get("nvidia", "").splitlines():
            parts = [part.strip() for part in line.split(",")]
            if len(parts) >= 2 and parts[0] == selected:
                return parts[1]
    if name.endswith("_videotoolbox") and cpu.startswith("Apple "):
        return cpu
    # An automatic backend may not identify its exact adapter on multi-GPU hosts.
    return backend_device(host, recipe)


def archived_curves(points):
    """Index curves whose entire rate ladder came from one archived session."""
    origins = {}
    for point in points:
        curve = point["scene"] + "/" + point["encoder"]
        origins.setdefault(curve, set()).add(point.get("measurement_source_run"))
    return {
        curve: next(iter(values))
        for curve, values in origins.items()
        if len(values) == 1 and None not in values
    }


def catalog_entry(run):
    host = run["host"]
    return {
        "id": run["id"],
        "protocol": run["protocol"],
        "cpu": host["cpu"],
        "profile": run["profile"],
        "comparison_profile": run.get("comparison_profile"),
        "archived_curves": archived_curves(run["points"]),
        "rates": run["rates"],
        "graphics": host.get("nvidia") or host.get("graphics", ""),
        "os": host.get("os", ""),
        "arch": host.get("arch", ""),
        "suite": run["suite"],
        "references": run["references"],
        "count": len(run["points"]),
        **({"scene_encoders": run["scene_encoders"]} if "scene_encoders" in run else {}),
        "encoders": {
            name: {"codec": recipe["codec"], "device": device_label(host, recipe)}
            for name, recipe in run["encoders"].items()
        },
    }


def render_explorer(dest):
    # Ship the DOM bindings with the matching controls, even across cached Pages deployments.
    page = dest / "index.html"
    html = page.read_text(encoding="utf-8")
    app = (dest / "app.js").read_text(encoding="utf-8")
    for name in ("catalog.mjs", "traces.mjs", "catalog.json"):
        url = f"./{name}"
        app = app.replace(f'"{url}"', f'"{url}?v={digest(dest / name)[:16]}"')
    module = '<script type="module" src="./app.js"></script>'
    page.write_text(
        html.replace(module, f'<script type="module">\n{app}</script>'), encoding="utf-8"
    )


def build(results, dest, cache):
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ASSETS, dest, dirs_exist_ok=True)
    chart_assets(dest, cache)
    catalog = []
    pilots = sorted((results.parent / "pilots").glob("*/run.json"), reverse=True)
    full = sorted(results.glob("*/run.json"), reverse=True)
    seen = set()
    for manifest in [*full, *pilots]:
        if manifest.parent.name in seen:
            continue
        run = validate(manifest.parent, pilot=manifest in pilots)
        seen.add(run["id"])
        target = dest / "runs" / run["id"]
        shutil.copytree(manifest.parent, target, dirs_exist_ok=True)
        if run.get("comparison_profile") not in COMPARISON_PROFILES:
            continue
        save(target / "comparisons.json", comparisons(run))
        (target / "curves.json").write_text(
            json.dumps(curve_library(run), separators=(",", ":"), allow_nan=False), encoding="utf-8"
        )
        catalog.append(catalog_entry(run))
    catalog.sort(key=lambda row: (row["profile"] == "full", row["id"]), reverse=True)
    save(dest / "catalog.json", catalog)
    render_explorer(dest)
    diagnostics = results.parent / "diagnostics" / "controls.json"
    if diagnostics.is_file():
        shutil.copyfile(diagnostics, dest / "controls.json")
