# Developing the framework

How the harness is built and how to extend it. To measure a machine with the existing harness, read [usage.md](usage.md), which also defines the vocabulary used here.

## Code layout

A run follows this path: generate references → probe encoders → encode and time → score → checkpoint → validate → build the site.

| Module in `src/codec_bench/` | Responsibility |
| --- | --- |
| `cli.py` | Subcommands. Keep it thin |
| `sources.py`, `references.json` | Scene generators, `Suite` (geometry, frame count, frame rate), bitrate ladder and canonical hashes |
| `encoders.py` | Encoder recipes, FFmpeg commands, tool discovery and host inventory |
| `rtc_probe.py` | Settings that each real-time encoder must confirm |
| `runner.py` | Probing, timing, checkpoints, resume and the run manifest |
| `control.py` | x264 control encode compared with a published run |
| `status.py` | Published encoders and gaps for this machine |
| `latency.py` | Paced real-time pass and its latency summary |
| `metrics.py` | PSNR, SSIM, XPSNR, VMAF and CAMBI scoring |
| `reported.py` | Encoder library versions and effective settings, read from the encoders' own output |
| `traces.py`, `traces.proto` | Packed frame traces of a complete run |
| `results.py` | Validation of published bundles, and pull request submission |
| `analysis.py` | BD-rate, the average bitrate difference at equal quality |
| `site.py`, `web/` | Catalog generation and the explorer |
| `diagnostics.py` | Known distortions that test the metrics |

`tools/` holds maintenance commands: pilot export, the repeatability study, v2 re-scoring and mutation testing.

## Rule for every extension: published runs stay valid

`codec-bench validate` rechecks every bundle in `results/` against the current code, and CI runs it. In particular, `check_encoder` requires each recorded recipe to equal one that `recipes()` still produces. Therefore:

- **Add, never edit.** Changing the options of a published recipe invalidates its runs. Give changed settings a new preset name.
- **Version the method.** A change to sources, scoring, timing or rate control needs a new protocol name next to `PROFILE_PROTOCOL`. Keep accepting the old names, and do not pool results across protocols.
- **Finish open runs first.** The resume identity includes the recipe list, host and toolchain. Adding a recipe that is available on a host makes its next unfiltered `run` start again from zero. Use `--encoders` to measure only the new recipe.

## Add an encoder or preset

Example: another x265 preset, or a new FFmpeg hardware encoder.

