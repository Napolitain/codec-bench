"""Record what the native encoders say about themselves: library version and settings."""

import re
from pathlib import Path

from .encoders import execute

# x265 logs a summary. Its complete option list is only in the stream, as an SEI message.
EMBEDDED = re.compile(rb"x265 \(build[\x20-\x7e]*options: [\x20-\x7e]+")
LIBRARY = re.compile(
    r"x265 \(build \d+\) - [^:\s]+"
    r"|SVT-AV1 Encoder Lib \S+"
    r"|libvvenc version: \S+"
    r"|264 - core \d+(?: r\d+)?(?: \w{7,})?"
    r"|Loaded Nvenc version \S+"
    r"|MFX session: implementation version is \d+\.\d+"
    r"|com\.apple\.videotoolbox\.\S+"
    r"|(?<=\[libaom-av1\] )v?\d+\.\d+\S*"
)
NATIVE = re.compile(r"(?:x265|vvenc) \[|Svt\[")
# FFmpeg logs these under the device, not the encoder. AMF's own trace shares its prefix and is
# unbounded, so only the session setup is kept.
SESSION = re.compile(
    r"\[QSV\] (?:Use Intel|Initialize MFX session)|\[AMF\] AMF initialisation succeeded"
)
# libaom prints its configuration as indented lines without a prefix.
AOM_VALUE = re.compile(r"\s+\w+:\s*-?\d+\s*$")
STATISTICS = re.compile(r"\] frame[ =]|\]: frame |Total Frames")


def executable(path: Path) -> Path:
    """Follow a Scoop launcher on Windows to the program it starts."""
    shim = path.with_suffix(".shim")
    if not shim.is_file():
        return path
    target = re.search(r'^path\s*=\s*"?([^"\r\n]+)', shim.read_text(encoding="utf-8"), re.MULTILINE)
    if not target or not Path(target[1].strip()).is_file():
        raise ValueError(f"Launcher {shim.name} does not name an installed program")
    return Path(target[1].strip())


def settings(name, log, stream=b""):
    """Keep the encoder's own lines up to its first per-frame statistic."""
    lines = []
    for raw in log.splitlines():
        line = re.sub(r" @ 0x[0-9a-fA-F]+", "", raw).rstrip()
        if STATISTICS.search(line):
            if lines:
                break
            continue
        own = line.startswith(f"[{name}] ") or NATIVE.match(line) or SESSION.match(line)
        if own or (name == "libaom-av1" and AOM_VALUE.match(line)):
            lines.append(line)
    if embedded := EMBEDDED.search(stream):
        lines.append(embedded[0].decode("ascii"))
    return lines


def report(tools, recipe, source, suite, directory):
    """Run the benchmark's 2 Mbps command on 12 frames with full encoder logging."""
    output = directory / "reported.mkv"
    log = execute(
        recipe.command(tools.ffmpeg, source, suite, 2, output, probe=True, loglevel="debug")
    ).stderr
    lines = settings(recipe.name, log, output.read_bytes())
    library = LIBRARY.search("\n".join(lines))
    return {
        "library": library[0] if library else "",
        "command": recipe.command("ffmpeg", Path("SOURCE"), suite, 2, Path("OUTPUT")),
        "settings": lines,
    }
