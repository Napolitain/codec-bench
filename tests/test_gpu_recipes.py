"""Intel Quick Sync (QSV) and AMD AMF checks that need no GPU."""

import json
import re
import shutil
from dataclasses import asdict
from functools import cache
from pathlib import Path

import pytest

from codec_bench import encoders, results, sources

QSV_DEVICE = ("-init_hw_device", "qsv=qs:hw", "-filter_hw_device", "qs")
QSV = ("-preset", "slow", "-pix_fmt")
AMF = ("-quality", "quality", "-rc", "vbr_peak", "-pix_fmt")
MAIN10 = ("-profile:v", "main10")
EXPECTED = {
    "offline": {
        "h264_qsv-slow": (*QSV, "nv12"),
        "hevc_qsv-slow": (*QSV, "nv12"),
        "av1_qsv-slow": (*QSV, "nv12"),
        "h264_amf-quality": (*AMF, "nv12"),
        "hevc_amf-quality": (*AMF, "nv12"),
        "av1_amf-quality": (*AMF, "nv12"),
    },
    encoders.TEN_BIT: {
        "hevc_qsv-slow": (*QSV, "p010le", *MAIN10),
        "av1_qsv-slow": (*QSV, "p010le"),
        "hevc_amf-quality": (*AMF, "p010le", *MAIN10),
        "av1_amf-quality": (*AMF, "p010le"),
    },
}
CASES = [(preset_set, name) for preset_set, names in EXPECTED.items() for name in names]


def gpu_recipes(preset_set):
    return {
        r.id: r
        for r in encoders.recipes(amd_nodes=[], nvenc_gpu="0", preset_set=preset_set)
        if r.name.endswith(("_qsv", "_amf"))
    }


@pytest.mark.parametrize("preset_set", EXPECTED)
def test_recipe_settings(preset_set):
    recipes = gpu_recipes(preset_set)
    assert {name: r.options for name, r in recipes.items()} == EXPECTED[preset_set]
    for recipe in recipes.values():
        assert recipe.device == (QSV_DEVICE if recipe.name.endswith("_qsv") else ())
        args = recipe.command("ffmpeg", Path("ref"), sources.FULL, 3, Path("out"))
        # FFmpeg creates the device while reading global options, before it opens the input.
        assert all(args.index(option) < args.index("-i") for option in recipe.device)
        assert args[args.index("-g") + 1] == "60" and args[args.index("-b:v") + 1] == "3M"
        # A peak equal to the target would select constant bitrate in both wrappers.
        assert "-maxrate" not in args


@pytest.mark.parametrize(("preset_set", "name"), CASES)
def test_published_recipe_is_accepted_and_changes_are_rejected(preset_set, name):
    record = json.loads(json.dumps(asdict(gpu_recipes(preset_set)[name])))
    results.check_encoder(name, record, preset_set)
    for field, value in (("options", [*record["options"], "-bf", "0"]), ("device", ["-x"])):
        with pytest.raises(ValueError, match="differ from the protocol"):
            results.check_encoder(name, {**record, field: value}, preset_set)


@cache
def encoder_help(ffmpeg, name):
    return encoders.execute([ffmpeg, "-hide_banner", "-h", "encoder=" + name]).stdout


def choices(text, option):
    """Return the named values FFmpeg lists below an option."""
    block = re.search(rf"^  {re.escape(option)} +<.*\n((?:     .*\n)*)", text, re.MULTILINE)
    assert block, f"FFmpeg does not list {option}"
    return {line.split()[0] for line in block[1].splitlines()}


@pytest.mark.parametrize(("preset_set", "name"), CASES)
def test_ffmpeg_build_supports_the_recipe(preset_set, name):
    """FFmpeg describes its encoders even where the GPU or its driver is absent."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is not installed")
    recipe = gpu_recipes(preset_set)[name]
    text = encoder_help(ffmpeg, recipe.name)
    if "Supported pixel formats" not in text:
        pytest.skip(f"This FFmpeg build lacks {recipe.name}")
    formats = re.search(r"Supported pixel formats: (.*)", text)
    assert formats
    for option, value in zip(recipe.options[::2], recipe.options[1::2], strict=True):
        if option == "-pix_fmt":
            assert value in formats[1].split()
        else:
            assert value in choices(text, option.removesuffix(":v"))
