"""FFmpeg recipes and observed device capabilities."""

import json
import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path

from .sources import Suite

BT709 = "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709"


def execute(args, *, cwd=None):
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, errors="replace")
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-2200:] or result.stdout.strip()[-2200:])
    return result


def binary(name: str) -> str:
    override = os.environ.get("CODEC_BENCH_" + name.upper())
    pinned = shutil.which("codec-bench-" + name) if os.name == "nt" else None
    path = shutil.which(override or pinned or name)
    if not path:
        raise ValueError(f"Missing {name}. Enter nix develop or run setup.ps1 first.")
    return path


@dataclass(frozen=True)
class Tools:
    ffmpeg: str
    ffprobe: str
    vmaf: str

    @classmethod
    def discover(cls):
        return cls(binary("ffmpeg"), binary("ffprobe"), binary("vmaf"))


def optional(*args: str) -> str:
    try:
        return execute(args).stdout.strip()
    except OSError, RuntimeError:
        return ""


def host():
    system = platform.system()
    cpu = platform.processor() or platform.machine()
    graphics = ""
    if system == "Linux":
        cpuinfo = Path("/proc/cpuinfo").read_text()
        model = re.search(r"^model name\s*:\s*(.*)", cpuinfo, re.MULTILINE)
        cpu = model[1] if model else cpu
        graphics = "\n".join(
            x
            for x in optional("lspci", "-nnk").splitlines()
            if any(k in x for k in ("VGA compatible", "Display controller", "3D controller"))
        )
    elif system == "Darwin":
        cpu = optional("sysctl", "-n", "machdep.cpu.brand_string") or cpu
        graphics = cpu + " / " + optional("sw_vers", "-buildVersion")
    elif system == "Windows":
        cpu = (
            optional(
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name",
            )
            or cpu
        )
        graphics = optional(
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_VideoController | "
            "ForEach-Object { $_.Name + ' / ' + $_.DriverVersion }",
        )
    nvidia = optional(
        "nvidia-smi", "--query-gpu=index,name,driver_version", "--format=csv,noheader"
    )
    info = {
        "os": system,
        "release": platform.release(),
        "arch": platform.machine(),
        "cpu": cpu,
        "logical_cpus": os.cpu_count(),
        "graphics": graphics,
        "nvidia": nvidia,
    }
    if system == "Linux":
        render_nodes = {}
        for node in amd_devices():
            pci = (Path("/sys/class/drm") / Path(node).name / "device").resolve().name
            label = optional("lspci", "-s", pci)
            if label:
                render_nodes[node] = label
        if render_nodes:
            info["render_nodes"] = render_nodes
    return info


@dataclass(frozen=True)
class Encoder:
    codec: str
    name: str
    preset: str
    options: tuple[str, ...]
    device: tuple[str, ...] = ()

    @property
    def id(self):
        return f"{self.name}-{self.preset}"

    def verify_probe(self, stderr: str):
        if self.name != "libsvtav1" or self.preset not in ("10", "rtc-10", "rtc-12"):
            return
        rtc = self.preset.startswith("rtc-")
        preset = self.preset.removeprefix("rtc-")
        structure = "low delay" if rtc else "random access"
        control = "CBR" if rtc else "VBR"
        if not (
            re.search(rf"pred struct\s*:\s*{preset} / [^/\n]+ / {structure}\b", stderr)
            and re.search(rf"target bitrate \(kbps\)\s*:\s*{control} / 2000\b", stderr)
        ):
            raise RuntimeError(f"SVT probe did not confirm preset {preset}, {structure}, {control}")

    def command(
        self,
        exe: str,
        source: Path,
        suite: Suite,
        rate: int,
        output: Path,
        probe=False,
        *,
        loglevel="error",
    ):
        conversion = BT709
        if self.name.endswith("_vaapi"):
            conversion += f",format={'p010' if suite.depth == 10 else 'nv12'},hwupload"
        return [
            exe,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            loglevel,
            "-y",
            *self.device,
            "-i",
            str(source),
            "-an",
            "-vf",
            conversion,
            "-c:v",
            self.name,
            *(
                opt.replace("{rate}M", f"{rate}M").replace("{initial_bits}", str(rate * 600_000))
                for opt in self.options
            ),
            "-b:v",
            f"{rate}M",
            "-g",
            str(2 * suite.fps),
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-color_range",
            "tv",
            "-frames:v",
            str(min(12, suite.frames) if probe else suite.frames),
            str(output),
        ]


def amd_devices():
    nodes = []
    for render in sorted(Path("/sys/class/drm").glob("renderD*")):
        vendor = render / "device/vendor"
        if vendor.is_file() and vendor.read_text().strip() == "0x1002":
            nodes.append("/dev/dri/" + render.name)
    return nodes


