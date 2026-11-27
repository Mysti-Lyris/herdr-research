#!/usr/bin/env python3
"""PI-owned Research State, Candidate Proposals, Logical Branches, and Append-Only Evidence (Herdr v2.3).

Highest Design Law:
    I_t  --[Analysis]-->  Delta I_t  --[Proposal]-->  ~I_{t+1}  --[PI Construction]-->  I_{t+1}

- Formal Idea versions (`ideas/<id>/versions/vNNN.{json,md}`) are IMMUTABLE once approved by PI.
- Agents (`@cat`, `@dragon`, `@fish`) may record State Updates (`annotations/`, `evidence/`) and
  Candidate Proposals (`proposals/`) or Logical Branch proposals (`branches/`), NEVER Formal Evolution.
- Formal Evolution (`init-idea`, `pi-construct`, `branch-decide`, `split-idea`, `merge-ideas`)
  is hard-restricted to PI outside agent pane environments and protected by Option A PI Seal +
  integrity hash ledger verification.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import secrets
import stat
import sys
from typing import Any

from .protocol import append_jsonl, ensure_project_dirs, file_sha256, now_iso, posix_path, read_jsonl, synapse_dir, with_lock

PROPOSAL_STATUSES = ("DRAFT", "PENDING_PI", "ACCEPTED", "REJECTED", "DEFERRED")
BRANCH_DECISIONS = ("PROPOSED", "SELECT", "KEEP-ALIVE", "EXPERIMENT", "PRUNE")
IDEA_STATUSES = ("ACTIVE", "SUPERSEDED", "SPLIT", "MERGED", "PAUSED", "ARCHIVED")
EVIDENCE_OUTCOMES = ("positive", "negative", "inconclusive", "anomaly", "repro", "literature")
ASSUMPTION_STATUSES = ("untested", "supported", "contested", "falsified")
CONFIDENCE_LEVELS = ("high", "medium", "low")
EVOLUTION_TYPES = ("refine", "pivot", "branch_propose", "merge", "split", "threat_model_change", "pi_direct")
EVAL_DIMENSIONS = (
    "goal_coverage",
    "security_assumptions",
    "technical_feasibility",
    "complexity",
    "compatibility",
    "novelty",
    "evidence_strength",
    "reversibility",
)

# Environment variables set inside Herdr/DSH/Codex/Agy worker panes; PI-only mutations reject these.
AGENT_PANE_ENV_MARKERS = (
    "HERDR_PANE_ID",
    "DSH_HOME",
    "CODEX_HOME",
    "ANTIGRAVITY_CLI_CONFIG_DIR",
    "HERDR_AGENT_NAME",
)


def default_pi_seal_path() -> pathlib.Path:
    return pathlib.Path.home() / ".herdr-pi-seal" / "pi_seal.token"


def research_dir(project: pathlib.Path) -> pathlib.Path:
    return synapse_dir(project) / "research"


def ensure_research_dirs(project: pathlib.Path) -> pathlib.Path:
    ensure_project_dirs(project)
    rd = research_dir(project)
    for sub in ("ideas", "proposals", "branches", "experiments", "evidence", "decisions"):
        (rd / sub).mkdir(parents=True, exist_ok=True)
    return rd


def _lock_path(project: pathlib.Path) -> pathlib.Path:
    return ensure_project_dirs(project) / "research.lock"


def _read_json(path: pathlib.Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _write_text_atomic(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _write_json_atomic(path: pathlib.Path, data: Any) -> None:
    _write_text_atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _mark_readonly(path: pathlib.Path) -> None:
    try:
        os.chmod(path, stat.S_IREAD)
    except OSError:
        pass


def _ensure_new_file(path: pathlib.Path, kind_label: str) -> None:
    if path.exists():
        raise PermissionError(f"Immutability violation: {kind_label} '{path.name}' already exists and cannot be overwritten.")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.encode("utf-8"))


def normalize_actor(actor: str) -> str:
    cleaned = (actor or "").strip().lstrip("@").lower()
    if cleaned == "user":
        return "pi"
    if cleaned in ("pi", "cat", "dragon", "fish"):
        return cleaned
    raise ValueError(f"Unknown actor {actor!r}; expected one of pi/user, cat, dragon, fish.")


def detect_agent_pane_env(env: dict[str, str] | None = None) -> list[str]:
    source = env if env is not None else os.environ
    return [k for k in AGENT_PANE_ENV_MARKERS if str(source.get(k) or "").strip()]


def is_research_initialized(project: pathlib.Path) -> bool:
    rd = research_dir(project)
    return (rd / "integrity_ledger.jsonl").is_file() or (rd / "active.json").is_file()


def check_role_permission(actor: str, action: str) -> str:
    """Enforce Phase 1 role matrix at code level; returns normalized actor."""
    norm = normalize_actor(actor)
    if action == "READ_IDEA":
        return norm
    if action == "STATE_UPDATE":
        # cat, fish, dragon (reviews/observations), pi allowed — NEVER touches versions/
        return norm
    if action == "PROPOSE":
        return norm
    if action == "REVIEW_PROPOSAL":
        if norm not in ("dragon", "pi", "cat"):
            raise PermissionError(f"Actor @{norm} cannot review proposals.")
        return norm
    if action == "PI_EVOLVE":
        if norm != "pi":
            raise PermissionError(
                f"PI Ownership violation: '{norm}' is strictly forbidden from modifying Formal Idea versions, "
                "deciding Research Branches, or forging PI decisions. Only PI may confirm evolution."
            )
        return norm
    raise ValueError(f"Unknown permission action: {action}")


def init_pi_seal(
    project: pathlib.Path,
    *,
    seal_path: pathlib.Path | None = None,
    force: bool = False,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Initialize external Option A PI seal token (outside workspace) & record only its digest in repo."""
    markers = detect_agent_pane_env(env)
    if markers:
        raise PermissionError(
            f"PI Seal initialization blocked inside agent pane environment ({', '.join(markers)}). "
            "Run from PI's standalone terminal."
        )
    rd = ensure_research_dirs(project)
    sp = seal_path or default_pi_seal_path()
    sp.parent.mkdir(parents=True, exist_ok=True)
    if sp.is_file() and not force:
        token = sp.read_text(encoding="utf-8").strip()
        if not token:
            token = secrets.token_hex(32)
            _write_text_atomic(sp, token + "\n")
    else:
        token = secrets.token_hex(32)
        _write_text_atomic(sp, token + "\n")
    try:
        os.chmod(sp, 0o600)
    except OSError:
        pass

    digest = _sha256_text(token)
    auth = {
        "schema_version": "2.3",
        "seal_sha256": digest,
        "require_seal": True,
        "updated_at": now_iso(),
    }
    _write_json_atomic(rd / "pi_authority.json", auth)
    return {"seal_path": str(sp), "seal_sha256": digest, "authority_file": str(rd / "pi_authority.json")}


def verify_pi_authority(
    project: pathlib.Path,
    *,
    actor: str,
    expected_confirm: str,
    confirm_phrase: str = "",
    seal_path: pathlib.Path | None = None,
    env: dict[str, str] | None = None,
    input_fn=None,
) -> dict[str, Any]:
    """Verify Option A physical PI confirmation: role == pi, not an agent pane, seal match, confirm phrase."""
    norm = check_role_permission(actor, "PI_EVOLVE")
    markers = detect_agent_pane_env(env)
    if markers:
        raise PermissionError(
            f"PI Ownership blocked: detected agent pane environment marker(s) {markers}. "
            "Agents in Herdr/Codex/Agy/DSH panes cannot impersonate PI."
        )

    rd = ensure_research_dirs(project)
    auth_file = rd / "pi_authority.json"
    if not auth_file.is_file():
        raise PermissionError(
            "PI Seal not initialized for this repository (`pi_authority.json` missing). "
            "Run `synapse.py research init-pi-seal --project ...` from PI terminal first."
        )
    auth = _read_json(auth_file, {})
    expected_digest = str(auth.get("seal_sha256") or "").strip()
    sp = seal_path or default_pi_seal_path()
    if auth.get("require_seal", True):
        if not sp.is_file():
            raise PermissionError(f"PI Seal token not found at '{sp}'. Agents without PI home seal cannot confirm evolution.")
        token = sp.read_text(encoding="utf-8").strip()
        if not token or _sha256_text(token) != expected_digest:
            raise PermissionError("PI Seal mismatch against repository `pi_authority.json`.")

    provided = (confirm_phrase or "").strip()
    if not provided:
        if input_fn is not None:
            provided = str(input_fn(f"Type exact confirmation '{expected_confirm}': ")).strip()
        elif sys.stdin is not None and sys.stdin.isatty():
            provided = input(f"Type exact confirmation '{expected_confirm}': ").strip()
        else:
            raise PermissionError(
                f"PI confirmation required in non-interactive mode: pass `--confirm \"{expected_confirm}\"` "
                "with valid PI Seal outside agent panes."
            )

    if provided != expected_confirm:
        raise PermissionError(f"PI confirmation phrase mismatch (expected {expected_confirm!r}, got {provided!r}).")

    return {
        "actor": norm,
        "seal_verified": True,
        "seal_sha256_prefix": expected_digest[:12],
        "confirm_phrase": expected_confirm,
        "tty": bool(sys.stdin is not None and sys.stdin.isatty()),
    }


def _ledger_path(project: pathlib.Path) -> pathlib.Path:
    return ensure_research_dirs(project) / "integrity_ledger.jsonl"


def _compute_ledger_entry_hash(entry: dict[str, Any]) -> str:
    payload = {k: entry[k] for k in ("seq", "ts", "kind", "rel_path", "file_sha256", "actor", "decision_id", "prev_hash")}
    return _sha256_text(json.dumps(payload, sort_keys=True, ensure_ascii=False))


def _record_integrity(
    project: pathlib.Path,
    *,
    kind: str,
    rel_path: str,
    full_path: pathlib.Path,
    actor: str,
    decision_id: str,
) -> dict[str, Any]:
    lp = _ledger_path(project)
    existing = read_jsonl(lp)
    prev_hash = str(existing[-1]["entry_hash"]) if existing else "GENESIS"
    seq = len(existing) + 1
    entry = {
        "seq": seq,
        "ts": now_iso(),
        "kind": kind,
        "rel_path": posix_path(rel_path),
        "file_sha256": file_sha256(full_path),
        "actor": actor,
        "decision_id": decision_id,
        "prev_hash": prev_hash,
    }
    entry["entry_hash"] = _compute_ledger_entry_hash(entry)
    append_jsonl(lp, entry)
    return entry


