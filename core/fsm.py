#!/usr/bin/env python3
"""Experiment Evidence Chain Manifests, FSM transitions, and Code-Enforced Gates."""

from __future__ import annotations

import pathlib
import subprocess
from typing import Any

from .protocol import (
    VALID_EXP_STATUSES,
    VALID_TIERS,
    VALID_VERDICTS,
    ensure_project_dirs,
    file_sha256,
    lookup_message_meta,
    now_iso,
    parse_flat_yaml,
    synapse_dir,
    with_lock,
    yaml_escape,
)
from .research import (
    is_research_initialized,
    load_idea_version,
    research_dir,
    verify_integrity,
)

# Standardized FSM stages for every experiment manifest
VALID_STAGES = (
    "IDEA_DRAFT",
    "LOOP_A_REVIEW",
    "AWAITING_PI_GATE",
    "AWAITING_DISPATCH",
    "DISPATCHED_FISH",
    "PHASE_A_SMOKE",
    "PHASE_B_RUNNING",
    "CRASHED_RECOVERY",
    "AUDIT_QUEUE",
    "REVISION_NEEDED",
    "VERIFIED_LGTM",
    "LOOP_C_CLOSED",
)

# Required machine-checkable section headers in a T2 Executable Spec (for @fish / DSH)
REQUIRED_SPEC_SECTIONS = (
    "[INPUTS & DIGESTS]",
    "[ENV & REPRO CONTRACT]",
    "[PHASE A: FALSIFYING SMOKE GATE]",
    "[STAGES & FREEZE POINTS]",
    "[ANTI-SHORTCUT & VALIDATOR]",
    "[BUDGET CAP & DEFER ORDER]",
)

# Required sections in a Context Bridge Packet (for A + B dynamic conversation merging)
REQUIRED_BRIDGE_SECTIONS = (
    "[ESTABLISHED FACTS]",
    "[REJECTED PATHS]",
    "[ARTIFACTS & CODE PATHS]",
    "[IMPACT ON ACTIVE THREAD]",
    "[OPEN QUESTIONS]",
)

# Required sections in an Idea-Catalyst Card (returned by @fish after a SPECULATIVE probe)
REQUIRED_CATALYST_SECTIONS = (
    "[OBSERVED ANOMALY]",
    "[QUANTITATIVE EVIDENCE]",
    "[CANDIDATE HYPOTHESIS]",
    "[SUGGESTED NEXT STEP]",
)

# Required 3-layer separation in Fish's Observation Feed (feeding Human-Cat Open-Ended Exploration)
REQUIRED_OBSERVATION_SECTIONS = (
    "[OBSERVATION]",
    "[INTERPRETATION]",
    "[OPEN QUESTIONS]",
)

# Required sections in an Unanchored Independent Verification Bundle sent to @dragon (v2.2)
REQUIRED_VERIFY_BUNDLE_SECTIONS = (
    "[RAW PROBLEM & CANDIDATE IDEAS]",
    "[RAW EVIDENCE & FISH OBSERVATIONS]",
    "[EQUIVALENCE CHECK SET]",
    "[RECONSTRUCTION ASK]",
)

MANIFEST_FIELD_ORDER = (
    "experiment_id",
    "tier",
    "stage",
    "revision",
    "gate_approved",
    "gate_approved_by",
    "gate_decision_id",
    "backend_id",
    "remote_host",
    "remote_epoch",
    "git_commit",
    "dirty_diff_sha256",
    "config",
    "seed",
    "environment",
    "command",
    "validator_cmd",
    "validator_rc",
    "metrics_file",
    "metrics_sha256",
    "artifacts",
    "status",
    "audit_verdict",
    "audit_report",
    "updated_at",
)


def manifest_path(project: pathlib.Path, exp_id: str) -> pathlib.Path:
    return synapse_dir(project) / "manifests" / f"{exp_id}.yaml"


