#!/usr/bin/env python3
"""Loop-0 Human-Cat Open-Ended Exploration Observatory (Synapse v2.2.1 — Zero Quantization).

Design Principle:
- Exploration happens in a continuous, fluid space: NEVER block or quantize creativity with hard CLI gates.
- Rigor is strictly enforced downstream by @dragon (Independent Verification) and @fish (Reproducible Execution).
- This module provides an optional Shadow Idea Map, non-blocking epistemic advisories, and an
  Anti-Anchoring Verification Packager so raw ideas & raw Fish observations reach @dragon unspun.
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

from .protocol import ensure_project_dirs, now_iso, posix_path, synapse_dir, with_lock

EXPLORE_PHASES = ("EXPLORE", "EXPAND", "CLUSTER", "EVALUATE", "CLOSED")
VALID_ORIGINS = ("human", "cat", "fish_anomaly", "bridge", "joint")

# Suggested cognitive lenses (free-form strings are always accepted; never a closed enum!)
SUGGESTED_LENSES = (
    "MAINLINE",
    "REFRAME_THEORY",
    "INVERT_ASSUMPTION",
    "CROSS_DOMAIN_MAP",
    "REDEFINE_OBJECTIVE",
    "BOUNDARY_ANOMALY",
)


def idea_space_path(project: pathlib.Path) -> pathlib.Path:
    return ensure_project_dirs(project) / "idea_space.json"


def load_idea_space(project: pathlib.Path) -> dict[str, Any]:
    p = idea_space_path(project)
    if not p.exists():
        return {"schema_version": "2.2.1", "sessions": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("sessions"), dict):
            return data
    except Exception:
        pass
    return {"schema_version": "2.2.1", "sessions": {}}


def save_idea_space(project: pathlib.Path, data: dict[str, Any]) -> None:
    p = idea_space_path(project)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def init_exploration_session(project: pathlib.Path, *, session_id: str, topic: str) -> dict[str, Any]:
    rt = ensure_project_dirs(project)

    def _op() -> dict[str, Any]:
        db = load_idea_space(project)
        if session_id in db["sessions"]:
            raise ValueError(f"Exploration session '{session_id}' already exists")
        sess = {
            "id": session_id,
            "topic": topic.strip(),
            "phase": "EXPLORE",
            "created_at": now_iso(),
            "updated_at": now_iso(),
            "ideas": [],
        }
        db["sessions"][session_id] = sess
        save_idea_space(project, db)
        return sess

    return with_lock(rt / "scheduler.lock", _op)


def add_idea_node(
    project: pathlib.Path,
    *,
    session_id: str,
    idea_id: str,
    title: str,
    origin: str = "joint",
    lens: str = "",
    summary: str = "",
    dissent: bool = False,
    dissent_note: str = "",
    evidence_refs: list[str] | None = None,
    cluster_id: str = "",
) -> dict[str, Any]:
    """Record a shadow idea note. Accepts ANY free-form `lens` without quantization."""
    if origin not in VALID_ORIGINS:
        origin = "joint"
    rt = ensure_project_dirs(project)

    def _op() -> dict[str, Any]:
        db = load_idea_space(project)
        sess = db["sessions"].get(session_id)
        if sess is None:
            raise ValueError(f"Exploration session '{session_id}' not found")
        if any(n.get("id") == idea_id for n in sess["ideas"]):
            raise ValueError(f"Idea '{idea_id}' already exists in session '{session_id}'")

        node = {
            "id": idea_id,
            "title": title.strip(),
            "origin": origin,
            "lens": (lens or "").strip(),
            "summary": summary.strip(),
            "dissent": bool(dissent),
            "dissent_note": dissent_note.strip(),
            "evidence_refs": list(evidence_refs or []),
            "cluster_id": cluster_id.strip(),
            "added_in_phase": sess["phase"],
            "created_at": now_iso(),
        }
        sess["ideas"].append(node)
        sess["updated_at"] = now_iso()
        save_idea_space(project, db)
        return node

    return with_lock(rt / "scheduler.lock", _op)


def assign_cluster(project: pathlib.Path, *, session_id: str, idea_id: str, cluster_id: str) -> dict[str, Any]:
    rt = ensure_project_dirs(project)

    def _op() -> dict[str, Any]:
        db = load_idea_space(project)
        sess = db["sessions"].get(session_id)
        if sess is None:
            raise ValueError(f"Exploration session '{session_id}' not found")
        for node in sess["ideas"]:
            if node.get("id") == idea_id:
                node["cluster_id"] = cluster_id.strip()
                sess["updated_at"] = now_iso()
                save_idea_space(project, db)
                return dict(node)
        raise ValueError(f"Idea '{idea_id}' not found in session '{session_id}'")

    return with_lock(rt / "scheduler.lock", _op)


def compute_coverage_stats(sess: dict[str, Any]) -> dict[str, Any]:
    ideas = sess.get("ideas") or []
    lenses_used = sorted({str(n.get("lens") or n.get("operator") or "") for n in ideas if (n.get("lens") or n.get("operator"))})
    non_mainline_lenses = [ln for ln in lenses_used if ln.upper() != "MAINLINE"]
    origins = sorted({str(n.get("origin", "")) for n in ideas if n.get("origin")})
    dissent_count = sum(1 for n in ideas if n.get("dissent"))
    clusters = sorted({str(n.get("cluster_id")) for n in ideas if n.get("cluster_id")})
    return {
        "total_ideas": len(ideas),
        "lenses_used": lenses_used,
        "non_mainline_lenses": non_mainline_lenses,
        "non_mainline_lens_count": len(non_mainline_lenses),
        "origins": origins,
        "dissent_count": dissent_count,
        "cluster_count": len(clusters),
    }


def build_soft_advisories(sess: dict[str, Any], target_phase: str = "") -> list[str]:
    """Non-blocking epistemic reminders (NEVER rejects user or Cat)."""
    stats = compute_coverage_stats(sess)
    advisories: list[str] = []
    if stats["total_ideas"] <= 1 and target_phase in ("CLUSTER", "EVALUATE"):
        advisories.append("Advisory: only 1 direction recorded so far; feel free to proceed or spend 30s testing an alternative angle.")
    if stats["non_mainline_lens_count"] == 0 and target_phase in ("CLUSTER", "EVALUATE"):
        advisories.append("Advisory: no non-mainline lens noted yet (e.g. reframing theory, inverting assumption, or boundary anomaly).")
    if stats["dissent_count"] == 0 and stats["total_ideas"] >= 2 and target_phase == "EVALUATE":
        advisories.append("Advisory: zero dissenting branches recorded — double-check whether Cat & User converged too quickly.")
    return advisories


def advance_exploration_phase(
    project: pathlib.Path,
    *,
    session_id: str,
    target_phase: str,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Fluid phase transition (NEVER blocks on phase skips or operator counts; emits soft advisories only)."""
    if target_phase not in EXPLORE_PHASES:
        return False, [f"Invalid target phase {target_phase!r}; expected one of {EXPLORE_PHASES}"], {}
    rt = ensure_project_dirs(project)

    def _op() -> tuple[bool, list[str], dict[str, Any]]:
        db = load_idea_space(project)
        sess = db["sessions"].get(session_id)
        if sess is None:
            return False, [f"Exploration session '{session_id}' not found"], {}

        prev = sess["phase"]
        advisories = build_soft_advisories(sess, target_phase=target_phase)
        if prev == "EXPLORE" and target_phase == "EVALUATE":
            advisories.insert(0, "Advisory: jumped directly from EXPLORE -> EVALUATE (bypassing EXPAND/CLUSTER). Allowed — proceeding cleanly.")

        sess["phase"] = target_phase
        sess["updated_at"] = now_iso()
        save_idea_space(project, db)
        return True, advisories, {"session": sess, "stats": compute_coverage_stats(sess)}

    return with_lock(rt / "scheduler.lock", _op)