PRESET_SETS = ("all", "baseline", "supplemental")
COMPARISON_PROFILES = ("offline", "realtime")
PROFILE_PROTOCOL = "sdr1080-v4"
# The 10-bit suite is an Offline method with its own protocol, sources and recipes.
TEN_BIT = "offline-10bit"
TEN_BIT_PROTOCOL = "sdr1080-10bit-v1"
RTC_RATES = (2, 5, 8)


def realtime_recipes():
    vbv = ("-minrate", "{rate}M", "-maxrate", "{rate}M", "-bufsize", "{rate}M")
    common = ("-bf", "0", "-keyint_min", "60")
    for preset in ("fast", "medium"):
        yield Encoder(
            "h264",
            "libx264",
            "zerolatency-" + preset,
            (
                "-preset",
                preset,
                "-tune",
                "zerolatency",
                "-x264-params",
                "scenecut=0:nal-hrd=cbr:vbv-init=0.60:rc-lookahead=0:sync-lookahead=0",
                *common,
                *vbv,
            ),
        )
    for preset in ("10", "12"):
        yield Encoder(
            "av1",
            "libsvtav1",
            "rtc-" + preset,
            (
                "-preset",
                preset,
                "-svtav1-params",
                "rtc=1:pred-struct=1:lookahead=0:enable-tf=0:scd=0:rc=2:"
                "buf-sz=1000:buf-initial-sz=600:buf-optimal-sz=600",
                *common,
            ),
        )
    yield Encoder(
        "av1",
        "libaom-av1",
        "realtime-8",
        (
            "-usage",
            "realtime",
            "-cpu-used",
            "8",
            "-lag-in-frames",
            "0",
            "-auto-alt-ref",
            "0",
            "-rc_init_occupancy",
            "{initial_bits}",
            *common,
            *vbv,
        ),
    )


def ten_bit_recipes(amd_nodes, nvenc_gpu):
    pixels = ("-pix_fmt", "yuv420p10le")
    for codec, name, presets in (
        ("hevc", "libx265", ("fast", "medium", "slow", "veryslow")),
        ("av1", "libsvtav1", ("10", "8", "6", "4", "2")),
    ):
        for preset in presets:
            yield Encoder(codec, name, preset, ("-preset", preset, *pixels))
    yield Encoder("av1", "libaom-av1", "good-6", ("-usage", "good", "-cpu-used", "6", *pixels))
    for preset in ("faster", "fast", "medium"):
        # Without poc0idr, VVenC places its first intra frame at the end of the first GOP.
        # QPA is its default perceptual tuning.
        yield Encoder(
            "vvc",
            "libvvenc",
            preset,
            (
                "-preset",
                preset,
                "-qpa",
                "1",
                "-vvenc-params",
                "intraperiod=60:poc0idr=1",
                *pixels,
            ),
        )
    for recipe in baseline_recipes(amd_nodes, nvenc_gpu):
        if recipe.codec == "h264" or recipe.name.startswith("lib"):
            continue
        options = tuple("p010le" if option == "nv12" else option for option in recipe.options)
        if "-pix_fmt" not in options and not recipe.name.endswith("_vaapi"):
            options += ("-pix_fmt", "p010le")
        if recipe.codec == "hevc":
            options += ("-profile:v", "main10")
        yield replace(recipe, options=options)


def recipes(*, amd_nodes=None, nvenc_gpu=None, preset_set="all"):
    if preset_set == "realtime":
        yield from realtime_recipes()
        return
    if preset_set == TEN_BIT:
        yield from ten_bit_recipes(amd_nodes, nvenc_gpu)
        return
    if preset_set == "offline":
        yield from (
            e
            for e in recipes(amd_nodes=amd_nodes, nvenc_gpu=nvenc_gpu)
            if not e.preset.startswith(("rtc-", "realtime-"))
        )
        yield Encoder("av1", "libaom-av1", "good-6", ("-usage", "good", "-cpu-used", "6"))
        return
    if preset_set not in PRESET_SETS:
        raise ValueError(f"Unknown preset set: {preset_set}")
    if preset_set != "supplemental":
        yield from baseline_recipes(amd_nodes, nvenc_gpu)
    if preset_set != "baseline":
        for preset in ("10", "12"):
            yield Encoder(
                "av1",
                "libsvtav1",
                f"rtc-{preset}",
                (
                    "-preset",
                    preset,
                    "-svtav1-params",
                    "rtc=1:pred-struct=1:rc=2:buf-sz=1000:buf-initial-sz=600:buf-optimal-sz=600",
                ),
            )
        yield Encoder(
            "av1",
            "libaom-av1",
            "realtime-8",
            (
                "-usage",
                "realtime",
                "-cpu-used",
                "8",
                "-lag-in-frames",
                "0",
                "-minrate",
                "{rate}M",
                "-maxrate",
                "{rate}M",
                "-bufsize",
                "{rate}M",
            ),
        )
        for codec, name, presets in (
            ("h264", "libx264", ("fast", "veryslow")),
            ("hevc", "libx265", ("fast", "veryslow")),
            ("av1", "libsvtav1", ("10", "8", "2")),
        ):
            for preset in presets:
                yield Encoder(codec, name, preset, ("-preset", preset))


