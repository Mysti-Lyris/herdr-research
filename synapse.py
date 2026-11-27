#!/usr/bin/env python3
"""Synapse v2 CLI: Typed Envelopes, Code-Enforced FSM Gates, AutoDL Switch, Leases, and A+B Bridges."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sys
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT_DIR = pathlib.Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.fsm import (
    VALID_STAGES,
    enforce_post_gates,
    load_manifest,
    upsert_manifest,
    validate_bridge_file,
    validate_spec_file,
)
from core.profile import (
    inspect_dsh_remote_binding,
    load_machine_profile,
    profile_path,
    save_machine_profile,
    update_dsh_remote_meta,
)
from core.protocol import (
    VALID_EXP_STATUSES,
    VALID_KINDS,
    VALID_PRIORITIES,
    VALID_TIERS,
    VALID_VERDICTS,
    append_jsonl,
    ensure_project_dirs,
    format_board_entry,
    load_state,
    lookup_message_meta,
    normalize_refs,
    now_iso,
    posix_path,
    queue_metrics,
    run_herdr,
    save_state,
    synapse_dir,
    with_lock,
)
from core.scheduler import (
    acquire_lease,
    clear_agent_cooldown,
    heartbeat_lease,
    is_agent_in_cooldown,
    list_leases,
    release_lease,
    set_agent_cooldown,
)
from core.exploration import (
    EXPLORE_PHASES,
    VALID_ORIGINS,
    add_idea_node,
    advance_exploration_phase,
    assign_cluster,
    build_direct_verify_bundle,
    build_proposal_draft_payload,
    compute_coverage_stats,
    export_unanchored_verification_bundle,
    init_exploration_session,
    load_idea_space,
)
from core.speculative import (
    VALID_PROBE_CATEGORIES,
    enqueue_probe,
    load_pool,
    pool_summary,
    update_probe_status,
)
from core.research import (
    ASSUMPTION_STATUSES,
    BRANCH_DECISIONS,
    CONFIDENCE_LEVELS,
    EVIDENCE_OUTCOMES,
    EVOLUTION_TYPES,
    add_evidence,
    annotate_idea,
    build_pi_comparison_view,
    build_research_summary,
    build_research_verify_bundle,
    create_proposal,
    decide_branch,
    init_idea,
    init_pi_seal,
    is_research_initialized,
    load_idea_version,
    merge_ideas,
    pi_construct_next_version,
    propose_branch,
    register_experiment,
    research_dir,
    resolve_proposals_without_evolution,
    review_proposal,
    split_idea,
    submit_proposal,
    verify_integrity,
)


def append_decision(project: pathlib.Path, title: str, decision: str, by: str = "user") -> str:
    rt = ensure_project_dirs(project)
    dec_file = synapse_dir(project) / "DECISIONS.md"

    def _write() -> str:
        st = load_state(project)
        n = int(st.get("next_dec_id", 1))
        dec_id = f"DEC-{n:03d}"
        st["next_dec_id"] = n + 1
        save_state(project, st)
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        if not dec_file.exists():
            dec_file.write_text(f"# Research Decisions Log ({project.name})\n", encoding="utf-8")
        with dec_file.open("a", encoding="utf-8") as f:
            f.write(f"\n- **[{dec_id}]** ({stamp}, by `{by}`) **{title}**: {decision}\n")
        return dec_id

    return with_lock(rt / "board.lock", _write)


def parse_agent_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip().lstrip("@").lower()
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return out


def cmd_post(args: argparse.Namespace) -> int:
    project = pathlib.Path(args.project).resolve()
    rt = ensure_project_dirs(project)
    board = synapse_dir(project) / "BOARD.md"
    if not board.exists():
        board.write_text(f"# Synapse v2 Research Board ({project.name})\n\n> Low-noise indexed board.\n\n---\n", encoding="utf-8")

    state = load_state(project)
    registered_agents = list((state.get("agents") or {}).keys())
    sender = args.sender.strip().lstrip("@").lower()

    if args.to.strip().lower() == "all":
        targets = [a for a in registered_agents if a != sender]
    else:
        targets = parse_agent_list(args.to)
    fyi = [a for a in parse_agent_list(args.fyi) if a not in targets and a != sender]
    refs = normalize_refs(args.ref)

    eff_idea_id = (getattr(args, "idea_id", "") or "").strip()
    eff_idea_ver = int(getattr(args, "idea_version", 0) or 0)
    eff_branch_id = (getattr(args, "branch_id", "") or "").strip()
    if args.reply_to and (not eff_idea_id or not eff_branch_id):
        parent_meta = lookup_message_meta(project, args.reply_to)
        if parent_meta:
            if not eff_idea_id and parent_meta.get("idea_id"):
                eff_idea_id = str(parent_meta["idea_id"])
            if not eff_idea_ver and parent_meta.get("idea_version"):
                eff_idea_ver = int(parent_meta["idea_version"] or 0)
            if not eff_branch_id and parent_meta.get("branch_id"):
                eff_branch_id = str(parent_meta["branch_id"])
    if eff_idea_id and not eff_idea_ver and is_research_initialized(project):
        try:
            eff_idea_ver = int(load_idea_version(project, eff_idea_id)["version"])
        except ValueError:
            eff_idea_ver = 0

    fish_wd = pathlib.Path(state["worktrees"]["fish"]) if state.get("worktrees", {}).get("fish") else None
    gate_errors, targets, fyi, stage_updates = enforce_post_gates(
        project,
        kind=args.kind,
        sender=sender,
        targets=targets,
        fyi=fyi,
        exp_id=args.exp or "",
        tier=args.tier,
        commit=args.commit or "",
        verdict=args.verdict,
        refs=refs,
        reply_to=args.reply_to or "",
        idea_id=eff_idea_id,
        idea_version=eff_idea_ver,
        branch_id=eff_branch_id,
        fish_workdir=fish_wd,
        check_git=bool(args.check_git),
    )

    if gate_errors:
        if args.force_bypass_gate:
            append_decision(
                project,
                f"Gate Bypass ({args.kind} / {args.exp or 'general'})",
                f"Bypassed by @{sender} reason={args.force_bypass_gate}; warnings={'; '.join(gate_errors)}",
                by=sender,
            )
        else:
            print(json.dumps({"ok": False, "gate_blocked": True, "errors": gate_errors}, ensure_ascii=False), file=sys.stderr)
            return 2

    body_file_str = args.body_file or ""
    body_text = args.body or ""

    def _commit_msg() -> dict[str, Any]:
        st = load_state(project)
        n = int(st.get("next_msg_id", 1))
        msg_id = f"MSG-{n:03d}"
        st["next_msg_id"] = n + 1
        save_state(project, st)

        saved_body_file = body_file_str
        if body_text and len(body_text) > 450 and not saved_body_file:
            art = synapse_dir(project) / "artifacts" / f"msg_{n:03d}_{sender}.md"
            art.write_text(f"# [{msg_id}] @{sender} -> {', '.join('@' + t for t in targets)}\n\n{body_text}\n", encoding="utf-8")
            saved_body_file = posix_path(art)

        envelope: dict[str, Any] = {
            "schema_version": 2,
            "id": msg_id,
            "ts": now_iso(),
            "kind": args.kind,
            "cycle": args.cycle,
            "priority": args.priority,
            "exp_id": args.exp or "",
            "idea_id": eff_idea_id,
            "idea_version": eff_idea_ver,
            "branch_id": eff_branch_id,
            "rev": args.rev,
            "reply_to": args.reply_to or "",
            "from": sender,
            "to": targets,
            "fyi": fyi,
            "not_before": args.not_before or "",
            "commit": args.commit or "",
            "verdict": args.verdict or "",
            "summary": args.summary.strip(),
            "refs": refs,
            "body_file": saved_body_file,
            "body_preview": body_text[:450] if body_text else "",
            "remote_epoch": st.get("remote_epoch", 1),
        }
        with board.open("a", encoding="utf-8") as f:
            f.write(format_board_entry(envelope))

        # Only actionable `to` targets get enqueued into live inboxes (fyi is board-recorded only!)
        if not args.no_route:
            for t in targets:
                if t == "user":
                    continue
                append_jsonl(rt / "inboxes" / f"{t}.jsonl", envelope)
        return {"envelope": envelope, "session": st.get("session", "research-v2")}

    res = with_lock(rt / "board.lock", _commit_msg)
    envelope = res["envelope"]
    session = res["session"]

    if args.exp and stage_updates:
        upsert_manifest(project, args.exp, stage_updates)

    if args.exp and eff_idea_id and args.kind in ("SPEC_DISPATCH", "PHASE_A_REPORT", "AUDIT_HANDOFF") and is_research_initialized(project):
        try:
            register_experiment(
                project,
                actor=sender,
                exp_id=args.exp,
                idea_id=eff_idea_id,
                branch_id=eff_branch_id,
                idea_version=eff_idea_ver or None,
                kind=args.tier or ("MDE" if args.kind == "SPEC_DISPATCH" and "mde" in args.exp.lower() else "support"),
                git_commit=args.commit or "",
                hypothesis_tested=args.summary.strip(),
            )
        except Exception:
            pass

    # Auto-close matching speculative probe when @fish returns an IDEA_CATALYST card
    if args.kind == "IDEA_CATALYST" and args.exp:
        update_probe_status(
            project,
            args.exp,
            status="completed",
            catalyst_card=refs[0] if refs else "",
        )

    routed: list[str] = []
    if not args.no_route:
        for t in targets:
            if t == "user":
                try:
                    run_herdr(session, ["notification", "show", f"[Synapse {envelope['id']}] @{sender}: {envelope['summary']}"], timeout=5.0)
                except Exception:
                    pass
                routed.append("@user (board + notification)")
            else:
                routed.append(f"@{t} (queued in inbox for daemon)")
        for x in fyi:
            routed.append(f"@{x} (fyi board-only, non-triggering)")

    if args.sync and not args.no_route:
        from synapse_daemon import sweep_once

        sweep_once(project, synapse_py=pathlib.Path(__file__).resolve(), wait_ms=2000)

    print(json.dumps({"ok": True, "id": envelope["id"], "kind": envelope["kind"], "to": targets, "fyi": fyi, "routed": routed}, ensure_ascii=False))
    return 0


def cmd_gate_approve(args: argparse.Namespace) -> int:
    project = pathlib.Path(args.project).resolve()
    dec_id = append_decision(
        project,
        f"PI Gate Approval ({args.exp})",
        args.note or f"Approved {args.exp} for Loop B execution.",
        by=args.by,
    )
    saved = upsert_manifest(
        project,
        args.exp,
        {
            "tier": args.tier,
            "gate_approved": True,
            "gate_approved_by": args.by,
            "gate_decision_id": dec_id,
            "stage": "AWAITING_DISPATCH",
        },
    )
    print(json.dumps({"ok": True, "exp": args.exp, "decision_id": dec_id, "manifest": saved}, ensure_ascii=False))
    return 0


def cmd_manifest(args: argparse.Namespace) -> int:
    project = pathlib.Path(args.project).resolve()
    updates = {
        "tier": args.tier,
        "stage": args.stage,
        "revision": args.rev,
        "backend_id": args.backend_id,
        "remote_host": args.remote_host,
        "remote_epoch": args.remote_epoch,
        "git_commit": args.git_commit,
        "dirty_diff_sha256": args.dirty_diff_sha256,
        "config": args.config,
        "seed": args.seed,
        "environment": args.environment,
        "command": args.command,
        "validator_cmd": args.validator_cmd,
        "validator_rc": args.validator_rc,
        "metrics_file": args.metrics_file,
        "artifacts": args.artifacts,
        "status": args.status,
        "audit_verdict": args.audit_verdict,
        "audit_report": args.audit_report,
    }
    saved = upsert_manifest(project, args.exp, updates)
    print(json.dumps({"ok": True, "exp": args.exp, "data": saved}, ensure_ascii=False))
    return 0


def cmd_validate_spec(args: argparse.Namespace) -> int:
    errs = validate_spec_file(pathlib.Path(args.file).resolve())
    print(json.dumps({"ok": len(errs) == 0, "file": args.file, "errors": errs}, ensure_ascii=False))
    return 0 if not errs else 1


def cmd_validate_bridge(args: argparse.Namespace) -> int:
    errs = validate_bridge_file(pathlib.Path(args.file).resolve())
    print(json.dumps({"ok": len(errs) == 0, "file": args.file, "errors": errs}, ensure_ascii=False))
    return 0 if not errs else 1


def cmd_bridge(args: argparse.Namespace) -> int:
    """Validate an A+B external conversation Bridge Packet and dispatch CONTEXT_BRIDGE to @cat."""
    bridge_path = pathlib.Path(args.file).resolve()
    errs = validate_bridge_file(bridge_path)
    if errs:
        print(json.dumps({"ok": False, "errors": errs}, ensure_ascii=False), file=sys.stderr)
        return 2
    post_args = argparse.Namespace(
        project=args.project,
        sender="user",
        to=args.to,
        fyi="",
        kind="CONTEXT_BRIDGE",
        cycle="A",
        priority=args.priority,
        exp=args.exp or "",
        tier=None,
        rev=1,
        reply_to="",
        not_before="",
        commit="",
        verdict=None,
        summary=args.summary,
        ref=[str(bridge_path)],
        body="",
        body_file="",
        check_git=False,
        force_bypass_gate="",
        sync=args.sync,
        no_route=args.no_route,
    )
    return cmd_post(post_args)


def _slugify_topic(raw: str, default: str = "task", max_len: int = 0) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", (raw or "").strip()).strip("_")
    if max_len > 0:
        slug = slug[:max_len]
    return slug or default


def cmd_survey(args: argparse.Namespace) -> int:
    """1-command direct @cat/@dragon -> @fish Literature & Codebase Support Offload."""
    project = pathlib.Path(args.project).resolve()
    ensure_project_dirs(project)
    sender = args.sender.strip().lstrip("@").lower()
    cycle = getattr(args, "cycle", "A") or "A"
    slug = _slugify_topic(args.topic, default="survey")
    brief_path = synapse_dir(project) / "artifacts" / f"survey_brief_{slug}.md"
    out_report = synapse_dir(project) / "artifacts" / f"survey_{slug}.md"
    exp_id = args.exp or f"survey_{slug}"
    fyi_flag = " --fyi cat" if sender == "dragon" else ""
    idea_id = (getattr(args, "idea_id", "") or "").strip()
    idea_ver = int(getattr(args, "idea_version", 0) or 0)
    branch_id = (getattr(args, "branch_id", "") or "").strip()
    idea_cli = (f" --idea-id \"{idea_id}\"" if idea_id else "") + (f" --branch-id \"{branch_id}\"" if branch_id else "")

    urls = [u.strip() for u in (args.url or []) if u.strip()]
    local_refs = normalize_refs(getattr(args, "local_ref", []) or [])
    if args.brief_file:
        brief_path = pathlib.Path(args.brief_file).resolve()
    else:
        extracts = args.extract or [
            "Core method, formulas, or architectural primitives (with exact page/file citations)",
            "Experimental setup, key metrics, and hidden failure modes / assumptions",
            "Code implementation details (if repo provided: entrypoints, hyperparams, paper-vs-code gaps)",
            "Direct comparison & reusable ideas for our active project",
            "Anomalies / Red-Team attack angles worth feeding back directly to the requester",
        ]
        lines = [
            f"# Survey Brief: `{slug}` (`SURVEY_DISPATCH` — Literature & Codebase Support)",
            "",
            f"- **Curated By**: `@{sender}`",
            f"- **Linked Exp**: `{exp_id}`",
            f"- **Cycle**: `{cycle}`",
            f"- **Research Question**: {args.question}",
            f"- **Expected Deliverable**: `{posix_path(out_report)}`",
            "",
            "## Seed URLs / Repos / Local Refs",
        ]
        seed_idx = 0
        for u in urls:
            seed_idx += 1
            kind_guess = "repo" if "github.com" in u.lower() else ("paper" if "arxiv.org" in u.lower() or u.lower().endswith(".pdf") else "doc")
            lines.append(f"{seed_idx}. `[{kind_guess}]` {u}")
        for lr in local_refs:
            seed_idx += 1
            lines.append(f"{seed_idx}. `[local-ref]` `{posix_path(lr)}`")
        if seed_idx == 0:
            lines.append("1. `[search/local]` No preset URLs — search arXiv/IACR/GitHub and inspect local `.synapse/artifacts/` to answer the Research Question.")
        lines.append("")
        lines.append("## Required Extraction Schema")
        for idx, ex in enumerate(extracts, 1):
            lines.append(f"{idx}. {ex}")
        lines.append("")
        lines.append("## Reply Contract")
        lines.append(
            f"Save structured report to `{posix_path(out_report)}` and reply directly via: "
            f"`synapse.py post --project \"{posix_path(project)}\" --from fish --to {sender}{fyi_flag} --kind SURVEY_REPORT "
            f"--cycle {cycle} --exp \"{exp_id}\"{idea_cli} --reply-to \"<MSG-ID>\" --summary \"<3-sentence synthesis>\" --ref \"{posix_path(out_report)}\"`"
        )
        brief_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    seed_count = len(urls) + len(local_refs)
    seed_label = f"{seed_count} seeds" if seed_count else ("brief" if args.brief_file else "open-search")
    refs_out = [str(brief_path), *local_refs]
    post_args = argparse.Namespace(
        project=str(project),
        sender=sender,
        to="fish",
        fyi="cat" if sender != "cat" else "",
        kind="SURVEY_DISPATCH",
        cycle=cycle,
        priority=args.priority,
        exp=exp_id,
        idea_id=idea_id,
        idea_version=idea_ver,
        branch_id=branch_id,
        tier="T0",
        rev=1,
        reply_to="",
        not_before="",
        commit="",
        verdict=None,
        summary=f"Search-Digest Offload [{slug}] ({seed_label}, from @{sender}): {args.question[:120]}",
        ref=refs_out,
        body="",
        body_file="",
        check_git=False,
        force_bypass_gate="",
        sync=False,
        no_route=args.no_route,
    )
    return cmd_post(post_args)


def cmd_probe(args: argparse.Namespace) -> int:
    """1-command direct @dragon/@cat -> @fish T0/T1 Support, Falsification & MDE Experiment Dispatch."""
    project = pathlib.Path(args.project).resolve()
    ensure_project_dirs(project)
    sender = args.sender.strip().lstrip("@").lower()
    slug = _slugify_topic(args.topic, default="probe")
    is_mde = bool(getattr(args, "mde", False))
    probe_exp = args.exp or (f"mde_{slug}" if is_mde and not slug.startswith("mde_") else f"probe_{slug}")
    brief_path = synapse_dir(project) / "artifacts" / f"probe_brief_{slug}.md"
    out_obs = synapse_dir(project) / "artifacts" / f"obs_{slug}.md"
    fyi_flag = " --fyi cat" if sender == "dragon" else ""
    extra_refs = normalize_refs(args.ref)
    idea_id = (getattr(args, "idea_id", "") or "").strip()
    idea_ver = int(getattr(args, "idea_version", 0) or 0)
    branch_id = (getattr(args, "branch_id", "") or "").strip()
    if not idea_id and is_research_initialized(project):
        # Record parent link softly only when explicitly requested via --idea-id or --parent-exp matching formal idea
        pass
    idea_cli = (f" --idea-id \"{idea_id}\"" if idea_id else "") + (f" --branch-id \"{branch_id}\"" if branch_id else "")

    if args.brief_file:
        brief_path = pathlib.Path(args.brief_file).resolve()
    else:
        cmds = [c.strip() for c in (args.cmd or []) if c.strip()]
        probe_kind_tag = "MDE — Minimum Discriminative Experiment" if is_mde else "Support Experiment"
        lines = [
            f"# {probe_kind_tag} Brief: `{probe_exp}` (`SPEC_DISPATCH` — Tier `{args.tier}`)",
            "",
            f"- **Requested By**: `@{sender}`",
            f"- **Parent Experiment**: `{args.parent_exp or 'general'}`",
            f"- **Bound Formal Idea / Branch**: `{idea_id or '-'}@{f'v{idea_ver}' if idea_ver else 'latest'}` / `{branch_id or '-'}`",
            f"- **Tier / Cycle**: `{args.tier}` / `{args.cycle}`",
            f"- **Verification / Falsification Goal**: {args.goal}",
        ]
        if args.pass_criterion:
            lines.append(f"- **Pass Criterion**: {args.pass_criterion}")
        if args.fail_criterion:
            lines.append(f"- **Falsification Trigger**: {args.fail_criterion}")
        lines.append(f"- **Expected Deliverable**: `{posix_path(out_obs)}`")
        lines.append("")
        lines.append("## Commands / Checks")
        if cmds:
            for idx, c in enumerate(cmds, 1):
                lines.append(f"{idx}. `{c}`")
        else:
            lines.append("1. Execute scoped verification inside local mirror / bound AutoDL GPU without altering main T2 branches or Formal Idea vNNN.")
        if extra_refs:
            lines.append("")
            lines.append("## Attached References")
            for idx, er in enumerate(extra_refs, 1):
                lines.append(f"{idx}. `{posix_path(er)}`")
        lines.append("")
        lines.append("## Reply & Evidence Contract")
        lines.append(
            f"Record raw `[OBSERVATION]`, `[INTERPRETATION]`, and `[OPEN QUESTIONS]` in `{posix_path(out_obs)}` "
            f"using `.synapse/docs/observation_feed_template.md`, then:"
        )
        if idea_id:
            lines.append(
                f"1. Append immutable evidence: `synapse.py research add-evidence --project \"{posix_path(project)}\" "
                f"--actor fish --exp-id \"{probe_exp}\" --idea-id \"{idea_id}\""
                + (f" --branch-id \"{branch_id}\"" if branch_id else "")
                + f" --outcome <positive|negative|inconclusive|anomaly|repro> --report \"{posix_path(out_obs)}\" --conclusion \"<concise>\"`"
            )
        lines.append(
            f"2. Reply directly: `synapse.py post --project \"{posix_path(project)}\" --from fish --to {sender}{fyi_flag} "
            f"--kind OBSERVATION_FEED --cycle {args.cycle} --exp \"{probe_exp}\"{idea_cli} --reply-to \"<MSG-ID>\" "
            f"--summary \"<concise result>\" --ref \"{posix_path(out_obs)}\"` (or `--kind FYI` / `--kind PHASE_A_REPORT`)."
        )
        brief_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    mde_prefix = "[MDE] " if is_mde else ""
    post_args = argparse.Namespace(
        project=str(project),
        sender=sender,
        to="fish",
        fyi="cat" if sender != "cat" else "",
        kind="SPEC_DISPATCH",
        cycle=args.cycle,
        priority=args.priority,
        exp=probe_exp,
        idea_id=idea_id,
        idea_version=idea_ver,
        branch_id=branch_id,
        tier=args.tier,
        rev=1,
        reply_to="",
        not_before="",
        commit="",
        verdict=None,
        summary=f"{mde_prefix}Support Experiment [{probe_exp}] ({args.tier}, from @{sender}): {args.goal[:115]}",
        ref=[str(brief_path), *extra_refs],
        body="",
        body_file="",
        check_git=False,
        force_bypass_gate="",
        sync=False,
        no_route=args.no_route,
    )
    return cmd_post(post_args)


def cmd_spec_pool(args: argparse.Namespace) -> int:
    """Manage the Speculative Idea-Catalysis Backfill Pool (turns idle @fish capacity into T_Idea)."""
    project = pathlib.Path(args.project).resolve()
    ensure_project_dirs(project)
    if args.action == "add":
        if not args.id or not args.title:
            print("Error: --id and --title required for spec-pool add", file=sys.stderr)
            return 2
        try:
            entry = enqueue_probe(
                project,
                probe_id=args.id,
                title=args.title,
                category=args.category,
                exp_id=args.exp or "",
                ref=args.ref or "",
                cost_cap_min=args.cost_cap_min,
                added_by=args.by,
            )
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        print(json.dumps({"ok": True, "probe": entry}, ensure_ascii=False))
        return 0
    if args.action == "cancel":
        updated = update_probe_status(project, args.id, status="cancelled")
        print(json.dumps({"ok": bool(updated), "probe": updated}, ensure_ascii=False))
        return 0 if updated else 1
    if args.action == "complete":
        updated = update_probe_status(project, args.id, status="completed", catalyst_card=args.ref or "")
        print(json.dumps({"ok": bool(updated), "probe": updated}, ensure_ascii=False))
        return 0 if updated else 1
    items = load_pool(project)
    print(json.dumps({"ok": True, "summary": pool_summary(project), "items": items}, ensure_ascii=False))
    return 0


def cmd_explore(args: argparse.Namespace) -> int:
    """Loop-0 Human-Cat Exploration Observatory (non-blocking shadow map + soft advisories; zero quantization)."""
    project = pathlib.Path(args.project).resolve()
    ensure_project_dirs(project)

    if args.action == "init":
        if not args.id or not args.topic:
            print("Error: --id and --topic required for explore init", file=sys.stderr)
            return 2
        try:
            sess = init_exploration_session(project, session_id=args.id, topic=args.topic)
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        print(json.dumps({"ok": True, "session": sess}, ensure_ascii=False))
        return 0

    if args.action == "add":
        if not args.id or not args.idea_id or not args.title:
            print("Error: --id, --idea-id, and --title required for explore add", file=sys.stderr)
            return 2
        lens_val = args.lens or args.operator or ""
        try:
            node = add_idea_node(
                project,
                session_id=args.id,
                idea_id=args.idea_id,
                title=args.title,
                origin=args.origin,
                lens=lens_val,
                summary=args.summary or "",
                dissent=bool(args.dissent),
                dissent_note=args.dissent_note or "",
                evidence_refs=normalize_refs(args.evidence_ref),
                cluster_id=args.cluster or "",
            )
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        print(json.dumps({"ok": True, "idea": node}, ensure_ascii=False))
        return 0

    if args.action == "cluster":
        if not args.id or not args.idea_id or not args.cluster:
            print("Error: --id, --idea-id, and --cluster required for explore cluster", file=sys.stderr)
            return 2
        try:
            node = assign_cluster(project, session_id=args.id, idea_id=args.idea_id, cluster_id=args.cluster)
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        print(json.dumps({"ok": True, "idea": node}, ensure_ascii=False))
        return 0

    if args.action == "advance":
        if not args.id or not args.to_phase:
            print("Error: --id and --to-phase required for explore advance", file=sys.stderr)
            return 2
        ok, advisories, info = advance_exploration_phase(
            project,
            session_id=args.id,
            target_phase=args.to_phase,
        )
        out = {"ok": ok, "advisories": advisories, **info}
        print(json.dumps(out, ensure_ascii=False), file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 2

    if args.action == "export-verify":
        if not args.id or not args.ideas:
            print("Error: --id and --ideas (comma-separated) required for explore export-verify", file=sys.stderr)
            return 2
        cids = [x.strip() for x in args.ideas.split(",") if x.strip()]
        out_p = pathlib.Path(args.out).resolve() if args.out else None
        try:
            bundle, advisories = export_unanchored_verification_bundle(
                project,
                session_id=args.id,
                candidate_ids=cids,
                out_path=out_p,
            )
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        if args.dispatch:
            post_args = argparse.Namespace(
                project=str(project),
                sender=args.by,
                to="dragon",
                fyi="",
                kind="INDEPENDENT_VERIFY",
                cycle="A",
                priority="P0",
                exp=args.exp or args.id,
                tier="T2",
                rev=1,
                reply_to="",
                not_before="",
                commit="",
                verdict=None,
                summary=f"Unanchored Independent Verification ({args.id}): candidates={','.join(cids)}",
                ref=[str(bundle)],
                body="",
                body_file="",
                check_git=False,
                force_bypass_gate="",
                sync=False,
                no_route=args.no_route,
            )
            return cmd_post(post_args)
        print(json.dumps({"ok": True, "bundle": str(bundle), "candidates": cids, "advisories": advisories}, ensure_ascii=False))
        return 0

    if args.action == "export-proposal":
        if not args.id or not args.ideas or not args.base_idea:
            print("Error: --id, --ideas, and --base-idea required for explore export-proposal", file=sys.stderr)
            return 2
        cids = [x.strip() for x in args.ideas.split(",") if x.strip()]
        try:
            payload = build_proposal_draft_payload(
                project,
                session_id=args.id,
                candidate_ids=cids,
                base_idea_id=args.base_idea,
            )
            res = create_proposal(
                project,
                actor=args.by,
                base_idea_id=payload["base_idea_id"],
                proposal_id=args.prop_id or "",
                motivation=payload["motivation"],
                proposed_changes=payload["proposed_changes"],
                supporting_evidence=payload["supporting_evidence"],
                alternative_proposals=payload["alternative_proposals"],
                unresolved_questions=payload["unresolved_questions"],
                submit=bool(args.submit),
            )
        except (ValueError, PermissionError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        print(json.dumps({"ok": True, **res}, ensure_ascii=False))
        return 0

    db = load_idea_space(project)
    sessions_out = []
    for sid, sess in (db.get("sessions") or {}).items():
        if args.id and sid != args.id:
            continue
        sessions_out.append({"id": sid, "topic": sess.get("topic"), "phase": sess.get("phase"), "stats": compute_coverage_stats(sess)})
    print(json.dumps({"ok": True, "sessions": sessions_out}, ensure_ascii=False))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    """Zero-ceremony Unanchored Independent Verification handoff to @dragon (supports Formal Idea + Proposals or direct --idea)."""
    project = pathlib.Path(args.project).resolve()
    ensure_project_dirs(project)
    ideas = [x.strip() for x in (args.idea or []) if x.strip()]
    idea_id = (getattr(args, "idea_id", "") or "").strip()
    idea_ver = int(getattr(args, "idea_version", 0) or 0)
    branch_id = (getattr(args, "branch_id", "") or "").strip()
    prop_ids = [x.strip() for x in (getattr(args, "prop_id", None) or []) if x.strip()]

    if not ideas and not idea_id:
        print(json.dumps({"ok": False, "error": "Provide at least one --idea statement or --idea-id"}, ensure_ascii=False), file=sys.stderr)
        return 2

    slug = _slugify_topic(args.topic or idea_id, default="verify", max_len=40)
    advisories: list[str] = []
    if idea_id:
        try:
            bundle, resolved_v = build_research_verify_bundle(
                project,
                idea_id=idea_id,
                idea_version=idea_ver or None,
                prop_ids=prop_ids or None,
                extra_ideas=ideas,
                dissents=args.dissent or [],
                siblings=args.sibling or [],
                extra_evidence=normalize_refs(args.evidence),
                topic=args.topic or f"Verify {idea_id}",
                slug=args.exp or slug,
            )
            idea_ver = resolved_v
        except (ValueError, PermissionError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
    else:
        bundle, advisories = build_direct_verify_bundle(
            project,
            slug=args.exp or slug,
            topic=args.topic,
            ideas=ideas,
            dissents=args.dissent or [],
            siblings=args.sibling or [],
            evidence_refs=normalize_refs(args.evidence),
        )

    summary_head = ideas[0][:120] if ideas else f"{idea_id}@v{idea_ver} (proposals={','.join(prop_ids) or 'open'})"
    if args.dispatch:
        post_args = argparse.Namespace(
            project=str(project),
            sender=args.by,
            to="dragon",
            fyi="",
            kind="INDEPENDENT_VERIFY",
            cycle="A",
            priority="P0",
            exp=args.exp or slug,
            idea_id=idea_id,
            idea_version=idea_ver,
            branch_id=branch_id,
            tier="T2",
            rev=1,
            reply_to="",
            not_before="",
            commit="",
            verdict=None,
            summary=f"Unanchored Independent Verification ({args.exp or slug}): {summary_head}",
            ref=[str(bundle)],
            body="",
            body_file="",
            check_git=False,
            force_bypass_gate="",
            sync=False,
            no_route=args.no_route,
        )
        rc = cmd_post(post_args)
        if rc == 0 and advisories:
            print(json.dumps({"advisories": advisories}, ensure_ascii=False), file=sys.stderr)
        return rc
    print(json.dumps({"ok": True, "bundle": str(bundle), "advisories": advisories}, ensure_ascii=False))
    return 0


def cmd_switch_remote(args: argparse.Namespace) -> int:
    """Switch active AutoDL remote backend while keeping local mirror workspace path unchanged."""
    project = pathlib.Path(args.project).resolve()
    rt = ensure_project_dirs(project)
    v2_root = pathlib.Path(args.v2_root).resolve() if args.v2_root else None
    prof_file = pathlib.Path(args.profile_file).resolve() if args.profile_file else profile_path(v2_root=v2_root, project=project)
    prof = load_machine_profile(v2_root=v2_root, project=project)

    fb = prof.setdefault("fish_backend", {})
    fb["mode"] = "dsh_remote"
    if args.backend_id:
        fb["backend_id"] = args.backend_id
    dr = fb.setdefault("dsh_remote", {})
    old_host = dr.get("host", "")
    old_port = dr.get("port", 22)
    dr["host"] = args.host
    dr["port"] = int(args.port)
    dr["username"] = args.username
    if args.remote_path is not None:
        dr["remote_path"] = args.remote_path
    if args.alias is not None:
        dr["alias"] = args.alias
    if args.gpu_spec is not None:
        dr["gpu_spec"] = args.gpu_spec
    if args.mirror_dir is not None:
        dr["local_mirror_dir"] = args.mirror_dir

    save_machine_profile(prof, prof_file)

    meta_updated = None
    mirror_dir_str = args.mirror_dir or dr.get("local_mirror_dir")
    if args.update_meta and mirror_dir_str:
        meta_updated = update_dsh_remote_meta(
            pathlib.Path(mirror_dir_str),
            host=args.host,
            port=int(args.port),
            username=args.username,
            remote_path=args.remote_path,
            alias=args.alias,
        )

    def _bump_epoch() -> int:
        st = load_state(project)
        st["remote_epoch"] = int(st.get("remote_epoch", 1)) + 1
        save_state(project, st)
        return st["remote_epoch"]

    new_epoch = with_lock(rt / "board.lock", _bump_epoch)

    if args.release_old_lease:
        release_lease(project, fb.get("backend_id", "autodl_active"), force=True)

    if not args.quiet:
        post_args = argparse.Namespace(
            project=str(project),
            sender="user",
            to="cat,fish",
            fyi="dragon",
            kind="REMOTE_SWITCH",
            cycle="B",
            priority="P0",
            exp="",
            tier=None,
            rev=1,
            reply_to="",
            not_before="",
            commit="",
            verdict=None,
            summary=(
                f"AutoDL backend switched (epoch {new_epoch}): "
                f"{old_host}:{old_port} -> {args.username}@{args.host}:{args.port} ({dr.get('gpu_spec', 'GPU')}); "
                "local mirror unchanged. Run preflight before next job."
            ),
            ref=[str(prof_file)],
            body="",
            body_file="",
            check_git=False,
            force_bypass_gate="",
            sync=False,
            no_route=args.no_route,
        )
        cmd_post(post_args)

    print(
        json.dumps(
            {
                "ok": True,
                "remote_epoch": new_epoch,
                "profile": str(prof_file),
                "active_remote": dr,
                "meta_updated": bool(meta_updated),
            },
            ensure_ascii=False,
        )
    )
    return 0


def cmd_lease(args: argparse.Namespace) -> int:
    project = pathlib.Path(args.project).resolve()
    if args.action == "acquire":
        res = acquire_lease(
            project,
            backend_id=args.backend_id,
            owner=args.owner,
            exp_id=args.exp,
            job_class=args.job_class,
            mode=args.mode,
            pid=args.pid,
            remote_host=args.remote_host or "",
            eta_min=args.eta_min,
            stale_sec=args.stale_sec,
        )
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if args.action == "heartbeat":
        res = heartbeat_lease(project, args.backend_id, args.owner, args.exp or "")
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if args.action == "release":
        res = release_lease(project, args.backend_id, owner=args.owner or "", force=bool(args.force))
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    leases = list_leases(project, stale_sec=args.stale_sec)
    print(json.dumps({"ok": True, "leases": leases}, ensure_ascii=False))
    return 0


def cmd_cooldown(args: argparse.Namespace) -> int:
    project = pathlib.Path(args.project).resolve()
    agent = args.agent.strip().lstrip("@").lower()
    if args.action == "set":
        if not args.until:
            print("Error: --until <ISO8601> required for set", file=sys.stderr)
            return 2
        cd = set_agent_cooldown(project, agent, args.until, reason=args.reason or "rate_limit")
        print(json.dumps({"ok": True, "agent": agent, "cooldown": cd}, ensure_ascii=False))
        return 0
    clear_agent_cooldown(project, agent)
    print(json.dumps({"ok": True, "agent": agent, "cleared": True}, ensure_ascii=False))
    return 0


def cmd_register_agent(args: argparse.Namespace) -> int:
    project = pathlib.Path(args.project).resolve()
    rt = ensure_project_dirs(project)
    name = args.name.strip().lstrip("@").lower()

    def _op() -> dict[str, Any]:
        st = load_state(project)
        st.setdefault("agents", {})[name] = {
            "harness": args.harness,
            "delivery": args.delivery,
            "role": args.role,
        }
        if args.pane_id:
            st.setdefault("panes", {})[name] = args.pane_id
        if args.workdir:
            st.setdefault("worktrees", {})[name] = args.workdir
        save_state(project, st)
        return st["agents"][name]

    saved = with_lock(rt / "board.lock", _op)
    print(json.dumps({"ok": True, "agent": name, "config": saved}, ensure_ascii=False))
    return 0


def cmd_decide(args: argparse.Namespace) -> int:
    project = pathlib.Path(args.project).resolve()
    dec_id = append_decision(project, args.title, args.decision, by=args.by)
    print(json.dumps({"ok": True, "id": dec_id, "file": str(synapse_dir(project) / "DECISIONS.md")}, ensure_ascii=False))
    return 0


def cmd_board(args: argparse.Namespace) -> int:
    board = synapse_dir(pathlib.Path(args.project)) / "BOARD.md"
    if not board.exists():
        print("(BOARD.md not found)")
        return 0
    text = board.read_text(encoding="utf-8")
    sections = re.split(r"(?=\n### \[MSG-)", text)
    if len(sections) <= 1:
        print(text.strip())
        return 0
    header, entries = sections[0], sections[1:]
    print(header.strip())
    for entry in entries[-args.tail :]:
        print(entry.rstrip())
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    project = pathlib.Path(args.project).resolve()
    st = load_state(project)
    prof = load_machine_profile(project=project)
    session = st.get("session", "research-v2")

    print(f"=== Synapse v2 Session: {session} | Remote Epoch: {st.get('remote_epoch', 1)} ===")
    agents_res = run_herdr(session, ["agent", "list"], timeout=8.0)
    if agents_res.returncode == 0:
        print(agents_res.stdout.strip())
    else:
        print(f"(herdr unavailable or not running: {agents_res.stderr.strip() or 'offline'})")

    fb = prof.get("fish_backend", {})
    print(f"\n=== Compute Backend ({fb.get('mode', 'dsh_remote')}) ===")
    if fb.get("mode") == "dsh_remote":
        dr = fb.get("dsh_remote", {})
        mirror = dr.get("local_mirror_dir") or st.get("worktrees", {}).get("fish", "")
        print(f"  Profile Target : {dr.get('username', 'root')}@{dr.get('host') or '(unset)'}:{dr.get('port', 22)} -> {dr.get('remote_path', '')} [{dr.get('gpu_spec', '')}]")
        if mirror:
            bind = inspect_dsh_remote_binding(pathlib.Path(mirror))
            if bind.get("bound"):
                print(f"  Live Binding   : {bind['pool_key']} -> {bind['remote_path']} (mirror={bind['mirror_dir']})")
            else:
                print(f"  Live Binding   : UNBOUND ({bind.get('error', '')})")

    hb_path = ensure_project_dirs(project) / "daemon.heartbeat.json"
    if hb_path.exists():
        try:
            hb = json.loads(hb_path.read_text(encoding="utf-8"))
            print(f"  Synapse Daemon : pid={hb.get('pid')} last_beat={hb.get('updated_at')}")
        except Exception:
            pass
    else:
        print("  Synapse Daemon : (not running / no heartbeat)")

    leases = list_leases(project)
    print(f"\n=== Active Compute Leases ({len(leases)}) ===")
    for ls in leases:
        stale_flag = f" [STALE: {ls['stale_reason']}]" if ls.get("stale") else ""
        print(f"  {ls['backend_id']:<16} | owner=@{ls['owner']} | exp={ls['exp_id']} | class={ls['job_class']} | host={ls.get('remote_host') or 'local'}{stale_flag}")

    print("\n=== Queues & Cooldowns (pending / total / failed) ===")
    members = list((st.get("agents") or {}).keys()) + ["user"]
    for m in members:
        qm = queue_metrics(project, m)
        flags: list[str] = []
        if qm["pending"] >= 3:
            flags.append("[BACKPRESSURE]")
        if qm["failed"] > 0:
            flags.append(f"[DEAD-LETTER:{qm['failed']}]")
        in_cd, cd_msg = is_agent_in_cooldown(st, m)
        if in_cd:
            flags.append(f"[{cd_msg}]")
        fstr = ("  " + " ".join(flags)) if flags else ""
        print(f"  @{m:<10}: {qm['pending']} pending / {qm['total']} total / {qm['failed']} failed{fstr}")

    ps_counts = pool_summary(project)
    print(
        f"\n=== Speculative Idea-Catalysis Pool ===\n"
        f"  queued={ps_counts['queued']} | dispatched={ps_counts['dispatched']} "
        f"| completed={ps_counts['completed']} | cancelled={ps_counts['cancelled']}"
    )

    exp_db = load_idea_space(project)
    exp_sessions = exp_db.get("sessions") or {}
    print(f"\n=== Loop-0 Human-Cat Exploration Sessions ({len(exp_sessions)}) ===")
    for sid, sess in list(exp_sessions.items())[-5:]:
        stats = compute_coverage_stats(sess)
        print(
            f"  {sid:<18} | phase={sess.get('phase', '-'):<8} | ideas={stats['total_ideas']} "
            f"| lenses={stats['non_mainline_lens_count']} | dissent={stats['dissent_count']} | clusters={stats['cluster_count']}"
        )

    mdir = synapse_dir(project) / "manifests"
    mfiles = sorted(mdir.glob("*.yaml")) if mdir.exists() else []
    print("\n=== Experiment FSM Manifests ({}) ===".format(len(mfiles)))
    for mf in mfiles[-10:]:
        d = load_manifest(project, mf.stem)
        print(
            f"  {d.get('experiment_id', mf.stem):<18} | {d.get('tier', '-'):<2} | {d.get('stage', '-'):<18} "
            f"| gate={'Y' if d.get('gate_approved') else 'N'} | commit={str(d.get('git_commit', '-'))[:10]:<10} "
            f"| audit={d.get('audit_verdict', 'pending')}"
        )

    if is_research_initialized(project):
        rs = build_research_summary(project)
        ri = rs["integrity"]
        act_i = rs.get("active_idea") or {}
        print(
            f"\n=== Research State (PI-Owned v2.3) | Integrity: {'OK' if ri['ok'] else 'TAMPER ALERT'} ({ri['checked']} ledger entries) ==="
        )
        if act_i:
            print(f"  Active Idea  : {act_i['idea_id']} v{act_i['version']} ({act_i['current_status']}) — {act_i['title']}")
        else:
            print("  Active Idea  : (none initialized yet)")
        print(
            f"  Entities     : ideas={len(rs['ideas'])} | branches={len(rs['branches'])} "
            f"| proposals={len(rs['proposals'])} | evidence={len(rs['evidence'])} | decisions={len(rs['decisions'])}"
        )
        for err in ri.get("errors") or []:
            print(f"  [!] {err}")

    print("\n=== Latest Board Entries ===")
    cmd_board(argparse.Namespace(project=str(project), tail=5))
    return 0


def _parse_kv_list(items: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" in item:
            k, v = item.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _load_json_arg(raw: str) -> Any:
    s = (raw or "").strip()
    if not s:
        return {}
    if s.startswith("@"):
        return json.loads(pathlib.Path(s[1:]).read_text(encoding="utf-8"))
    p = pathlib.Path(s)
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return json.loads(s)


def _install_git_hook(project: pathlib.Path) -> dict[str, Any]:
    git_dir = project / ".git"
    if not git_dir.exists():
        raise ValueError(f"Not a Git repository: {project}")
    hooks_dir = git_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-commit"
    py_posix = posix_path(sys.executable)
    syn_posix = posix_path(pathlib.Path(__file__).resolve())
    marker = "# >>> HERDR-V23-RESEARCH-INTEGRITY >>>"
    end_marker = "# <<< HERDR-V23-RESEARCH-INTEGRITY <<<"
    block = "\n".join([
        marker,
        "if [ -f \".synapse/research/integrity_ledger.jsonl\" ]; then",
        f"  \"{py_posix}\" \"{syn_posix}\" research verify-integrity --project . || exit 1",
        "fi",
        end_marker,
    ])
    if hook_path.is_file():
        existing = hook_path.read_text(encoding="utf-8", errors="replace")
        if marker in existing and end_marker in existing:
            existing = re.sub(rf"{re.escape(marker)}.*?{re.escape(end_marker)}", block, existing, flags=re.DOTALL)
            hook_path.write_text(existing, encoding="utf-8")
        else:
            with hook_path.open("a", encoding="utf-8") as f:
                f.write("\n" + block + "\n")
    else:
        hook_path.write_text("#!/bin/sh\n" + block + "\n", encoding="utf-8")
    try:
        os.chmod(hook_path, 0o755)
    except OSError:
        pass
    return {"ok": True, "hook_path": posix_path(hook_path)}


def cmd_research(args: argparse.Namespace) -> int:
    """PI-owned Research State, Candidate Proposals, Logical Branches & Append-Only Evidence CLI."""
    project = pathlib.Path(args.project).resolve()
    act = args.research_cmd
    try:
        if act == "init-pi-seal":
            res = init_pi_seal(project, force=bool(args.force))
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return 0
        if act == "init-idea":
            res = init_idea(
                project,
                actor=args.actor,
                idea_id=args.id,
                title=args.title,
                problem_definition=args.problem,
                core_hypothesis=args.hypothesis,
                assumptions=args.assumption,
                threat_model_scope=args.threat_model,
                construction_note=args.note,
                open_questions=args.question,
                confirm_phrase=args.confirm,
            )
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return 0
        if act == "pi-construct":
            res = pi_construct_next_version(
                project,
                actor=args.actor,
                idea_id=args.id,
                construction_note=args.note,
                title=args.title,
                problem_definition=args.problem,
                core_hypothesis=args.hypothesis,
                assumptions=args.assumption if args.assumption else None,
                threat_model_scope=args.threat_model,
                open_questions=args.question if args.question else None,
                related_commits=args.commit,
                accept_proposals=args.accept_prop,
                reject_proposals=args.reject_prop,
                defer_proposals=args.defer_prop,
                confirm_phrase=args.confirm,
            )
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return 0
        if act == "resolve-proposals":
            res = resolve_proposals_without_evolution(
                project,
                actor=args.actor,
                idea_id=args.id,
                reject_proposals=args.reject_prop,
                defer_proposals=args.defer_prop,
                note=args.note,
                confirm_phrase=args.confirm,
            )
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return 0
        if act == "split-idea":
            spec = _load_json_arg(args.spec_file)
            children = spec.get("children") if isinstance(spec, dict) else spec
            res = split_idea(
                project,
                actor=args.actor,
                source_idea_id=args.id,
                children=children,
                note=args.note,
                confirm_phrase=args.confirm,
            )
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return 0
        if act == "merge-ideas":
            res = merge_ideas(
                project,
                actor=args.actor,
                source_idea_ids=args.source_id,
                target_idea_id=args.target_id,
                title=args.title,
                problem_definition=args.problem,
                core_hypothesis=args.hypothesis,
                assumptions=args.assumption,
                threat_model_scope=args.threat_model,
                note=args.note,
                confirm_phrase=args.confirm,
            )
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return 0
        if act == "annotate":
            res = annotate_idea(
                project,
                actor=args.actor,
                idea_id=args.id,
                assumption_id=args.assumption_id,
                assumption_status=args.assumption_status,
                note=args.note,
                open_question=args.question,
                source_ref=args.ref,
            )
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return 0
        if act == "propose":
            changes = _load_json_arg(args.changes_json) if args.changes_json else {}
            if not isinstance(changes, dict):
                raise ValueError("--changes-json must resolve to a JSON object.")
            if args.candidate_title:
                changes["title"] = args.candidate_title
            if args.candidate_problem:
                changes["problem_definition"] = args.candidate_problem
            if args.candidate_hypothesis:
                changes["core_hypothesis"] = args.candidate_hypothesis
            if args.candidate_threat_model:
                changes["threat_model_scope"] = args.candidate_threat_model
            res = create_proposal(
                project,
                actor=args.actor,
                base_idea_id=args.id,
                proposal_id=args.prop_id,
                evolution_type=args.evolution_type,
                motivation=args.motivation,
                proposed_changes=changes,
                supporting_evidence=args.support,
                contradicting_evidence=args.conflict,
                assumptions=args.assumption,
                expected_benefits=args.benefit,
                potential_risks=args.risk,
                alternative_proposals=args.alt,
                unresolved_questions=args.question,
                submit=bool(args.submit),
            )
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return 0
        if act == "submit-proposal":
            prop = submit_proposal(project, actor=args.actor, proposal_id=args.prop_id)
            print(json.dumps({"ok": True, "proposal": prop}, ensure_ascii=False))
            return 0
        if act == "review-proposal":
            prop = review_proposal(
                project,
                actor=args.actor,
                proposal_id=args.prop_id,
                assessment=args.assessment,
                stance=args.stance,
                counterexamples=args.counterexample,
                mde_suggestion=args.mde,
                steelman_alt=args.steelman,
            )
            print(json.dumps({"ok": True, "proposal": prop}, ensure_ascii=False))
            return 0
        if act == "branch-propose":
            br = propose_branch(
                project,
                actor=args.actor,
                idea_id=args.idea_id,
                branch_id=args.branch_id,
                title=args.title,
                core_hypothesis=args.hypothesis,
                differences_from_main=args.diff,
                evaluation=_parse_kv_list(args.eval_dim),
                mde_exp_id=args.mde_exp,
                linked_git_branches=args.git_branch,
                reopen_condition=args.reopen,
            )
            print(json.dumps({"ok": True, "branch": br}, ensure_ascii=False))
            return 0
        if act == "branch-decide":
            res = decide_branch(
                project,
                actor=args.actor,
                branch_id=args.branch_id,
                decision=args.decision,
                note=args.note,
                mde_exp_id=args.mde_exp,
                reopen_condition=args.reopen,
                linked_git_branches=args.git_branch if args.git_branch else None,
                confirm_phrase=args.confirm,
            )
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return 0
        if act == "register-exp":
            rec = register_experiment(
                project,
                actor=args.actor,
                exp_id=args.exp_id,
                idea_id=args.idea_id,
                branch_id=args.branch_id,
                kind=args.tier,
                hypothesis_tested=args.hypothesis,
                config_and_seeds=args.config,
                git_branch=args.git_branch,
                git_commit=args.git_commit,
                execution_env=args.env,
                idea_version=args.idea_version,
            )
            print(json.dumps({"ok": True, "experiment": rec}, ensure_ascii=False))
            return 0
        if act == "add-evidence":
            res = add_evidence(
                project,
                actor=args.actor,
                exp_id=args.exp_id,
                idea_id=args.idea_id,
                branch_id=args.branch_id,
                idea_version=args.idea_version,
                hypothesis_tested=args.hypothesis,
                config_and_seeds=args.config,
                commit_sha=args.commit,
                git_branch=args.git_branch,
                execution_env=args.env,
                raw_results_path=args.raw_results,
                analysis_report_path=args.report,
                metrics_sha256=args.metrics_sha256,
                outcome=args.outcome,
                conclusion=args.conclusion,
                confidence=args.confidence,
            )
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return 0
        if act == "verify-integrity":
            ri = verify_integrity(project)
            print(json.dumps(ri, ensure_ascii=False))
            return 0 if ri["ok"] else 2
        if act == "install-git-hook":
            print(json.dumps(_install_git_hook(project), ensure_ascii=False))
            return 0
        if act == "compare-view":
            out_p = pathlib.Path(args.out).resolve() if args.out else None
            view_path = build_pi_comparison_view(project, idea_id=args.idea_id, out_path=out_p)
            print(json.dumps({"ok": True, "file": str(view_path)}, ensure_ascii=False))
            return 0
        if act in ("show", "status"):
            summary = build_research_summary(project, idea_id=args.idea_id)
            if args.json:
                print(json.dumps(summary, indent=2, ensure_ascii=False))
                return 0 if summary["integrity"]["ok"] else 2
            ai = summary.get("active_idea")
            ri = summary["integrity"]
            print(f"=== Research Summary | Integrity: {'OK' if ri['ok'] else 'FAILED'} ({ri['checked']} ledger entries) ===")
            if ai:
                print(f"[I_{ai['version']}] {ai['idea_id']}: {ai['title']} ({ai['current_status']}, approved={ai['approved_by']}@{ai['approved_at']})")
                print(f"  Problem   : {ai['problem_definition']}")
                print(f"  Hypothesis: {ai['core_hypothesis']}")
            else:
                print("(No active Formal Idea initialized yet)")
            print(f"\n--- Branches ({len(summary['branches'])}) ---")
            for b in summary["branches"]:
                print(f"  {b['branch_id']:<20} | {b['status']:<10} | mde={b.get('mde_exp_id') or '-'} | {b['title']}")
            print(f"\n--- Proposals ({len(summary['proposals'])}) ---")
            for p in summary["proposals"]:
                print(f"  {p['proposal_id']:<12} | {p['status']:<10} | by=@{p['created_by']} | {p['motivation'][:80]}")
            print(f"\n--- Evidence ({len(summary['evidence'])}) ---")
            for e in summary["evidence"]:
                print(f"  {e['evidence_id']} | exp={e['experiment_id']} (I_{e['idea_version']}, br={e.get('branch_id') or '-'}) | {e['outcome']}/{e['confidence']} | {e['conclusion'][:80]}")
            for err in ri.get("errors") or []:
                print(f"[!] INTEGRITY ERROR: {err}")
            return 0 if ri["ok"] else 2
    except (PermissionError, ValueError, RuntimeError, FileNotFoundError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Herdr + Synapse v2 Control Plane CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    pb = sub.add_parser("board", help="Read recent messages from BOARD.md")
    pb.add_argument("--project", required=True)
    pb.add_argument("--tail", type=int, default=10)
    pb.set_defaults(func=cmd_board)

    pp = sub.add_parser("post", help="Append typed envelope to BOARD.md & inboxes with Code-Enforced Gates")
    pp.add_argument("--project", required=True)
    pp.add_argument("--from", dest="sender", required=True)
    pp.add_argument("--to", required=True)
    pp.add_argument("--fyi", default="", help="Comma-separated board-only FYI targets (never wake inbox)")
    pp.add_argument("--kind", choices=VALID_KINDS, default="FYI")
    pp.add_argument("--cycle", default="B")
    pp.add_argument("--priority", choices=VALID_PRIORITIES, default="P1")
    pp.add_argument("--exp", default="")
    pp.add_argument("--idea-id", default="", help="Optional linked Formal Idea ID")
    pp.add_argument("--idea-version", type=int, default=0, help="Optional Formal Idea version (defaults to latest)")
    pp.add_argument("--branch-id", default="", help="Optional Logical Research Branch ID")
    pp.add_argument("--tier", choices=VALID_TIERS, default=None)
    pp.add_argument("--rev", type=int, default=1)
    pp.add_argument("--reply-to", default="")
    pp.add_argument("--not-before", default="", help="ISO-8601 earliest delivery timestamp")
    pp.add_argument("--commit", default="")
    pp.add_argument("--verdict", choices=VALID_VERDICTS, default=None)
    pp.add_argument("--summary", required=True)
    pp.add_argument("--ref", action="append", default=[])
    pp.add_argument("--body", default="")
    pp.add_argument("--body-file", default="")
    pp.add_argument("--check-git", action="store_true", help="Enforce clean git tree check on AUDIT_HANDOFF")
    pp.add_argument("--force-bypass-gate", default="", help="Emergency human bypass reason (logged to DECISIONS.md)")
    pp.add_argument("--sync", action="store_true", help="Run an immediate one-shot daemon sweep after queuing")
    pp.add_argument("--no-route", action="store_true")
    pp.set_defaults(func=cmd_post)

    pg = sub.add_parser("gate-approve", help="Record PI Gate approval for an experiment")
    pg.add_argument("--project", required=True)
    pg.add_argument("--exp", required=True)
    pg.add_argument("--tier", choices=VALID_TIERS, default="T2")
    pg.add_argument("--by", default="user")
    pg.add_argument("--note", default="")
    pg.set_defaults(func=cmd_gate_approve)

    pm = sub.add_parser("manifest", help="Upsert Experiment Evidence Chain manifest")
    pm.add_argument("--project", required=True)
    pm.add_argument("--exp", required=True)
    pm.add_argument("--tier", choices=VALID_TIERS, default=None)
    pm.add_argument("--stage", choices=VALID_STAGES, default=None)
    pm.add_argument("--rev", type=int, default=None)
    pm.add_argument("--backend-id", default=None)
    pm.add_argument("--remote-host", default=None)
    pm.add_argument("--remote-epoch", type=int, default=None)
    pm.add_argument("--commit", dest="git_commit", default=None)
    pm.add_argument("--dirty-diff", dest="dirty_diff_sha256", default=None)
    pm.add_argument("--config", default=None)
    pm.add_argument("--seed", default=None)
    pm.add_argument("--environment", default=None)
    pm.add_argument("--command", default=None)
    pm.add_argument("--validator-cmd", default=None)
    pm.add_argument("--validator-rc", type=int, default=None)
    pm.add_argument("--metrics-file", default=None)
    pm.add_argument("--artifacts", default=None)
    pm.add_argument("--status", choices=VALID_EXP_STATUSES, default=None)
    pm.add_argument("--audit-verdict", choices=("pending", *VALID_VERDICTS), default=None)
    pm.add_argument("--audit-report", default=None)
    pm.set_defaults(func=cmd_manifest)

    pvs = sub.add_parser("validate-spec", help="Validate 6-section Executable Spec file")
    pvs.add_argument("--file", required=True)
    pvs.set_defaults(func=cmd_validate_spec)

    pvb = sub.add_parser("validate-bridge", help="Validate 5-section A+B Context Bridge packet")
    pvb.add_argument("--file", required=True)
    pvb.set_defaults(func=cmd_validate_bridge)

    pbr = sub.add_parser("bridge", help="Validate and inject an A+B external conversation Bridge Packet")
    pbr.add_argument("--project", required=True)
    pbr.add_argument("--file", required=True)
    pbr.add_argument("--summary", required=True)
    pbr.add_argument("--to", default="cat")
    pbr.add_argument("--exp", default="")
    pbr.add_argument("--priority", choices=VALID_PRIORITIES, default="P1")
    pbr.add_argument("--sync", action="store_true")
    pbr.add_argument("--no-route", action="store_true")
    pbr.set_defaults(func=cmd_bridge)

    psv = sub.add_parser("survey", help="Direct @cat/@dragon -> @fish Literature & Codebase Support Offload")
    psv.add_argument("--project", required=True)
    psv.add_argument("--topic", required=True, help="Short slug for the survey topic")
    psv.add_argument("--question", required=True, help="Core research question to answer")
    psv.add_argument("--url", action="append", default=[], help="Curated seed URL / arXiv / GitHub repo (repeatable)")
    psv.add_argument("--local-ref", action="append", default=[], help="Local artifact/PDF/repo path to inspect (repeatable)")
    psv.add_argument("--extract", action="append", default=[], help="Custom extraction field (repeatable)")
    psv.add_argument("--brief-file", default="", help="Optional existing Survey Brief markdown path")
    psv.add_argument("--from", dest="sender", choices=("cat", "dragon", "user"), default="cat")
    psv.add_argument("--cycle", choices=("A", "B"), default="A")
    psv.add_argument("--exp", default="")
    psv.add_argument("--idea-id", default="", help="Optional linked Formal Idea ID")
    psv.add_argument("--idea-version", type=int, default=0)
    psv.add_argument("--branch-id", default="", help="Optional Logical Research Branch ID")
    psv.add_argument("--priority", choices=VALID_PRIORITIES, default="P1")
    psv.add_argument("--no-route", action="store_true")
    psv.set_defaults(func=cmd_survey)

    prb = sub.add_parser("probe", help="Direct @dragon/@cat -> @fish T0/T1 Support & Falsification Experiment Dispatch")
    prb.add_argument("--project", required=True)
    prb.add_argument("--from", dest="sender", choices=("dragon", "cat", "user"), required=True)
    prb.add_argument("--topic", required=True, help="Short slug for the support/verification probe")
    prb.add_argument("--goal", required=True, help="Verification, falsification, or ablation question")
    prb.add_argument("--tier", choices=("T0", "T1"), default="T0")
    prb.add_argument("--cycle", choices=("A", "B"), default="A")
    prb.add_argument("--priority", choices=VALID_PRIORITIES, default="P1")
    prb.add_argument("--exp", default="", help="Support exp ID (defaults to probe_<topic> to avoid clobbering parent T2 manifest)")
    prb.add_argument("--parent-exp", default="", help="Optional parent T2 exp ID recorded inside the brief")
    prb.add_argument("--idea-id", default="", help="Optional linked Formal Idea ID")
    prb.add_argument("--idea-version", type=int, default=0)
    prb.add_argument("--branch-id", default="", help="Optional Logical Research Branch ID")
    prb.add_argument("--mde", action="store_true", help="Mark as Minimum Discriminative Experiment (MDE)")
    prb.add_argument("--cmd", action="append", default=[], help="Exact command or check to execute (repeatable)")
    prb.add_argument("--pass-criterion", default="", help="Expected numeric/assertion pass threshold")
    prb.add_argument("--fail-criterion", default="", help="Condition under which hypothesis is falsified")
    prb.add_argument("--ref", action="append", default=[], help="Supporting script/artifact/audit file path (repeatable)")
    prb.add_argument("--brief-file", default="", help="Optional existing support brief markdown path")
    prb.add_argument("--no-route", action="store_true")
    prb.set_defaults(func=cmd_probe)

    psp = sub.add_parser("spec-pool", help="Manage Speculative Idea-Catalysis Backfill Pool for idle @fish")
    psp.add_argument("action", choices=("add", "list", "cancel", "complete"))
    psp.add_argument("--project", required=True)
    psp.add_argument("--id", default="", help="Unique probe ID (e.g. probe_001)")
    psp.add_argument("--title", default="", help="Short description of speculative diagnostic/probe")
    psp.add_argument("--category", choices=VALID_PROBE_CATEGORIES, default="anomaly_audit")
    psp.add_argument("--exp", default="", help="Related experiment ID")
    psp.add_argument("--ref", default="", help="Optional probe brief or resulting Idea-Catalyst Card path")
    psp.add_argument("--cost-cap-min", type=int, default=15)
    psp.add_argument("--by", default="cat")
    psp.set_defaults(func=cmd_spec_pool)

    pex = sub.add_parser("explore", help="Optional Shadow Idea Map Observatory (non-blocking, zero quantization)")
    pex.add_argument("action", choices=("init", "add", "cluster", "advance", "export-verify", "export-proposal", "status"))
    pex.add_argument("--project", required=True)
    pex.add_argument("--id", default="", help="Exploration session ID (e.g. brain_001)")
    pex.add_argument("--topic", default="", help="Open-ended research question / exploration theme")
    pex.add_argument("--idea-id", default="", help="Candidate idea ID (e.g. I1)")
    pex.add_argument("--title", default="", help="Short title of the candidate idea")
    pex.add_argument("--origin", choices=VALID_ORIGINS, default="joint")
    pex.add_argument("--lens", default="", help="Optional free-form perspective/lens tag (never a closed enum)")
    pex.add_argument("--operator", default="", help="Alias for --lens (free-form)")
    pex.add_argument("--summary", default="", help="Raw idea statement (no persuasive spin)")
    pex.add_argument("--dissent", action="store_true", help="Flag preserved productive disagreement between User and Cat")
    pex.add_argument("--dissent-note", default="", help="Why one side still defends/challenges this branch")
    pex.add_argument("--evidence-ref", action="append", default=[], help="Raw Fish Observation or artifact path")
    pex.add_argument("--cluster", default="", help="Optional cluster label")
    pex.add_argument("--to-phase", choices=EXPLORE_PHASES, default=None)
    pex.add_argument("--ideas", default="", help="Comma-separated candidate idea IDs for export-verify / export-proposal")
    pex.add_argument("--base-idea", default="", help="Target Formal Idea ID when running export-proposal")
    pex.add_argument("--prop-id", default="", help="Optional Proposal ID when running export-proposal")
    pex.add_argument("--submit", action="store_true", help="Submit exported Proposal to PENDING_PI immediately")
    pex.add_argument("--out", default="", help="Optional output path for Unanchored Verification Bundle")
    pex.add_argument("--dispatch", action="store_true", help="Immediately post INDEPENDENT_VERIFY to @dragon after export")
    pex.add_argument("--exp", default="")
    pex.add_argument("--by", default="cat")
    pex.add_argument("--no-route", action="store_true")
    pex.set_defaults(func=cmd_explore)

    pvf = sub.add_parser("verify", help="Zero-ceremony Unanchored Independent Verification handoff to @dragon")
    pvf.add_argument("--project", required=True)
    pvf.add_argument("--topic", default="")
    pvf.add_argument("--idea-id", default="", help="Verify directly from immutable Formal Idea + open Proposals + Evidence")
    pvf.add_argument("--idea-version", type=int, default=0)
    pvf.add_argument("--branch-id", default="")
    pvf.add_argument("--prop-id", action="append", default=[], help="Proposal ID(s) to include (defaults to open/pending proposals)")
    pvf.add_argument("--idea", action="append", default=[], help="Raw candidate idea statement (repeatable)")
    pvf.add_argument("--dissent", action="append", default=[], help="Preserved dissenting direction (repeatable)")
    pvf.add_argument("--sibling", action="append", default=[], help="Sibling idea for equivalence check (repeatable)")
    pvf.add_argument("--evidence", action="append", default=[], help="Raw Fish observation / artifact path (repeatable)")
    pvf.add_argument("--exp", default="")
    pvf.add_argument("--by", default="cat")
    pvf.add_argument("--dispatch", action="store_true", help="Immediately dispatch INDEPENDENT_VERIFY to @dragon")
    pvf.add_argument("--no-route", action="store_true")
    pvf.set_defaults(func=cmd_verify)

    psr = sub.add_parser("switch-remote", help="Switch active AutoDL server while keeping local mirror workspace path unchanged")
    psr.add_argument("--project", required=True)
    psr.add_argument("--host", required=True)
    psr.add_argument("--port", type=int, default=22)
    psr.add_argument("--username", default="root")
    psr.add_argument("--remote-path", default=None)
    psr.add_argument("--alias", default=None)
    psr.add_argument("--gpu-spec", default=None)
    psr.add_argument("--backend-id", default="autodl_active")
    psr.add_argument("--mirror-dir", default=None)
    psr.add_argument("--update-meta", action="store_true", help="Update .dsh-remote-meta.json in place inside mirror-dir")
    psr.add_argument("--release-old-lease", action="store_true")
    psr.add_argument("--v2-root", default=None)
    psr.add_argument("--profile-file", default=None)
    psr.add_argument("--quiet", action="store_true")
    psr.add_argument("--no-route", action="store_true")
    psr.set_defaults(func=cmd_switch_remote)

    pl = sub.add_parser("lease", help="Manage exclusive compute backend leases")
    pl.add_argument("action", choices=("acquire", "heartbeat", "release", "status"))
    pl.add_argument("--project", required=True)
    pl.add_argument("--backend-id", default="autodl_active")
    pl.add_argument("--owner", default="fish")
    pl.add_argument("--exp", default="general")
    pl.add_argument("--job-class", default="batch_train")
    pl.add_argument("--mode", default="dsh_remote")
    pl.add_argument("--pid", type=int, default=0)
    pl.add_argument("--remote-host", default="")
    pl.add_argument("--eta-min", type=int, default=60)
    pl.add_argument("--stale-sec", type=int, default=300)
    pl.add_argument("--force", action="store_true")
    pl.set_defaults(func=cmd_lease)

    pc = sub.add_parser("cooldown", help="Manage rate-limit cooldown windows for agents")
    pc.add_argument("action", choices=("set", "clear"))
    pc.add_argument("--project", required=True)
    pc.add_argument("--agent", required=True)
    pc.add_argument("--until", default="", help="ISO-8601 timestamp (e.g. 2026-11-24T19:56:00+08:00)")
    pc.add_argument("--reason", default="rate_limit")
    pc.set_defaults(func=cmd_cooldown)

    pra = sub.add_parser("register-agent", help="Dynamically attach an extra specialist pane/agent to the federation")
    pra.add_argument("--project", required=True)
    pra.add_argument("--name", required=True)
    pra.add_argument("--harness", default="custom")
    pra.add_argument("--delivery", choices=("herdr_daemon", "fish_daemon", "pull_only"), default="herdr_daemon")
    pra.add_argument("--role", default="specialist")
    pra.add_argument("--pane-id", default="")
    pra.add_argument("--workdir", default="")
    pra.set_defaults(func=cmd_register_agent)

    pdec = sub.add_parser("decide", help="Append a human/architecture decision to DECISIONS.md")
    pdec.add_argument("--project", required=True)
    pdec.add_argument("--title", required=True)
    pdec.add_argument("--decision", required=True)
    pdec.add_argument("--by", default="user")
    pdec.set_defaults(func=cmd_decide)

    ps = sub.add_parser("status", help="Show full Synapse v2 OS status dashboard")
    ps.add_argument("--project", required=True)
    ps.set_defaults(func=cmd_status)

    # PI-Owned Research State v2.3 subcommands
    pr = sub.add_parser("research", help="PI-owned Research State, Proposals, Logical Branches & Append-Only Evidence")
    rsub = pr.add_subparsers(dest="research_cmd", required=True)

    r_seal = rsub.add_parser("init-pi-seal", help="Initialize external Option A PI Seal token (outside agent panes)")
    r_seal.add_argument("--project", required=True)
    r_seal.add_argument("--force", action="store_true")
    r_seal.set_defaults(func=cmd_research)

    r_init = rsub.add_parser("init-idea", help="PI-ONLY: initialize formal I_1 Idea State")
    r_init.add_argument("--project", required=True)
    r_init.add_argument("--actor", default="pi")
    r_init.add_argument("--id", required=True)
    r_init.add_argument("--title", required=True)
    r_init.add_argument("--problem", required=True)
    r_init.add_argument("--hypothesis", required=True)
    r_init.add_argument("--assumption", action="append", default=[])
    r_init.add_argument("--threat-model", default="")
    r_init.add_argument("--note", default="")
    r_init.add_argument("--question", action="append", default=[])
    r_init.add_argument("--confirm", default="")
    r_init.set_defaults(func=cmd_research)

    r_con = rsub.add_parser("pi-construct", help="PI-ONLY: construct immutable Formal Idea I_{t+1}")
    r_con.add_argument("--project", required=True)
    r_con.add_argument("--actor", default="pi")
    r_con.add_argument("--id", required=True)
    r_con.add_argument("--note", required=True, help="PI construction rationale")
    r_con.add_argument("--title", default=None)
    r_con.add_argument("--problem", default=None)
    r_con.add_argument("--hypothesis", default=None)
    r_con.add_argument("--assumption", action="append", default=[])
    r_con.add_argument("--threat-model", default=None)
    r_con.add_argument("--question", action="append", default=[])
    r_con.add_argument("--commit", action="append", default=[])
    r_con.add_argument("--accept-prop", action="append", default=[])
    r_con.add_argument("--reject-prop", action="append", default=[])
    r_con.add_argument("--defer-prop", action="append", default=[])
    r_con.add_argument("--confirm", default="")
    r_con.set_defaults(func=cmd_research)

    r_res = rsub.add_parser("resolve-proposals", help="PI-ONLY: reject/defer proposals while keeping I_t unchanged")
    r_res.add_argument("--project", required=True)
    r_res.add_argument("--actor", default="pi")
    r_res.add_argument("--id", required=True)
    r_res.add_argument("--reject-prop", action="append", default=[])
    r_res.add_argument("--defer-prop", action="append", default=[])
    r_res.add_argument("--note", default="")
    r_res.add_argument("--confirm", default="")
    r_res.set_defaults(func=cmd_research)

    r_spl = rsub.add_parser("split-idea", help="PI-ONLY: split one Idea into 2+ child Ideas")
    r_spl.add_argument("--project", required=True)
    r_spl.add_argument("--actor", default="pi")
    r_spl.add_argument("--id", required=True)
    r_spl.add_argument("--spec-file", required=True, help="JSON file or inline JSON defining child idea objects")
    r_spl.add_argument("--note", default="")
    r_spl.add_argument("--confirm", default="")
    r_spl.set_defaults(func=cmd_research)

    r_mrg = rsub.add_parser("merge-ideas", help="PI-ONLY: merge 2+ Ideas into a new Formal Idea")
    r_mrg.add_argument("--project", required=True)
    r_mrg.add_argument("--actor", default="pi")
    r_mrg.add_argument("--source-id", action="append", required=True)
    r_mrg.add_argument("--target-id", required=True)
    r_mrg.add_argument("--title", required=True)
    r_mrg.add_argument("--problem", required=True)
    r_mrg.add_argument("--hypothesis", required=True)
    r_mrg.add_argument("--assumption", action="append", default=[])
    r_mrg.add_argument("--threat-model", default="")
    r_mrg.add_argument("--note", default="")
    r_mrg.add_argument("--confirm", default="")
    r_mrg.set_defaults(func=cmd_research)

    r_ann = rsub.add_parser("annotate", help="State Update (non-evolving): flag assumption status, note, or open question")
    r_ann.add_argument("--project", required=True)
    r_ann.add_argument("--actor", required=True)
    r_ann.add_argument("--id", required=True)
    r_ann.add_argument("--assumption-id", default="")
    r_ann.add_argument("--assumption-status", choices=("", *ASSUMPTION_STATUSES), default="")
    r_ann.add_argument("--note", default="")
    r_ann.add_argument("--question", default="")
    r_ann.add_argument("--ref", default="")
    r_ann.set_defaults(func=cmd_research)

    r_prp = rsub.add_parser("propose", help="Create a Candidate Proposal (~I_{t+1}) without altering Formal I_t")
    r_prp.add_argument("--project", required=True)
    r_prp.add_argument("--actor", required=True)
    r_prp.add_argument("--id", required=True, help="Base formal idea_id")
    r_prp.add_argument("--prop-id", default="")
    r_prp.add_argument("--type", dest="evolution_type", choices=EVOLUTION_TYPES, default="refine")
    r_prp.add_argument("--motivation", required=True)
    r_prp.add_argument("--changes-json", default="")
    r_prp.add_argument("--candidate-title", default="")
    r_prp.add_argument("--candidate-problem", default="")
    r_prp.add_argument("--candidate-hypothesis", default="")
    r_prp.add_argument("--candidate-threat-model", default="")
    r_prp.add_argument("--support", action="append", default=[])
    r_prp.add_argument("--conflict", action="append", default=[])
    r_prp.add_argument("--assumption", action="append", default=[])
    r_prp.add_argument("--benefit", default="")
    r_prp.add_argument("--risk", default="")
    r_prp.add_argument("--alt", action="append", default=[])
    r_prp.add_argument("--question", action="append", default=[])
    r_prp.add_argument("--submit", action="store_true", help="Mark status PENDING_PI immediately")
    r_prp.set_defaults(func=cmd_research)

    r_sub = rsub.add_parser("submit-proposal", help="Move a DRAFT/DEFERRED Candidate Proposal to PENDING_PI")
    r_sub.add_argument("--project", required=True)
    r_sub.add_argument("--actor", required=True)
    r_sub.add_argument("--prop-id", required=True)
    r_sub.set_defaults(func=cmd_research)

    r_rev = rsub.add_parser("review-proposal", help="Append independent review (@dragon / @pi) onto a Candidate Proposal")
    r_rev.add_argument("--project", required=True)
    r_rev.add_argument("--actor", required=True)
    r_rev.add_argument("--prop-id", required=True)
    r_rev.add_argument("--assessment", required=True)
    r_rev.add_argument("--stance", default="red_team")
    r_rev.add_argument("--counterexample", action="append", default=[])
    r_rev.add_argument("--mde", default="")
    r_rev.add_argument("--steelman", default="")
    r_rev.set_defaults(func=cmd_research)

    r_bp = rsub.add_parser("branch-propose", help="Create a Logical Research Branch (PROPOSED)")
    r_bp.add_argument("--project", required=True)
    r_bp.add_argument("--actor", required=True)
    r_bp.add_argument("--idea-id", required=True)
    r_bp.add_argument("--branch-id", required=True)
    r_bp.add_argument("--title", required=True)
    r_bp.add_argument("--hypothesis", required=True)
    r_bp.add_argument("--diff", default="")
    r_bp.add_argument("--eval", dest="eval_dim", action="append", default=[], help="dimension=rating (repeatable)")
    r_bp.add_argument("--mde-exp", default="")
    r_bp.add_argument("--git-branch", action="append", default=[])
    r_bp.add_argument("--reopen", default="")
    r_bp.set_defaults(func=cmd_research)

    r_bd = rsub.add_parser("branch-decide", help="PI-ONLY: SELECT | KEEP-ALIVE | EXPERIMENT | PRUNE a Research Branch")
    r_bd.add_argument("--project", required=True)
    r_bd.add_argument("--actor", default="pi")
    r_bd.add_argument("--branch-id", required=True)
    r_bd.add_argument("--decision", choices=("SELECT", "KEEP-ALIVE", "EXPERIMENT", "PRUNE"), required=True)
    r_bd.add_argument("--note", default="")
    r_bd.add_argument("--mde-exp", default="")
    r_bd.add_argument("--reopen", default="")
    r_bd.add_argument("--git-branch", action="append", default=None)
    r_bd.add_argument("--confirm", default="")
    r_bd.set_defaults(func=cmd_research)

    r_exp = rsub.add_parser("register-exp", help="Register experiment bound to Idea version, Branch, and Git commit")
    r_exp.add_argument("--project", required=True)
    r_exp.add_argument("--actor", required=True)
    r_exp.add_argument("--exp-id", required=True)
    r_exp.add_argument("--idea-id", required=True)
    r_exp.add_argument("--branch-id", default="")
    r_exp.add_argument("--idea-version", type=int, default=None)
    r_exp.add_argument("--tier", default="T0")
    r_exp.add_argument("--hypothesis", default="")
    r_exp.add_argument("--config", default="")
    r_exp.add_argument("--git-branch", default="")
    r_exp.add_argument("--git-commit", default="")
    r_exp.add_argument("--env", default="")
    r_exp.set_defaults(func=cmd_research)

    r_ev = rsub.add_parser("add-evidence", help="Append an immutable Evidence Record linked to Commit SHA + Idea")
    r_ev.add_argument("--project", required=True)
    r_ev.add_argument("--actor", required=True)
    r_ev.add_argument("--exp-id", required=True)
    r_ev.add_argument("--idea-id", required=True)
    r_ev.add_argument("--branch-id", default="")
    r_ev.add_argument("--idea-version", type=int, default=None)
    r_ev.add_argument("--hypothesis", default="")
    r_ev.add_argument("--config", default="")
    r_ev.add_argument("--commit", default="")
    r_ev.add_argument("--git-branch", default="")
    r_ev.add_argument("--env", default="")
    r_ev.add_argument("--raw-results", default="")
    r_ev.add_argument("--report", default="")
    r_ev.add_argument("--metrics-sha256", default="")
    r_ev.add_argument("--outcome", choices=EVIDENCE_OUTCOMES, required=True)
    r_ev.add_argument("--conclusion", required=True)
    r_ev.add_argument("--confidence", choices=CONFIDENCE_LEVELS, default="medium")
    r_ev.set_defaults(func=cmd_research)

    r_sh = rsub.add_parser("show", help="Show PI-owned Research summary & provenance")
    r_sh.add_argument("--project", required=True)
    r_sh.add_argument("--idea-id", default="")
    r_sh.add_argument("--json", action="store_true")
    r_sh.set_defaults(func=cmd_research)

    r_rst = rsub.add_parser("status", help="Alias for `research show`")
    r_rst.add_argument("--project", required=True)
    r_rst.add_argument("--idea-id", default="")
    r_rst.add_argument("--json", action="store_true")
    r_rst.set_defaults(func=cmd_research)

    r_vi = rsub.add_parser("verify-integrity", help="Verify Research ledger hashes and immutability")
    r_vi.add_argument("--project", required=True)
    r_vi.set_defaults(func=cmd_research)

    r_hk = rsub.add_parser("install-git-hook", help="Install non-destructive Git pre-commit integrity check")
    r_hk.add_argument("--project", required=True)
    r_hk.set_defaults(func=cmd_research)

    r_cv = rsub.add_parser("compare-view", help="Render side-by-side PI Construction comparison workbench card")
    r_cv.add_argument("--project", required=True)
    r_cv.add_argument("--id", dest="idea_id", default="")
    r_cv.add_argument("--out", default="")
    r_cv.set_defaults(func=cmd_research)

    return p


def main() -> int:
    args = build_parser().parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
