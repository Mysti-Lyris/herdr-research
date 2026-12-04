#!/usr/bin/env python3
"""Synapse v2 Persistent Control-Plane Daemon.

Solves v1's missing persistent router:
- Delivers queued inbox messages for all `herdr_daemon` agents (@cat, @dragon, dynamic peers)
- Enforces Priority ordering (P0 > P1 > P2) and `not_before` / agent rate-limit cooldowns
- Tracks retry counts, dead-letters undeliverable messages, and sweeps stale compute leases
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import signal
import sys
import time
from typing import Any, Callable

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT_DIR = pathlib.Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.protocol import (
    PRIORITY_RANK,
    append_jsonl,
    atomic_write_text,
    build_pointer_prompt,
    ensure_project_dirs,
    format_board_entry,
    load_ack_ids,
    load_state,
    mark_delivered,
    now_iso,
    posix_path,
    queue_metrics,
    read_jsonl,
    record_dead_letter,
    run_herdr,
    save_state,
    synapse_dir,
    with_lock,
)
from core.scheduler import is_agent_in_cooldown, list_leases, parse_iso, release_lease
from core.speculative import pop_next_queued_probe, update_probe_status


def select_next_pending(
    project: pathlib.Path,
    agent: str,
    state: dict[str, Any],
    now: dt.datetime | None = None,
) -> dict[str, Any] | None:
    """Pick highest-priority deliverable message for `agent`, respecting cooldowns and not_before."""
    ref = now or dt.datetime.now().astimezone()
    in_cd, _ = is_agent_in_cooldown(state, agent, now=ref)
    if in_cd:
        return None

    inboxes = ensure_project_dirs(project) / "inboxes"
    inbox = read_jsonl(inboxes / f"{agent}.jsonl")
    done = load_ack_ids(project, agent)
    failed = read_jsonl(inboxes / f"{agent}.failed.jsonl")
    dead_ids = {str(x.get("id")) for x in failed if x.get("id") and str(x.get("id")) not in done}

    candidates: list[tuple[int, int, dict[str, Any]]] = []
    for idx, msg in enumerate(inbox):
        mid = str(msg.get("id") or "")
        if not mid or mid in done or mid in dead_ids:
            continue
        nb = parse_iso(msg.get("not_before"))
        if nb is not None and ref < nb:
            continue
        rank = PRIORITY_RANK.get(str(msg.get("priority", "P1")), 1)
        candidates.append((rank, idx, msg))

    if not candidates:
        return None
    candidates.sort(key=lambda t: (t[0], t[1]))
    return candidates[0][2]


def herdr_deliver_fn(session: str, target: str, prompt_text: str, wait_ms: int = 1500) -> tuple[bool, str, bool]:
    """Return (ok, message, is_busy_retryable)."""
    try:
        wait_res = run_herdr(
            session,
            ["agent", "wait", target, "--until", "idle", "--until", "done", "--timeout", str(wait_ms)],
            timeout=(wait_ms / 1000.0) + 10.0,
        )
    except Exception as exc:
        return False, f"wait exception: {exc}", True

    if wait_res.returncode != 0:
        err = (wait_res.stderr or wait_res.stdout or "").strip()
        # Timeout while agent is working is normal backpressure, not a hard failure
        return False, f"agent busy or wait rc={wait_res.returncode}: {err}", True

    time.sleep(0.3)
    try:
        prompt_res = run_herdr(session, ["agent", "prompt", target, prompt_text], timeout=30.0)
    except Exception as exc:
        return False, f"prompt exception: {exc}", False

    if prompt_res.returncode != 0:
        err = (prompt_res.stderr or prompt_res.stdout or "").strip()
        return False, f"prompt rc={prompt_res.returncode}: {err}", False
    return True, "delivered", False


def try_backfill_speculative_probe(project: pathlib.Path, stale_lease_sec: int = 300) -> dict[str, Any] | None:
    """SLURM-style opportunistic backfill: when @fish inbox & compute leases are idle,
    convert surplus @fish capacity into an Idea-Catalysis probe (zero @dragon wake)."""
    fish_q = queue_metrics(project, "fish")
    if fish_q["pending"] > 0:
        return None
    active_leases = [ls for ls in list_leases(project, stale_sec=stale_lease_sec) if not ls.get("stale")]
    if active_leases:
        return None

    probe = pop_next_queued_probe(project)
    if probe is None:
        return None

    rt = ensure_project_dirs(project)
    board = synapse_dir(project) / "BOARD.md"
    if not board.exists():
        board.write_text(f"# Synapse v2 Research Board ({project.name})\n\n---\n", encoding="utf-8")

    card_out = posix_path(synapse_dir(project) / "artifacts" / f"catalyst_{probe['id']}.md")

    def _enqueue() -> dict[str, Any]:
        st = load_state(project)
        n = int(st.get("next_msg_id", 1))
        msg_id = f"MSG-{n:03d}"
        st["next_msg_id"] = n + 1
        save_state(project, st)

        refs = [probe["ref"]] if probe.get("ref") else []
        envelope = {
            "schema_version": 2,
            "id": msg_id,
            "ts": now_iso(),
            "kind": "SPECULATIVE",
            "cycle": "B",
            "priority": "P2",
            "exp_id": probe["id"],
            "rev": 1,
            "reply_to": "",
            "from": "daemon",
            "to": ["fish"],
            "fyi": [],
            "not_before": "",
            "commit": "",
            "verdict": "",
            "summary": (
                f"[Backfill Speculative/{probe['category']}] {probe['title']} "
                f"(cap<={probe['cost_cap_min']}m; write Idea-Catalyst Card -> {card_out})"
            ),
            "refs": refs,
            "body_file": "",
            "body_preview": (
                f"Opportunistic idle-time probe ({probe['id']}, linked_exp={probe.get('exp_id') or 'general'}). "
                f"Strictly non-destructive; do NOT mutate main hypotheses or wake @dragon. "
                f"Save 4-section Idea-Catalyst Card to {card_out} and post --kind IDEA_CATALYST --to cat --exp {probe['id']} --ref {card_out}."
            ),
            "remote_epoch": st.get("remote_epoch", 1),
        }
        with board.open("a", encoding="utf-8") as f:
            f.write(format_board_entry(envelope))
        append_jsonl(rt / "inboxes" / "fish.jsonl", envelope)
        return envelope

    env = with_lock(rt / "board.lock", _enqueue)
    update_probe_status(project, probe["id"], dispatched_msg_id=env["id"])
    return {"probe_id": probe["id"], "msg_id": env["id"], "category": probe["category"]}


def sweep_once(
    project: pathlib.Path,
    *,
    synapse_py: pathlib.Path,
    wait_ms: int = 1500,
    max_hard_retries: int = 3,
    retry_tracker: dict[tuple[str, str], int] | None = None,
    deliver_cb: Callable[[str, str, str, int], tuple[bool, str, bool]] = herdr_deliver_fn,
    stale_lease_sec: int = 300,
    enable_backfill: bool = True,
) -> dict[str, Any]:
    """Execute one control-plane routing, lease-reclamation, and speculative-backfill sweep."""
    state = load_state(project)
    session = state.get("session", "research-v2")
    agents = state.get("agents") or {}
    delivered: list[dict[str, str]] = []
    deferred: list[dict[str, str]] = []
    dead_lettered: list[dict[str, str]] = []
    reclaimed_leases: list[dict[str, Any]] = []
    backfilled_probes: list[dict[str, Any]] = []
    tracker = retry_tracker if retry_tracker is not None else {}

    for agent_name, cfg in agents.items():
        if cfg.get("delivery") != "herdr_daemon":
            continue
        msg = select_next_pending(project, agent_name, state)
        if msg is None:
            continue
        msg_id = str(msg["id"])
        prompt = build_pointer_prompt(project, msg, agent_name, synapse_py)
        ok, info, is_busy = deliver_cb(session, agent_name, prompt, wait_ms)
        fallback_pane = str((state.get("panes") or {}).get(agent_name) or "").strip()
        if (not ok) and fallback_pane and fallback_pane != agent_name and "agent_not_found" in info:
            if deliver_cb is herdr_deliver_fn:
                try:
                    run_herdr(session, ["agent", "rename", fallback_pane, agent_name], timeout=5.0)
                except Exception:
                    pass
            ok, info, is_busy = deliver_cb(session, fallback_pane, prompt, wait_ms)
        if ok:
            mark_delivered(project, agent_name, msg_id)
            tracker.pop((agent_name, msg_id), None)
            delivered.append({"agent": agent_name, "msg_id": msg_id})
        elif is_busy:
            deferred.append({"agent": agent_name, "msg_id": msg_id, "reason": info})
        else:
            key = (agent_name, msg_id)
            attempts = tracker.get(key, 0) + 1
            tracker[key] = attempts
            if attempts >= max_hard_retries:
                record_dead_letter(project, agent_name, msg_id, info, attempts=attempts)
                tracker.pop(key, None)
                dead_lettered.append({"agent": agent_name, "msg_id": msg_id, "reason": info})
            else:
                deferred.append({"agent": agent_name, "msg_id": msg_id, "reason": f"retry {attempts}/{max_hard_retries}: {info}"})

    # Reclaim stale/dead compute leases automatically
    for ls in list_leases(project, stale_sec=stale_lease_sec):
        if ls.get("stale"):
            release_lease(project, ls["backend_id"], force=True)
            reclaimed_leases.append({"backend_id": ls["backend_id"], "owner": ls.get("owner"), "reason": ls.get("stale_reason")})

    # Opportunistic Speculative Idea-Catalysis Backfill for idle @fish
    if enable_backfill:
        bf = try_backfill_speculative_probe(project, stale_lease_sec=stale_lease_sec)
        if bf is not None:
            backfilled_probes.append(bf)

    return {
        "delivered": delivered,
        "deferred": deferred,
        "dead_lettered": dead_lettered,
        "reclaimed_leases": reclaimed_leases,
        "backfilled_probes": backfilled_probes,
    }


def write_heartbeat(project: pathlib.Path, last_summary: dict[str, Any]) -> None:
    rt = ensure_project_dirs(project)
    hb = {
        "pid": os.getpid(),
        "updated_at": now_iso(),
        "last_sweep": last_summary,
    }
    atomic_write_text(rt / "daemon.heartbeat.json", json.dumps(hb, indent=2, ensure_ascii=False))


def main() -> int:
    ap = argparse.ArgumentParser(description="Synapse v2 Persistent Control-Plane Daemon")
    ap.add_argument("--project", required=True)
    ap.add_argument("--poll-sec", type=float, default=1.5)
    ap.add_argument("--wait-ms", type=int, default=1500)
    ap.add_argument("--stale-lease-sec", type=int, default=300)
    ap.add_argument("--once", action="store_true", help="Run one sweep and exit")
    args = ap.parse_args()

    project = pathlib.Path(args.project).resolve()
    rt = ensure_project_dirs(project)
    synapse_py = ROOT_DIR / "synapse.py"
    pid_file = rt / "daemon.pid"

    running = True

    def _stop(*_a):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    atomic_write_text(pid_file, str(os.getpid()))
    tracker: dict[tuple[str, str], int] = {}

    if args.once:
        res = sweep_once(
            project,
            synapse_py=synapse_py,
            wait_ms=args.wait_ms,
            retry_tracker=tracker,
            stale_lease_sec=args.stale_lease_sec,
        )
        write_heartbeat(project, res)
        print(json.dumps({"ok": True, **res}, ensure_ascii=False))
        return 0

    print(f"[synapse-daemon] Watching project={project} pid={os.getpid()} poll={args.poll_sec}s", flush=True)
    try:
        while running:
            try:
                res = sweep_once(
                    project,
                    synapse_py=synapse_py,
                    wait_ms=args.wait_ms,
                    retry_tracker=tracker,
                    stale_lease_sec=args.stale_lease_sec,
                )
                for item in res["delivered"]:
                    print(f"[synapse-daemon] Delivered {item['msg_id']} -> @{item['agent']}", flush=True)
                for item in res["dead_lettered"]:
                    print(f"[synapse-daemon] DEAD-LETTER {item['msg_id']} -> @{item['agent']}: {item['reason']}", flush=True)
                for item in res["reclaimed_leases"]:
                    print(f"[synapse-daemon] Reclaimed stale lease {item['backend_id']} ({item['reason']})", flush=True)
                for item in res["backfilled_probes"]:
                    print(f"[synapse-daemon] Backfilled speculative probe {item['probe_id']} ({item['category']}) -> @fish as {item['msg_id']}", flush=True)
                try:
                    write_heartbeat(project, res)
                except Exception as exc:
                    print(f"[synapse-daemon] WARN heartbeat error: {type(exc).__name__}: {exc}", flush=True)
            except Exception as exc:
                print(f"[synapse-daemon] WARN sweep error: {type(exc).__name__}: {exc}", flush=True)
            time.sleep(args.poll_sec)
    finally:
        pid_file.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