1. In `encoders.py`, add the `Encoder(codec, name, preset, options, device)` to the `offline` branch of `recipes()`, where libaom `good-6` is added. 10-bit recipes go in `ten_bit_recipes()`. `baseline_recipes()` and the preset sets describe historical protocols, so leave them alone.
2. `name` is the FFmpeg encoder name. `{name}-{preset}` becomes the public ID and must match `[A-Za-z0-9_-]{1,80}`.
3. If the encoder needs hardware frames or a device argument, extend `Encoder.command()` and use the `device` field. `check_encoder` in `results.py` must also accept any host-specific argument, as it does for the NVENC index and VAAPI node.
4. For a new backend, teach `device_label()` and `backend_device()` in `site.py` to name the device, and add a display name in `web/app.js`. A new codec also needs `ANCHORS` in `analysis.py` and `codecNames` in `web/app.js`.
5. Extend `test_method_matrices_and_encoder_settings` in `tests/test_profiles.py` and `test_adapter_arguments` in `tests/test_protocol.py`. Use `tests/test_catalog.py` for device labels. Quick Sync and AMF recipes are pinned in `tests/test_gpu_recipes.py`, which also checks each option against the installed FFmpeg, without needing the GPU.
6. Run `uv run codec-bench run --smoke`. Check that the recipe is listed as available, or that `unavailable` gives a sensible reason.
7. Update the encoder coverage table in [usage.md](usage.md#encoder-coverage).

**Real-time recipes**, including hardware ones, go in `realtime_recipes()`. They must satisfy the [real-time contract](usage.md#offline-and-real-time-profiles): fixed GOP (keyframe interval), no lookahead, no frame reordering and a one-second CBR buffer. Add an explicit branch to both `expected_settings()` and `observed_settings()`; unknown encoders currently fall through to the libaom branch. If FFmpeg does not report a setting the encoder actually applied, the recipe cannot be confirmed and must not be published as real-time.

## Add a scene

1. Add an integer-only generator to `GENERATORS` and a seed to `SEEDS` in `sources.py`. Integer arithmetic keeps the samples identical on every platform.
2. Add its `full` and `smoke` SHA-256 to `references.json`. CI verifies the hashes on Linux, macOS and Windows.
3. Create a new protocol. `validate()` requires a full run to contain exactly the scenes in `SEEDS`, so first make the scene set depend on the protocol. Otherwise every existing run becomes invalid.
4. Add the title, description and preview used by the explorer in `web/app.js` and `web/previews/`.
5. A real film clip also needs its origin, license and hash. References are generated today, so downloading and verifying a clip is new work.

## Add a resolution, frame rate or pixel format

A *suite* fixes the geometry, frame count, frame rate and bit depth. The 10-bit suite is the example to follow: `FULL_10BIT` in `sources.py`, `TEN_BIT` with its protocol and recipes in `encoders.py`, and `suite_for()` and `profile_metadata()` in `runner.py`. `validate()` selects the suite from the protocol.

Both suites are 1920 × 1080, 240 frames, 30 fps, 4:2:0, limited-range BT.709. The planned order for new formats is [4K SDR 10-bit](https://github.com/Napolitain/codec-bench/issues/28), [HDR10](https://github.com/Napolitain/codec-bench/issues/29), then [real clips](https://github.com/Napolitain/codec-bench/issues/13). Their issues hold the agreed settings and open questions, so read them first and record new decisions there. These places still depend on the shared assumptions:

- `Suite`, its Y4M header and `RATES` in `sources.py`. New reference hashes go in `references.json` under a name in `REFERENCE_SETS`. Higher resolutions need another bitrate ladder.
- `BT709`, the color flags in `Encoder.command()` and the stream checks in `inspect_stream()`.
- `ten_bit()`, the PSNR and XPSNR pooling constants and the VMAF models in `metrics.py`. The v1 model is for 1080p at three screen heights. HDR needs different metrics.
- `CONTRACT` and the 60-frame GOP options for real-time profiles.
- Explorer grouping in `web/catalog.mjs`. Curves are comparable only on identical samples.

Give the suite a new protocol and add tests that a mixed bundle is rejected.

## Change the trace format

A running benchmark checkpoints one exact JSON file per point, so it can resume. When the run is complete, `runner.finalize()` replaces them with one gzip-compressed protobuf file per curve, and `run.json` lists the file hashes under `traces`. The explorer reads the same files through `web/traces.mjs`.

- **Published files depend on the schema.** Add fields to `traces.proto`, but never renumber or reuse them. A change that old readers would misread needs a new `VERSION`, and both readers must keep the old one.
- **Generated code:** after editing the schema, regenerate `traces_pb2.py` and `traces_pb2.pyi`:

  ```sh
  uv run --no-project --python 3.14 --with grpcio-tools python -m grpc_tools.protoc -Isrc/codec_bench --python_out=src/codec_bench --pyi_out=src/codec_bench traces.proto
  ```

- **Why this format:** on 324 published points, delta-coded integers with gzip took 6.05 KB per point against 9.7 KB for JSON with gzip. zstd saved only 0.3% more, and most browsers cannot read it. The chosen rounding reduces it further. SSIM keeps 6 decimals because rounding it would turn near-perfect frames into perfect ones.

## Storage limits

Git holds manifests and traces. Videos and encoded streams stay out of it. The first limit is the number of files on the site: Cloudflare's free plan allows 20,000 per deployment. GitHub recommends keeping a repository below 1 GB. Where to store real source clips is undecided; see [the issue](https://github.com/Napolitain/codec-bench/issues/13).

Plan about 250 points per format and machine. Storage and run time both grow with scenes × encoders × bitrates, so give new scenes a few representative presets.

## Add decoder benchmarks

Nothing measures decoding speed yet. Agree on the design with the user before writing code. The questions to settle are:

- **Input:** which bitstreams to decode. They must be fixed, hashed files that every host shares, because locally encoded files differ between machines.
- **Boundary:** whether timing includes process startup, reading the file, and copying hardware frames back to system memory (*readback*). Discard output with FFmpeg's `null` muxer rather than writing it.
- **Correctness:** compare decoded frame hashes with a reference decoder. H.264, HEVC and AV1 decoding is exactly specified, so conforming decoders agree bit for bit.
- **Evidence:** that hardware decoding really ran, since FFmpeg can silently fall back to software.

Implement it as a separate profile with its own protocol, recipe type and validation. It has throughput but no rate-distortion curve, so keep it out of BD-rate.

## Build and check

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

## Deliver a change

Commit development work to `main` and push it once the checks above pass. Benchmark data goes through a pull request instead, as described in [usage.md](usage.md#add-results-from-this-machine). Keep the two in separate commits.

## Site and CI

Pushes to `main` build the site and deploy it to a Cloudflare Worker configured in [`wrangler.jsonc`](../wrangler.jsonc). The workflow needs the `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` repository secrets. The site build embeds the explorer controls’ JavaScript in its HTML and versions the catalog URLs so a cached mobile session can load a consistent release. The site build verifies its pinned Chart.js download and serves the bundle locally. SciPy computes one PCHIP antiderivative per measurable curve. The browser uses those coefficients to integrate the selected pair over its shared quality interval. The Nix shell includes Node.js for browser calculation and catalog tests. CI checks the source hashes on Linux, macOS and Windows. GPU support is established by the recorded device probes and successful full runs.

### Scene previews

The three 800 × 450 WebP previews show frame 120 of the generated references. To reproduce one, use the following command with the generated Y4M path.

```sh
ffmpeg -i SOURCE.y4m -vf "select=eq(n\\,119),setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709,scale=800:450:in_color_matrix=bt709" -frames:v 1 -c:v libwebp -quality 90 scene.webp
```
