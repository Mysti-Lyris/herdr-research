# Support Experiment Brief: `<exp_id>` (`SPEC_DISPATCH` — Tier `T0` / `T1`)

> Generated or checked for direct `@dragon` / `@cat` -> `@fish` experimental support (`synapse.py probe` / `SPEC_DISPATCH --tier T0|T1`).
> Zero `@cat` relay required when `@dragon` requests falsification checks, ablations, or GPU audit replays.

- **Requested By**: `@<dragon|cat|user>`
- **Parent Experiment**: `<parent_exp_id or general>`
- **Tier / Cycle**: `<T0|T1>` / `<A|B>`
- **Verification / Falsification Goal**: <precise claim, threshold, or failure mode to test>
- **Pass Criterion**: <quantitative or assertion threshold>
- **Falsification Trigger**: <condition that disproves the claim>
- **Expected Deliverable**: `.synapse/artifacts/obs_<slug>.md`

## Commands / Checks
1. `<exact command / script / dataset check inside local mirror or bound AutoDL GPU>`

## Reply Contract
- Save 3-layer `[OBSERVATION]`, `[INTERPRETATION]`, and `[OPEN QUESTIONS]` memo to `.synapse/artifacts/obs_<slug>.md`.
- Reply directly to the requester (`--to dragon --fyi cat` if `@dragon` requested; `--to cat` if `@cat` requested), always passing `--reply-to <MSG-ID>`:
  `synapse.py post --project "<PROJECT_DIR>" --from fish --to <requester> [--fyi cat] --kind OBSERVATION_FEED --cycle <A|B> --exp "<exp_id>" --reply-to "<MSG-ID>" --summary "<concise result>" --ref "<memo_path>"`
