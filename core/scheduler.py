#!/usr/bin/env python3
"""OS-grade resource scheduler: compute backend leases, quota cooldowns, and stale-lock reclamation."""

from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
from typing import Any

from .protocol import ensure_project_dirs, load_state, now_iso, save_state, with_lock


def is_local_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ctypes.get_last_error() == ERROR_ACCESS_DENIED
        try:
            exit_code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def parse_iso(ts: str | None) -> dt.datetime | None:
    if not ts:
        return None
    try:
        parsed = dt.datetime.fromisoformat(ts)
        if parsed.tzinfo is None:
            parsed = parsed.astimezone()
        return parsed
    except Exception:
        return None


def lease_path(project: pathlib.Path, backend_id: str) -> pathlib.Path:
    safe = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in backend_id)
    return ensure_project_dirs(project) / "locks" / f"backend_{safe}.lease.json"


def is_lease_stale(lease: dict[str, Any], stale_sec: int = 300) -> tuple[bool, str]:
    mode = lease.get("mode", "local")
    if mode == "local":
        pid = int(lease.get("pid") or 0)
        if pid > 0 and not is_local_pid_alive(pid):
            return True, f"local pid {pid} is no longer alive"
    hb = parse_iso(lease.get("heartbeat_at") or lease.get("acquired_at"))
    if hb is not None:
        age = (dt.datetime.now().astimezone() - hb).total_seconds()
        if age > stale_sec:
            return True, f"heartbeat stale ({int(age)}s > {stale_sec}s)"
    return False, ""


def acquire_lease(
    project: pathlib.Path,
    *,
    backend_id: str,
    owner: str,
    exp_id: str,
    job_class: str = "batch_train",
    mode: str = "dsh_remote",
    pid: int = 0,
    remote_host: str = "",
    eta_min: int = 60,
    stale_sec: int = 300,
) -> dict[str, Any]:
    rt = ensure_project_dirs(project)
    lp = lease_path(project, backend_id)

    def _op() -> dict[str, Any]:
        reclaimed_reason = ""
        if lp.exists():
            try:
                cur = json.loads(lp.read_text(encoding="utf-8"))
            except Exception:
                cur = {}
            stale, reason = is_lease_stale(cur, stale_sec=stale_sec)
            same_owner = cur.get("owner") == owner and cur.get("exp_id") == exp_id
            if not stale and not same_owner:
                return {"ok": False, "holder": cur, "error": f"Backend '{backend_id}' is currently held by @{cur.get('owner')} ({cur.get('exp_id')})"}
            if stale:
                reclaimed_reason = reason

        record = {
            "backend_id": backend_id,
            "mode": mode,
            "owner": owner,
            "exp_id": exp_id,
            "job_class": job_class,
            "pid": int(pid),
            "remote_host": remote_host,
            "eta_min": int(eta_min),
            "acquired_at": now_iso(),
            "heartbeat_at": now_iso(),
        }
        tmp = lp.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(lp)
        return {"ok": True, "lease": record, "reclaimed": reclaimed_reason}

    return with_lock(rt / "scheduler.lock", _op)


def heartbeat_lease(project: pathlib.Path, backend_id: str, owner: str, exp_id: str = "") -> dict[str, Any]:
    rt = ensure_project_dirs(project)
    lp = lease_path(project, backend_id)

    def _op() -> dict[str, Any]:
        if not lp.exists():
            return {"ok": False, "error": f"No active lease for {backend_id}"}
        cur = json.loads(lp.read_text(encoding="utf-8"))
        if cur.get("owner") != owner:
            return {"ok": False, "error": f"Lease owned by @{cur.get('owner')}, not @{owner}"}
        if exp_id and cur.get("exp_id") != exp_id:
            return {"ok": False, "error": f"Lease exp_id mismatch ({cur.get('exp_id')} != {exp_id})"}
        cur["heartbeat_at"] = now_iso()
        tmp = lp.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cur, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(lp)
        return {"ok": True, "lease": cur}

    return with_lock(rt / "scheduler.lock", _op)


def release_lease(project: pathlib.Path, backend_id: str, owner: str = "", force: bool = False) -> dict[str, Any]:
    rt = ensure_project_dirs(project)
    lp = lease_path(project, backend_id)

    def _op() -> dict[str, Any]:
        if not lp.exists():
            return {"ok": True, "released": False}
        cur = json.loads(lp.read_text(encoding="utf-8"))
        if not force and owner and cur.get("owner") != owner:
            return {"ok": False, "error": f"Cannot release lease held by @{cur.get('owner')}"}
        lp.unlink(missing_ok=True)
        return {"ok": True, "released": True, "previous": cur}

    return with_lock(rt / "scheduler.lock", _op)


def list_leases(project: pathlib.Path, stale_sec: int = 300) -> list[dict[str, Any]]:
    locks_dir = ensure_project_dirs(project) / "locks"
    out: list[dict[str, Any]] = []
    for lp in sorted(locks_dir.glob("backend_*.lease.json")):
        try:
            cur = json.loads(lp.read_text(encoding="utf-8"))
            stale, reason = is_lease_stale(cur, stale_sec=stale_sec)
            cur["stale"] = stale
            cur["stale_reason"] = reason
            out.append(cur)
        except Exception:
            continue
    return out


def set_agent_cooldown(project: pathlib.Path, agent: str, not_before_iso: str, reason: str = "rate_limit") -> dict[str, Any]:
    rt = ensure_project_dirs(project)

    def _op() -> dict[str, Any]:
        st = load_state(project)
        st.setdefault("cooldowns", {})[agent] = {
            "not_before": not_before_iso,
            "reason": reason,
            "set_at": now_iso(),
        }
        save_state(project, st)
        return st["cooldowns"][agent]

    return with_lock(rt / "board.lock", _op)


def clear_agent_cooldown(project: pathlib.Path, agent: str) -> None:
    rt = ensure_project_dirs(project)

    def _op() -> None:
        st = load_state(project)
        if agent in st.get("cooldowns", {}):
            del st["cooldowns"][agent]
            save_state(project, st)

    with_lock(rt / "board.lock", _op)


def is_agent_in_cooldown(state: dict[str, Any], agent: str, now: dt.datetime | None = None) -> tuple[bool, str]:
    cd = (state.get("cooldowns") or {}).get(agent)
    if not cd:
        return False, ""
    until = parse_iso(cd.get("not_before"))
    if until is None:
        return False, ""
    ref = now or dt.datetime.now().astimezone()
    if ref < until:
        return True, f"cooldown until {cd['not_before']} ({cd.get('reason', 'rate_limit')})"
    return False, ""
