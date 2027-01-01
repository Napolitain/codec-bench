# Using the benchmark

How to measure encoders on a machine, check the measurements and publish them. To change the benchmark itself, read [development.md](development.md).

## Vocabulary

| Term | Meaning here |
| --- | --- |
| Host | The machine being measured, with its CPU, GPU, operating system and drivers |
| Encoder recipe | One encoder with fixed settings, e.g. `libx264-medium` or `hevc_videotoolbox-offline` |
| Backend | The hardware encoding API behind a recipe: NVENC, Quick Sync (QSV), AMF, VAAPI or VideoToolbox. FFmpeg calls all of them |
| Scene | One of the generated lossless reference clips |
| Operating point | One scene, recipe and target bitrate. Its ID looks like `terrain_libx264-medium_5M` |
| Matrix | Every operating point of a run |
| Run | One measurement session on one host. `run.json` is its manifest |
| Frame trace | The per-frame scores behind an operating point |
| Pilot | The finished curves of a run that is still incomplete |

The benchmark measures **encoders**. It decodes only to score quality and does not time decoding.

## Add results from this machine

Run everything from the repository root. On Linux and macOS, prefix commands with `nix develop --command` or work inside `nix develop`, because runs record the exact tools they used.

1. **See what exists.** `uv run codec-bench status` lists the published machines, then every encoder recipe with its state on this machine. A recipe that is not published may also be unavailable here.
2. **Check the machine.** Connect it to power, close other heavy work and prevent sleep. On macOS, start the run under `caffeinate -i`. Only one benchmark can hold a cache directory at a time.
3. **Smoke test.** `uv run codec-bench run --smoke` exercises every available encoder on 12 frames. It prints the available recipes, and its `run.json` explains the others under `unavailable`. Smoke results cannot be published.
4. **Check against a published machine.** `uv run codec-bench check` encodes and scores each scene once with x264 `medium` at 5 Mbps, then compares size and quality with the published Core i7-14700K run. It takes about a minute and exits with an error if they differ. Do not publish until a failure is explained. See [Control check](#control-check).
5. **Measure.** Choose one profile:

   ```sh
   uv run codec-bench run                                  # Offline: quality and throughput
   uv run codec-bench run --ten-bit                        # Offline on 10-bit sources, including VVC
   uv run codec-bench run --comparison-profile realtime    # Real-time: adds paced latency
   ```

   Add `--encoders` to measure a subset. See [Partial results](#partial-results).

   Progress prints as `[done/total] point`. Rerun the same command after an interruption or a failed point to resume. A changed host, toolchain or recipe list starts a new run. Use `--fresh` for an independent repeat.
6. **Validate.** The last line printed is the manifest path. Run `uv run codec-bench validate .codec-bench/runs/RUN_ID`.
7. **Report, then ask.** Summarize the control check, host, profile, available and unavailable encoders, point count, and anything unusual. Recommend a pull request and wait for approval: submitting is public, and merging deploys the site.
8. **Publish after approval.** `uv run codec-bench submit .codec-bench/runs/RUN_ID` opens the pull request.

Never edit a measured value, and never commit smoke results or `.codec-bench/`.

### Partial results

A machine does not need every encoder. Select recipes with shell-style patterns, quoted so that the shell does not expand them:

```sh
# First visit: hardware encoders, x264 and x265
uv run codec-bench run --encoders 'libx264-*' 'libx265-*' '*_nvenc-*' '*_qsv-*' '*_amf-*' '*_vaapi-*' '*_videotoolbox-*'

# Later: add SVT-AV1 without its slowest preset
uv run codec-bench run --encoders 'libsvtav1-[468]' 'libsvtav1-10'
```

Each selection is its own run, with its own validation and pull request. It appears in the normal Offline or Real-time view, not as a pilot. Repeat the same selection to resume it.

Published runs are never merged on disk. The site groups encoders by CPU, operating system, architecture and encoding device, so runs from one machine appear together. If a later run measures an encoder again, the newer finished run is shown first and the older one stays available under **Measurement sessions**. Two computers with the same CPU model, operating system and encoding device are shown as one machine.

### Control check

The check uses x264 as a *control*: a software encoder whose output should not depend on the machine. A match shows that the references, FFmpeg, x264 and the scorers behave as they do on the published host. It says nothing about speed or about hardware encoders.

The thread count must match too. By default x264 chooses it from the number of CPU cores, and *frame threading* (encoding several frames in parallel) changes how rate control distributes bits. The check therefore forces 34 threads, which reproduces the published run. On an Apple M4 the largest differences were 0.05% in size, 0.041 VMAF and 0.126 dB PSNR. With the M4's default of 15 threads, size differed by 0.9–6.7%.

The normal x264 recipes keep the default thread count, so their results legitimately differ between machines: up to 14% in size and 2.5 dB in luma PSNR between the published i7 and M4 runs. If the check fails, first compare the FFmpeg and x264 versions with the published manifest: a different x264 release can change its output.

### Current limits

- Every selected encoder is measured on all scenes at all bitrates, because the site compares complete curves. Scenes cannot be selected. Only the real-time profile accepts a shorter bitrate ladder, through `--rtc-rates`.
- `submit` accepts only finished runs. The finished curves of an interrupted run can be exported as a pilot with `tools/pilot.py` and committed by hand.
- An Offline run takes hours. The timed encodes alone took about 1.6 hours for 306 points on a Core i7-14700K and 5.1 hours for 282 points on an Apple M4, before scoring.

## Command details

`run` generates missing references and automatically resumes its last matching run. `run --smoke` exercises the available encoders and all metrics on 12 frames. `run --fresh` starts an independent timing run. Use `run --keep-streams` to retain each first timed Matroska file locally under `.codec-bench/streams/RUN_ID/` for subsequent scoring. The submitted result contains only measurements and hashes. During a full run, leave the machine idle and keep its power settings consistent. The three sources occupy approximately 2.1 GiB. Allow 8 GiB of working space and substantially more time for the slow CPU presets.

`submit` uses your authenticated GitHub CLI and Git commit identity to open a pull request containing the latest completed full run. Sign in with `gh auth login` first. An existing contributor fork works, or the command creates one. Merging the result rebuilds Pages. By submitting a measurement bundle you dedicate that data under CC0.

### Native tooling

For each encoder, `run.json` also stores a `reported` record: `library` is the encoder library's version, `command` is the FFmpeg command at 2 Mbps, and `settings` holds the lines in which the encoder states its effective configuration, including the thread count it chose. x264, x265, SVT-AV1, libaom and VVenC report these in detail. VideoToolbox only names its encoder, so its settings are the recorded command and OS build. Quick Sync reports its effective settings, and its `library` is the version of the Intel runtime. AMF reports only how its session started and a few rate-control messages, so `library` is empty; on Windows the driver version is in the host's `graphics` record. Runs published before this record was added remain valid without it.

A native installation can supply uv, FFmpeg, ffprobe and the upstream v3.2.1 VMAF executable. FFmpeg needs the software encoders, PSNR, SSIM and XPSNR. The standalone scorer supplies both VMAF models independently of FFmpeg's build. The tagged v3.2.1 source reports 3.2.0 internally. Each run records executable and model hashes. On Windows these are the hashes of the programs, not of their Scoop launchers; run `20261231T103143Z-1066c256` predates this and holds the launcher hash. Model hashes use LF line endings on every platform; validation also accepts the CRLF hashes that earlier Windows checkouts recorded. The Windows and Nix FFmpeg distributions have their own build configurations.

Use the global `--cache DIRECTORY` option before the subcommand or set `CODEC_BENCH_CACHE` to move the local cache. `CODEC_BENCH_FFMPEG`, `CODEC_BENCH_FFPROBE` and `CODEC_BENCH_VMAF` select explicit executables. Use `CODEC_BENCH_NVENC_GPU` to select the NVIDIA device index (default 0). GPU drivers and device permissions come from the host.

## Benchmark protocol

There are two *suites*, each a fixed set of sources and conditions. Most of this section describes the 8-bit suite. The [10-bit suite](#10-bit-suite) lists its differences.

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

The explorer selects one comparison profile at a time and keeps different real-time rate ladders separate. The compact ladder supports direct point comparisons. BD-rate still requires at least four usable points. The public catalog contains **Offline** and **Real-time** measurements. An older comparison link opens the matching Offline session when the selected scene and encoder curve were carried forward. Archived manifests and frame traces remain downloadable at their original URLs.

### Encoder coverage

| Codec | Offline software | Offline hardware, when available | Real-time software |
| --- | --- | --- | --- |
| H.264 | x264 fast, medium, slow, veryslow | NVENC, Quick Sync, VideoToolbox, AMD AMF, AMD VAAPI | x264 zerolatency fast, medium |
| HEVC | x265 fast, medium, slow, veryslow | NVENC, Quick Sync, VideoToolbox, AMD AMF, AMD VAAPI | — |
| AV1 | SVT-AV1 2, 4, 6, 8, 10 and libaom good cpu-used 6 | NVENC, Quick Sync, AMD AMF, AMD VAAPI | SVT-AV1 RTC 10, 12 and libaom realtime cpu-used 8 |

The SVT-AV1 4.1.0 build maps random-access preset 12 to 11 at 1080p. Its RTC implementation supports effective presets 10 and 12 with low-delay prediction and CBR. The startup probe checks the effective configuration. [SVT parameters](https://gitlab.com/AOMediaCodec/SVT-AV1/-/blob/v4.1.0/Docs/Parameters.md)

Compare presets on the same machine and scene using achieved bitrate, quality and median encoding FPS. For a bitrate cap and minimum acceptable quality, compare the FPS of the measured points that meet both. Preset labels are specific to an implementation. Higher numbered SVT-AV1 presets are faster. [SVT-AV1 options](https://ffmpeg.org/ffmpeg-codecs.html#libsvtav1) · [x265 presets](https://x265.readthedocs.io/en/stable/presets.html)

NVENC uses p6/HQ/VBR, QSV uses slow on a hardware session, AMF uses quality/peak-constrained VBR, and VideoToolbox uses offline hardware encoding. AMD VAAPI uses a detected AMD render node and requests VBR. Each available recipe gets a real untimed probe. Each point then gets three sequential timed FFmpeg processes. Reported FPS is frame count divided by the median wall time, including startup, input reads, upload and muxing. The first timed output supplies the quality scores and packet-byte measurement. Source generation, decoding for scoring, and metric computation occur outside the timer.

### Intel Quick Sync and AMD AMF

**Status:** no Intel or AMD GPU has completed a run yet. Automated tests cover the recipes, the options of the FFmpeg build, the log records and publication checks, but not an encode. Start with a smoke test, which takes 12 frames per recipe:

```sh
uv run codec-bench run --smoke --encoders '*_qsv-*' '*_amf-*'
uv run codec-bench run --smoke --ten-bit --encoders '*_qsv-*' '*_amf-*'
```

If a recipe is missing, read its reason under `unavailable` in `run.json`. The usual causes are:

| Message | Meaning |
| --- | --- |
| `Encoder absent from FFmpeg build` | The FFmpeg in use lacks this backend, as on macOS |
| `Error creating a MFX session: -9` | FFmpeg found no Intel *runtime*, the library that drives the GPU. On Linux install Intel's VPL GPU runtime (`vpl-gpu-rt` in nixpkgs), which needs 11th-generation Core graphics or newer. Older GPUs need the discontinued Media SDK, which has known vulnerabilities |
| `Failed to find d3d11va adapter by vendor id 0x8086` | Windows exposes no Intel GPU. An integrated GPU can be disabled in the firmware when a graphics card is installed |
| `DLL libamfrt64.so.1 failed to open` or `amfrt64.dll` | The AMD AMF runtime is missing. It ships with AMD's Windows driver and its proprietary Linux packages |

Three details matter when reading results:

- **Peak bitrate:** the recipes set a target but no maximum, so the driver chooses the peak.
- **AV1 on AMF:** FFmpeg 9.0.2 logs `Rate control turned to CBR` after it has already applied the requested peak-constrained VBR. The message does not describe the encode.
- **1082 lines:** some AMD GPUs code 1080p AV1 as 1082 lines and store a crop in the container. The harness checks and scores the 1080 displayed lines.

[FFmpeg AMF AV1 source](https://github.com/FFmpeg/FFmpeg/blob/n9.0.2/libavcodec/amfenc_av1.c) · [Intel VPL GPU runtime](https://github.com/intel/vpl-gpu-rt)

### 10-bit suite

`run --ten-bit` measures the Offline method under protocol `sdr1080-10bit-v1`. It keeps the geometry, duration, bitrates, repetitions, BT.709 SDR color and metrics of the 8-bit suite. It is not HDR.

- **Sources:** the same three scenes, computed at 10-bit precision with their own hashes. Roughly three quarters of their samples fall between 8-bit levels, so they are not expanded 8-bit clips. They occupy about 4.5 GB.
- **Separation:** the explorer lists 10-bit scenes separately, because curves are comparable only on identical samples.
- **Bit depth check:** the probe and the scored stream must be 10-bit. FFmpeg can otherwise reduce the depth silently, as it does for H.264 VideoToolbox.
- **Scoring:** PSNR uses the 10-bit peak of 1023, and CAMBI, the banding metric, receives a 10-bit encode depth.

| Codec | 10-bit software | 10-bit hardware, when available |
| --- | --- | --- |
| HEVC Main 10 | x265 fast, medium, slow, veryslow | NVENC, Quick Sync, VideoToolbox, AMD AMF, AMD VAAPI |
| AV1 | SVT-AV1 2, 4, 6, 8, 10 and libaom good cpu-used 6 | NVENC, Quick Sync, AMD AMF, AMD VAAPI |
| VVC (H.266) | VVenC faster, fast, medium | — |

VVenC only accepts 10-bit input, so it has no 8-bit results. It keeps its default perceptual optimization (QPA), which can lower PSNR in favor of visual quality. The recipe sets a 60-frame intra period and `poc0idr=1`; otherwise VVenC places its first intra frame at the end of the first group of pictures. Only VideoToolbox has been tested among the 10-bit hardware recipes.

VVenC is slow. On an Apple M4, one 240-frame encode at 5 Mbps took about 23 seconds with `faster` and 63 seconds with `fast`.

### SVT-AV1 repeatability

Each point in the explorer describes the first scored output. At the 1 Mbps Mandelbrot target, two independent SVT-AV1 preset 6 encodes on the same host produced 1,511,117 and 1,432,025 video payload bytes. Their VMAF v1 scores were 83.11 and 82.50. [Original paired measurements](https://github.com/Napolitain/codec-bench/issues/8#issuecomment-7508042919)

In a follow-up on the same Core i7-14700K, five fresh encodes at the 8 Mbps target achieved **9.28–10.00 Mbps**. VMAF v1 ranged from **95.92 to 97.09**, luma PSNR from **39.00 to 41.14 dB**, and all-plane SSIM from **0.992707 to 0.993643**. Across all 15 outputs, scoring one more encode took a median of 15.85 seconds and its compressed trace occupied 11.5 KiB. The figure pairs each quality score with its own achieved bitrate. [Scatterplots](../diagnostics/svt-av1-repeatability/quality.svg) · [Raw observations and toolchain](../diagnostics/svt-av1-repeatability/study.json) · [Frame traces](../diagnostics/svt-av1-repeatability/traces)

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

Historical `sdr1080-v2` runs used the encoded candidate to derive XPSNR masking weights. Their archived `xpsnr_y`, `xpsnr_u` and `xpsnr_v` fields represent encode-weighted XPSNR. Standard reference-weighted XPSNR starts with v3. PSNR, SSIM, MS-SSIM, both VMAF scores, CAMBI and timing follow the same definitions in v2 and v3. [FFmpeg XPSNR input order](https://ffmpeg.org/ffmpeg-filters.html#xpsnr)

Publication validation checks the encoder recipe, executable versions and SHA-256 identifiers. Each point’s declared scene, encoder and integer target rate must match the corresponding entry in the measurement matrix. The host record supplies a CPU label and, when available, GPU inventory for the explorer. It also reconstructs pooled scores and worst windows from the frame traces, allowing for their stored precision. PSNR pools normalized squared error. XPSNR normally pools the square root of weighted squared error and has a near-perfect fallback. The validator allows for printed log precision and preserves tiny floating-point MS-SSIM overshoots around 1. [FFmpeg XPSNR pooling](https://ffmpeg.org/doxygen/9.0/vf__xpsnr_8c_source.html)

**BD-rate** is available for individual metrics between any two selected encoder curves on the same lossless samples and playback conditions. CPU and hardware encoders can each serve as the baseline, including across codecs and machines. A negative result indicates fewer bits at equal measured quality. The implementation integrates PCHIP-interpolated log bitrate over the shared quality range. PSNR and XPSNR use their dB scales. SSIM and VMAF use `−10 log10(1 − quality/ceiling)` with ceilings 1 and 100. Trailing ceiling scores are omitted from the integral and retained in the plots. At least four strictly increasing finite usable points per curve are required. The display flags overlap below 75% of the combined transformed span. A tie, reversal, or missing interval produces an explanation.

[Netflix VMAF models](https://github.com/Netflix/vmaf/blob/v3.2.1/resource/doc/models_v1.md) · [CAMBI](https://github.com/Netflix/vmaf/blob/v3.2.1/resource/doc/cambi.md) · [The Bjøntegaard Bible](https://arxiv.org/abs/2304.12852) · [Independent BD-rate implementation](https://github.com/FAU-LMS/bjontegaard)

## Inspect and reproduce

Run `uv run codec-bench diagnose` to score a source against itself, a luma blur, a steady Cb shift, an alternating Cb shift, and a quantized gradient. The published controls use the first second of the full-resolution gradients scene. To repeat the optional spatiotemporal assessment, install `cvvdp==0.5.7` in a separate compatible Python environment and pass its executable to `diagnose --cvvdp PATH`. The CPU study uses the `standard_fhd` display, a 24-inch 1080p monitor at 0.6 m, 200 cd/m² and 250 lux. [ColorVideoVDP](https://github.com/gfxdisp/ColorVideoVDP)

A pilot publishes each curve with all of its session’s selected rates while the remaining combinations are being measured. Run `uv run python tools/pilot.py .codec-bench/runs/RUN_ID --output NEW_DIRECTORY` to export all finished curves from one checkpoint. The pilot records the available encoders for each scene so earlier curves stay accessible as measurements arrive. The full run replaces its matching pilot after validation.

Choose a source, then choose the baseline and comparison independently. The picker groups encoders by hardware and includes every published codec by default. For example, a contributed Apple Silicon VideoToolbox measurement can be compared directly with NVENC on a GeForce card or x265 on an Intel CPU. Multiple sessions for the same hardware and preset appear under **Measurement sessions**. When two machines have results for the selected scene and codec, the explorer initially compares across machines. Each picker lists full runs ahead of pilots and newer sessions first within each group. Each side keeps its own timing samples, frame traces and downloadable manifest. Links preserve both selected sessions.

Select a target bitrate to highlight each encoder’s achieved rate on the quality curves, compare median encoding FPS and inspect per-frame quality. The shaded timeline interval marks the worst one-second window for the chosen metric. On a phone, switch plots using the metric tabs. Expand **Exact measurements** for the numerical rows. Each run directory contains one summary, `run.json`, and its compressed frame traces. New runs store one `.pb.gz` file per curve with VMAF, CAMBI and XPSNR rounded to 3 decimals. PSNR and SSIM keep the digits FFmpeg prints, and the scores in `run.json` are not rounded. Print a trace as JSON with `uv run codec-bench trace FILE`. Older runs keep one `.json.gz` file per point. Use `uv run codec-bench replay PATH/TO/run.json POINT_ID BASELINE_ID` on a machine with the selected encoders to regenerate a synchronized lossless comparison. The three panels show the reference, baseline and candidate in that order. A replay uses the current machine and toolchain.

### Re-score an archived v2 run

On its original machine and toolchain, run `uv run python tools/rescore_v2.py PATH/TO/V2_RUN` and then `uv run codec-bench run --preset-set baseline --keep-streams`. The migration accepts only previously retained Matroska files whose SHA-256 matches the first timed stream. It verifies timestamps, payload, keyframes and every unchanged PSNR/SSIM frame value, recomputes source-weighted XPSNR, and records the original timing run ID on each reused point. The ordinary runner measures every remaining point from scratch.
