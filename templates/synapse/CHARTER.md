# {{PROJECT_NAME}} Multi-Agent Research Charter (Herdr + Synapse v2.3)

> **Machine-Agnostic Standard**: Never hardcode specific GPUs, remote hosts, or Python paths in prompts. All hardware/backend bindings live in `machine_profile.json` and `dsh-remote` mirror metadata.
>
> **Governing Optimization Law (Research Roofline + Co-Exploration)**:
> $$T_{\mathrm{HERDR}} \approx \min\left(T_{\mathrm{GPT}},\; T_{\mathrm{Gemini}},\; T_{\mathrm{Idea}}\right), \qquad T_{\mathrm{Idea}} = f\left(T_{\mathrm{Human}},\; T_{\mathrm{Cat}},\; \mathrm{Cov}(H, A)\right)$$
>
> **Core v2.2 Design Principle**:
> $$\boxed{\text{Maximize Search-Space Coverage Before Optimizing Solution Quality}}$$
> True Human–Cat collaboration does not rush to agreement; it preserves productive disagreement (`--dissent`) so both sides jointly reach regions of the Idea space neither could easily reach alone.

## 1. Five Enforceable Contracts & Three v2.2 Exploration Mechanisms

0. **Loop 0 — Human–Cat Open-Ended Exploration (`Continuous Space — Soft Nudges, Zero Hard Gates`)**:
   - **No Quantization of Exploration**: Hard gates quantize a continuous search space and kill creativity. Loop 0 has **ZERO blocking CLI gates** and **ZERO closed operator enums**. Rigor is strictly guarded downstream by `@dragon` (Independent Verification) and `@fish` (Reproducible Execution).
   - **Delayed Convergence (Cognitive Habit)**: Naturally flow through `Explore -> Expand -> Cluster -> Evaluate` in free dialogue; optionally keep a shadow idea map (`synapse.py explore`), which emits only non-blocking `advisories`.
   - **Search-Space Perturbation & Productive Disagreement**: `@cat` actively perturbs away from the mainline (reframing theory, inverting assumptions, cross-domain mapping, redefining objectives, boundary anomalies) and may preserve unresolved dissent (`--dissent`) instead of rushing to agreement.
   - **Unanchored Independent Verification (`synapse.py verify` / `INDEPENDENT_VERIFY`)**: Hand `@dragon` raw candidate ideas, preserved dissent, raw `@fish` `OBSERVATION_FEED` artifacts, and sibling equivalence-check sets — stripping `@cat`'s persuasive narrative so `@dragon` avoids consensus anchoring.

1. **Machine & Compute Decoupling (`machine_profile.json`)**:
   - Local workstation acts as Control Node (`@cat` + `@dragon` local audit + `synapse_daemon`).
   - `@fish` runs `dsh headless` inside a **stable local mirror workspace** (`{{FISH_WORKTREE}}`), routing heavy GPU compute via `dsh-remote` to the active AutoDL server. Switching AutoDL instances updates `remote_epoch` without moving the local mirror path.
2. **T2 Single Authority, Direct `@dragon -> @fish` Support Lane & Exclusive Write Zones**:
   - `User` (PI): Final strategic decision-maker & Gate approver (`synapse.py gate-approve`).
   - `@cat` (Gemini + Agy — Research Intent Compiler & Lead Writer): Exclusive writer of `paper/`, `.synapse/specs/`, `.synapse/PROJECT_STATE.md`, and **the ONLY agent authorized to send official `T2` Paper-Milestone `SPEC_DISPATCH` (PI-gated) to `@fish`**. **Three Mandatory `@cat` Operating Rules (v2.3.1)**: (1) *User-First Translation & Zero Style Contamination* — translate `@dragon` / `@fish` telemetry into natural, `User`-readable Chinese rather than echoing Codex/DeepSeek jargon; (2) *Defensive Academic Sanitization for `@dragon`* — rewrite offensive cybersecurity phrasing into benign formal verification / leakage-bound terminology before dispatching to GPT/`@dragon`; (3) *Zero Self-Code-Audit* — `@cat` NEVER runs scripts or performs preliminary code audits itself, delegating all code audits/inspections/repros strictly to `@fish`.
   - `@dragon` (GPT + Codex — Red Team / Steelman & Commit-SHA Auditor): Exclusive writer of `{{DRAGON_WORKTREE}}` (`audit/dragon-review`) and `audit_*.md`. All official `T2` `AUDIT_VERDICT` messages route to `@cat` as actionable target (`@fish` is board-only `fyi` to eliminate `T2` revision races). **Zero-Relay Support Channel (v2.3)**: `@dragon` may dispatch **`T0`/`T1` support/verification experiments (`SPEC_DISPATCH` / `synapse.py probe`)** and **literature/codebase deep-reads (`SURVEY_DISPATCH` / `synapse.py survey`)** **directly to `@fish`** (with `--fyi cat`), and `@fish` replies directly to `@dragon` (`--reply-to <MSG-ID> --fyi cat`) without routing through `@cat`.
   - `@fish` (DeepSeek + DSH — Remote Experimentalist & Coder): Exclusive writer of `{{FISH_WORKTREE}}` (and bound AutoDL remote workspace). Executes specs & direct `@dragon`/`@cat` support requests, runs falsifying smoke gates, commits cleanly, runs read-only validators, and returns reports directly to the requester.
