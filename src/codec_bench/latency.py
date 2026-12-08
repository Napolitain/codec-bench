"""Paced delivery of canonical Y4M frames to FFmpeg, matched to flushed packet PTS."""

import math
import os
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from statistics import median

NS = 1_000_000_000
CONTRACT = {
    "input": "Canonical Y4M on stdin, one frame per scheduled source interval",
    "output": "Flushed FFmpeg framecrc packet record on stdout, matched by PTS",
    "clock": "monotonic nanoseconds relative to process launch",
    "deadline": "one frame interval after scheduled input release",
    "gop_frames": 60,
    "lookahead_frames": 0,
    "reordering_frames": 0,
    "rate_control": "CBR target, 1000 ms buffer, 600 ms initial occupancy",
    "threads": "encoder default; inherited host affinity",
}


def feed_frames(pipe, source, suite, start):
    submitted = []
    size = suite.width * suite.height * 3 // 2
    with pipe, source.open("rb") as reference:
        header = reference.readline(256)
        if header != suite.header:
            raise ValueError("Unexpected paced source header")
        pipe.write(header)
        for index in range(suite.frames):
            marker = reference.read(6)
            frame = reference.read(size)
            if marker != b"FRAME\n" or len(frame) != size:
                raise ValueError("Incomplete paced source frame")
            remaining = start + index * NS // suite.fps - time.perf_counter_ns()
            if remaining > 0:
                time.sleep(remaining / NS)
            submitted.append(time.perf_counter_ns() - start)
            pipe.write(marker)
            pipe.write(frame)
            pipe.flush()
    return submitted


def read_packets(pipe, suite, start):
    ready, sizes = [], []
    clock_ok = False
    for line in pipe:
        now = time.perf_counter_ns() - start
        if line.startswith(b"#tb 0:"):
            clock_ok = line.split(b":", 1)[1].strip() == f"1/{suite.fps}".encode()
        elif not line.startswith(b"#"):
            fields = line.split(b",")
            stream, dts, pts, duration, size = map(int, fields[:5])
            if not clock_ok or (stream, dts, pts, duration) != (0, len(ready), len(ready), 1):
                raise ValueError("Unexpected, missing or reordered paced packet timestamp")
            ready.append(now)
            sizes.append(size)
    return ready, sizes


def summary(trace, suite, rate):
    submitted = trace["submitted_ns"]
    ready = trace["packet_ns"]
    sizes = trace["packet_bytes"]
    frames = suite.frames
    if any(len(series) != frames for series in (submitted, ready, sizes)):
        raise ValueError("Missing paced frame evidence")
    if any(type(v) is not int or v < 0 for series in (submitted, ready, sizes) for v in series):
        raise ValueError("Invalid paced frame evidence")
    releases = [i * NS // suite.fps for i in range(frames)]
    if (
        submitted != sorted(submitted)
        or ready != sorted(ready)
        or ready[-1] <= ready[0]
        or min(sizes) <= 0
        or any(not r <= s <= p for r, s, p in zip(releases, submitted, ready, strict=True))
    ):
        raise ValueError("Invalid paced frame timestamps or sizes")
    cpu = trace["child_cpu_seconds"]
    if cpu is not None and (type(cpu) not in (float, int) or not math.isfinite(cpu) or cpu < 0):
        raise ValueError("Invalid paced CPU time")
    delays = sorted((p - s) / 1e6 for s, p in zip(submitted, ready, strict=True))
    mbps = sum(sizes) * 8 * suite.fps / frames / 1e6
    return {
        "first_frame_ms": (ready[0] - submitted[0]) / 1e6,
        "startup_ms": ready[0] / 1e6,
        "median_ms": median(delays),
        "median_input_late_ms": median(
            (s - r) / 1e6 for s, r in zip(submitted, releases, strict=True)
        ),
        "p95_ms": delays[math.ceil(0.95 * frames) - 1],
        "p99_ms": delays[math.ceil(0.99 * frames) - 1],
        "delivered_fps": (frames - 1) * NS / (ready[-1] - ready[0]),
        "deadline_misses": sum(p * suite.fps > (i + 1) * NS for i, p in enumerate(ready)),
        "peak_backlog_frames": max(
            min(frames, p * suite.fps // NS + 1) - i for i, p in enumerate(ready)
        ),
        "mbps": mbps,
        "target_error_pct": 100 * (mbps / rate - 1),
        "cpu_ms_per_frame": None if cpu is None else cpu * 1000 / frames,
    }


def paced_encode(tools, recipe, source, suite, rate):
    # Both passes use the same recipe and color conversion. Change only I/O and pacing.
    args = recipe.command(tools.ffmpeg, source, suite, rate, source)
    index = args.index("-i")
    args[index : index + 2] = [
        "-f",
        "yuv4mpegpipe",
        "-probesize",
        "32",
        "-analyzeduration",
        "0",
        "-i",
        "pipe:0",
    ]
    args[-1:] = ["-flush_packets", "1", "-f", "framecrc", "pipe:1"]
    before = os.times()
    with tempfile.TemporaryFile() as errors, ThreadPoolExecutor(1) as writer:
        start = time.perf_counter_ns()
        with subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors
        ) as proc:
            assert proc.stdin is not None and proc.stdout is not None
            sent = writer.submit(feed_frames, proc.stdin, source, suite, start)
            try:
                ready, sizes = read_packets(proc.stdout, suite, start)
            except BaseException:
                proc.kill()
                raise
            if proc.wait():
                errors.seek(0)
                raise RuntimeError(
                    "Paced encode failed: " + errors.read().decode(errors="replace")[-1500:]
                )
            submitted = sent.result()
    after = os.times()
    cpu = (after.children_user - before.children_user) + (
        after.children_system - before.children_system
    )
    trace = {
        "submitted_ns": submitted,
        "packet_ns": ready,
        "packet_bytes": sizes,
        "child_cpu_seconds": cpu if os.name == "posix" else None,
    }
    return summary(trace, suite, rate), trace