def render_unanchored_bundle(
    *,
    title: str,
    topic: str,
    candidates: list[dict[str, Any]],
    siblings: list[dict[str, Any]],
    evidence_refs: list[str],
    phase_label: str = "DIRECT",
) -> str:
    lines = [
        f"# Unanchored Independent Verification Bundle: `{title}`",
        "",
        f"- **Topic**: {topic}",
        f"- **Source Phase**: `{phase_label}` | **Generated**: `{now_iso()}`",
        "- **Anti-Anchoring Notice**: Strips persuasive brainstorming conclusions. "
        "Please audit raw logic, math, hidden assumptions, novelty, and substantive equivalence independently.",
        "",
        "## [RAW PROBLEM & CANDIDATE IDEAS]",
    ]
    for idx, c in enumerate(candidates, 1):
        cid = c.get("id") or f"C{idx}"
        origin = c.get("origin") or "joint"
        lens = c.get("lens") or "untagged"
        dissent_tag = f" | **DISSENT PRESERVED**: {c.get('dissent_note') or 'unresolved disagreement'}" if c.get("dissent") else ""
        summary_part = f" — {c['summary']}" if c.get("summary") else ""
        lines.append(f"- **`{cid}`** (`origin={origin}`, `lens={lens}`{dissent_tag}): **{c['title']}**{summary_part}")

    lines.append("")
    lines.append("## [RAW EVIDENCE & FISH OBSERVATIONS]")
    if evidence_refs:
        for ref in evidence_refs:
            lines.append(f"- `{posix_path(ref)}`")
    else:
        lines.append("- *(No prior experiment artifacts attached yet — theoretical/conceptual verification)*")

    lines.append("")
    lines.append("## [EQUIVALENCE CHECK SET]")
    if siblings:
        for idx, s in enumerate(siblings, 1):
            sid = s.get("id") or f"S{idx}"
            dissent_tag = " [DISSENT]" if s.get("dissent") else ""
            summary_part = f" — {s['summary']}" if s.get("summary") else ""
            lines.append(f"- **`{sid}`** (`lens={s.get('lens') or 'untagged'}`{dissent_tag}): {s['title']}{summary_part}")
    else:
        lines.append("- *(No sibling branches attached; check equivalence against known prior-art formulations)*")

    lines.append("")
    lines.append("## [RECONSTRUCTION ASK]")
    lines.append("1. Independently audit math/logic soundness and reconstruct key derivations from first principles.")
    lines.append("2. Expose hidden assumptions, counterexamples, and whether novelty claims hold.")
    lines.append("3. Judge whether any candidate/sibling ideas are merely surface-different yet substantively equivalent.")
    lines.append("4. Propose the sharpest falsification experiment and verification path (plus Steelman viable version).")
    return "\n".join(lines) + "\n"


