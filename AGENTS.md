# Codec Bench Instructions

This policy applies to this repository and to projects created from this template.
Keep these instructions aligned with the README, `docs/`, hooks, build configuration and CI.

## Start Here

This repository benchmarks software and hardware video **encoders** through FFmpeg.
Pick the guide that matches the request and read it before acting:

- **Add or refresh results on this machine**: follow [docs/usage.md](docs/usage.md),
  starting at "Add results from this machine". No source changes are needed.
- **Extend or fix the harness** (encoders, presets, scenes, formats, decoders,
  explorer): follow [docs/development.md](docs/development.md).

Two rules apply to both. Published runs must stay valid, so add recipes and
protocols instead of editing them. Submitting results is public, so summarize the
validated run, recommend a pull request and wait for the user's approval.

Delivery depends on the kind of change:

- **Development work** (code, tests, documentation, build, CI) is committed and
  pushed directly to `main` once the required checks pass. Do not open a pull request.
- **Benchmark data** (`results/` and `pilots/`) always goes through a pull request.

Every push to `main` deploys the site, so confirm that CI and the deployment pass.

## Vocabulary

In every reply, teach the user the standard terminology and domain-specific
vocabulary relevant to the task. When the user describes something informally,
give its accepted name so they can look it up and discuss it. At first use,
expand abbreviations and explain each term in plain language using the current
work as context. Distinguish project-specific names from widely used terms.

## Working Policy

Read `README.md`, the matching guide in `docs/`, the relevant source, build
configuration, hooks and CI before editing. Inspect the branch and worktree;
preserve unrelated user changes and keep the work focused on the requested
outcome. Finish implementation, verification and documentation together.

Prefer small, clear changes that fit the existing design. Keep entry points thin,
put reusable behavior in testable modules, and refactor excessive complexity
instead of suppressing checks. Do not weaken warnings, type checks, safety rules,
coverage thresholds or tests to make a change pass. Review every autofix,
especially fixes that can change behavior.

Use the latest stable compatible languages, runtimes, tools and dependencies when
selecting or upgrading them. Verify choices against current primary sources and
document compatibility constraints. Respect the existing pinned environment for
routine work; keep dependency upgrades intentional and include the relevant lock
files. Clarify consequential library choices or missing constraints with the user
before adopting them.

## Verification Policy

Use the repository's existing build, lint and test commands. Add meaningful
regression tests for bug fixes and cover new behavior, boundaries and failure
paths. Prefer observable behavior over tests that duplicate implementation.
Use the existing property and mutation testing tools where they help validate
invariants or expose weak assertions.

Run focused checks while iterating. Before committing code, run the affected
template's pre-commit and pre-push gates and the relevant build, including the
release build when compilation, packaging or performance is affected. Review
autofixes and rerun affected checks after the final edit. Reserve the manual mutation gate for final release acceptance.

For documentation-only changes, verify commands and paths against the actual
configuration, check formatting and links, and run hooks on the changed files.
Hooks configured to always run still apply. Do not add artificial tests or run
unrelated builds merely to validate prose. Changes to executable examples,
configuration or build instructions may require the corresponding commands.

All required checks must pass before committing. If a required check cannot run,
report the blocker and leave the affected work uncommitted unless the user
explicitly accepts that verification gap. Record exact commands, results and
limitations; distinguish static review, local tests, builds, CI and runtime proof.
Never report an unrun check as passing.

## Performance Policy

Treat performance as part of design, alongside correctness and maintainability.
Consider algorithmic cost, allocations, data layout, I/O, concurrency, dependency
weight and build cost. Prefer efficient supported options, but justify tradeoffs
with evidence and avoid speculative complexity.

Before optimization, establish the workload, baseline and success metric. Clarify
missing latency, throughput, memory, startup or resource constraints with the user
when they affect the approach. Profile to identify the bottleneck, then compare
baseline and candidate on representative inputs using the same toolchain,
dependencies, flags and environment.

Use optimized production builds for performance measurements and test their
correctness. Keep debug, coverage and instrumentation overhead out of the final
comparison. Use repeated runs and appropriate warmups; record variability, relevant
tail latency, peak memory, output size and build cost. Preserve reproducible
commands and results, and report regressions as well as gains. A greeting or
pipeline smoke test is not evidence of an application speedup.

Keep profile-guided optimization optional. Separate training inputs from evaluation
inputs, regenerate profiles after relevant source/toolchain/workload changes, and
check the final optimized artifact. Use only modes supported by this template.
Retain the baseline when gains are within noise or violate agreed constraints.
Respect host resource limits and run competing benchmarks or profiling builds
serially.

## Commit Message Policy

Create git commits automatically as work reaches coherent checkpoints unless the
user explicitly asks not to commit, the worktree contains user-owned changes that
cannot be safely separated, or verification has not reached a reasonable commit
point. Keep commits as granular as practical: one commit per independently
reviewable feature, fix, test, documentation update, refactor, performance change,
build change, CI change, chore or revert. Do not mix unrelated concerns to reduce
commit count, or split a behavior change from the tests, documentation and
generated artifacts needed to understand and verify it. Every commit must pass
the required checks and tests described above before it is made.

Every commit must use a Conventional Commits subject and a highly descriptive
body. Use the type matching the change: `feat`, `fix`, `test`, `docs`,
`refactor`, `perf`, `build`, `ci`, `chore` or `revert`. The body is mandatory:
commit descriptions are the durable audit trail and are used for internal logging.

Every commit body and pull request description must use the following four
labels exactly as written, in this order. Start each section on a new line and
fill it with details specific to the change.

```text
What: Describe what changed in this commit or pull request.

Why: Explain the problem or need that motivated the change.

How: Explain how the change was implemented.

Result: State the observed outcome. Include before-and-after behavior or
verification results where relevant, and identify anything still unverified.
```

Use specific evidence such as affected options, issue numbers and generated files.
Avoid vague subjects such as `fix`, `update` or `changes`, bodies that merely
repeat the subject, and unsupported verification claims. A future reader must be
able to understand the task, motivation and implementation from the commit alone.

## Build and Test Commands

Run commands from this repository's root. Use uv with the committed dependency
lock; `nix develop --command "$SHELL"` supplies an optional environment.

```sh
uv sync --locked
prek run -a
prek run -a --hook-stage pre-push
uv build
```

Use `uv run --frozen pytest` for focused tests. Hooks run Ruff formatting/linting,
ty and pytest with branch coverage and an 80% coverage gate. Review unsafe Ruff
fixes and ty autofixes for behavior changes. Keep implementation in `src/codec_bench/`
and tests in `tests/`; Hypothesis properties run with pytest. Preserve Ruff's
cyclomatic complexity limit of 10 and strict typing. Target Python 3.15 consistently
in `.python-version`, `requires-python`, Ruff and the optional Nix shell. Retain the
`PTH`, `C4` and stable `FURB` lint families for pathlib, comprehension and idiomatic
standard-library suggestions; preview rules are not enabled.

Run `prek run --hook-stage manual mutmut --all-files` once at final release acceptance. Use `tools/mutation.py` through the hook so survivors fail the check;
account for mutmut's decorated-function limitation when interpreting results.

## Template Performance Guidance

Measure representative application work with a fixed interpreter and dependencies.
Profile before changing algorithms, allocations or I/O. `uv build` creates a
distribution; this template has no application PGO, AutoFDO or Propeller build.
Interpreter optimization and native extensions require a separately validated
workflow. Coverage output is not optimization training data.