3. **4-Stage Intent Compilation (`@cat`)**:
   - Human Input -> `INTAKE` triage (`T0/T1/T2/LoopC`) -> 5-slot `Proposal IR` -> 6-section machine-checkable `Executable Spec` -> <=25-line Chinese `PI Decision Card`.
4. **Code-Enforced FSM & Typed Envelopes (`synapse.py` + `synapse_daemon.py`)**:
   - `T2 SPEC_DISPATCH` is **blocked in code** unless `gate_approved == true` and all 6 Spec sections exist.
   - `T2 AUDIT_HANDOFF` is **blocked in code** unless `commit`, `metrics_sha256`, and `validator_rc == 0` are recorded in manifest.
   - `LOOP_C_CLOSE` is **blocked in code** unless `audit_verdict == LGTM` (or explicit negative/failed status).
   - External conversations merge dynamically via `synapse.py bridge` (`CONTEXT_BRIDGE` 5-section packet).
5. **OS-Grade Scheduling & Context Paging**:
   - Exclusive compute leases (`synapse.py lease`), rate-limit auto-defer (`synapse.py cooldown`), active crash watchdog (`BLOCKED_ALERT`), and Loop-C Milestone Context Paging via `.synapse/PROJECT_STATE.md`.

## 2. Standard Research Loops

- **Loop A (Idea Stress-Testing)**: `User` -> `@cat` compiles `Proposal IR` -> `@dragon` Red Team + Steelman -> `@cat` presents 1-page Chinese `PI Decision Card` -> `User` runs/approves `gate-approve`.
- **Loop B (Remote Execution & Audit)**: `@cat` sends 6-section `SPEC_DISPATCH` (linked to `--idea-id` / `--branch-id`) -> `@fish` runs Phase A smoke (on AutoDL via `dsh-remote`) & Phase B detached job -> `@fish` syncs metrics/artifacts to local mirror, commits cleanly, logs factual `research add-evidence`, runs `validate_<exp>.py`, posts `AUDIT_HANDOFF` -> `@dragon` audits Commit SHA + synced metrics/code -> `@dragon` posts `AUDIT_VERDICT` to `@cat`.
- **Loop C (Evidence-Backed Paper Writing)**: `@cat` updates `paper/evidence_ledger.md`, `paper/*.tex`, and `.synapse/PROJECT_STATE.md`, then closes Loop C.

## 3. PI-Owned Research State & Idea Evolution (v2.3)

Reference guides: `.synapse/docs/research_state_guide.md`, `.synapse/docs/research_mde_template.md`.

1. **Single Human Owner (`PI Authority`)**:
   - **ONLY `User (PI)`** (authenticated by `--actor pi` + `~/.herdr-pi-seal/pi_seal.token`) may initialize or evolve **Formal Idea Versions** (`I_t -> I_{t+1}` via `research pi-construct`), issue Branch Decisions (`SELECT` / `KEEP-ALIVE` / `EXPERIMENT` / `PRUNE` via `research branch-decide`), or run `split-idea` / `merge-ideas`.
   - Agents (`@cat`, `@dragon`, `@fish`) have **Read-Only** access to Formal Ideas and **append-only** write rights to annotations, Candidate Proposals (`~I_{t+1}`), branch suggestions, reviews, and Evidence records (`EV-*`). Violations are blocked in code AND checked by `.synapse/research/integrity_ledger.json` + Git `pre-commit` hook (`research verify-integrity`).
2. **Continuous Evolution Chain (`I_t -> Delta I_t -> ~I_{t+1} -> I_{t+1}`) & Anti-Drift**:
   - **State Update vs Idea Evolution**: Routine factual updates (`research add-evidence`, `research annotate`) NEVER mutate `Formal Idea I_t` (negative or anomalous runs do NOT cause silent drift).
   - **Formal Evolution**: Candidate revisions start as a **Proposal (`~I_{t+1}`, `research propose` or `explore export-proposal`)** -> undergo `@dragon` unanchored review (`verify --idea-id` + `review-proposal` + MDE `probe --mde`) -> are rendered side-by-side (`research compare-view`) -> and are selectively constructed by `User` via `Accept | Partial | Custom | Reject | Defer`.
3. **Logical Branch (`br_*`) vs Git Branch**:
   - Research hypotheses branch logically in `.synapse/research/branches/` (preserving `KEEP-ALIVE` / `EXPERIMENT` alternatives even after `PRUNE`), decoupled from code-implementation Git branches.