def export_unanchored_verification_bundle(
    project: pathlib.Path,
    *,
    session_id: str,
    candidate_ids: list[str],
    out_path: pathlib.Path | None = None,
) -> tuple[pathlib.Path, list[str]]:
    """Export an Anti-Anchoring Verification Bundle from ANY exploration phase (zero blocking)."""
    db = load_idea_space(project)
    sess = db["sessions"].get(session_id)
    if sess is None:
        raise ValueError(f"Exploration session '{session_id}' not found")

    idea_map = {n["id"]: n for n in sess.get("ideas") or []}
    missing = [cid for cid in candidate_ids if cid not in idea_map]
    if missing:
        raise ValueError(f"Candidate idea(s) not found in '{session_id}': {missing}")

    selected = [idea_map[cid] for cid in candidate_ids]
    siblings = [n for n in (sess.get("ideas") or []) if n["id"] not in candidate_ids]

    all_evidence: list[str] = []
    for n in selected + siblings:
        for ref in n.get("evidence_refs") or []:
            if ref not in all_evidence:
                all_evidence.append(ref)

    target = out_path or (synapse_dir(project) / "artifacts" / f"verify_bundle_{session_id}.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    text = render_unanchored_bundle(
        title=session_id,
        topic=sess["topic"],
        candidates=selected,
        siblings=siblings,
        evidence_refs=all_evidence,
        phase_label=sess["phase"],
    )
    target.write_text(text, encoding="utf-8")
    advisories = build_soft_advisories(sess, target_phase="EVALUATE")
    return target, advisories


