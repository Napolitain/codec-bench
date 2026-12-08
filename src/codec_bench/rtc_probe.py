"""Read the settings the native encoders report during the 2 Mbps real-time probe."""

import re


def expected_settings(recipe):
    if recipe.name == "libx264":
        return {
            "bframes": "0",
            "rc_lookahead": "0",
            "rc": "cbr",
            "bitrate": "2000",
            "vbv_bufsize": "2000",
            "vbv_maxrate": "2000",
            "nal_hrd": "cbr",
            "keyint": "60",
            "scenecut": "0",
        }
    if recipe.name == "libsvtav1":
        return {
            "preset": recipe.preset.removeprefix("rtc-"),
            "prediction": "low delay",
            "rate_control": "CBR",
            "target_kbps": "2000",
            "gop": "60",
        }
    # libaom's aom_rc_mode CBR and AOM_USAGE_REALTIME both have value 1.
    return {
        "g_usage": "1",
        "g_lag_in_frames": "0",
        "rc_end_usage": "1",
        "rc_target_bitrate": "2000",
        "rc_buf_sz": "1000",
        "rc_buf_initial_sz": "600",
        "kf_max_dist": "60",
        "AOME_SET_CPUUSED": "8",
        "AOME_SET_ENABLEAUTOALTREF": "0",
    }


def validate_settings(recipe, settings):
    if not isinstance(settings, dict) or not expected_settings(recipe).items() <= settings.items():
        raise ValueError(f"Probe did not confirm real-time settings for {recipe.id}")


def svt_settings(log):
    settings = {}
    searches = (
        (r"pred struct\s*:\s*(\d+) / [^/\n]+ / (low delay)", ("preset", "prediction")),
        (r"target bitrate \(kbps\)\s*:\s*(\w+) / (\d+)", ("rate_control", "target_kbps")),
        (r"key-frame type\s*:\s*(\d+) /", ("gop",)),
        (r"Level of Parallelism:\s*(\d+)", ("parallelism",)),
    )
    for pattern, keys in searches:
        if match := re.search(pattern, log):
            settings.update(zip(keys, match.groups(), strict=True))
    return settings


def observed_settings(recipe, log):
    if re.search(
        r"error (?:parsing|setting)|unknown parameter|has not been used for any stream",
        log,
        re.IGNORECASE,
    ):
        raise ValueError(f"Encoder rejected a real-time option for {recipe.id}")
    if recipe.name == "libsvtav1":
        settings = svt_settings(log)
    elif recipe.name == "libx264":
        line = next(
            (
                line.partition("options: ")[2]
                for line in log.splitlines()
                if "options: " in line and "bframes=" in line
            ),
            "",
        )
        settings = dict(re.findall(r"(\w+)=([^ ]+)", line))
    else:
        # FFmpeg prints both defaults and final configuration; later values win.
        settings = dict(re.findall(r"(\w+):\s+(\d+)\s*$", log, re.MULTILINE))
    fields = expected_settings(recipe).keys() | {
        "threads",
        "keyint_min",
        "parallelism",
        "g_threads",
        "rc_buf_optimal_sz",
    }
    result = {k: v for k, v in settings.items() if k in fields}
    validate_settings(recipe, result)
    return result