def verify_integrity(project: pathlib.Path) -> dict[str, Any]:
    """Verify integrity_ledger chain, file SHA-256 parity, and detect unauthorized mutations across ideas/proposals/branches."""
    rd = research_dir(project)
    if not rd.exists():
        return {"ok": True, "initialized": False, "checked": 0, "errors": []}

    lp = rd / "integrity_ledger.jsonl"
    errors: list[str] = []
    entries = read_jsonl(lp) if lp.is_file() else []
    tracked_paths: set[str] = set()
    decision_records: dict[str, dict[str, Any]] = {}
    idea_ledger_versions: dict[str, int] = {}
    prev_hash = "GENESIS"

    for idx, item in enumerate(entries, 1):
        if int(item.get("seq") or 0) != idx:
            errors.append(f"Ledger seq mismatch at line {idx}: got {item.get('seq')!r}")
        if str(item.get("prev_hash") or "") != prev_hash:
            errors.append(f"Ledger chain broken at seq {idx} ({item.get('rel_path')})")
        expected_entry_hash = _compute_ledger_entry_hash(item)
        if str(item.get("entry_hash") or "") != expected_entry_hash:
            errors.append(f"Ledger self-hash tampered at seq {idx} ({item.get('rel_path')})")
        prev_hash = str(item.get("entry_hash") or "")

        rel = posix_path(str(item.get("rel_path") or ""))
        tracked_paths.add(rel)
        target = rd / rel
        if not target.is_file():
            errors.append(f"Ledger-tracked immutable file missing: {rel}")
            continue
        actual_sha = file_sha256(target)
        if actual_sha != str(item.get("file_sha256") or ""):
            errors.append(
                f"TAMPER DETECTED: '{rel}' SHA-256 changed after {item.get('decision_id')} confirmation!"
            )
            continue
        if item.get("kind") == "PI_DECISION":
            dec_data = _read_json(target, {})
            if dec_data and dec_data.get("decision_id"):
                decision_records[str(dec_data["decision_id"])] = dec_data
        elif item.get("kind") == "IDEA_VERSION":
            m_id = re.match(r"^ideas/([^/]+)/versions/v(\d+)\.json$", rel)
            if m_id:
                idea_ledger_versions[m_id.group(1)] = max(idea_ledger_versions.get(m_id.group(1), 0), int(m_id.group(2)))

    # 1. Check for unauthorized un-ledgered immutable artifacts on disk
    protected_patterns = ("ideas/*/versions/v*.json", "ideas/*/versions/v*.md", "decisions/PI-DEC-*.json", "evidence/EV-*.json")
    for pat in protected_patterns:
        for fp in sorted(rd.glob(pat)):
            rel = posix_path(fp.relative_to(rd))
            if rel not in tracked_paths:
                errors.append(f"Unauthorized un-ledgered protected file on disk: {rel}")

    # 2. Verify idea meta latest_version matches ledger-recorded version
    if (rd / "ideas").exists():
        for mp in sorted((rd / "ideas").glob("*/meta.json")):
            meta = _read_json(mp, {})
            iid = mp.parent.name
            lv = int(meta.get("latest_version") or 0)
            if lv != idea_ledger_versions.get(iid, 0):
                errors.append(f"Idea '{iid}' meta latest_version={lv} diverges from ledger ({idea_ledger_versions.get(iid, 0)})")

    # 3. Verify finalized proposals & decided branches trace back to a real PI_DECISION in ledger
    if (rd / "proposals").exists():
        for pp in sorted((rd / "proposals").glob("*/proposal.json")):
            prop = _read_json(pp, {})
            st = prop.get("status")
            if st in ("ACCEPTED", "REJECTED", "DEFERRED"):
                did = str((prop.get("pi_resolution") or {}).get("decision_id") or "")
                if did not in decision_records:
                    errors.append(f"Proposal '{pp.parent.name}' marked {st} without verified PI decision '{did}'.")

    if (rd / "branches").exists():
        for bp in sorted((rd / "branches").glob("*.json")):
            br = _read_json(bp, {})
            st = br.get("status")
            if st and st != "PROPOSED":
                hist = br.get("decision_history") or []
                last_dec = hist[-1] if hist else {}
                did = str(last_dec.get("decision_id") or "")
                dec_rec = decision_records.get(did)
                matched = False
                if dec_rec:
                    for item in dec_rec.get("branch_decisions") or []:
                        if item.get("branch_id") == br.get("branch_id") and item.get("to") == st:
                            matched = True
                            break
                if not matched:
                    errors.append(f"Branch '{bp.stem}' status {st} lacks matching ledger PI decision '{did}'.")

    return {
        "ok": len(errors) == 0,
        "initialized": is_research_initialized(project),
        "checked": len(entries),
        "errors": errors,
    }


def _next_counter_id(directory: pathlib.Path, prefix: str, width: int = 4) -> str:
    max_num = 0
    pat = re.compile(rf"^{re.escape(prefix)}(\d+)")
    if directory.exists():
        for p in directory.iterdir():
            m = pat.match(p.stem)
            if m:
                max_num = max(max_num, int(m.group(1)))
    return f"{prefix}{max_num + 1:0{width}d}"


def _sync_project_decisions_md(project: pathlib.Path, *, decision_id: str, title: str, summary: str, by: str) -> None:
    dec_file = synapse_dir(project) / "DECISIONS.md"
    stamp = now_iso()[:16].replace("T", " ")
    if not dec_file.exists():
        dec_file.write_text(f"# Research Decisions Log ({project.name})\n", encoding="utf-8")
    with dec_file.open("a", encoding="utf-8") as f:
        f.write(f"\n- **[{decision_id}]** ({stamp}, by `{by}`) **{title}**: {summary}\n")


def _record_pi_decision(
    project: pathlib.Path,
    *,
    action: str,
    auth_info: dict[str, Any],
    idea_id: str,
    from_version: int,
    to_version: int,
    proposal_ids: list[str] | None = None,
    branch_decisions: list[dict[str, Any]] | None = None,
    note: str = "",
) -> dict[str, Any]:
    rd = ensure_research_dirs(project)
    dec_id = _next_counter_id(rd / "decisions", "PI-DEC-")
    dec_path = rd / "decisions" / f"{dec_id}.json"
    _ensure_new_file(dec_path, "PI decision")
    rec = {
        "schema_version": "2.3",
        "decision_id": dec_id,
        "action": action,
        "actor": auth_info["actor"],
        "idea_id": idea_id,
        "from_version": from_version,
        "to_version": to_version,
        "proposal_ids": list(proposal_ids or []),
        "branch_decisions": list(branch_decisions or []),
        "note": note.strip(),
        "seal_verified": bool(auth_info.get("seal_verified")),
        "seal_sha256_prefix": auth_info.get("seal_sha256_prefix", ""),
        "confirm_phrase": auth_info.get("confirm_phrase", ""),
        "ts": now_iso(),
    }
    _write_json_atomic(dec_path, rec)
    _mark_readonly(dec_path)
    _record_integrity(
        project,
        kind="PI_DECISION",
        rel_path=f"decisions/{dec_id}.json",
        full_path=dec_path,
        actor=auth_info["actor"],
        decision_id=dec_id,
    )
    _sync_project_decisions_md(
        project,
        decision_id=dec_id,
        title=f"{action} ({idea_id} v{from_version}->v{to_version})",
        summary=note or f"proposals={proposal_ids or []}",
        by=auth_info["actor"],
    )
    return rec


def _load_active(project: pathlib.Path) -> dict[str, Any]:
    return _read_json(
        research_dir(project) / "active.json",
        {"schema_version": "2.3", "active_idea_id": "", "active_version": 0, "selected_branches": [], "updated_at": ""},
    )


def _save_active(project: pathlib.Path, data: dict[str, Any]) -> None:
    data["updated_at"] = now_iso()
    _write_json_atomic(research_dir(project) / "active.json", data)


def _render_idea_markdown(idea: dict[str, Any]) -> str:
    lines = [
        f"# Formal Idea `{idea['idea_id']}` — v{idea['version']}: {idea['title']}",
        "",
        f"- **Version**: `v{idea['version']}` (parent: `v{idea.get('parent_version', 0)}`)",
        f"- **Status**: `{idea['current_status']}`",
        f"- **Approved By**: `{idea['approved_by']}` at `{idea['approved_at']}`",
        f"- **Source Proposals**: {', '.join(f'`{p}`' for p in (idea.get('source_proposals') or [])) or '`PI_DIRECT`'}",
        f"- **Decisions**: {', '.join(f'`{d}`' for d in (idea.get('decision_history') or []))}",
        "",
        "## 1. Problem Definition",
        idea["problem_definition"],
        "",
        "## 2. Core Hypothesis",
        idea["core_hypothesis"],
        "",
        "## 3. Assumptions",
    ]
    for idx, a in enumerate(idea.get("assumptions") or [], 1):
        if isinstance(a, dict):
            lines.append(f"- **`{a.get('id', f'A{idx}')}`**: {a.get('statement', '')}")
        else:
            lines.append(f"- **`A{idx}`**: {a}")
    lines += [
        "",
        "## 4. Threat Model & Security / Isolation Scope",
        idea.get("threat_model_scope") or "(unspecified)",
        "",
        "## 5. Linked Branches, Evidence & Commits (Snapshot at Confirmation)",
        f"- **Research Branches**: {', '.join(f'`{b}`' for b in (idea.get('research_branches') or [])) or '(none yet)'}",
        f"- **Supporting Evidence**: {', '.join(f'`{e}`' for e in (idea.get('evidence') or [])) or '(none yet)'}",
        f"- **Experiments**: {', '.join(f'`{x}`' for x in (idea.get('experiments') or [])) or '(none yet)'}",
        f"- **Open Questions**: {', '.join(str(q) for q in (idea.get('open_questions') or [])) or '(none)'}",
        "",
        "## 6. PI Construction Note",
        idea.get("construction_note") or "(initial PI framing)",
        "",
    ]
    return "\n".join(lines)


