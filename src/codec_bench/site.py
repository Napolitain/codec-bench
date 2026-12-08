"""Create a self-contained Pages artifact, including an integrity-checked Chart.js bundle."""

import base64
import hashlib
import io
import shutil
import ssl
import struct
import tarfile
import urllib.request
import zlib
from pathlib import Path

import numpy as np

from .analysis import comparisons
from .results import validate
from .runner import save
from .sources import SEEDS, SMOKE, frames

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


def thumbnail(scene, dest):
    width, height = SMOKE.width, SMOKE.height
    raw = np.frombuffer(next(frames(scene, SMOKE)), dtype="u1").astype(float)
    y = (raw[: width * height].reshape(height, width) - 16) * 255 / 219
    u, v = (
        p.reshape(height // 2, width // 2).repeat(2, 0).repeat(2, 1) * 255 / 224
        for p in np.split(raw[width * height :] - 128, 2)
    )
    rgb = (
        np.stack([y + 1.5748 * v, y - 0.1873 * u - 0.4681 * v, y + 1.8556 * u], axis=2)
        .clip(0, 255)
        .astype("u1")
    )

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    header = struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0)
    pixels = b"".join(b"\0" + row.tobytes() for row in rgb)
    dest.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


def build(results, dest, cache):
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ASSETS, dest, dirs_exist_ok=True)
    chart_assets(dest, cache)
    for scene in SEEDS:
        thumbnail(scene, dest / (scene + ".png"))
    catalog = []
    pilots = sorted((results.parent / "pilots").glob("*/run.json"), reverse=True)
    full = sorted(results.glob("*/run.json"), reverse=True)
    for manifest in [*full, *pilots]:
        if any(item["id"] == manifest.parent.name for item in catalog):
            continue
        run = validate(manifest.parent, pilot=manifest in pilots)
        target = dest / "runs" / run["id"]
        shutil.copytree(manifest.parent, target, dirs_exist_ok=True)
        save(target / "comparisons.json", comparisons(run))
        catalog.append(
            {
                "id": run["id"],
                "cpu": run["host"]["cpu"],
                "profile": run["profile"],
                "graphics": run["host"]["nvidia"] or run["host"]["graphics"],
            }
        )
    save(dest / "catalog.json", catalog)
    diagnostics = results.parent / "diagnostics" / "controls.json"
    if diagnostics.is_file():
        shutil.copyfile(diagnostics, dest / "controls.json")
