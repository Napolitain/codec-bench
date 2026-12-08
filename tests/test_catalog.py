import json
import shutil
import subprocess
from pathlib import Path

import pytest

from codec_bench import analysis, site


def test_reported_device_for_each_backend():
    host = {
        "cpu": "Intel Core i7",
        "nvidia": "0, NVIDIA RTX 4060, 620\n1, NVIDIA RTX 4070 SUPER, 620",
        "graphics": "Intel Arc A770 / 32.0\nAMD Radeon RX 7900 XT / 32.0",
        "render_nodes": {
            "/dev/dri/renderD129": "03:00.0 VGA compatible controller: AMD Radeon RX 7600"
        },
    }
    for name, options, device, expected in [
        ("libx264", [], [], "Intel Core i7"),
        ("hevc_nvenc", ["-gpu", "1"], [], "NVIDIA RTX 4070 SUPER"),
        ("av1_qsv", [], [], "Intel Arc A770"),
        ("av1_amf", [], [], "AMD Radeon RX 7900 XT"),
        ("av1_vaapi", [], ["-vaapi_device", "/dev/dri/renderD129"], "AMD Radeon RX 7600"),
    ]:
        assert (
            site.device_label(host, {"name": name, "options": options, "device": device})
            == expected
        )
    assert (
        site.device_label({"cpu": "Apple M4 Pro"}, {"name": "hevc_videotoolbox"}) == "Apple M4 Pro"
    )
    host["graphics"] += "\nIntel UHD Graphics / 32.0"
    assert site.device_label(host, {"name": "hevc_qsv"}) == "QSV on Intel Core i7"


def test_browser_catalog_and_arbitrary_bd_rate_against_scipy():
    node = shutil.which("node")
    if not node:
        pytest.skip("Browser comparison tests require Node.js from the Nix development shell")
    # Different codec, sample positions and rates ensure the antiderivatives are
    # evaluated inside segments. Swapping direction also changes the denominator.
    raw = {
        "x264": [(1, 14), (3, 44), (7, 70), (12, 86), (17, 100)],
        "nvenc-av1": [(2, 31), (3, 50), (5, 69), (9, 78), (13, 91)],
        "reversal": [(1, 20), (2, 50), (3, 30), (4, 75)],
    }
    run = {"points": []}
    metric_values = {"psnr_y": 1, "vmaf_v1": 1, "ssim_all": 0.01}
    for encoder, points in raw.items():
        for rate, quality in points:
            run["points"].append(
                {
                    "scene": "terrain",
                    "encoder": encoder,
                    "bytes": rate * 100_000,
                    "metrics": {k: quality * factor for k, factor in metric_values.items()},
                }
            )
    library = analysis.curve_library(run)
    cases = []
    for baseline, left in raw.items():
        for candidate, right in raw.items():
            for metric, scale in metric_values.items():
                expected = analysis.bd_rate(
                    [(r * 100_000, q * scale) for r, q in left],
                    [(r * 100_000, q * scale) for r, q in right],
                    analysis.ceiling_for(metric),
                )
                cases.append(
                    [
                        library["terrain/" + baseline][metric],
                        library["terrain/" + candidate][metric],
                        expected,
                    ]
                )
    script = Path(__file__).with_name("catalog.mjs")
    subprocess.run([node, str(script)], input=json.dumps(cases), text=True, check=True)