def _normalize_assumptions(raw: list[Any] | None) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for idx, item in enumerate(raw or [], 1):
        if isinstance(item, dict):
            out.append({
                "id": str(item.get("id") or f"A{idx}"),
                "statement": str(item.get("statement") or "").strip(),
                "criticality": str(item.get("criticality") or "core"),
            })
        else:
            txt = str(item).strip()
            if txt:
                out.append({"id": f"A{idx}", "statement": txt, "criticality": "core"})
    return out


def _norm_statement_key(aid: str, statement: str) -> str:
    """Normalize an assumption statement for semantic identity comparison across versions."""
    s = " ".join(str(statement or "").split())
    if aid:
        s = re.sub(rf"^{re.escape(aid)}\s*[:：]\s*", "", s)
    return s.strip().lower()


def _build_initial_assumptions_status(
    assumptions: list[dict[str, str]],
    *,
    version: int,
    actor: str,
    ts: str,
    prior_map: dict[str, Any] | None = None,
    prior_version: int = 0,
    prior_statements: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build version-scoped active entries + by_version history for assumptions_status.json.

    Carries forward status/notes only when the assumption ID AND normalized statement match;
    changed or newly introduced assumptions start cleanly as `untested`.
    """
    old_by_ver = dict((prior_map or {}).get("by_version") or {})
    if prior_version and str(prior_version) not in old_by_ver and prior_map:
        legacy_flat: dict[str, Any] = {}
        for k, val in prior_map.items():
            if k == "by_version" or not isinstance(val, dict):
                continue
            entry = dict(val)
            entry.setdefault("idea_version", prior_version)
            if prior_statements and k in prior_statements and not entry.get("statement"):
                entry["statement"] = prior_statements[k]
            legacy_flat[k] = entry
        if legacy_flat:
            old_by_ver[str(prior_version)] = legacy_flat

    prev_snapshot = dict(old_by_ver.get(str(prior_version)) or {}) if prior_version else {}
    active_entries: dict[str, Any] = {}
    for a in assumptions:
        aid = str(a.get("id") or "")
        stmt = str(a.get("statement") or "")
        prev_entry = prev_snapshot.get(aid) if isinstance(prev_snapshot.get(aid), dict) else None
        prev_stmt = str((prev_entry or {}).get("statement") or (prior_statements or {}).get(aid) or "")
        same_meaning = bool(
            prev_entry
            and prev_stmt
            and _norm_statement_key(aid, prev_stmt) == _norm_statement_key(aid, stmt)
        )
        if same_meaning and prev_entry is not None:
            active_entries[aid] = {
                "idea_version": version,
                "statement": stmt,
                "status": str(prev_entry.get("status") or "untested"),
                "notes": list(prev_entry.get("notes") or []),
                "inherited_from_version": prior_version,
                "updated_by": str(prev_entry.get("updated_by") or actor),
                "updated_at": str(prev_entry.get("updated_at") or ts),
            }
        else:
            entry: dict[str, Any] = {
                "idea_version": version,
                "statement": stmt,
                "status": "untested",
                "notes": [],
                "updated_by": actor,
                "updated_at": ts,
            }
            if prev_entry is not None and prev_stmt:
                entry["supersedes"] = {
                    "version": prior_version,
                    "status": str(prev_entry.get("status") or "untested"),
                    "statement": prev_stmt,
                }
            active_entries[aid] = entry

    old_by_ver[str(version)] = {k: dict(v) for k, v in active_entries.items()}
    out = dict(active_entries)
    out["by_version"] = old_by_ver
    return out


def _resolve_assumptions_for_idea(project: pathlib.Path, idea: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return assumption statuses strictly scoped to `idea['version']` and matching statements."""
    rd = research_dir(project)
    apath = rd / "ideas" / idea["idea_id"] / "annotations" / "assumptions_status.json"
    raw = _read_json(apath, {})
    vnum = int(idea["version"])
    by_ver = raw.get("by_version") if isinstance(raw.get("by_version"), dict) else {}
    ver_bucket = by_ver.get(str(vnum)) if isinstance(by_ver.get(str(vnum)), dict) else {}

    resolved: dict[str, dict[str, Any]] = {}
    for a in idea.get("assumptions") or []:
        aid = str(a.get("id") or "")
        stmt = str(a.get("statement") or "")
        cand = ver_bucket.get(aid)
        if not isinstance(cand, dict):
            top = raw.get(aid)
            if isinstance(top, dict):
                top_v = top.get("idea_version")
                top_stmt = str(top.get("statement") or "")
                ver_ok = (top_v is None) or (int(top_v) == vnum)
                stmt_ok = (not top_stmt) or (_norm_statement_key(aid, top_stmt) == _norm_statement_key(aid, stmt))
                if ver_ok and stmt_ok:
                    cand = top
        elif cand.get("statement") and _norm_statement_key(aid, str(cand["statement"])) != _norm_statement_key(aid, stmt):
            cand = None

        if isinstance(cand, dict):
            resolved[aid] = dict(cand)
        else:
            resolved[aid] = {
                "idea_version": vnum,
                "statement": stmt,
                "status": "untested",
                "notes": [],
            }
    return resolved


def _write_immutable_idea_version(
    project: pathlib.Path,
    *,
    idea: dict[str, Any],
    decision_id: str,
    actor: str,
) -> tuple[pathlib.Path, pathlib.Path]:
    rd = ensure_research_dirs(project)
    vdir = rd / "ideas" / idea["idea_id"] / "versions"
    vdir.mkdir(parents=True, exist_ok=True)
    vnum = int(idea["version"])
    v_tag = f"v{vnum:03d}"
    json_path = vdir / f"{v_tag}.json"
    md_path = vdir / f"{v_tag}.md"
    _ensure_new_file(json_path, "Formal Idea version")
    _ensure_new_file(md_path, "Formal Idea markdown")

    md_text = _render_idea_markdown(idea)
    _write_json_atomic(json_path, idea)
    _write_text_atomic(md_path, md_text)
    _mark_readonly(json_path)
    _mark_readonly(md_path)

    rel_base = f"ideas/{idea['idea_id']}/versions/{v_tag}"
    _record_integrity(project, kind="IDEA_VERSION", rel_path=f"{rel_base}.json", full_path=json_path, actor=actor, decision_id=decision_id)
    _record_integrity(project, kind="IDEA_VERSION_MD", rel_path=f"{rel_base}.md", full_path=md_path, actor=actor, decision_id=decision_id)
    return json_path, md_path


def load_idea_version(project: pathlib.Path, idea_id: str, version: int | None = None) -> dict[str, Any]:
    rd = research_dir(project)
    meta = _read_json(rd / "ideas" / idea_id / "meta.json")
    if not meta:
        raise ValueError(f"Formal Idea '{idea_id}' does not exist.")
    v = int(version or meta.get("latest_version") or 1)
    data = _read_json(rd / "ideas" / idea_id / "versions" / f"v{v:03d}.json")
    if not data:
        raise ValueError(f"Formal Idea '{idea_id}' version v{v:03d} not found.")
    return data


def init_idea(
    project: pathlib.Path,
    *,
    actor: str,
    idea_id: str,
    title: str,
    problem_definition: str,
    core_hypothesis: str,
    assumptions: list[Any] | None = None,
    threat_model_scope: str = "",
    construction_note: str = "",
    open_questions: list[str] | None = None,
    confirm_phrase: str = "",
    seal_path: pathlib.Path | None = None,
    env: dict[str, str] | None = None,
    input_fn=None,
) -> dict[str, Any]:
    """Create initial PI-confirmed Formal Idea I_1 (PI ONLY)."""
    clean_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", idea_id.strip()).strip("_")
    if not clean_id:
        raise ValueError("Invalid idea_id")

    def _op() -> dict[str, Any]:
        rd = ensure_research_dirs(project)
        idir = rd / "ideas" / clean_id
        if (idir / "meta.json").exists():
            raise ValueError(f"Idea '{clean_id}' already exists; use `pi-construct` for new version.")
        expected = f"CONFIRM {clean_id} v1"
        auth = verify_pi_authority(
            project,
            actor=actor,
            expected_confirm=expected,
            confirm_phrase=confirm_phrase,
            seal_path=seal_path,
            env=env,
            input_fn=input_fn,
        )
        dec = _record_pi_decision(
            project,
            action="INIT_IDEA",
            auth_info=auth,
            idea_id=clean_id,
            from_version=0,
            to_version=1,
            note=construction_note or f"Initialized formal Idea I_1: {title}",
        )
        ts = now_iso()
        norm_assump = _normalize_assumptions(assumptions)
        idea = {
            "schema_version": "2.3",
            "idea_id": clean_id,
            "version": 1,
            "parent_version": 0,
            "parent_ideas": [],
            "title": title.strip(),
            "problem_definition": problem_definition.strip(),
            "core_hypothesis": core_hypothesis.strip(),
            "assumptions": norm_assump,
            "threat_model_scope": threat_model_scope.strip(),
            "current_status": "ACTIVE",
            "research_branches": [],
            "evidence": [],
            "experiments": [],
            "open_questions": [str(q).strip() for q in (open_questions or []) if str(q).strip()],
            "decision_history": [dec["decision_id"]],
            "related_commits": [],
            "source_proposals": ["PI_DIRECT"],
            "construction_note": construction_note.strip(),
            "approved_by": auth["actor"],
            "approved_at": ts,
        }
        vjson, vmd = _write_immutable_idea_version(project, idea=idea, decision_id=dec["decision_id"], actor=auth["actor"])
        (idir / "annotations").mkdir(parents=True, exist_ok=True)
        assump_status = _build_initial_assumptions_status(
            norm_assump,
            version=1,
            actor=auth["actor"],
            ts=ts,
        )
        _write_json_atomic(idir / "annotations" / "assumptions_status.json", assump_status)
        _write_json_atomic(
            idir / "meta.json",
            {
                "idea_id": clean_id,
                "latest_version": 1,
                "current_status": "ACTIVE",
                "created_at": ts,
                "updated_at": ts,
            },
        )
        act = _load_active(project)
        act["active_idea_id"] = clean_id
        act["active_version"] = 1
        _save_active(project, act)
        return {"idea": idea, "decision": dec, "version_file": str(vjson), "markdown_file": str(vmd)}

    return with_lock(_lock_path(project), _op)


def annotate_idea(
    project: pathlib.Path,
    *,
    actor: str,
    idea_id: str,
    assumption_id: str = "",
    assumption_status: str = "",
    note: str = "",
    open_question: str = "",
    source_ref: str = "",
) -> dict[str, Any]:
    """State Update (Delta I_t / cognition only): NEVER modifies Formal Idea versions/."""
    norm = check_role_permission(actor, "STATE_UPDATE")
    if assumption_status and assumption_status not in ASSUMPTION_STATUSES:
        raise ValueError(f"Invalid assumption_status {assumption_status!r}; expected one of {ASSUMPTION_STATUSES}")

    def _op() -> dict[str, Any]:
        idea = load_idea_version(project, idea_id)
        adir = research_dir(project) / "ideas" / idea_id / "annotations"
        adir.mkdir(parents=True, exist_ok=True)
        ts = now_iso()
        updated: dict[str, Any] = {"idea_id": idea_id, "observed_against_version": idea["version"]}

        if assumption_id:
            apath = adir / "assumptions_status.json"
            astat = _read_json(apath, {})
            cur_v = int(idea["version"])
            canonical_stmt = next(
                (str(a.get("statement") or "") for a in (idea.get("assumptions") or []) if a.get("id") == assumption_id),
                "",
            )
            by_ver = dict(astat.get("by_version") or {}) if isinstance(astat.get("by_version"), dict) else {}
            existing = astat.get(assumption_id)
            if isinstance(existing, dict):
                old_v = int(existing.get("idea_version") or 0)
                old_stmt = str(existing.get("statement") or "")
                ver_mismatch = bool(old_v and old_v != cur_v)
                stmt_mismatch = bool(
                    canonical_stmt
                    and old_stmt
                    and _norm_statement_key(assumption_id, old_stmt) != _norm_statement_key(assumption_id, canonical_stmt)
                )
                if ver_mismatch or stmt_mismatch:
                    hist_v = str(old_v or max(1, cur_v - 1))
                    hist_bucket = dict(by_ver.get(hist_v) or {})
                    hist_bucket.setdefault(assumption_id, dict(existing))
                    by_ver[hist_v] = hist_bucket
                    existing = None
            cur = dict(existing) if isinstance(existing, dict) else {
                "statement": canonical_stmt,
                "status": "untested",
                "notes": [],
            }
            cur["idea_version"] = cur_v
            if canonical_stmt:
                cur["statement"] = canonical_stmt
            if assumption_status:
                cur["status"] = assumption_status
            if note:
                cur.setdefault("notes", []).append(
                    {"by": norm, "note": note.strip(), "ref": source_ref, "ts": ts, "idea_version": cur_v}
                )
            cur["updated_by"] = norm
            cur["updated_at"] = ts
            astat[assumption_id] = cur
            ver_bucket = dict(by_ver.get(str(cur_v)) or {})
            ver_bucket[assumption_id] = dict(cur)
            by_ver[str(cur_v)] = ver_bucket
            astat["by_version"] = by_ver
            _write_json_atomic(apath, astat)
            updated["assumption"] = {assumption_id: cur}
        elif note:
            n_entry = {
                "by": norm,
                "idea_version": idea["version"],
                "note": note.strip(),
                "ref": source_ref,
                "ts": ts,
            }
            append_jsonl(adir / "notes.jsonl", n_entry)
            updated["note_entry"] = n_entry

        if open_question:
            q_entry = {
                "by": norm,
                "idea_version": idea["version"],
                "question": open_question.strip(),
                "ref": source_ref,
                "ts": ts,
            }
            append_jsonl(adir / "open_questions.jsonl", q_entry)
            updated["open_question"] = q_entry

        return updated

    return with_lock(_lock_path(project), _op)


def _render_proposal_markdown(prop: dict[str, Any]) -> str:
    lines = [
        f"# Candidate Proposal `{prop['proposal_id']}` (Status: `{prop['status']}`)",
        "",
        f"- **Created By**: `@{prop['created_by']}` at `{prop['created_at']}`",
        f"- **Target Idea**: `{prop['base_idea_id']}` (base `v{prop['base_version']}`)",
        f"- **Evolution Type**: `{prop['evolution_type']}`",
        "",
        "## 1. Current Formal Idea & Trigger Motivation (Delta I_t -> Why Evolve?)",
        prop["motivation"],
        "",
        "## 2. Candidate Construction (~I_{t+1} Proposed Changes)",
        "```json",
        json.dumps(prop.get("proposed_changes") or {}, indent=2, ensure_ascii=False),
        "```",
        "",
        "## 3. Supporting & Contradicting Evidence",
        f"- **Supporting**: {', '.join(f'`{x}`' for x in (prop.get('supporting_evidence') or [])) or '(none)'}",
        f"- **Contradicting**: {', '.join(f'`{x}`' for x in (prop.get('contradicting_evidence') or [])) or '(none)'}",
        "",
        "## 4. Assumptions, Expected Benefits & Potential Risks",
        "- **Assumptions**: " + ("; ".join(prop.get("assumptions") or []) or "(inherited)"),
        "- **Benefits**: " + (prop.get("expected_benefits") or "(unspecified)"),
        "- **Risks**: " + (prop.get("potential_risks") or "(unspecified)"),
        "",
        "## 5. Alternative Candidate Formulations",
    ]
    alts = prop.get("alternative_proposals") or []
    if alts:
        for i, alt in enumerate(alts, 1):
            lines.append(f"{i}. {alt}")
    else:
        lines.append("- *(Only single candidate listed; PI may still select partial changes or construct a distinct version.)*")
    lines += ["", "## 6. Unresolved Questions Requiring PI Judgment"]
    uqs = prop.get("unresolved_questions") or []
    for i, uq in enumerate(uqs, 1):
        lines.append(f"{i}. {uq}")
    if not uqs:
        lines.append("1. (none logged)")
    revs = prop.get("dragon_reviews") or []
    if revs:
        lines += ["", "## Independent Reviews (@dragon / Red Team)"]
        for rv in revs:
            lines.append(f"- **`@{rv['by']}`** ({rv['ts']}, stance=`{rv.get('stance', 'review')}`): {rv['assessment']}")
    lines.append("")
    return "\n".join(lines)


def create_proposal(
    project: pathlib.Path,
    *,
    actor: str,
    base_idea_id: str,
    motivation: str,
    proposed_changes: dict[str, Any],
    proposal_id: str = "",
    evolution_type: str = "refine",
    supporting_evidence: list[str] | None = None,
    contradicting_evidence: list[str] | None = None,
    assumptions: list[str] | None = None,
    expected_benefits: str = "",
    potential_risks: str = "",
    alternative_proposals: list[str] | None = None,
    unresolved_questions: list[str] | None = None,
    submit: bool = False,
) -> dict[str, Any]:
    """Create a Candidate Proposal (~I_{t+1}). NEVER mutates Formal Idea vNNN."""
    norm = check_role_permission(actor, "PROPOSE")
    if evolution_type not in EVOLUTION_TYPES:
        raise ValueError(f"Invalid evolution_type {evolution_type!r}")

    def _op() -> dict[str, Any]:
        rd = ensure_research_dirs(project)
        base_idea = load_idea_version(project, base_idea_id)
        pdir_root = rd / "proposals"
        pid = re.sub(r"[^A-Za-z0-9_.-]+", "_", proposal_id.strip()).strip("_") if proposal_id else _next_counter_id(pdir_root, "PROP-")
        pdir = pdir_root / pid
        if (pdir / "proposal.json").exists():
            raise ValueError(f"Proposal '{pid}' already exists.")
        pdir.mkdir(parents=True, exist_ok=True)
        ts = now_iso()
        prop = {
            "schema_version": "2.3",
            "proposal_id": pid,
            "created_by": norm,
            "base_idea_id": base_idea_id,
            "base_version": int(base_idea["version"]),
            "status": "PENDING_PI" if submit else "DRAFT",
            "evolution_type": evolution_type,
            "proposed_changes": dict(proposed_changes),
            "motivation": motivation.strip(),
            "supporting_evidence": list(supporting_evidence or []),
            "contradicting_evidence": list(contradicting_evidence or []),
            "assumptions": [str(a).strip() for a in (assumptions or []) if str(a).strip()],
            "expected_benefits": expected_benefits.strip(),
            "potential_risks": potential_risks.strip(),
            "alternative_proposals": [str(x).strip() for x in (alternative_proposals or []) if str(x).strip()],
            "unresolved_questions": [str(x).strip() for x in (unresolved_questions or []) if str(x).strip()],
            "dragon_reviews": [],
            "pi_resolution": None,
            "created_at": ts,
            "updated_at": ts,
        }
        pjson = pdir / "proposal.json"
        pmd = pdir / "proposal.md"
        _write_json_atomic(pjson, prop)
        _write_text_atomic(pmd, _render_proposal_markdown(prop))
        return {"proposal": prop, "json_file": str(pjson), "markdown_file": str(pmd)}

    return with_lock(_lock_path(project), _op)


def submit_proposal(project: pathlib.Path, *, actor: str, proposal_id: str) -> dict[str, Any]:
    check_role_permission(actor, "PROPOSE")

    def _op() -> dict[str, Any]:
        pdir = research_dir(project) / "proposals" / proposal_id
        pjson = pdir / "proposal.json"
        prop = _read_json(pjson)
        if not prop:
            raise ValueError(f"Proposal '{proposal_id}' not found.")
        if prop["status"] not in ("DRAFT", "DEFERRED"):
            raise ValueError(f"Cannot submit proposal in status {prop['status']!r}.")
        prop["status"] = "PENDING_PI"
        prop["updated_at"] = now_iso()
        _write_json_atomic(pjson, prop)
        _write_text_atomic(pdir / "proposal.md", _render_proposal_markdown(prop))
        return prop

    return with_lock(_lock_path(project), _op)


def review_proposal(
    project: pathlib.Path,
    *,
    actor: str,
    proposal_id: str,
    assessment: str,
    stance: str = "red_team",
    counterexamples: list[str] | None = None,
    mde_suggestion: str = "",
    steelman_alt: str = "",
) -> dict[str, Any]:
    """Append independent Red Team / Steelman review to a Candidate Proposal."""
    norm = check_role_permission(actor, "REVIEW_PROPOSAL")

    def _op() -> dict[str, Any]:
        pdir = research_dir(project) / "proposals" / proposal_id
        pjson = pdir / "proposal.json"
        prop = _read_json(pjson)
        if not prop:
            raise ValueError(f"Proposal '{proposal_id}' not found.")
        entry = {
            "by": norm,
            "stance": stance,
            "assessment": assessment.strip(),
            "counterexamples": [str(c).strip() for c in (counterexamples or []) if str(c).strip()],
            "mde_suggestion": mde_suggestion.strip(),
            "steelman_alt": steelman_alt.strip(),
            "ts": now_iso(),
        }
        prop.setdefault("dragon_reviews", []).append(entry)
        prop["updated_at"] = now_iso()
        _write_json_atomic(pjson, prop)
        _write_text_atomic(pdir / "proposal.md", _render_proposal_markdown(prop))
        return prop

    return with_lock(_lock_path(project), _op)


def propose_branch(
    project: pathlib.Path,
    *,
    actor: str,
    idea_id: str,
    branch_id: str,
    title: str,
    core_hypothesis: str,
    differences_from_main: str = "",
    evaluation: dict[str, str] | None = None,
    mde_exp_id: str = "",
    linked_git_branches: list[str] | None = None,
    reopen_condition: str = "",
) -> dict[str, Any]:
    """Create a Logical Research Branch in PROPOSED state (never auto-creates a Git worktree)."""
    norm = check_role_permission(actor, "PROPOSE")
    clean_bid = re.sub(r"[^A-Za-z0-9_.-]+", "_", branch_id.strip()).strip("_")
    if not clean_bid:
        raise ValueError("Invalid branch_id")

    def _op() -> dict[str, Any]:
        idea = load_idea_version(project, idea_id)
        bfile = ensure_research_dirs(project) / "branches" / f"{clean_bid}.json"
        if bfile.exists():
            raise ValueError(f"Logical Research Branch '{clean_bid}' already exists.")
        eval_dict = {dim: str((evaluation or {}).get(dim) or "unassessed") for dim in EVAL_DIMENSIONS}
        ts = now_iso()
        branch = {
            "schema_version": "2.3",
            "branch_id": clean_bid,
            "idea_id": idea_id,
            "idea_version": int(idea["version"]),
            "title": title.strip(),
            "core_hypothesis": core_hypothesis.strip(),
            "differences_from_main": differences_from_main.strip(),
            "status": "PROPOSED",
            "evaluation": eval_dict,
            "mde_exp_id": mde_exp_id.strip(),
            "linked_git_branches": list(linked_git_branches or []),
            "evidence_ids": [],
            "reopen_condition": reopen_condition.strip(),
            "created_by": norm,
            "decision_history": [],
            "created_at": ts,
            "updated_at": ts,
        }
        _write_json_atomic(bfile, branch)
        return branch

    return with_lock(_lock_path(project), _op)


def decide_branch(
    project: pathlib.Path,
    *,
    actor: str,
    branch_id: str,
    decision: str,
    note: str = "",
    mde_exp_id: str = "",
    reopen_condition: str = "",
    linked_git_branches: list[str] | None = None,
    confirm_phrase: str = "",
    seal_path: pathlib.Path | None = None,
    env: dict[str, str] | None = None,
    input_fn=None,
) -> dict[str, Any]:
    """PI-ONLY formal route decision: SELECT | KEEP-ALIVE | EXPERIMENT | PRUNE."""
    if decision not in ("SELECT", "KEEP-ALIVE", "EXPERIMENT", "PRUNE"):
        raise ValueError(f"Invalid branch decision {decision!r}; expected SELECT, KEEP-ALIVE, EXPERIMENT, or PRUNE.")

    def _op() -> dict[str, Any]:
        bfile = ensure_research_dirs(project) / "branches" / f"{branch_id}.json"
        branch = _read_json(bfile)
        if not branch:
            raise ValueError(f"Research Branch '{branch_id}' not found.")
        expected = f"DECIDE {branch_id} {decision}"
        auth = verify_pi_authority(
            project,
            actor=actor,
            expected_confirm=expected,
            confirm_phrase=confirm_phrase,
            seal_path=seal_path,
            env=env,
            input_fn=input_fn,
        )
        dec = _record_pi_decision(
            project,
            action="BRANCH_DECIDE",
            auth_info=auth,
            idea_id=branch["idea_id"],
            from_version=int(branch.get("idea_version") or 1),
            to_version=int(branch.get("idea_version") or 1),
            branch_decisions=[{"branch_id": branch_id, "from": branch["status"], "to": decision, "note": note}],
            note=note or f"Branch {branch_id} -> {decision}",
        )
        branch["status"] = decision
        if mde_exp_id:
            branch["mde_exp_id"] = mde_exp_id.strip()
        if reopen_condition:
            branch["reopen_condition"] = reopen_condition.strip()
        if linked_git_branches is not None:
            branch["linked_git_branches"] = list(linked_git_branches)
        branch.setdefault("decision_history", []).append(
            {"decision_id": dec["decision_id"], "decision": decision, "by": auth["actor"], "note": note.strip(), "ts": dec["ts"]}
        )
        branch["updated_at"] = now_iso()
        _write_json_atomic(bfile, branch)

        act = _load_active(project)
        selected = [b for b in (act.get("selected_branches") or []) if b != branch_id]
        if decision == "SELECT":
            selected.append(branch_id)
        act["selected_branches"] = selected
        _save_active(project, act)
        return {"branch": branch, "decision": dec}

    return with_lock(_lock_path(project), _op)


def register_experiment(
    project: pathlib.Path,
    *,
    actor: str,
    exp_id: str,
    idea_id: str,
    branch_id: str = "",
    hypothesis_tested: str = "",
    config_and_seeds: str = "",
    git_branch: str = "",
    git_commit: str = "",
    execution_env: str = "",
    kind: str = "T0",
    idea_version: int | None = None,
) -> dict[str, Any]:
    """Bind an experiment record to a specific Idea version, Logical Branch, and Git commit."""
    norm = check_role_permission(actor, "STATE_UPDATE")
    clean_exp = re.sub(r"[^A-Za-z0-9_.-]+", "_", exp_id.strip()).strip("_")
    if not clean_exp:
        raise ValueError("Invalid exp_id")

    def _op() -> dict[str, Any]:
        idea = load_idea_version(project, idea_id, version=idea_version)
        if branch_id:
            bfile = research_dir(project) / "branches" / f"{branch_id}.json"
            if not bfile.is_file():
                raise ValueError(f"Research Branch '{branch_id}' not found.")
        ef = ensure_research_dirs(project) / "experiments" / f"{clean_exp}.json"
        existing = _read_json(ef, {})
        ts = now_iso()
        rec = {
            "schema_version": "2.3",
            "experiment_id": clean_exp,
            "idea_id": idea_id,
            "idea_version": int(idea["version"]),
            "branch_id": branch_id or existing.get("branch_id", ""),
            "kind": kind,
            "hypothesis_tested": hypothesis_tested.strip() or existing.get("hypothesis_tested", ""),
            "config_and_seeds": config_and_seeds.strip() or existing.get("config_and_seeds", ""),
            "git_branch": git_branch.strip() or existing.get("git_branch", ""),
            "git_commit": git_commit.strip() or existing.get("git_commit", ""),
            "execution_env": execution_env.strip() or existing.get("execution_env", ""),
            "evidence_ids": list(existing.get("evidence_ids") or []),
            "registered_by": existing.get("registered_by") or norm,
            "created_at": existing.get("created_at") or ts,
            "updated_at": ts,
        }
        _write_json_atomic(ef, rec)
        return rec

    return with_lock(_lock_path(project), _op)


def add_evidence(
    project: pathlib.Path,
    *,
    actor: str,
    exp_id: str,
    idea_id: str,
    outcome: str,
    conclusion: str,
    confidence: str = "medium",
    branch_id: str = "",
    idea_version: int | None = None,
    hypothesis_tested: str = "",
    config_and_seeds: str = "",
    commit_sha: str = "",
    git_branch: str = "",
    execution_env: str = "",
    raw_results_path: str = "",
    analysis_report_path: str = "",
    metrics_sha256: str = "",
) -> dict[str, Any]:
    """Append an immutable Evidence Record (NEVER overwrites past results; NEVER edits Formal Idea)."""
    norm = check_role_permission(actor, "STATE_UPDATE")
    if outcome not in EVIDENCE_OUTCOMES:
        raise ValueError(f"Invalid outcome {outcome!r}; expected one of {EVIDENCE_OUTCOMES}")
    if confidence not in CONFIDENCE_LEVELS:
        raise ValueError(f"Invalid confidence {confidence!r}; expected one of {CONFIDENCE_LEVELS}")

    def _op() -> dict[str, Any]:
        rd = ensure_research_dirs(project)
        idea = load_idea_version(project, idea_id, version=idea_version)
        clean_exp = re.sub(r"[^A-Za-z0-9_.-]+", "_", exp_id.strip()).strip("_") or "exp"
        ef = rd / "experiments" / f"{clean_exp}.json"
        exp_rec = _read_json(ef)
        if not exp_rec:
            exp_rec = {
                "schema_version": "2.3",
                "experiment_id": clean_exp,
                "idea_id": idea_id,
                "idea_version": int(idea["version"]),
                "branch_id": branch_id,
                "kind": "support",
                "hypothesis_tested": hypothesis_tested.strip(),
                "config_and_seeds": config_and_seeds.strip(),
                "git_branch": git_branch.strip(),
                "git_commit": commit_sha.strip(),
                "execution_env": execution_env.strip(),
                "evidence_ids": [],
                "registered_by": norm,
                "created_at": now_iso(),
                "updated_at": now_iso(),
            }

        eff_branch = branch_id or str(exp_rec.get("branch_id") or "")
        ev_dir = rd / "evidence"
        ev_id = _next_counter_id(ev_dir, "EV-")
        fname = f"{ev_id}_{clean_exp}.json"
        ev_path = ev_dir / fname
        _ensure_new_file(ev_path, "Evidence Record")

        raw_sha = ""
        if raw_results_path:
            rp = pathlib.Path(raw_results_path)
            if not rp.is_absolute():
                rp = (project / rp).resolve()
            raw_sha = file_sha256(rp)
        ev = {
            "schema_version": "2.3",
            "evidence_id": ev_id,
            "experiment_id": clean_exp,
            "idea_id": idea_id,
            "idea_version": int(idea["version"]),
            "branch_id": eff_branch,
            "hypothesis_tested": hypothesis_tested.strip() or exp_rec.get("hypothesis_tested", ""),
            "config_and_seeds": config_and_seeds.strip() or exp_rec.get("config_and_seeds", ""),
            "commit_sha": commit_sha.strip() or exp_rec.get("git_commit", ""),
            "git_branch": git_branch.strip() or exp_rec.get("git_branch", ""),
            "execution_env": execution_env.strip() or exp_rec.get("execution_env", ""),
            "raw_results_path": posix_path(raw_results_path) if raw_results_path else "",
            "raw_results_sha256": metrics_sha256 or raw_sha,
            "analysis_report_path": posix_path(analysis_report_path) if analysis_report_path else "",
            "outcome": outcome,
            "conclusion": conclusion.strip(),
            "confidence": confidence,
            "recorded_by": norm,
            "recorded_at": now_iso(),
        }
        _write_json_atomic(ev_path, ev)
        _mark_readonly(ev_path)
        _record_integrity(
            project,
            kind="EVIDENCE",
            rel_path=f"evidence/{fname}",
            full_path=ev_path,
            actor=norm,
            decision_id=ev_id,
        )

        exp_rec.setdefault("evidence_ids", []).append(ev_id)
        if commit_sha and not exp_rec.get("git_commit"):
            exp_rec["git_commit"] = commit_sha.strip()
        exp_rec["updated_at"] = now_iso()
        _write_json_atomic(ef, exp_rec)

        if eff_branch:
            bf = rd / "branches" / f"{eff_branch}.json"
            b_rec = _read_json(bf)
            if b_rec is not None:
                b_rec.setdefault("evidence_ids", []).append(ev_id)
                b_rec["updated_at"] = now_iso()
                _write_json_atomic(bf, b_rec)

        return {"evidence": ev, "file": str(ev_path), "experiment": exp_rec}

    return with_lock(_lock_path(project), _op)


def resolve_proposals_without_evolution(
    project: pathlib.Path,
    *,
    actor: str,
    idea_id: str,
    reject_proposals: list[str] | None = None,
    defer_proposals: list[str] | None = None,
    note: str = "",
    confirm_phrase: str = "",
    seal_path: pathlib.Path | None = None,
    env: dict[str, str] | None = None,
    input_fn=None,
) -> dict[str, Any]:
    """PI rejects/defers proposals while keeping I_t completely unchanged (no new version)."""
    def _op() -> dict[str, Any]:
        idea = load_idea_version(project, idea_id)
        cur_v = int(idea["version"])
        expected = f"KEEP {idea_id} v{cur_v}"
        auth = verify_pi_authority(
            project,
            actor=actor,
            expected_confirm=expected,
            confirm_phrase=confirm_phrase,
            seal_path=seal_path,
            env=env,
            input_fn=input_fn,
        )
        rej = list(reject_proposals or [])
        dfd = list(defer_proposals or [])
        if set(rej) & set(dfd):
            raise ValueError("Proposal cannot be both rejected and deferred.")
        rd = ensure_research_dirs(project)
        dec = _record_pi_decision(
            project,
            action="REJECT_OR_DEFER_PROPOSALS",
            auth_info=auth,
            idea_id=idea_id,
            from_version=cur_v,
            to_version=cur_v,
            proposal_ids=rej + dfd,
            note=note or f"Kept I_{cur_v} unchanged; rejected={rej}, deferred={dfd}",
        )
        updated: list[str] = []
        for status_val, plist in (("REJECTED", rej), ("DEFERRED", dfd)):
            for pid in plist:
                pdir = rd / "proposals" / pid
                pjson = pdir / "proposal.json"
                prop = _read_json(pjson)
                if not prop:
                    raise ValueError(f"Proposal '{pid}' not found.")
                prop["status"] = status_val
                prop["pi_resolution"] = {"decision_id": dec["decision_id"], "note": note.strip(), "resolved_at": dec["ts"]}
                prop["updated_at"] = now_iso()
                _write_json_atomic(pjson, prop)
                _write_text_atomic(pdir / "proposal.md", _render_proposal_markdown(prop))
                updated.append(pid)
        return {"kept_version": cur_v, "decision": dec, "updated_proposals": updated}

    return with_lock(_lock_path(project), _op)


def pi_construct_next_version(
    project: pathlib.Path,
    *,
    actor: str,
    idea_id: str,
    construction_note: str,
    title: str | None = None,
    problem_definition: str | None = None,
    core_hypothesis: str | None = None,
    assumptions: list[Any] | None = None,
    threat_model_scope: str | None = None,
    open_questions: list[str] | None = None,
    related_commits: list[str] | None = None,
    accept_proposals: list[str] | None = None,
    reject_proposals: list[str] | None = None,
    defer_proposals: list[str] | None = None,
    confirm_phrase: str = "",
    seal_path: pathlib.Path | None = None,
    env: dict[str, str] | None = None,
    input_fn=None,
) -> dict[str, Any]:
    """PI-ONLY Construction of I_{t+1} from I_t + PI's chosen/custom edits (never auto-applies proposals)."""
    def _op() -> dict[str, Any]:
        integrity = verify_integrity(project)
        if not integrity["ok"]:
            raise RuntimeError("Integrity check failed before evolution: " + "; ".join(integrity["errors"]))

        rd = ensure_research_dirs(project)
        meta_path = rd / "ideas" / idea_id / "meta.json"
        meta = _read_json(meta_path)
        if not meta:
            raise ValueError(f"Formal Idea '{idea_id}' not found.")
        cur_v = int(meta["latest_version"])
        next_v = cur_v + 1
        cur_idea = load_idea_version(project, idea_id, version=cur_v)

        expected = f"CONSTRUCT {idea_id} v{next_v}"
        auth = verify_pi_authority(
            project,
            actor=actor,
            expected_confirm=expected,
            confirm_phrase=confirm_phrase,
            seal_path=seal_path,
            env=env,
            input_fn=input_fn,
        )

        acc = list(accept_proposals or [])
        rej = list(reject_proposals or [])
        dfd = list(defer_proposals or [])
        dec = _record_pi_decision(
            project,
            action="PI_CONSTRUCT",
            auth_info=auth,
            idea_id=idea_id,
            from_version=cur_v,
            to_version=next_v,
            proposal_ids=acc + rej + dfd,
            note=construction_note,
        )

        # Collect current branch/evidence/experiment snapshots for immutable v(N+1) traceability
        branch_ids = sorted(p.stem for p in (rd / "branches").glob("*.json") if (_read_json(p, {}) or {}).get("idea_id") == idea_id)
        ev_ids = sorted(
            (_read_json(p, {}) or {}).get("evidence_id", p.stem)
            for p in (rd / "evidence").glob("EV-*.json")
            if (_read_json(p, {}) or {}).get("idea_id") == idea_id
        )
        exp_ids = sorted(
            p.stem for p in (rd / "experiments").glob("*.json") if (_read_json(p, {}) or {}).get("idea_id") == idea_id
        )
        merged_commits = list(cur_idea.get("related_commits") or [])
        for c in (related_commits or []):
            if c and c not in merged_commits:
                merged_commits.append(c)

        ts = now_iso()
        new_idea = {
            "schema_version": "2.3",
            "idea_id": idea_id,
            "version": next_v,
            "parent_version": cur_v,
            "parent_ideas": list(cur_idea.get("parent_ideas") or []),
            "title": (title if title is not None else cur_idea["title"]).strip(),
            "problem_definition": (problem_definition if problem_definition is not None else cur_idea["problem_definition"]).strip(),
            "core_hypothesis": (core_hypothesis if core_hypothesis is not None else cur_idea["core_hypothesis"]).strip(),
            "assumptions": _normalize_assumptions(assumptions) if assumptions is not None else list(cur_idea.get("assumptions") or []),
            "threat_model_scope": (threat_model_scope if threat_model_scope is not None else cur_idea.get("threat_model_scope", "")).strip(),
            "current_status": "ACTIVE",
            "research_branches": branch_ids,
            "evidence": ev_ids,
            "experiments": exp_ids,
            "open_questions": (
                [str(q).strip() for q in open_questions if str(q).strip()]
                if open_questions is not None
                else list(cur_idea.get("open_questions") or [])
            ),
            "decision_history": list(cur_idea.get("decision_history") or []) + [dec["decision_id"]],
            "related_commits": merged_commits,
            "source_proposals": acc if acc else ["PI_DIRECT"],
            "construction_note": construction_note.strip(),
            "approved_by": auth["actor"],
            "approved_at": ts,
        }
        vjson, vmd = _write_immutable_idea_version(project, idea=new_idea, decision_id=dec["decision_id"], actor=auth["actor"])
        adir = rd / "ideas" / idea_id / "annotations"
        adir.mkdir(parents=True, exist_ok=True)
        apath = adir / "assumptions_status.json"
        prior_astat = _read_json(apath, {})
        prior_stmts = {str(a.get("id") or ""): str(a.get("statement") or "") for a in (cur_idea.get("assumptions") or [])}
        next_astat = _build_initial_assumptions_status(
            new_idea["assumptions"],
            version=next_v,
            actor=auth["actor"],
            ts=ts,
            prior_map=prior_astat,
            prior_version=cur_v,
            prior_statements=prior_stmts,
        )
        _write_json_atomic(apath, next_astat)

        for status_val, plist in (("ACCEPTED", acc), ("REJECTED", rej), ("DEFERRED", dfd)):
            for pid in plist:
                pdir = rd / "proposals" / pid
                pjson = pdir / "proposal.json"
                prop = _read_json(pjson)
                if not prop:
                    raise ValueError(f"Proposal '{pid}' not found.")
                prop["status"] = status_val
                prop["pi_resolution"] = {
                    "decision_id": dec["decision_id"],
                    "resulting_version": next_v,
                    "note": construction_note.strip(),
                    "resolved_at": ts,
                }
                prop["updated_at"] = ts
                _write_json_atomic(pjson, prop)
                _write_text_atomic(pdir / "proposal.md", _render_proposal_markdown(prop))

        meta["latest_version"] = next_v
        meta["updated_at"] = ts
        _write_json_atomic(meta_path, meta)

        act = _load_active(project)
        act["active_idea_id"] = idea_id
        act["active_version"] = next_v
        _save_active(project, act)

        return {"idea": new_idea, "decision": dec, "version_file": str(vjson), "markdown_file": str(vmd)}

    return with_lock(_lock_path(project), _op)


def split_idea(
    project: pathlib.Path,
    *,
    actor: str,
    source_idea_id: str,
    children: list[dict[str, Any]],
    note: str = "",
    confirm_phrase: str = "",
    seal_path: pathlib.Path | None = None,
    env: dict[str, str] | None = None,
    input_fn=None,
) -> dict[str, Any]:
    """PI-ONLY split of one Idea into 2+ independent child Formal Ideas (parent history preserved)."""
    if len(children) < 2:
        raise ValueError("split_idea requires at least 2 child specs.")

    def _op() -> dict[str, Any]:
        rd = ensure_research_dirs(project)
        src = load_idea_version(project, source_idea_id)
        expected = f"SPLIT {source_idea_id} v{src['version']}"
        auth = verify_pi_authority(
            project, actor=actor, expected_confirm=expected, confirm_phrase=confirm_phrase, seal_path=seal_path, env=env, input_fn=input_fn
        )
        dec = _record_pi_decision(
            project,
            action="SPLIT_IDEA",
            auth_info=auth,
            idea_id=source_idea_id,
            from_version=int(src["version"]),
            to_version=int(src["version"]),
            note=note or f"Split into {[c['idea_id'] for c in children]}",
        )
        ts = now_iso()
        created: list[dict[str, Any]] = []
        for ch in children:
            cid = re.sub(r"[^A-Za-z0-9_.-]+", "_", ch["idea_id"].strip()).strip("_")
            cdir = rd / "ideas" / cid
            if (cdir / "meta.json").exists():
                raise ValueError(f"Child idea '{cid}' already exists.")
            child_idea = {
                "schema_version": "2.3",
                "idea_id": cid,
                "version": 1,
                "parent_version": 0,
                "parent_ideas": [{"idea_id": source_idea_id, "version": int(src["version"])}],
                "title": str(ch["title"]).strip(),
                "problem_definition": str(ch.get("problem_definition") or src["problem_definition"]).strip(),
                "core_hypothesis": str(ch["core_hypothesis"]).strip(),
                "assumptions": _normalize_assumptions(ch.get("assumptions")) or list(src.get("assumptions") or []),
                "threat_model_scope": str(ch.get("threat_model_scope") or src.get("threat_model_scope", "")).strip(),
                "current_status": "ACTIVE",
                "research_branches": [],
                "evidence": [],
                "experiments": [],
                "open_questions": list(ch.get("open_questions") or []),
                "decision_history": [dec["decision_id"]],
                "related_commits": [],
                "source_proposals": ["PI_SPLIT"],
                "construction_note": note.strip() or f"Split from {source_idea_id}@v{src['version']}",
                "approved_by": auth["actor"],
                "approved_at": ts,
            }
            _write_immutable_idea_version(project, idea=child_idea, decision_id=dec["decision_id"], actor=auth["actor"])
            (cdir / "annotations").mkdir(parents=True, exist_ok=True)
            _write_json_atomic(
                cdir / "annotations" / "assumptions_status.json",
                _build_initial_assumptions_status(
                    child_idea["assumptions"],
                    version=1,
                    actor=auth["actor"],
                    ts=ts,
                ),
            )
            _write_json_atomic(cdir / "meta.json", {"idea_id": cid, "latest_version": 1, "current_status": "ACTIVE", "created_at": ts, "updated_at": ts})
            created.append(child_idea)

        smeta_p = rd / "ideas" / source_idea_id / "meta.json"
        smeta = _read_json(smeta_p, {})
        smeta["current_status"] = "SPLIT"
        smeta["split_into"] = [c["idea_id"] for c in created]
        smeta["updated_at"] = ts
        _write_json_atomic(smeta_p, smeta)
        return {"decision": dec, "children": created}

    return with_lock(_lock_path(project), _op)


def merge_ideas(
    project: pathlib.Path,
    *,
    actor: str,
    source_idea_ids: list[str],
    target_idea_id: str,
    title: str,
    problem_definition: str,
    core_hypothesis: str,
    assumptions: list[Any] | None = None,
    threat_model_scope: str = "",
    note: str = "",
    confirm_phrase: str = "",
    seal_path: pathlib.Path | None = None,
    env: dict[str, str] | None = None,
    input_fn=None,
) -> dict[str, Any]:
    """PI-ONLY merge of 2+ existing Ideas into one newly constructed Formal Idea (originals preserved)."""
    if len(source_idea_ids) < 2:
        raise ValueError("merge_ideas requires at least 2 source_idea_ids.")

    def _op() -> dict[str, Any]:
        rd = ensure_research_dirs(project)
        sources = [load_idea_version(project, sid) for sid in source_idea_ids]
        tid = re.sub(r"[^A-Za-z0-9_.-]+", "_", target_idea_id.strip()).strip("_")
        if (rd / "ideas" / tid / "meta.json").exists():
            raise ValueError(f"Target idea '{tid}' already exists.")
        expected = f"MERGE {tid}"
        auth = verify_pi_authority(
            project, actor=actor, expected_confirm=expected, confirm_phrase=confirm_phrase, seal_path=seal_path, env=env, input_fn=input_fn
        )
        dec = _record_pi_decision(
            project,
            action="MERGE_IDEAS",
            auth_info=auth,
            idea_id=tid,
            from_version=0,
            to_version=1,
            note=note or f"Merged {source_idea_ids} -> {tid}",
        )
        ts = now_iso()
        merged_idea = {
            "schema_version": "2.3",
            "idea_id": tid,
            "version": 1,
            "parent_version": 0,
            "parent_ideas": [{"idea_id": s["idea_id"], "version": int(s["version"])} for s in sources],
            "title": title.strip(),
            "problem_definition": problem_definition.strip(),
            "core_hypothesis": core_hypothesis.strip(),
            "assumptions": _normalize_assumptions(assumptions),
            "threat_model_scope": threat_model_scope.strip(),
            "current_status": "ACTIVE",
            "research_branches": [],
            "evidence": [],
            "experiments": [],
            "open_questions": [],
            "decision_history": [dec["decision_id"]],
            "related_commits": [],
            "source_proposals": ["PI_MERGE"],
            "construction_note": note.strip() or f"Merged from {source_idea_ids}",
            "approved_by": auth["actor"],
            "approved_at": ts,
        }
        _write_immutable_idea_version(project, idea=merged_idea, decision_id=dec["decision_id"], actor=auth["actor"])
        tdir = rd / "ideas" / tid
        (tdir / "annotations").mkdir(parents=True, exist_ok=True)
        _write_json_atomic(
            tdir / "annotations" / "assumptions_status.json",
            _build_initial_assumptions_status(
                merged_idea["assumptions"],
                version=1,
                actor=auth["actor"],
                ts=ts,
            ),
        )
        _write_json_atomic(tdir / "meta.json", {"idea_id": tid, "latest_version": 1, "current_status": "ACTIVE", "created_at": ts, "updated_at": ts})

        for sid in source_idea_ids:
            mp = rd / "ideas" / sid / "meta.json"
            m = _read_json(mp, {})
            m["current_status"] = "MERGED"
            m["merged_into"] = tid
            m["updated_at"] = ts
            _write_json_atomic(mp, m)

        act = _load_active(project)
        act["active_idea_id"] = tid
        act["active_version"] = 1
        _save_active(project, act)
        return {"decision": dec, "idea": merged_idea}

    return with_lock(_lock_path(project), _op)


def build_research_summary(project: pathlib.Path, idea_id: str = "", idea_version: int | None = None) -> dict[str, Any]:
    """Assemble the complete trace answering the PI's 5 core research questions."""
    rd = research_dir(project)
    act = _load_active(project)
    target_id = idea_id or act.get("active_idea_id") or ""
    integrity = verify_integrity(project)
    ideas_list = sorted(p.name for p in (rd / "ideas").iterdir() if p.is_dir()) if (rd / "ideas").exists() else []
    branches = [_read_json(p) for p in sorted((rd / "branches").glob("*.json"))] if (rd / "branches").exists() else []
    proposals = [_read_json(p) for p in sorted((rd / "proposals").glob("*/proposal.json"))] if (rd / "proposals").exists() else []
    evidence = [_read_json(p) for p in sorted((rd / "evidence").glob("EV-*.json"))] if (rd / "evidence").exists() else []
    decisions = [_read_json(p) for p in sorted((rd / "decisions").glob("PI-DEC-*.json"))] if (rd / "decisions").exists() else []

    active_idea = (
        load_idea_version(project, target_id, version=idea_version)
        if (target_id and (rd / "ideas" / target_id / "meta.json").is_file())
        else None
    )
    assump_status = _resolve_assumptions_for_idea(project, active_idea) if active_idea else {}
    open_qs = read_jsonl(rd / "ideas" / target_id / "annotations" / "open_questions.jsonl") if target_id else []

    return {
        "initialized": is_research_initialized(project),
        "integrity": integrity,
        "active": act,
        "ideas": ideas_list,
        "active_idea": active_idea,
        "assumptions_status": assump_status,
        "open_questions_log": open_qs,
        "branches": [b for b in branches if not target_id or b.get("idea_id") == target_id],
        "proposals": [p for p in proposals if not target_id or p.get("base_idea_id") == target_id],
        "evidence": [e for e in evidence if not target_id or e.get("idea_id") == target_id],
        "decisions": decisions,
    }


def build_research_verify_bundle(
    project: pathlib.Path,
    *,
    idea_id: str,
    idea_version: int | None = None,
    prop_ids: list[str] | None = None,
    extra_ideas: list[str] | None = None,
    dissents: list[str] | None = None,
    siblings: list[str] | None = None,
    extra_evidence: list[str] | None = None,
    topic: str = "",
    slug: str = "",
    out_path: pathlib.Path | None = None,
) -> tuple[pathlib.Path, int]:
    """Assemble an Unanchored Verification Bundle straight from immutable Formal Idea + Proposals + Append-Only Evidence."""
    summary = build_research_summary(project, idea_id=idea_id, idea_version=idea_version)
    idea = summary.get("active_idea") or load_idea_version(project, idea_id, version=idea_version)
    eff_v = int(idea["version"])
    rd = research_dir(project)

    target_props: list[dict[str, Any]] = []
    if prop_ids:
        for pid in prop_ids:
            pdata = _read_json(rd / "proposals" / pid / "proposal.json")
            if not pdata:
                raise ValueError(f"Proposal '{pid}' not found.")
            target_props.append(pdata)
    else:
        target_props = [p for p in summary["proposals"] if p.get("status") in ("DRAFT", "PENDING_PI")]

    lines = [
        f"# Unanchored Independent Verification Bundle: `{idea_id}@v{eff_v}`",
        "",
        f"- **Topic**: {topic or idea['title']}",
        f"- **Formal Ground Truth**: `{idea_id}` `v{eff_v}` (approved `{idea['approved_by']}` @ `{idea['approved_at']}`)",
        "- **Anti-Anchoring Notice**: Built directly from immutable PI-owned Formal Idea + unspun Proposals + raw Evidence.",
        "  Audit soundness, hidden assumptions, and substantive equivalence independently — do NOT defer to agent narratives.",
        "",
        "## [RAW PROBLEM & CANDIDATE IDEAS]",
        f"- **Formal $I_{eff_v}$ Title**: {idea['title']}",
        f"- **Formal $I_{eff_v}$ Problem**: {idea['problem_definition']}",
        f"- **Formal $I_{eff_v}$ Core Hypothesis**: {idea['core_hypothesis']}",
        f"- **Formal $I_{eff_v}$ Threat Model**: {idea.get('threat_model_scope') or '(unspecified)'}",
    ]
    assump_status = summary.get("assumptions_status") or {}
    for a in idea.get("assumptions") or []:
        aid = a.get("id", "")
        ast = (assump_status.get(aid) or {}).get("status", "untested")
        lines.append(f"- **Assumption `{aid}` (`{ast}`)**: {a.get('statement', '')}")

    if target_props:
        lines.append("")
        lines.append("### Candidate Proposals (~I_{t+1} Under Independent Audit)")
        for p in target_props:
            ch = json.dumps(p.get("proposed_changes") or {}, ensure_ascii=False)
            lines.append(f"- **`{p['proposal_id']}`** (`{p['status']}`, type=`{p['evolution_type']}`, by `@{p['created_by']}`): changes={ch}")
            for alt_idx, alt in enumerate(p.get("alternative_proposals") or [], 1):
                lines.append(f"  - Alt {alt_idx}: {alt}")
            for uq in p.get("unresolved_questions") or []:
                lines.append(f"  - Unresolved ask: {uq}")
    for idx, txt in enumerate(extra_ideas or [], 1):
        lines.append(f"- **Extra Candidate `C{idx}`**: {txt}")
    for j, dtxt in enumerate(dissents or [], 1):
        lines.append(f"- **Preserved Dissent `D{j}`**: {dtxt}")

    lines += ["", "## [RAW EVIDENCE & FISH OBSERVATIONS]"]
    seen_ev_paths: set[str] = set()
    for ev in summary["evidence"]:
        eid = ev["evidence_id"]
        lines.append(
            f"- **`{eid}`** (`{ev['outcome']}/{ev['confidence']}`, exp=`{ev['experiment_id']}`, I_`{ev['idea_version']}`, "
            f"br=`{ev.get('branch_id') or '-'}`, commit=`{ev.get('commit_sha') or '-'}`): {ev['conclusion']}"
        )
        for rp in (ev.get("raw_results_path"), ev.get("analysis_report_path")):
            if rp and rp not in seen_ev_paths:
                seen_ev_paths.add(rp)
                lines.append(f"  - artifact: `{rp}`")
    for ref in extra_evidence or []:
        pr = posix_path(ref)
        if pr not in seen_ev_paths:
            seen_ev_paths.add(pr)
            lines.append(f"- `{pr}`")
    if not summary["evidence"] and not extra_evidence:
        lines.append("- *(No append-only EV records attached yet.)*")

    lines += ["", "## [EQUIVALENCE CHECK SET]"]
    branches = summary["branches"]
    if branches or siblings:
        for b in branches:
            lines.append(
                f"- **Logical Branch `{b['branch_id']}`** (`{b['status']}`, mde=`{b.get('mde_exp_id') or '-'}`): "
                f"{b['title']} — {b['core_hypothesis']}"
            )
        for k, stxt in enumerate(siblings or [], 1):
            lines.append(f"- **`S{k}`**: {stxt}")
    else:
        lines.append("- *(No sibling branches registered yet; check substantive equivalence against prior art.)*")

    lines += [
        "",
        "## [RECONSTRUCTION ASK]",
        "1. Independently audit math/security soundness of $I_t$ and candidate Proposals from first principles.",
        "2. Inspect contested/falsified assumptions and identify any remaining unverified/hidden couplings.",
        "3. Judge whether competing branches or proposals are substantively equivalent vs truly distinct.",
        "4. Where >=2 branches look viable, specify the sharpest Minimum Discriminative Experiment (`MDE`) and dispatch directly to `@fish` via `synapse.py probe --mde` if GPU verification is needed, then record `review-proposal` + `REVIEW_RETURN`.",
        "",
    ]
    clean_slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", (slug or f"{idea_id}_v{eff_v}")).strip("_")
    target = out_path or (synapse_dir(project) / "artifacts" / f"verify_bundle_{clean_slug}.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_text_atomic(target, "\n".join(lines))
    return target, eff_v


def build_pi_comparison_view(
    project: pathlib.Path,
    *,
    idea_id: str = "",
    out_path: pathlib.Path | None = None,
) -> pathlib.Path:
    """Render side-by-side PI Construction Workbench Card comparing I_t, pending ~I_{t+1}, reviews, branches & MDEs."""
    summary = build_research_summary(project, idea_id=idea_id)
    idea = summary.get("active_idea")
    if not idea:
        raise ValueError("No active Formal Idea found; initialize with `synapse.py research init-idea` first.")
    iid = idea["idea_id"]
    cur_v = int(idea["version"])
    next_v = cur_v + 1

    lines = [
        f"# PI Construction Workbench: `{iid}` (Current Formal State: `I_{cur_v}`)",
        "",
        f"> **Principle**: Candidate Proposals do NOT mutate $I_{cur_v}$. Use `pi-construct` to craft $I_{next_v}$ from selected slices/custom edits, OR `resolve-proposals` to keep $I_{cur_v}$.",
        "",
        f"## 1. Current Formal Idea (`I_{cur_v}` — `{idea['title']}`)",
        f"- **Problem**: {idea['problem_definition']}",
        f"- **Core Hypothesis**: {idea['core_hypothesis']}",
        f"- **Threat Model**: {idea.get('threat_model_scope') or '(unspecified)'}",
        "- **Assumptions**:",
    ]
    assump_status = summary.get("assumptions_status") or {}
    for a in idea.get("assumptions") or []:
        aid = a.get("id", "")
        ast = (assump_status.get(aid) or {}).get("status", "untested")
        lines.append(f"  - `{aid}` [**{ast}**]: {a.get('statement', '')}")

    lines += ["", "## 2. Logical Research Branches & Discriminative MDEs"]
    for b in summary["branches"]:
        ev_str = ", ".join(b.get("evidence_ids") or []) or "(none)"
        lines.append(
            f"- **`{b['branch_id']}`** [`{b['status']}`] — {b['title']} | `mde={b.get('mde_exp_id') or '-'}` | `evidence={ev_str}`"
        )
        if b.get("reopen_condition"):
            lines.append(f"  - Reopen condition: {b['reopen_condition']}")

    pending = [p for p in summary["proposals"] if p.get("status") in ("PENDING_PI", "DRAFT")]
    lines += ["", f"## 3. Candidate Proposals (`PENDING_PI` / `DRAFT`: {len(pending)})"]
    if not pending:
        lines.append(f"- *(No open Candidate Proposals — $I_{{{cur_v}}}$ stands unless PI initiates direct construction.)*")
    for p in pending:
        lines.append(f"### `{p['proposal_id']}` (`{p['status']}`, type=`{p['evolution_type']}`, by `@{p['created_by']}`)")
        lines.append(f"- **Motivation**: {p['motivation']}")
        lines.append(f"- **Proposed Changes**: `{json.dumps(p.get('proposed_changes') or {}, ensure_ascii=False)}`")
        if p.get("alternative_proposals"):
            lines.append("- **Alternatives**: " + " | ".join(p["alternative_proposals"]))
        for rv in p.get("dragon_reviews") or []:
            lines.append(f"- **Dragon Review (`{rv.get('stance', 'red_team')}`)**: {rv['assessment']}")
            if rv.get("mde_suggestion"):
                lines.append(f"  - Suggested MDE: {rv['mde_suggestion']}")

    lines += ["", f"## 4. Recent Append-Only Evidence ({len(summary['evidence'])} total)"]
    for ev in summary["evidence"][-8:]:
        lines.append(
            f"- **`{ev['evidence_id']}`** (`{ev['outcome']}/{ev['confidence']}`, `exp={ev['experiment_id']}`, `commit={ev.get('commit_sha') or '-'}`): {ev['conclusion']}"
        )

    lines += [
        "",
        "## 5. PI Action Commands (Interactive Seal Required)",
        f"- **Keep `I_{cur_v}` unchanged (reject/defer proposals)**:",
        f"  `synapse.py research resolve-proposals --project \"<Repo>\" --actor pi --id {iid} --reject-prop <PROP_ID> --note \"...\" --confirm \"KEEP {iid} v{cur_v}\"`",
        f"- **Construct `I_{next_v}` (selective accept + custom PI wording)**:",
        f"  `synapse.py research pi-construct --project \"<Repo>\" --actor pi --id {iid} --title \"...\" --hypothesis \"...\" --accept-prop <PROP_ID> --note \"...\" --confirm \"CONSTRUCT {iid} v{next_v}\"`",
        "",
    ]
    target = out_path or (synapse_dir(project) / "artifacts" / f"pi_comparison_{iid}.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_text_atomic(target, "\n".join(lines))
    return target
