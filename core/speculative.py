#!/usr/bin/env python3
"""Speculative Idea-Catalysis Pool (SLURM-style backfill scheduler turning surplus @fish capacity into T_Idea)."""

from __future__ import annotations

import json
import pathlib
from typing import Any

from .protocol import ensure_project_dirs, now_iso, with_lock

VALID_PROBE_CATEGORIES = (
    "anomaly_audit",
    "boundary_scan",
    "steelman_branch",
    "negative_repro",
    "literature_followup",
)


def pool_path(project: pathlib.Path) -> pathlib.Path:
    return ensure_project_dirs(project) / "speculative_pool.json"


def load_pool(project: pathlib.Path) -> list[dict[str, Any]]:
    p = pool_path(project)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_pool(project: pathlib.Path, items: list[dict[str, Any]]) -> None:
    p = pool_path(project)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def enqueue_probe(
    project: pathlib.Path,
    *,
    probe_id: str,
    title: str,
    category: str = "anomaly_audit",
    exp_id: str = "",
    ref: str = "",
    cost_cap_min: int = 15,
    added_by: str = "cat",
) -> dict[str, Any]:
    if category not in VALID_PROBE_CATEGORIES:
        raise ValueError(f"Invalid probe category {category!r}; expected one of {VALID_PROBE_CATEGORIES}")
    rt = ensure_project_dirs(project)

    def _op() -> dict[str, Any]:
        items = load_pool(project)
        if any(it.get("id") == probe_id for it in items):
            raise ValueError(f"Speculative probe '{probe_id}' already exists in pool")
        entry = {
            "id": probe_id,
            "title": title.strip(),
            "category": category,
            "exp_id": exp_id,
            "ref": ref,
            "cost_cap_min": int(cost_cap_min),
            "added_by": added_by,
            "status": "queued",  # queued | dispatched | completed | cancelled
            "dispatched_msg_id": "",
            "catalyst_card": "",
            "created_at": now_iso(),
            "updated_at": now_iso(),
        }
        items.append(entry)
        save_pool(project, items)
        return entry

    return with_lock(rt / "scheduler.lock", _op)


def has_in_flight_probe(items: list[dict[str, Any]]) -> bool:
    return any(it.get("status") == "dispatched" for it in items)


def pop_next_queued_probe(project: pathlib.Path) -> dict[str, Any] | None:
    """Atomically reserve the next queued probe if none is currently in flight."""
    rt = ensure_project_dirs(project)

    def _op() -> dict[str, Any] | None:
        items = load_pool(project)
        if has_in_flight_probe(items):
            return None
        for it in items:
            if it.get("status") == "queued":
                it["status"] = "dispatched"
                it["updated_at"] = now_iso()
                save_pool(project, items)
                return dict(it)
        return None

    return with_lock(rt / "scheduler.lock", _op)


def update_probe_status(
    project: pathlib.Path,
    probe_id: str,
    *,
    status: str | None = None,
    dispatched_msg_id: str | None = None,
    catalyst_card: str | None = None,
) -> dict[str, Any] | None:
    rt = ensure_project_dirs(project)

    def _op() -> dict[str, Any] | None:
        items = load_pool(project)
        for it in items:
            if it.get("id") == probe_id:
                if status is not None:
                    it["status"] = status
                if dispatched_msg_id is not None:
                    it["dispatched_msg_id"] = dispatched_msg_id
                if catalyst_card is not None:
                    it["catalyst_card"] = catalyst_card
                it["updated_at"] = now_iso()
                save_pool(project, items)
                return dict(it)
        return None

    return with_lock(rt / "scheduler.lock", _op)


def pool_summary(project: pathlib.Path) -> dict[str, int]:
    items = load_pool(project)
    counts = {"queued": 0, "dispatched": 0, "completed": 0, "cancelled": 0}
    for it in items:
        st = str(it.get("status") or "queued")
        counts[st] = counts.get(st, 0) + 1
    return counts
