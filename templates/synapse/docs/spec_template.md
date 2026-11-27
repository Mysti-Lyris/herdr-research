# Executable Spec: `<exp_id>` (rev `1`, Tier: `T2`)

> Checked by `synapse.py validate-spec`. Do NOT rename the 6 bracketed section headers below.

## [INPUTS & DIGESTS]
- **Base Commit / Branch**: `feat/fish-exp` @ `<BASE_SHA>`
- **Immutable Assets (SHA-256 verified before training)**:
  - Dataset / Checkpoint 1: `<path_or_shared_store_ref>` (`sha256: <hex>`)
- **Output Guard**: Write strictly into fresh `runs/<exp_id>_r<k>/`; refuse non-empty directory (`guard_run_output`).

## [ENV & REPRO CONTRACT]
- **Execution Backend**: `dsh-remote` active AutoDL host (verify `nvidia-smi` & `git rev-parse HEAD` in preflight).
- **Dependency Lock**: `<uv.lock / environment.lock>` — zero implicit `PYTHONPATH` or unpinned host packages.
- **Single-Command Repro**: Must run cleanly from a fresh checkout using the exact recorded command in `manifest.yaml`.

## [PHASE A: FALSIFYING SMOKE GATE]
- **Negative Tests (MUST fail nonzero)**:
  1. Invalid flag/prior combination -> explicit refusal (`rc != 0`).
  2. Wrong input checkpoint SHA-256 -> explicit refusal before forward pass (`rc != 0`).
- **Functional & Timing Benchmark**:
  - Warmup `>= 4` steps + timed `>= 10` steps (record `ms/step` & peak VRAM in `smoke.json`).
  - Strict JSON (`allow_nan=False`, zero `NaN`/`Infinity`).

## [STAGES & FREEZE POINTS]
- **Stage 1**: ... -> write `stage1_freeze.json` (SHA-256s of produced checkpoints).
- **Stage 2**: ... -> write `metrics.json` and sync canonical artifacts (`metrics.json`, `smoke.json`, `status.json`, plots) back to local mirror.

## [ANTI-SHORTCUT & VALIDATOR]
- **Commit-First**: Commit all experiment scripts + read-only `validate_<exp_id>.py` (`dirty=false`) BEFORE running official Phase A/B.
- **Dynamic Summary**: Generate `executive_summary.md` strictly from `metrics.json` (zero hardcoded claims).
- **Validator Gate**: `python validate_<exp_id>.py --run <out> --expect-commit <SHA>` MUST exit `rc=0` before `AUDIT_HANDOFF`.

## [BUDGET CAP & DEFER ORDER]
- **Runtime Cap**: `RUNTIME_CAP_MIN = <N>` (calibrated from Phase A warmup-corrected `smoke.json`).
- **Priority Defer Order (if cap approached)**:
  1. Optional extra diagnostic / bridge panel (defer first)
  2. Auxiliary control arm (defer second)
  3. Core primary panel (NEVER silently drop; escalate via `BLOCKED_ALERT`).
