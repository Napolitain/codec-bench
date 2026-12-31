import copy
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from codec_bench import control
from codec_bench.sources import SEEDS

RESULTS = Path(__file__).parents[1] / "results"
PUBLISHED = {
    p["id"]: p
    for p in json.loads((RESULTS / control.RUN / "run.json").read_text(encoding="utf-8"))["points"]
}


def stub_measurements(monkeypatch, change=lambda point: None):
    def measure(_tools, recipe, scene, rate, *_):
        point = copy.deepcopy(PUBLISHED[f"{scene}_{recipe.id}_{rate}M"])
        change(point)
        return point, {}

    monkeypatch.setattr(control, "measure", measure)
    for name in ("Tools", "reference", "ten_bit"):
        monkeypatch.setattr(control, name, Mock())


def test_control_accepts_the_published_measurements(tmp_path, monkeypatch, capsys):
    stub_measurements(monkeypatch)
    control.control(tmp_path / "cache", RESULTS)
    output = capsys.readouterr().out
    assert output.count("ok ") == len(SEEDS)
    assert "i7-14700K" in output


@pytest.mark.parametrize(
    ("name", "value"),
    [("bytes", 1.009), ("vmaf_v1", 0.2), ("psnr_y", 0.3), ("ssim_all", 0.001), ("cambi", 0.02)],
)
def test_control_rejects_one_differing_scene(tmp_path, monkeypatch, capsys, name, value):
    def change(point):
        if point["scene"] != "terrain":
            return
        if name == "bytes":
            point["bytes"] = round(point["bytes"] * value)
        else:
            point["metrics"][name] += value

    stub_measurements(monkeypatch, change)
    with pytest.raises(ValueError, match="Control encode differs"):
        control.control(tmp_path, RESULTS)
    output = capsys.readouterr().out
    assert output.count("FAIL") == 1
    assert f"{name} differs by" in output


@pytest.mark.parametrize(
    ("measured", "published", "expected"),
    [(None, None, 0), (None, 60.0, float("inf")), (60.0, None, float("inf")), (59.5, 60.0, 0.5)],
)
def test_perfect_scores_only_match_perfect_scores(measured, published, expected):
    assert control.gap(measured, published) == expected
