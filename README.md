# Codec Bench

Compare hardware and software video encoders against identical lossless samples. Explore PSNR, SSIM, VMAF and other quality measurements at the bitrate each encoder actually produced. Inspect individual frames, timing repetitions, encoder settings and the source of every published point.

**[Open the encoder comparisons](https://codec-bench.mxboucher.me/)**

## Run the benchmark

Clone this repository. On Linux (x86-64 or ARM64) or Apple Silicon, enter `nix develop` with Nix flakes enabled. On x64 Windows, run `.\setup.ps1` in PowerShell as your normal user. The Windows setup installs checksummed FFmpeg and VMAF builds through Scoop under project-specific names and runs a smoke test. Both environments use Python 3.15 and the committed uv lock.

```sh
uv run codec-bench generate
uv run codec-bench run
uv run codec-bench submit
```

`run` measures every encoder available on the machine and resumes after an interruption. `submit` opens a public pull request with the latest completed run. Read the usage guide before a full run: it takes hours and needs an idle machine.

## Documentation

- [Using the benchmark](docs/usage.md): measure a machine, publish results, and read the protocol and metric definitions.
- [Developing the framework](docs/development.md): code layout, checks, and how to add encoders, scenes, formats or decoder benchmarks.
- [AGENTS.md](AGENTS.md): working rules for coding agents.

## License

Code and site sources use [MIT](LICENSE). The generated synthetic sources, diagnostic measurements and public runs use [CC0](LICENSE-DATA). The two unmodified Netflix scoring models retain their [upstream license](src/codec_bench/models/LICENSE). Chart.js carries its own MIT notice in the site artifact. The locally served Geist font is licensed under the [SIL Open Font License](src/codec_bench/web/fonts/OFL.txt).
