# Codec Bench

Compare hardware and software video encoders against identical lossless samples. Explore PSNR, SSIM, VMAF and other quality measurements at the bitrate each encoder actually produced. Inspect individual frames, timing repetitions, encoder settings and the source of every published point.

**[Open the encoder comparisons](https://napolitain.github.io/codec-bench/)**

## Run the benchmark

Clone this repository. On Linux (x86-64 or ARM64) or Apple Silicon, enter `nix develop` with Nix flakes enabled. On x64 Windows, run `.\setup.ps1` in PowerShell as your normal user. The Windows setup installs checksummed FFmpeg and VMAF builds through Scoop under project-specific names and runs a smoke test. Both environments use Python 3.15 and the committed uv lock.

```sh
uv run codec-bench generate
uv run codec-bench run
uv run codec-bench submit
```

`run` generates missing references and automatically resumes its last matching run. `run --smoke` exercises the available encoders and all metrics on 12 frames. `run --fresh` starts an independent timing run. Use `run --keep-streams` to retain each first timed Matroska file locally under `.codec-bench/streams/RUN_ID/` for subsequent scoring. The submitted result contains only measurements and hashes. During a full run, leave the machine idle and keep its power settings consistent. The three sources occupy approximately 2.1 GiB. Allow 8 GiB of working space and substantially more time for the slow CPU presets.

`submit` uses your authenticated GitHub CLI and Git commit identity to open a pull request containing the latest completed full run. Sign in with `gh auth login` first. An existing contributor fork works, or the command creates one. Merging the result rebuilds Pages. By submitting a measurement bundle you dedicate that data under CC0.

### Native tooling

A native installation can supply uv, FFmpeg, ffprobe and the upstream v3.2.1 VMAF executable. FFmpeg needs the software encoders, PSNR, SSIM and XPSNR. The standalone scorer supplies both VMAF models independently of FFmpeg's build. The tagged v3.2.1 source reports 3.2.0 internally. Each run records executable and model hashes. The Windows and Nix FFmpeg distributions have their own build configurations.

Use the global `--cache DIRECTORY` option before the subcommand or set `CODEC_BENCH_CACHE` to move the local cache. `CODEC_BENCH_FFMPEG`, `CODEC_BENCH_FFPROBE` and `CODEC_BENCH_VMAF` select explicit executables. Use `CODEC_BENCH_NVENC_GPU` to select the NVIDIA device index (default 0). GPU drivers and device permissions come from the host.

## Benchmark protocol

The current `sdr1080-v4` profiles and the historical `sdr1080-v3` throughput suite use single-pass encoding of 240 frames at 1920 × 1080, 30 fps. Input is 8-bit 4:2:0 limited-range BT.709. A two-second maximum keyframe interval is checked on decoded output. The six offline target rates are 1, 2, 3, 5, 8 and 12 decimal Mbps.

Before timing a full run, the harness wraps a moving reference losslessly in Matroska and requires perfect PSNR, SSIM and XPSNR on every decoded frame. It verifies presentation timestamps, pairs frames by index on a common clock, and labels both inputs BT.709 so that the scorer reads their original YUV samples. Tests independently compute luma PSNR from decoded bytes and check the 10-bit expansion used by VMAF. The first pilot was withdrawn after identifying frame mismatches from millisecond timestamp rounding and an implicit color-matrix conversion on the untagged Y4M reference.

| Scene | Seed | What to inspect |
| --- | ---: | --- |
| Mandelbrot zoom | 701 | Fine boundary detail and movement across the pixel grid |
| Panning terrain | 491 | A coherent field of textures at four spatial scales |
| Gradients and shapes | 173 | Contours in a ramp, moving edges and thin lines |

The integer generators write planar Y, Cb and Cr into Y4M. SHA-256 covers ordered sample bytes and excludes container headers. All three canonical hashes are checked during generation and on cache reuse. A new source or scoring protocol needs a new version before pooling its results. These scenes characterize synthetic workloads. Future film excerpts need their own provenance and reference hashes.

### Offline and real-time profiles

The default `uv run codec-bench run` selects **Offline**. It measures bitrate, quality and unpaced file-encoding throughput. x264 and x265 each use fast, medium, slow and veryslow. SVT-AV1 uses random-access presets 2, 4, 6, 8 and 10. libaom uses good-quality mode at cpu-used 6 with its normal lookahead. Available hardware encoders use their offline recipes below.

To fill gaps on the machine that collected a full v3 run, use `uv run codec-bench run --reuse-offline results/V3_RUN_ID --keep-streams`. The source bundle must validate and match the current host, toolchain, reference hashes, suite, rates and repetition count. Each reused point needs an identical encoder recipe and a validated frame trace. Point details show the original measurement run and preserve any earlier timing provenance. Available scored streams under `.codec-bench/streams/V3_RUN_ID/` are checked against their recorded SHA-256. With `--keep-streams`, a missing stream gets a fresh encode. Omit that flag to reuse the published measurements and frame traces alone. New presets always receive fresh measurements. Real-time measurements always require their own paced run.

**Real-time** adds an independent paced pass to each operating point. Use the same run command with `--comparison-profile realtime`. The default matrix is 45 points across three scenes, five recipes and 2, 5 and 8 Mbps. To select a smaller ladder, use e.g. `--rtc-rates 2 8` with this profile. Supply one to three distinct ascending targets from the six standard rates. Both profiles support `--smoke`, `--fresh`, `--keep-streams`, resume and submission.

| Real-time encoder | Recipes | Latency and rate-control settings |
| --- | --- | --- |
| x264 | fast and medium | zerolatency tune, no B-frames, zero rate-control and sync lookahead, CBR HRD |
| SVT-AV1 | RTC 10 and 12 | low-delay prediction, zero lookahead, temporal filtering off, CBR |
| libaom | realtime cpu-used 8 | zero lag, alternate references off, CBR |

The shared contract requests a 60-frame GOP, no future-frame lookahead or presentation reordering, and a one-second CBR buffer initially 60% full. The harness checks keyframe positions in the scored stream and requires one paced packet per input frame, in order with matching PTS and DTS. Each real-time encoder must confirm the settings it reports in a 2 Mbps startup probe. The manifest records x264’s effective lookahead, rate control and threads, SVT’s prediction structure and parallelism, and libaom’s lag, rate control, buffer and speed controls. It also retains the requested options for reproduction. Unsupported or unconfirmed recipes appear under `unavailable` with the probe reason. x265 and hardware encoders currently contribute offline results. [FFmpeg codec options](https://ffmpeg.org/ffmpeg-codecs.html) · [SVT-AV1 parameters](https://gitlab.com/AOMediaCodec/SVT-AV1/-/blob/v4.1.0/Docs/Parameters.md)

The paced pass feeds the canonical Y4M to FFmpeg on monotonic 30 Hz release times. A writer timestamps each frame immediately before writing its marker and pixels. A concurrent reader timestamps receipt of the flushed framecrc packet record for that frame's PTS. This boundary includes pipe transfer, FFmpeg scheduling, color handling, encoding, packet checksumming and observation by the reader. Capture, network, playback and display are outside it. Each trace retains submission and receipt offsets in nanoseconds and packet sizes in bytes. [FFmpeg framecrc format](https://ffmpeg.org/ffmpeg-formats.html#framecrc)

- First-frame latency runs from the first submission to its packet. Startup also includes process launch. Median, p95 and p99 summarize per-frame delays in milliseconds with nearest-rank tail percentiles.
- Each packet is due one frame interval after its **scheduled** release. Frames that have accumulated are sent in order as soon as the pipe permits. Median input lateness shows pacing and backpressure delays. Late input writes count against that deadline. Peak backlog counts released frames still awaiting packets. Delivered FPS uses the first-to-last packet interval and excludes initial startup.
- Paced bitrate uses packet bytes over source duration. The signed percentage shows overshoot or undershoot against the target. Quality and unpaced throughput use the independent file encodes, so their achieved bitrate may differ.
- Encoder threads use library defaults and inherit host affinity. The manifest records the allowed CPU indices when the OS exposes them. On POSIX the harness records the child's user and system CPU time per frame. An unavailable CPU measurement is displayed explicitly.

The explorer selects one comparison profile at a time and keeps different real-time rate ladders separate. The compact ladder supports direct point comparisons. BD-rate still requires at least four usable points. Older sessions are labeled **Legacy · unpaced throughput** and retain their original manifests, settings and deep links.

### Historical throughput matrix

| Codec | Baseline software presets | Supplemental software presets | Hardware adapters |
| --- | --- | --- | --- |
| H.264 | x264 medium, slow | x264 fast, veryslow | NVENC, Quick Sync, VideoToolbox, AMD AMF, AMD VAAPI |
| HEVC | x265 medium, slow | x265 fast, veryslow | NVENC, Quick Sync, VideoToolbox, AMD AMF, AMD VAAPI |
| AV1 | SVT-AV1 6, 4 | SVT-AV1 10, 8, 2 · SVT-AV1 RTC 10, 12 · libaom realtime cpu-used 8 | NVENC, Quick Sync, AMD AMF, AMD VAAPI |

The historical `run --preset-set all` measures both software columns and the available hardware adapters. On a machine with an existing baseline, `uv run codec-bench run --preset-set supplemental --keep-streams` measures just the ten additional recipes in a separate session. With all ten available, that adds 180 points and 540 timed encodes. Use `--preset-set baseline` to reproduce or resume the original matrix. Each set supports smoke tests and checkpoint resume. Submit a completed supplemental session using the ordinary `submit` command.

The SVT-AV1 4.1.0 build maps random-access preset 12 to 11 at 1080p. The RTC recipes exercise the effective presets 10 and 12 with low-delay prediction and CBR. The untimed probe checks the effective SVT configuration. libaom uses FFmpeg realtime mode, cpu-used 8, zero lookahead and CBR. Both RTC implementations use a one-second rate-control buffer. The suite measures file-encoding throughput and quality. Live capture, transport and frame-delivery latency require separate measurements. [SVT parameters](https://gitlab.com/AOMediaCodec/SVT-AV1/-/blob/v4.1.0/Docs/Parameters.md) · [FFmpeg libaom options](https://ffmpeg.org/ffmpeg-codecs.html#libaom_002dav1)

Compare presets on the same machine and scene using achieved bitrate, quality and median encoding FPS. For a bitrate cap and minimum acceptable quality, compare the FPS of the measured points that meet both. Preset labels are specific to an implementation. Higher numbered SVT-AV1 presets are faster. [SVT-AV1 options](https://ffmpeg.org/ffmpeg-codecs.html#libsvtav1) · [x265 presets](https://x265.readthedocs.io/en/stable/presets.html)

NVENC uses p6/HQ/VBR, QSV uses slow on a hardware session, AMF uses quality/peak-constrained VBR, and VideoToolbox uses offline hardware encoding. AMD VAAPI uses a detected AMD render node and requests VBR. Each available recipe gets a real untimed probe. Each point then gets three sequential timed FFmpeg processes. Reported FPS is frame count divided by the median wall time, including startup, input reads, upload and muxing. The first timed output supplies the quality scores and packet-byte measurement. Source generation, decoding for scoring, and metric computation occur outside the timer.

### SVT-AV1 repeatability

Each point in the explorer describes the first scored output. At the 1 Mbps Mandelbrot target, two independent SVT-AV1 preset 6 encodes on the same host produced 1,511,117 and 1,432,025 video payload bytes. Their VMAF v1 scores were 83.11 and 82.50. [Original paired measurements](https://github.com/Napolitain/codec-bench/issues/8#issuecomment-7508042919)

In a follow-up on the same Core i7-14700K, five fresh encodes at the 8 Mbps target achieved **9.28–10.00 Mbps**. VMAF v1 ranged from **95.92 to 97.09**, luma PSNR from **39.00 to 41.14 dB**, and all-plane SSIM from **0.992707 to 0.993643**. Across all 15 outputs, scoring one more encode took a median of 15.85 seconds and its compressed trace occupied 11.5 KiB. The figure pairs each quality score with its own achieved bitrate. [Scatterplots](diagnostics/svt-av1-repeatability/quality.svg) · [Raw observations and toolchain](diagnostics/svt-av1-repeatability/study.json) · [Frame traces](diagnostics/svt-av1-repeatability/traces)

To reproduce the follow-up study, run `uv run --locked python tools/repeatability.py .codec-bench/repeatability` in the benchmark environment. It starts five independent encodes at each of the 1, 3 and 8 Mbps targets, rotating target order between rounds. Each encode gets its own payload measurement, all 15 pooled metrics and a compressed 240-frame trace. Encoding and scoring are timed separately. Supply a new output directory for each study.

### Reading the metrics

| Metric | What is reported |
| --- | --- |
| PSNR | Y, Cb, Cr and sample-weighted YUV. Clip PSNR uses pooled squared error before conversion to dB. |
| SSIM | FFmpeg per-plane and all-plane means. Inspect chroma separately on colored detail. |
| MS-SSIM | libvmaf multiscale structural similarity on luma. |
| XPSNR | FFmpeg perceptually weighted PSNR for Y, Cb and Cr. Protocol v3 puts the lossless source first to derive masking weights. |
| VMAF | Netflix v0.6.1 NEG and v1.0.16 1080p/3H, reported separately with arithmetic frame means. |
| Full-reference CAMBI | Additional banding relative to the measured source. Higher values indicate more banding. |

The scorer checks decoded frame count, presentation order and timestamps, format, color tags and geometry. VMAF inputs use matching 10-bit expansions and the v1 CAMBI feature receives the original 8-bit encode depth. Fidelity metrics operate at the original precision. The worst one-second window uses the mean of 30 consecutive frame scores, choosing the earliest tie. FFmpeg's frame log precision applies to its traces. JSON `null` represents positive infinity for a perfect dB score. The manifest's `stream_sha256` identifies the scored Matroska file, and `bytes` sums video packet payloads, excluding container overhead.

Historical `sdr1080-v2` runs used the encoded candidate to derive XPSNR masking weights. Their raw `xpsnr_y`, `xpsnr_u` and `xpsnr_v` fields are labeled **Encode-weighted XPSNR** in the explorer. Standard reference-weighted XPSNR starts with v3. PSNR, SSIM, MS-SSIM, both VMAF scores, CAMBI and timing follow the same definitions in v2 and v3. [FFmpeg XPSNR input order](https://ffmpeg.org/ffmpeg-filters.html#xpsnr)

Publication validation checks the encoder recipe, executable versions and SHA-256 identifiers. Each point’s declared scene, encoder and integer target rate must match the corresponding entry in the measurement matrix. The host record supplies a CPU label and, when available, GPU inventory for the explorer. It also reconstructs pooled scores and worst windows from the frame traces. PSNR pools normalized squared error. XPSNR normally pools the square root of weighted squared error and has a near-perfect fallback. The validator allows for printed log precision and preserves tiny floating-point MS-SSIM overshoots around 1. [FFmpeg XPSNR pooling](https://ffmpeg.org/doxygen/9.0/vf__xpsnr_8c_source.html)

**BD-rate** is available for individual metrics between any two selected encoder curves on the same lossless samples and playback conditions. CPU and hardware encoders can each serve as the baseline, including across codecs and machines. A negative result indicates fewer bits at equal measured quality. The implementation integrates PCHIP-interpolated log bitrate over the shared quality range. PSNR and XPSNR use their dB scales. SSIM and VMAF use `−10 log10(1 − quality/ceiling)` with ceilings 1 and 100. Trailing ceiling scores are omitted from the integral and retained in the plots. At least four strictly increasing finite usable points per curve are required. The display flags overlap below 75% of the combined transformed span. A tie, reversal, or missing interval produces an explanation.

[Netflix VMAF models](https://github.com/Netflix/vmaf/blob/v3.2.1/resource/doc/models_v1.md) · [CAMBI](https://github.com/Netflix/vmaf/blob/v3.2.1/resource/doc/cambi.md) · [The Bjøntegaard Bible](https://arxiv.org/abs/2304.12852) · [Independent BD-rate implementation](https://github.com/FAU-LMS/bjontegaard)

## Inspect and reproduce

Run `uv run codec-bench diagnose` to score a source against itself, a luma blur, a steady Cb shift, an alternating Cb shift, and a quantized gradient. The published controls use the first second of the full-resolution gradients scene. To repeat the optional spatiotemporal assessment, install `cvvdp==0.5.7` in a separate compatible Python environment and pass its executable to `diagnose --cvvdp PATH`. The CPU study uses the `standard_fhd` display, a 24-inch 1080p monitor at 0.6 m, 200 cd/m² and 250 lux. [ColorVideoVDP](https://github.com/gfxdisp/ColorVideoVDP)

A pilot publishes each curve with all of its session’s selected rates while the remaining combinations are being measured. Run `uv run python tools/pilot.py .codec-bench/runs/RUN_ID --output NEW_DIRECTORY` to export all finished curves from one checkpoint. The pilot records the available encoders for each scene so earlier curves stay accessible as measurements arrive. The full run replaces its matching pilot after validation.

Choose a source, then choose the baseline and comparison independently. The picker groups encoders by hardware and includes every published codec by default. For example, a contributed Apple Silicon VideoToolbox measurement can be compared directly with NVENC on a GeForce card or x265 on an Intel CPU. Multiple sessions for the same hardware and preset appear under **Measurement sessions**. The default is the first compatible result in the catalog, ordered by current protocol, full-run status and session ID. Each side keeps its own timing samples, frame traces and downloadable manifest. Links preserve both selected sessions. Cross-protocol comparisons between v2 and v3 show PSNR, SSIM and VMAF. XPSNR requires a matching weighting definition.

Select a target bitrate to highlight each encoder’s achieved rate on the quality curves, compare median encoding FPS and inspect per-frame quality. The shaded timeline interval marks the worst one-second window for the chosen metric. On a phone, switch plots using the metric tabs. Expand **Exact measurements** for the numerical rows. Each run directory contains one summary and individually compressed frame traces. Use `uv run codec-bench replay PATH/TO/run.json POINT_ID BASELINE_ID` on a machine with the selected encoders to regenerate a synchronized lossless comparison. The three panels show the reference, baseline and candidate in that order. A replay uses the current machine and toolchain.

### Re-score an archived v2 run

On its original machine and toolchain, run `uv run python tools/rescore_v2.py PATH/TO/V2_RUN` and then `uv run codec-bench run --preset-set baseline --keep-streams`. The migration accepts only previously retained Matroska files whose SHA-256 matches the first timed stream. It verifies timestamps, payload, keyframes and every unchanged PSNR/SSIM frame value, recomputes source-weighted XPSNR, and records the original timing run ID on each reused point. The ordinary runner measures every remaining point from scratch.

## Development

```sh
nix develop
uv sync --locked
prek install
prek run --all-files
prek run --all-files --hook-stage pre-push
uv build
uv run codec-bench validate
uv run codec-bench site
uv run python -m http.server --directory _site 8000
```

Mutation testing runs once at final release acceptance with the **Final mutation check** workflow or `prek run --all-files --hook-stage manual mutmut`. Ordinary iterations use the regular prek gates.

The site build verifies its pinned Chart.js download and serves the bundle locally. SciPy computes one PCHIP antiderivative per measurable curve. The browser uses those coefficients to integrate the selected pair over its shared quality interval. The Nix shell includes Node.js for browser calculation and catalog tests. CI checks the source hashes on Linux, macOS and Windows. GPU support is established by the recorded device probes and successful full runs.

Code and site sources use [MIT](LICENSE). The generated synthetic sources, diagnostic measurements and public runs use [CC0](LICENSE-DATA). The two unmodified Netflix scoring models retain their [upstream license](src/codec_bench/models/LICENSE). Chart.js carries its own MIT notice in the site artifact. The locally served Geist font is licensed under the [SIL Open Font License](src/codec_bench/web/fonts/OFL.txt). The three 800 × 450 WebP previews show frame 120 of the generated references. To reproduce one, use the following command with the generated Y4M path.

```sh
ffmpeg -i SOURCE.y4m -vf "select=eq(n\\,119),setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709,scale=800:450:in_color_matrix=bt709" -frames:v 1 -c:v libwebp -quality 90 scene.webp
```