def baseline_recipes(amd_nodes, nvenc_gpu):
    if amd_nodes is None:
        amd_nodes = amd_devices()
    if nvenc_gpu is None:
        nvenc_gpu = os.environ.get("CODEC_BENCH_NVENC_GPU", "0")
    for codec, name, presets in (
        ("h264", "libx264", ("medium", "slow")),
        ("hevc", "libx265", ("medium", "slow")),
        ("av1", "libsvtav1", ("6", "4")),
    ):
        for preset in presets:
            yield Encoder(codec, name, preset, ("-preset", preset))
        yield Encoder(
            codec,
            codec + "_nvenc",
            "p6",
            (
                "-gpu",
                nvenc_gpu,
                "-preset",
                "p6",
                "-tune",
                "hq",
                "-rc",
                "vbr",
            ),
        )
        yield Encoder(
            codec,
            codec + "_qsv",
            "slow",
            ("-preset", "slow", "-pix_fmt", "nv12"),
            ("-init_hw_device", "qsv=qs:hw", "-filter_hw_device", "qs"),
        )
        yield Encoder(
            codec,
            codec + "_amf",
            "quality",
            ("-quality", "quality", "-rc", "vbr_peak", "-pix_fmt", "nv12"),
        )
        for node in amd_nodes:
            yield Encoder(
                codec,
                codec + "_vaapi",
                "vbr-" + Path(node).name,
                (
                    "-rc_mode",
                    "VBR",
                ),
                ("-vaapi_device", node),
            )
        if codec != "av1":
            yield Encoder(
                codec, codec + "_videotoolbox", "offline", ("-allow_sw", "0", "-realtime", "0")
            )


def verify_pixel_format(tool: str, path: Path, suite: Suite):
    """Reject encoders that silently reduce the bit depth."""
    args = ("-v", "error", "-select_streams", "v:0", "-show_entries", "stream=pix_fmt")
    actual = execute([tool, *args, "-of", "default=nk=1:nw=1", str(path)]).stdout.strip()
    if actual != suite.pixel_format:
        raise ValueError(f"Encoder produced {actual} instead of {suite.pixel_format}")


def displayed_size(stream):
    """Apply container cropping, as decoders do. AV1 hardware can code 1080 lines as 1082."""
    crop = {}
    for entry in stream.get("side_data_list", ()):
        if entry.get("side_data_type") == "Frame Cropping":
            crop = entry
    edges = {side: int(crop.get("crop_" + side, 0)) for side in ("left", "right", "top", "bottom")}
    return (
        stream["width"] - edges["left"] - edges["right"],
        stream["height"] - edges["top"] - edges["bottom"],
    )


def inspect_stream(tool: str, path: Path, suite: Suite, codec: str):
    args = [
        tool,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_streams",
        "-show_packets",
        "-show_frames",
        "-show_entries",
        "stream=width,height,pix_fmt,codec_name,color_range,color_space,color_transfer,color_primaries:stream_side_data:packet=size:frame=best_effort_timestamp_time,key_frame",
        "-of",
        "json",
        str(path),
    ]
    data = json.loads(execute(args).stdout)
    stream = data["streams"][0]
    expected = (
        suite.width,
        suite.height,
        suite.pixel_format,
        codec,
        "tv",
        "bt709",
        "bt709",
        "bt709",
    )
    keys = (
        "pix_fmt",
        "codec_name",
        "color_range",
        "color_space",
        "color_transfer",
        "color_primaries",
    )
    if (*displayed_size(stream), *(stream.get(k) for k in keys)) != expected:
        raise ValueError(f"Unexpected stream format: {stream}")
    records = data["packets_and_frames"]
    pts = [r for r in records if r["type"] == "frame"]
    if len(pts) != suite.frames or any(
        abs(float(r["best_effort_timestamp_time"]) - i / suite.fps) > 0.001
        for i, r in enumerate(pts)
    ):
        raise ValueError("Decoded frame count or presentation timestamps differ from the reference")
    keys = [i for i, r in enumerate(pts) if r["key_frame"]]
    if (
        not keys
        or keys[0]
        or max(b - a for a, b in zip(keys, [*keys[1:], suite.frames], strict=True)) > 2 * suite.fps
    ):
        raise ValueError(f"Unexpected keyframe spacing: {keys}")
    size = sum(int(r["size"]) for r in records if r["type"] == "packet")
    return size, keys