def render_manifest_yaml(data: dict[str, Any]) -> str:
    lines = ["# Synapse v2 Experiment Evidence Chain Manifest"]
    for k in MANIFEST_FIELD_ORDER:
        lines.append(f"{k}: {yaml_escape(data.get(k, ''))}")
    for k, v in data.items():
        if k not in MANIFEST_FIELD_ORDER:
            lines.append(f"{k}: {yaml_escape(v)}")
    return "\n".join(lines) + "\n"


def load_manifest(project: pathlib.Path, exp_id: str) -> dict[str, Any]:
    p = manifest_path(project, exp_id)
    if not p.exists():
        return {}
    return parse_flat_yaml(p.read_text(encoding="utf-8"))


def upsert_manifest(project: pathlib.Path, exp_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    rt = ensure_project_dirs(project)
    mp = manifest_path(project, exp_id)

    def _op() -> dict[str, Any]:
        existing = load_manifest(project, exp_id)
        data: dict[str, Any] = {
            "experiment_id": exp_id,
            "tier": existing.get("tier", "T2"),
            "stage": existing.get("stage", "IDEA_DRAFT"),
            "revision": existing.get("revision", 1),
            "gate_approved": existing.get("gate_approved", False),
            "gate_approved_by": existing.get("gate_approved_by", ""),
            "gate_decision_id": existing.get("gate_decision_id", ""),
            "backend_id": existing.get("backend_id", ""),
            "remote_host": existing.get("remote_host", ""),
            "remote_epoch": existing.get("remote_epoch", 1),
            "git_commit": existing.get("git_commit", ""),
            "dirty_diff_sha256": existing.get("dirty_diff_sha256", ""),
            "config": existing.get("config", ""),
            "seed": existing.get("seed", ""),
            "environment": existing.get("environment", ""),
            "command": existing.get("command", ""),
            "validator_cmd": existing.get("validator_cmd", ""),
            "validator_rc": existing.get("validator_rc", ""),
            "metrics_file": existing.get("metrics_file", ""),
            "metrics_sha256": existing.get("metrics_sha256", ""),
            "artifacts": existing.get("artifacts", ""),
            "status": existing.get("status", "planned"),
            "audit_verdict": existing.get("audit_verdict", "pending"),
            "audit_report": existing.get("audit_report", ""),
        }
        for k, v in updates.items():
            if v is not None:
                data[k] = v

        mf = data.get("metrics_file")
        if mf:
            mf_path = pathlib.Path(str(mf))
            if not mf_path.is_absolute():
                mf_path = project / mf_path
            sha = file_sha256(mf_path)
            if sha:
                data["metrics_sha256"] = sha

        data["updated_at"] = now_iso()
        tmp = mp.with_suffix(".yaml.tmp")
        tmp.write_text(render_manifest_yaml(data), encoding="utf-8")
        tmp.replace(mp)
        return data

    return with_lock(rt / "board.lock", _op)


def validate_markdown_sections(file_path: pathlib.Path, required_sections: tuple[str, ...]) -> list[str]:
    if not file_path.is_file():
        return [f"File not found: {file_path}"]
    text = file_path.read_text(encoding="utf-8", errors="replace")
    missing = [sec for sec in required_sections if sec not in text]
    return [f"Missing required section `{sec}` in {file_path.name}" for sec in missing]


def validate_spec_file(file_path: pathlib.Path) -> list[str]:
    return validate_markdown_sections(file_path, REQUIRED_SPEC_SECTIONS)


def validate_bridge_file(file_path: pathlib.Path) -> list[str]:
    return validate_markdown_sections(file_path, REQUIRED_BRIDGE_SECTIONS)


def validate_catalyst_file(file_path: pathlib.Path) -> list[str]:
    return validate_markdown_sections(file_path, REQUIRED_CATALYST_SECTIONS)


def validate_observation_file(file_path: pathlib.Path) -> list[str]:
    return validate_markdown_sections(file_path, REQUIRED_OBSERVATION_SECTIONS)


def validate_verify_bundle_file(file_path: pathlib.Path) -> list[str]:
    return validate_markdown_sections(file_path, REQUIRED_VERIFY_BUNDLE_SECTIONS)


def check_git_clean_commit(workdir: pathlib.Path, expected_commit: str) -> list[str]:
    errors: list[str] = []
    if not (workdir / ".git").exists():
        return errors
    try:
        st = subprocess.run(
            ["git", "-C", str(workdir), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if st.returncode == 0 and st.stdout.strip():
            errors.append(f"Git working tree in {workdir} is dirty; commit cleanly before T2 AUDIT_HANDOFF.")
        head = subprocess.run(
            ["git", "-C", str(workdir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if head.returncode == 0 and expected_commit:
            actual = head.stdout.strip()
            if not actual.startswith(expected_commit) and not expected_commit.startswith(actual):
                errors.append(f"HEAD ({actual[:12]}) does not match handed-off commit ({expected_commit[:12]}).")
    except Exception as exc:
        errors.append(f"Git clean check failed: {exc}")
    return errors


def resolve_ref_path(project: pathlib.Path, ref: str) -> pathlib.Path:
    p = pathlib.Path(ref)
    if p.is_absolute():
        return p
    return (project / p).resolve()


def _add_unique(items: list[str], agent: str, *, front: bool = False) -> None:
    if agent in items:
        return
    if front:
        items.insert(0, agent)
    else:
        items.append(agent)


def _demote_to_fyi(norm_targets: list[str], norm_fyi: list[str], agent: str) -> list[str]:
    if agent in norm_targets:
        norm_targets = [t for t in norm_targets if t != agent]
        _add_unique(norm_fyi, agent)
    return norm_targets


def _resolve_support_requester(project: pathlib.Path, reply_to: str, norm_targets: list[str]) -> str:
    """Determine whether a Fish report/observation replies directly to @dragon or routes to @cat."""
    parent = lookup_message_meta(project, reply_to) if reply_to else None
    if parent and parent.get("from") == "dragon":
        return "dragon"
    if norm_targets == ["dragon"]:
        return "dragon"
    return "cat"


def _apply_requester_route(
    norm_targets: list[str],
    norm_fyi: list[str],
    requester: str,
) -> list[str]:
    """Route direct support responses back to requester; shield @dragon when requester is @cat."""
    if requester == "dragon":
        _add_unique(norm_targets, "dragon", front=True)
        if "cat" not in norm_targets:
            _add_unique(norm_fyi, "cat")
        return norm_targets
    norm_targets = _demote_to_fyi(norm_targets, norm_fyi, "dragon")
    _add_unique(norm_targets, "cat", front=True)
    return norm_targets


def _preserve_parent_t2_manifest(manifest: dict[str, Any], effective_tier: str) -> bool:
    """Prevent T0/T1 support probes referencing a parent T2 exp_id from overwriting its T2 state."""
    return bool(manifest) and str(manifest.get("tier") or "") == "T2" and effective_tier in ("T0", "T1")


def enforce_post_gates(
    project: pathlib.Path,
    *,
    kind: str,
    sender: str,
    targets: list[str],
    fyi: list[str],
    exp_id: str,
    tier: str | None,
    commit: str,
    verdict: str | None,
    refs: list[str],
    reply_to: str = "",
    idea_id: str = "",
    idea_version: int = 0,
    branch_id: str = "",
    fish_workdir: pathlib.Path | None = None,
    check_git: bool = False,
) -> tuple[list[str], list[str], list[str], dict[str, Any]]:
    """Validate Code-Enforced Gates and normalize routing (T2 Single Authority + direct @dragon<->@fish support).

    Returns (errors, normalized_targets, normalized_fyi, manifest_stage_updates).
    """
    errors: list[str] = []
    norm_targets = list(targets)
    norm_fyi = list(fyi)
    stage_updates: dict[str, Any] = {}

    if is_research_initialized(project):
        if idea_id:
            try:
                load_idea_version(project, idea_id, version=idea_version or None)
            except ValueError as exc:
                errors.append(f"Research reference check failed: {exc}")
        if branch_id and not (research_dir(project) / "branches" / f"{branch_id}.json").is_file():
            errors.append(f"Research Branch '{branch_id}' not found in .synapse/research/branches/.")

    manifest = load_manifest(project, exp_id) if exp_id else {}
    manifest_tier = str(manifest.get("tier") or "")
    if tier:
        effective_tier = tier
    elif sender == "dragon" and kind == "SPEC_DISPATCH":
        # Default @dragon experiment support requests to T0 (or T1 if manifest is T1) so they never hijack T2.
        effective_tier = manifest_tier if manifest_tier in ("T0", "T1") else "T0"
    else:
        effective_tier = manifest_tier or "T2"

    if effective_tier not in VALID_TIERS:
        errors.append(f"Invalid tier: {effective_tier}")

    if kind == "PROPOSAL_REVIEW":
        if exp_id:
            stage_updates["stage"] = "LOOP_A_REVIEW"
            stage_updates["tier"] = effective_tier

    elif kind == "OBSERVATION_FEED":
        # @fish supplies separated Observation / Interpretation / Open Questions; replies to requester directly
        if not refs:
            errors.append("OBSERVATION_FEED requires --ref pointing to a 3-section Observation Memo markdown file.")
        else:
            o_errs = validate_observation_file(resolve_ref_path(project, refs[0]))
            if o_errs:
                errors.append("OBSERVATION_FEED check failed: " + "; ".join(o_errs))
        requester = _resolve_support_requester(project, reply_to, norm_targets)
        norm_targets = _apply_requester_route(norm_targets, norm_fyi, requester)

    elif kind == "INDEPENDENT_VERIFY":
        # v2.2 Anti-Anchoring Verification: requires raw idea + raw evidence + equivalence set + reconstruction ask
        if sender not in ("cat", "user"):
            errors.append(f"Only @cat or @user may send INDEPENDENT_VERIFY to @dragon (got @{sender}).")
        if not refs:
            errors.append("INDEPENDENT_VERIFY requires --ref pointing to a 4-section Unanchored Verification Bundle.")
        else:
            v_errs = validate_verify_bundle_file(resolve_ref_path(project, refs[0]))
            if v_errs:
                errors.append("INDEPENDENT_VERIFY bundle check failed: " + "; ".join(v_errs))
        _add_unique(norm_targets, "dragon", front=True)
        if exp_id:
            stage_updates["stage"] = "LOOP_A_REVIEW"
            stage_updates["tier"] = effective_tier

    elif kind == "GATE_REQUEST":
        if exp_id:
            stage_updates["stage"] = "AWAITING_PI_GATE"

    elif kind == "GATE_APPROVED":
        if sender != "user":
            errors.append("Only @user (Human PI) may send GATE_APPROVED.")
        if exp_id:
            stage_updates["gate_approved"] = True
            stage_updates["gate_approved_by"] = "user"
            stage_updates["stage"] = "AWAITING_DISPATCH"

    elif kind == "SPEC_DISPATCH":
        # T2 official Paper-Milestone specs remain @cat-only (+ PI Gate); T0/T1 support experiments may be sent by @dragon too.
        if "fish" in norm_targets:
            if effective_tier == "T2" and sender != "cat":
                errors.append(
                    f"Single Command Authority violation: only @cat may send T2 SPEC_DISPATCH to @fish "
                    f"(got @{sender}; @dragon may dispatch T0/T1 support/verification experiments directly)."
                )
            elif effective_tier in ("T0", "T1") and sender not in ("cat", "dragon", "user"):
                errors.append(
                    f"Single Command Authority violation: only @cat, @dragon, or @user may send {effective_tier} SPEC_DISPATCH to @fish (got @{sender})."
                )
        if not exp_id:
            errors.append("SPEC_DISPATCH requires --exp <exp_id>.")
        if effective_tier == "T2":
            if is_research_initialized(project):
                ri = verify_integrity(project)
                if not ri["ok"]:
                    errors.append("Research Integrity violation: " + "; ".join(ri["errors"][:3]))
            if not manifest.get("gate_approved"):
                errors.append(
                    f"Gate violation: T2 experiment '{exp_id}' has gate_approved=false. "
                    f"Run `synapse.py gate-approve --project ... --exp {exp_id}` after PI approval first."
                )
            spec_ok = False
            spec_errors: list[str] = []
            for r in refs:
                rp = resolve_ref_path(project, r)
                errs = validate_spec_file(rp)
                if not errs:
                    spec_ok = True
                    break
                spec_errors.extend(errs)
            if not refs:
                errors.append("T2 SPEC_DISPATCH requires at least one --ref pointing to a 6-section Executable Spec.")
            elif not spec_ok:
                errors.append("T2 SPEC_DISPATCH failed 6-section Spec check: " + "; ".join(spec_errors[:6]))
        if sender == "dragon" and "cat" not in norm_targets:
            _add_unique(norm_fyi, "cat")
        if exp_id and not _preserve_parent_t2_manifest(manifest, effective_tier):
            stage_updates["stage"] = "DISPATCHED_FISH"
            stage_updates["tier"] = effective_tier

    elif kind == "PHASE_A_REPORT":
        if exp_id and not _preserve_parent_t2_manifest(manifest, effective_tier):
            stage_updates["stage"] = "PHASE_A_SMOKE"
            if commit:
                stage_updates["git_commit"] = commit

    elif kind == "AUDIT_HANDOFF":
        if not exp_id:
            errors.append("AUDIT_HANDOFF requires --exp <exp_id>.")
        if effective_tier == "T2":
            if is_research_initialized(project):
                ri = verify_integrity(project)
                if not ri["ok"]:
                    errors.append("Research Integrity violation: " + "; ".join(ri["errors"][:3]))
            if not commit:
                errors.append("T2 AUDIT_HANDOFF requires --commit <SHA>.")
            if not manifest:
                errors.append(f"T2 AUDIT_HANDOFF requires an existing manifest for '{exp_id}'.")
            else:
                if not manifest.get("metrics_sha256"):
                    errors.append(f"T2 manifest '{exp_id}' is missing metrics_sha256 (run `synapse.py manifest --metrics-file ...`).")
                vrc = manifest.get("validator_rc", "")
                if str(vrc) != "0":
                    errors.append(f"T2 manifest '{exp_id}' requires validator_rc == 0 before AUDIT_HANDOFF (current: {vrc!r}).")
            if check_git and fish_workdir and commit:
                errors.extend(check_git_clean_commit(fish_workdir, commit))
        if exp_id and not _preserve_parent_t2_manifest(manifest, effective_tier):
            stage_updates["stage"] = "AUDIT_QUEUE"
            if commit:
                stage_updates["git_commit"] = commit
            stage_updates["audit_verdict"] = "pending"

    elif kind == "AUDIT_VERDICT":
        if sender != "dragon":
            errors.append(f"Only @dragon may issue AUDIT_VERDICT (got @{sender}).")
        if verdict not in VALID_VERDICTS:
            errors.append(f"AUDIT_VERDICT requires --verdict in {VALID_VERDICTS}.")
        # Enforce Single Command Authority on T2 revision verdicts: action target MUST be @cat; move @fish to fyi!
        norm_targets = _demote_to_fyi(norm_targets, norm_fyi, "fish")
        _add_unique(norm_targets, "cat", front=True)
        if exp_id:
            stage_updates["audit_verdict"] = verdict
            stage_updates["stage"] = "VERIFIED_LGTM" if verdict == "LGTM" else "REVISION_NEEDED"

    elif kind == "LOOP_C_CLOSE":
        if sender != "cat":
            errors.append("Only @cat may issue LOOP_C_CLOSE.")
        if is_research_initialized(project):
            ri = verify_integrity(project)
            if not ri["ok"]:
                errors.append("Research Integrity violation: " + "; ".join(ri["errors"][:3]))
        if exp_id:
            m_verdict = str(manifest.get("audit_verdict") or "pending")
            m_status = str(manifest.get("status") or "")
            if m_verdict != "LGTM" and m_status not in ("failed", "negative"):
                errors.append(
                    f"LOOP_C_CLOSE blocked: experiment '{exp_id}' has audit_verdict={m_verdict!r}. "
                    "Paper claims require @dragon LGTM (or explicit failed/negative status)."
                )
            stage_updates["stage"] = "LOOP_C_CLOSED"

    elif kind == "CONTEXT_BRIDGE":
        if not refs:
            errors.append("CONTEXT_BRIDGE requires --ref pointing to a Bridge Packet markdown file.")
        else:
            b_errs = validate_bridge_file(resolve_ref_path(project, refs[0]))
            if b_errs:
                errors.append("CONTEXT_BRIDGE packet check failed: " + "; ".join(b_errs))

    elif kind == "SURVEY_DISPATCH":
        # Direct Search-Digest / Verification Offloading: @cat, @dragon, or @user may dispatch literature support directly to @fish.
        if "fish" in norm_targets and sender not in ("cat", "dragon", "user"):
            errors.append(f"Only @cat, @dragon, or @user may send SURVEY_DISPATCH to @fish (got @{sender}).")
        if "dragon" in norm_targets:
            norm_targets = [t for t in norm_targets if t != "dragon"]
        if sender == "dragon" and "cat" not in norm_targets:
            _add_unique(norm_fyi, "cat")
        if not refs:
            errors.append("SURVEY_DISPATCH requires --ref pointing to a Survey Brief markdown file with seed URLs.")

    elif kind == "SURVEY_REPORT":
        # @fish returns structured digested survey directly to the requester (@dragon if @dragon asked, else @cat).
        if not refs:
            errors.append("SURVEY_REPORT requires --ref pointing to the generated survey report markdown file.")
        else:
            rp = resolve_ref_path(project, refs[0])
            if not rp.is_file():
                errors.append(f"SURVEY_REPORT file not found: {rp}")
        requester = _resolve_support_requester(project, reply_to, norm_targets)
        norm_targets = _apply_requester_route(norm_targets, norm_fyi, requester)

    elif kind == "SPECULATIVE":
        # Speculative Research: low-priority surplus-capacity exploration for @fish without waking @dragon.
        if sender not in ("cat", "daemon"):
            errors.append(f"Only @cat or @daemon may dispatch SPECULATIVE probes (got @{sender}).")
        norm_targets = _demote_to_fyi(norm_targets, norm_fyi, "dragon")

    elif kind == "IDEA_CATALYST":
        # @fish turns surplus speculative compute into a structured Idea-Catalyst Card for @cat / User!
        if not refs:
            errors.append("IDEA_CATALYST requires --ref pointing to a 4-section Idea-Catalyst Card markdown file.")
        else:
            c_errs = validate_catalyst_file(resolve_ref_path(project, refs[0]))
            if c_errs:
                errors.append("IDEA_CATALYST card check failed: " + "; ".join(c_errs))
        norm_targets = _demote_to_fyi(norm_targets, norm_fyi, "dragon")
        _add_unique(norm_targets, "cat", front=True)

    elif kind == "BLOCKED_ALERT":
        if exp_id:
            stage_updates["stage"] = "CRASHED_RECOVERY"

    return errors, norm_targets, norm_fyi, stage_updates