def build_proposal_draft_payload(
    project: pathlib.Path,
    *,
    session_id: str,
    candidate_ids: list[str],
    base_idea_id: str,
) -> dict[str, Any]:
    """Convert Loop-0 exploration ideas into structured inputs for a Candidate Proposal (DRAFT, never formal I_t)."""
    db = load_idea_space(project)
    sess = db["sessions"].get(session_id)
    if sess is None:
        raise ValueError(f"Exploration session '{session_id}' not found")
    idea_map = {n["id"]: n for n in sess.get("ideas") or []}
    missing = [cid for cid in candidate_ids if cid not in idea_map]
    if missing:
        raise ValueError(f"Candidate idea(s) not found in '{session_id}': {missing}")

    selected = [idea_map[cid] for cid in candidate_ids]
    primary = selected[0]
    alts = [
        f"{n.get('id')}: {n.get('title')}" + (f" — {n['summary']}" if n.get("summary") else "")
        for n in selected[1:]
    ]
    evidence: list[str] = []
    questions: list[str] = []
    for n in selected:
        for ref in n.get("evidence_refs") or []:
            if ref not in evidence:
                evidence.append(ref)
        if n.get("dissent"):
            questions.append(f"Resolve dissent on {n.get('id')}: {n.get('dissent_note') or n.get('title')}")
    return {
        "base_idea_id": base_idea_id,
        "motivation": f"Loop-0 exploration ({session_id}): {sess.get('topic', '')}",
        "proposed_changes": {
            "candidate_title": primary.get("title", ""),
            "candidate_summary": primary.get("summary", ""),
            "selected_nodes": [{"id": n.get("id"), "title": n.get("title"), "lens": n.get("lens")} for n in selected],
        },
        "supporting_evidence": evidence,
        "alternative_proposals": alts,
        "unresolved_questions": questions,
    }


def build_direct_verify_bundle(
    project: pathlib.Path,
    *,
    slug: str,
    topic: str,
    ideas: list[str],
    dissents: list[str] | None = None,
    siblings: list[str] | None = None,
    evidence_refs: list[str] | None = None,
    out_path: pathlib.Path | None = None,
) -> tuple[pathlib.Path, list[str]]:
    """Zero-ceremony direct Unanchored Verification Bundle (no Loop-0 session required!)."""
    cand_nodes = [{"id": f"I{i}", "title": txt, "origin": "joint", "lens": "direct"} for i, txt in enumerate(ideas, 1)]
    for j, dtxt in enumerate(dissents or [], 1):
        cand_nodes.append({"id": f"D{j}", "title": dtxt, "origin": "cat", "lens": "dissent", "dissent": True, "dissent_note": "Preserved dissent"})
    sib_nodes = [{"id": f"S{k}", "title": stxt, "lens": "sibling"} for k, stxt in enumerate(siblings or [], 1)]

    advisories: list[str] = []
    if len(cand_nodes) == 1 and not sib_nodes:
        advisories.append("Advisory: sending a single mainline idea without alternatives/dissent; allowed — Dragon will still check prior-art equivalence.")
    if not evidence_refs:
        advisories.append("Advisory: no raw Fish observation/artifact attached (pure conceptual verification).")

    target = out_path or (synapse_dir(project) / "artifacts" / f"verify_bundle_{slug}.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    text = render_unanchored_bundle(
        title=slug,
        topic=topic,
        candidates=cand_nodes,
        siblings=sib_nodes,
        evidence_refs=list(evidence_refs or []),
        phase_label="DIRECT",
    )
    target.write_text(text, encoding="utf-8")
    return target, advisories
