# Herdr + Synapse (v2.3)

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](./LICENSE)

**A local-sovereign, zero-interference Multi-Agent Research OS built on top of [Herdr](https://github.com/herdrdev/herdr).**

`Herdr + Synapse` coordinates three cross-family AI CLI harnesses in isolated Git worktrees inside one terminal multiplexer session, combining **open-ended Human–AI co-exploration** with **code-enforced reproducibility gates, immutable commit-SHA audits, and PI-owned research state evolution**.

> **Core Governing Law**
> $$T_{\mathrm{HERDR}} \approx \min\left(T_{\mathrm{GPT}},\; T_{\mathrm{Gemini}},\; T_{\mathrm{Idea}}\right), \qquad T_{\mathrm{Idea}} = f\left(T_{\mathrm{Human}},\; T_{\mathrm{Cat}},\; \mathrm{Cov}(H, A)\right)$$
> *Maximize search-space coverage before optimizing solution quality — while locking downstream execution and paper claims behind cryptographic digests, immutable Git commit SHAs, and independent cross-family verification.*

---

## 1. Why This Architecture? (Three-Way Separation of Powers)

| Role | Default Harness | Exclusive Workspace | Core Responsibility |
| :--- | :--- | :--- | :--- |
| **Human PI (`User`)** | Control / External Terminal | Repo + `~/.herdr-pi-seal` | Core intuition, final approval gates, formal Idea version construction (`I_t -> I_{t+1}`), branch decisions (`SELECT`/`KEEP-ALIVE`/`EXPERIMENT`/`PRUNE`) |
| **`@cat`** (Research Manager & Lead Writer) | `agy` (Antigravity CLI) | `<ProjectDir>` (`main`) | Loop-0 co-exploration, 4-stage intent compilation (`INTAKE` -> `Proposal IR` -> 6-section `Spec` -> 1-page decision card), `paper/` & `specs/` |
| **`@dragon`** (Red Team / Steelman & Auditor) | `codex` (Codex CLI) | `<Worktrees>\dragon` (`audit/dragon-review`) | Unanchored idea stress-testing (`INDEPENDENT_VERIFY`), Red-Team + Steelman reviews, commit-SHA code/math/metrics audits (`LGTM`/`NEEDS_REVISION`) |
| **`@fish`** (Experimentalist & Coder) | `dsh` (`dsh headless --json` via `fish_pane.py`) | `<Worktrees>\fish` (`feat/fish-exp`) | High-throughput coding, Phase A falsifying smoke gates, Phase B local or `dsh-remote` GPU runs, literature digestion (`SURVEY_DISPATCH`), MDE probes |

### Key Capabilities (v2.3)
- **Zero Desktop Interference**: Isolates `ANTIGRAVITY_CLI_CONFIG_DIR`, `CODEX_HOME`, and `DSH_HOME` under `%USERPROFILE%\.herdr-research-v2\` so running desktop GUIs (`Antigravity`, `Codex`, `DeepSeek Harness`) are never modified or locked.
- **Persistent Control Plane & Windows Resilience (`synapse_daemon.py`)**: Priority-ordered (`P0 > P1 > P2`) inbox delivery, rate-limit `cooldown` deferral, stale GPU `lease` reclamation, opportunistic `SPECULATIVE` backfill probes, automatic `agent_not_found` pane-ID alias recovery, and retry-hardened `atomic_write_text()` against transient Windows file read locks (`WinError 5`/`32`).
- **Role Hygiene & Safety Guardrails (`v2.3.1`)**: Enforces clear human-centered translation by `@cat` (zero Codex/DeepSeek jargon leakage), academic defensive framing for `@dragon` safety compatibility, and strict delegation of all code audits/checks to `@fish`.
- **Localhost Web Control Bridge (`herdr_web_host.py`)**: Zero-dependency stdlib HTTP + SSE dashboard bound to `127.0.0.1` for external port forwarding (e.g., WireGuard / SSH tunnels), supporting persistent custom passwords (`~/.herdr-pi-seal/web_host.token`), `--no-auth` for already-isolated private VPN ports, `--read-only`, live pane streaming, and remote PI Gate approval.
- **Dual Compute Backend (`machine_profile.json`)**:
  - **`local` mode**: Run `@fish` directly on your local workstation GPU (`OpenProcess` PID watchdog).
  - **`dsh_remote` mode**: Keep a constant local mirror path while hot-swapping remote GPU servers (e.g., AutoDL / SSH hosts) via `scripts/switch_autodl.ps1` with `remote_epoch` tracking and stale-heartbeat watchdogs.
- **PI-Owned Formal Research State (`core/research.py`)**:
  - Enforces $I_t \to \Delta I_t \to \tilde{I}_{t+1} \to I_{t+1}$: agents can append evidence (`EV-*`), annotations, logical branches (`br_*`), and candidate proposals ($\tilde{I}_{t+1}$), while **only the Human PI** (verified via out-of-workspace `~/.herdr-pi-seal/pi_seal.token` + integrity SHA-256 ledger + Git `pre-commit` hook) can mutate formal Idea versions or branch decisions.
- **Code-Enforced FSM Gates (`core/fsm.py`)**:
  - Blocks `T2 SPEC_DISPATCH` unless `gate_approved == true` and all 6 required Spec sections exist.
  - Blocks `T2 AUDIT_HANDOFF` unless clean `git commit`, `metrics_sha256`, and `validator_rc == 0` are recorded.
  - Blocks `LOOP_C_CLOSE` unless verified `audit_verdict` is present.

---

## 2. Repository Layout

```text
herdr-synapse/
├── synapse.py                 # Main CLI: typed envelopes, FSM gates, explore/verify/research primitives
├── synapse_daemon.py          # Persistent priority router, cooldown scheduler, lease reaper & backfill
├── fish_pane.py               # @fish pane daemon wrapping `dsh headless --json` with live NDJSON bubbles
├── herdr_web_host.py          # Zero-dependency localhost Web UI & SSE bridge for external remote control
├── core/                      # Pure stdlib kernel (fsm, protocol, research, exploration, profile, scheduler, web_bridge)
├── configs/
│   ├── dsh-fish.patch.example.yml        # Clean example DSH model/provider overlay (copy -> dsh-fish.patch.yml)
│   ├── machine_profile.example.json      # Example remote GPU (dsh-remote) profile
│   ├── machine_profile.local.example.json# Example local workstation GPU profile
│   └── research.gitignore                # Recommended .gitignore rules for target research repos
├── scripts/
│   ├── bootstrap_v2.ps1       # Zero-interference Windows installer into %USERPROFILE%\.herdr-research-v2
│   ├── launch_team_v2.ps1     # Workspace-agnostic 3-pane launcher + .synapse initializer + daemon starter
│   ├── start_cat_v2.ps1       # Concise launcher helper for @cat (agy) with full add-dir permissions
│   ├── start_web_host.ps1     # Loopback Web Host launcher with password / no-auth / read-only options
│   └── switch_autodl.ps1      # One-command remote GPU host switcher preserving local mirror path
├── templates/synapse/         # Charter, role prompts (cat/dragon/fish), and structured card/spec docs
├── docs/                      # Architecture & paradigm comparisons (ARCHITECTURE_AND_COMPARISON.md)
├── tests/                     # Standalone stdlib unittest suites (27 integration & unit tests across 4 files)
├── LICENSE                    # Apache License 2.0 (matching upstream Herdr)
└── NOTICE                     # Upstream Herdr attribution & third-party runtime notice
```

---

## 3. Prerequisites

- **OS**: Windows 10/11 (PowerShell 5.1+ / Windows Terminal `wt` recommended) — Python core (`synapse.py`, `synapse_daemon.py`, `core/*`) is stdlib-only (`Python 3.12+`).
- **[Herdr](https://github.com/herdrdev/herdr)** (`herdr.exe` on `PATH` or under `~/.herdr/packages/standalone/releases`).
- **Git** (`>= 2.30`, with `git worktree` support).
- **Agent CLIs** (installed & authenticated by you separately):
  - `agy` (Antigravity CLI)
  - `codex` (OpenAI Codex CLI)
  - `dsh` (DeepSeek Harness CLI)

---

## 4. Quick Start

### Step 1: Verify Unit & Integration Tests (Zero Side Effects)
```powershell
python3.12 tests\test_v2_core.py
python3.12 tests\test_v23_research.py
python3.12 tests\test_v23_workflow.py
python3.12 tests\test_v23_web_host.py
```

### Step 2: Bootstrap Isolated Runtime (`%USERPROFILE%\.herdr-research-v2`)
Choose either **local workstation GPU** or **remote GPU (`dsh-remote`)** mode:
```powershell
# Option A: Local GPU workstation
powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap_v2.ps1 -BackendMode local

# Option B: Control workstation + remote GPU server (via dsh-remote)
powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap_v2.ps1 -BackendMode dsh_remote
```
Then customize inside `%USERPROFILE%\.herdr-research-v2\`:
1. `machine_profile.json` — workstation name, GPU spec, or remote host/port/mirror path.
2. `configs\dsh-fish.patch.yml` — your provider, model slug, and API key env var (copied automatically from `dsh-fish.patch.example.yml`).

*(Tip: use `-CatModel` and `-DragonModel` in `launch_team_v2.ps1` to override default `@cat` / `@dragon` model slugs.)*

### Step 3: Initialize PI Seal (Run in an External User Terminal, NOT inside an Agent Pane)
```powershell
python3.12 "$env:USERPROFILE\.herdr-research-v2\synapse.py" research init-pi-seal --project "D:\Research\MyProject"
```
This creates your out-of-repo token at `%USERPROFILE%\.herdr-pi-seal\pi_seal.token` and stores only its SHA-256 digest in `.synapse/research/integrity_ledger.json`. **Never commit `pi_seal.token` or `.herdr-pi-seal/` to Git.**

### Step 4: Launch the 3-Pane Research Team on Any Git Repository
```powershell
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\.herdr-research-v2\scripts\launch_team_v2.ps1" `
  -ProjectDir "D:\Research\MyProject"

# Open the 3-pane multiplexer UI (Windows Terminal `wt` recommended)
herdr --session myproject-research-v2
```
If upgrading an existing `.synapse/` v1 workspace without losing `BOARD.md`, `manifests/`, or `runtime/`, add `-UpgradePrompts` (never pass `-Reset` unless you intend to recreate panes).

---

## 5. Localhost Web Host & Remote Control (Optional)

Monitor `@cat`, `@dragon`, and `@fish`, send prompts, approve PI Gates, and stream live terminal output from a zero-dependency web console bound safely to `127.0.0.1`:

```powershell
# Default: persistent token saved at %USERPROFILE%\.herdr-pi-seal\web_host.token (30-day HttpOnly cookie)
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\.herdr-research-v2\scripts\start_web_host.ps1" `
  -ProjectDir "D:\Research\MyProject" -Port 8765

# Custom short password (persisted BOM-safely to web_host.token)
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\.herdr-research-v2\scripts\start_web_host.ps1" `
  -ProjectDir "D:\Research\MyProject" -Port 8765 -Password "your-custom-password"

# Private WireGuard / SSH tunnel on an isolated loopback port (skip extra browser login)
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\.herdr-research-v2\scripts\start_web_host.ps1" `
  -ProjectDir "D:\Research\MyProject" -Port 8765 -NoAuth
```

Use `-ReadOnly` to disable all Herdr/Synapse mutating actions, or `-NoPiEvolve` (`--no-pi-evolve`) to block formal `branch-decide` / `pi-construct` actions from the browser.

---

## 6. Switching Remote GPU Hosts (Optional `dsh-remote` Mode)

Keep your local mirror directory unchanged while rotating cloud GPU instances:
```powershell
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\.herdr-research-v2\scripts\switch_autodl.ps1" `
  -ProjectDir "D:\Research\MyProject" `
  -HostName "connect.example.com" -Port 22222 -GpuSpec "RTX 4090 24GB" -UpdateMeta
```

---

## 7. Security & Open-Source Hygiene

- **No secrets in repo**: `machine_profile.json`, `configs/dsh-fish.patch.yml`, `.herdr-pi-seal/`, `*.token`, `auth.json`, `.credentials.yaml`, `machines.json`, and `known_hosts.json` are excluded via `.gitignore`.
- **Target repo `.gitignore`**: Copy `configs/research.gitignore` rules into your research repository so volatile `.synapse/runtime/` queues, logs, and raw `runs/` binaries stay untracked while immutable `CHARTER.md`, `BOARD.md`, `manifests/`, `specs/`, and `.synapse/research/` state remain version-controlled.

---

## 8. License

Licensed under the **Apache License, Version 2.0** — see [LICENSE](./LICENSE) and [NOTICE](./NOTICE) for full terms and upstream **Herdr** attribution.
