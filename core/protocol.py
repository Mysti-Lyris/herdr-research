#!/usr/bin/env python3
"""Typed envelope protocol, atomic file locking, minimal YAML helpers, and inbox primitives."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import threading
import time
from typing import Any

VALID_KINDS = (
    "INTAKE",
    "EXPLORE_NOTE",
    "OBSERVATION_FEED",
    "INDEPENDENT_VERIFY",
    "SURVEY_DISPATCH",
    "SURVEY_REPORT",
    "SPECULATIVE",
    "IDEA_CATALYST",
    "PROPOSAL_REVIEW",
    "REVIEW_RETURN",
    "GATE_REQUEST",
    "GATE_APPROVED",
    "SPEC_DISPATCH",
    "PHASE_A_REPORT",
    "AUDIT_HANDOFF",
    "AUDIT_VERDICT",
    "LOOP_C_CLOSE",
    "BLOCKED_ALERT",
    "CONTEXT_BRIDGE",
    "REMOTE_SWITCH",
    "FYI",
)

VALID_VERDICTS = ("LGTM", "NEEDS_REVISION", "BLOCKED", "NOT_REPRODUCIBLE")
VALID_PRIORITIES = ("P0", "P1", "P2")
PRIORITY_RANK = {"P0": 0, "P1": 1, "P2": 2}
VALID_TIERS = ("T0", "T1", "T2")
VALID_EXP_STATUSES = ("planned", "running", "completed", "failed", "negative", "inconclusive")


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def posix_path(p: str | pathlib.Path) -> str:
    return str(p).replace("\\", "/")


def atomic_write_text(
    path: pathlib.Path,
    content: str,
    *,
    encoding: str = "utf-8",
    retries: int = 8,
    initial_delay: float = 0.005,
) -> pathlib.Path:
    """Atomically write text via a unique temp file + bounded retries on transient Windows file locks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    attempts = max(1, int(retries))
    delay = max(0.0, float(initial_delay))
    try:
        tmp.write_text(content, encoding=encoding)
        for attempt in range(attempts):
            try:
                tmp.replace(path)
                return path
            except OSError as exc:
                # Windows raises PermissionError (WinError 5) or sharing violation (WinError 32)
                # when a concurrent reader holds the destination open without FILE_SHARE_DELETE.
                winerr = getattr(exc, "winerror", None)
                is_transient = isinstance(exc, PermissionError) or winerr in (5, 32)
                if not is_transient or attempt + 1 >= attempts:
                    raise
                if delay > 0:
                    time.sleep(delay)
                    delay = min(delay * 2.0, 0.25)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return path


def normalize_refs(raw_refs: list[str] | None) -> list[str]:
    """Split accidental semicolon-joined refs and deduplicate while preserving order."""
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_refs or []:
        for part in str(item).split(";"):
            cleaned = part.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                out.append(cleaned)
    return out


def find_herdr() -> str:
    env_bin = os.environ.get("HERDR_BIN_PATH")
    if env_bin and pathlib.Path(env_bin).exists():
        return env_bin
    which = shutil.which("herdr")
    if which:
        return which
    home = pathlib.Path.home()
    candidates = [
        home / ".herdr" / "packages" / "standalone" / "current" / "herdr.exe",
        home / ".herdr" / "bin" / "herdr.exe",
        home / ".herdr" / "current" / "herdr.exe",
        home / "AppData" / "Local" / "herdr" / "bin" / "herdr.exe",
        home / ".local" / "bin" / "herdr",
    ]
    releases_dir = home / ".herdr" / "packages" / "standalone" / "releases"
    if releases_dir.exists():
        candidates.extend(sorted(releases_dir.glob("*/herdr.exe"), reverse=True))
    for c in candidates:
        if c.exists():
            return str(c)
    return "herdr"


def run_herdr(session: str, args: list[str], timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    cmd = [find_herdr(), "--session", session, *args]
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def synapse_dir(project: pathlib.Path) -> pathlib.Path:
    return project / ".synapse"


def ensure_project_dirs(project: pathlib.Path) -> pathlib.Path:
    sd = synapse_dir(project)
    rt = sd / "runtime"
    for sub in (
        rt / "inboxes",
        rt / "sessions",
        rt / "logs",
        rt / "locks",
        sd / "artifacts",
        sd / "manifests",
        sd / "specs",
        sd / "bridges",
    ):
        sub.mkdir(parents=True, exist_ok=True)
    return rt


def with_lock(lock_path: pathlib.Path, fn, timeout_sec: float = 15.0, stale_sec: float = 30.0):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + timeout_sec
    fd = None
    while time.time() < deadline:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
            break
        except FileExistsError:
            try:
                if time.time() - lock_path.stat().st_mtime > stale_sec:
                    lock_path.unlink(missing_ok=True)
            except OSError:
                pass
            time.sleep(0.05)
    if fd is None:
        raise RuntimeError(f"Timed out acquiring lock: {lock_path}")
    try:
        return fn()
    finally:
        try:
            os.close(fd)
        finally:
            lock_path.unlink(missing_ok=True)


def default_state(session: str = "research-v2") -> dict[str, Any]:
    return {
        "schema_version": 2,
        "session": session,
        "next_msg_id": 1,
        "next_dec_id": 1,
        "remote_epoch": 1,
        "panes": {},
        "agents": {
            "cat": {"harness": "agy", "delivery": "herdr_daemon", "role": "orchestrator"},
            "dragon": {"harness": "codex", "delivery": "herdr_daemon", "role": "auditor"},
            "fish": {"harness": "dsh", "delivery": "fish_daemon", "role": "executor"},
        },
        "cooldowns": {},
        "worktrees": {},
    }


def load_state(project: pathlib.Path) -> dict[str, Any]:
    rt = ensure_project_dirs(project)
    p = rt / "state.json"
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            base = default_state(data.get("session", "research-v2"))
            base.update(data)
            if "agents" not in data:
                base["agents"] = default_state()["agents"]
            if "cooldowns" not in data:
                base["cooldowns"] = {}
            return base
        except Exception:
            pass
    return default_state()


def save_state(project: pathlib.Path, state: dict[str, Any]) -> None:
    rt = ensure_project_dirs(project)
    atomic_write_text(rt / "state.json", json.dumps(state, indent=2, ensure_ascii=False))


def file_sha256(path_str: str | pathlib.Path) -> str:
    p = pathlib.Path(path_str)
    if not p.is_file():
        return ""
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def yaml_escape(val: Any) -> str:
    if val is None:
        return '""'
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    s = str(val)
    if s == "" or any(ch in s for ch in (":", "#", "\n", '"', "'", "{", "}", "[", "]")) or s.strip() != s:
        return json.dumps(s, ensure_ascii=False)
    return s


def parse_flat_yaml(text: str) -> dict[str, Any]:
    """Parse simple flat key: value YAML used by manifests."""
    data: dict[str, Any] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
            try:
                data[k] = json.loads(v)
                continue
            except Exception:
                data[k] = v[1:-1]
                continue
        if v.lower() == "true":
            data[k] = True
        elif v.lower() == "false":
            data[k] = False
        elif re.fullmatch(r"-?\d+", v):
            data[k] = int(v)
        else:
            data[k] = v
    return data


def read_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not ln.strip():
            continue
        try:
            out.append(json.loads(ln))
        except Exception:
            continue
    return out


def append_jsonl(path: pathlib.Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def load_ack_ids(project: pathlib.Path, agent: str) -> set[str]:
    inboxes = ensure_project_dirs(project) / "inboxes"
    done: set[str] = set()
    ack_json = inboxes / f"{agent}.ack.json"
    if ack_json.exists():
        try:
            done.update(json.loads(ack_json.read_text(encoding="utf-8")))
        except Exception:
            pass
    delivered = inboxes / f"{agent}.delivered.jsonl"
    for item in read_jsonl(delivered):
        mid = item.get("id")
        if mid:
            done.add(str(mid))
    return done


def mark_delivered(project: pathlib.Path, agent: str, msg_id: str, extra: dict[str, Any] | None = None) -> None:
    inboxes = ensure_project_dirs(project) / "inboxes"
    rec = {"id": msg_id, "delivered_at": now_iso()}
    if extra:
        rec.update(extra)
    append_jsonl(inboxes / f"{agent}.delivered.jsonl", rec)


def record_dead_letter(project: pathlib.Path, agent: str, msg_id: str, reason: str, attempts: int = 1) -> None:
    inboxes = ensure_project_dirs(project) / "inboxes"
    append_jsonl(
        inboxes / f"{agent}.failed.jsonl",
        {"id": msg_id, "failed_at": now_iso(), "attempts": attempts, "reason": reason[:500]},
    )


def queue_metrics(project: pathlib.Path, agent: str) -> dict[str, int]:
    inboxes = ensure_project_dirs(project) / "inboxes"
    inbox = read_jsonl(inboxes / f"{agent}.jsonl")
    done = load_ack_ids(project, agent)
    failed = read_jsonl(inboxes / f"{agent}.failed.jsonl")
    failed_ids = {str(x.get("id")) for x in failed if x.get("id") and str(x.get("id")) not in done}
    pending = sum(1 for m in inbox if str(m.get("id")) not in done and str(m.get("id")) not in failed_ids)
    return {
        "pending": pending,
        "total": len(inbox),
        "failed": len(failed_ids),
    }


def format_board_entry(envelope: dict[str, Any]) -> str:
    """Keep BOARD.md strictly low-noise (<= 8 lines per entry; long bodies live in artifacts/)."""
    to_str = ", ".join(f"@{t}" for t in envelope.get("to") or [])
    fyi = envelope.get("fyi") or []
    fyi_part = f" (fyi: {', '.join('@' + x for x in fyi)})" if fyi else ""
    tags = [
        f"Kind `{envelope.get('kind', 'FYI')}`",
        f"Cycle `{envelope.get('cycle', 'B')}`",
        f"Priority `{envelope.get('priority', 'P1')}`",
    ]
    if envelope.get("exp_id"):
        rev = envelope.get("rev")
        exp_tag = f"{envelope['exp_id']}#r{rev}" if rev else envelope["exp_id"]
        tags.append(f"Exp `{exp_tag}`")
    if envelope.get("idea_id"):
        iv = envelope.get("idea_version")
        br = envelope.get("branch_id")
        rtag = f"{envelope['idea_id']}@v{iv}" if iv else str(envelope["idea_id"])
        if br:
            rtag += f"/{br}"
        tags.append(f"Idea `{rtag}`")
    if envelope.get("commit"):
        tags.append(f"Commit `{envelope['commit'][:12]}`")
    if envelope.get("verdict"):
        tags.append(f"Verdict `{envelope['verdict']}`")

    lines = [
        f"\n### [{envelope['id']}] {envelope['ts']} | `@{envelope['from']}` -> `{to_str}`{fyi_part} | " + " | ".join(tags),
        f"- **Summary**: {envelope['summary'].strip()}",
    ]
    refs = envelope.get("refs") or []
    if refs:
        lines.append("- **Refs**: " + ", ".join(f"`{r}`" for r in refs))
    if envelope.get("body_file"):
        lines.append(f"- **DetailsFile**: `{envelope['body_file']}`")
    elif envelope.get("body_preview"):
        preview = envelope["body_preview"].strip().replace("\r\n", "\n")
        if len(preview) > 420:
            preview = preview[:420] + "... (truncated; use --body-file or artifacts)"
        lines.append(f"- **Preview**: {preview.splitlines()[0]}")
    lines.append("")
    return "\n".join(lines)


def lookup_message_meta(project: pathlib.Path, msg_id: str) -> dict[str, Any] | None:
    """Look up sender/kind metadata for a historical MSG-xxx id from inboxes or BOARD.md."""
    mid = (msg_id or "").strip()
    if not mid:
        return None
    inboxes = ensure_project_dirs(project) / "inboxes"
    if inboxes.exists():
        for jf in sorted(inboxes.glob("*.jsonl")):
            name = jf.name
            if name.endswith(".delivered.jsonl") or name.endswith(".failed.jsonl"):
                continue
            for item in read_jsonl(jf):
                if str(item.get("id") or "") == mid:
                    return item

    board = synapse_dir(project) / "BOARD.md"
    if board.exists():
        pattern = re.compile(rf"^### \[{re.escape(mid)}\]\s+([^|]+)\|\s*(.+)$")
        for line in board.read_text(encoding="utf-8", errors="replace").splitlines():
            m = pattern.match(line.strip())
            if not m:
                continue
            rest = m.group(2)
            from_m = re.search(r"`@([A-Za-z0-9_.-]+)`\s*->", rest)
            kind_m = re.search(r"Kind `([^`]+)`", rest)
            cycle_m = re.search(r"Cycle `([^`]+)`", rest)
            exp_m = re.search(r"Exp `([^`]+)`", rest)
            idea_m = re.search(r"Idea `([^`]+)`", rest)
            res_idea_id, res_idea_ver, res_branch_id = "", 0, ""
            if idea_m:
                raw_id = idea_m.group(1)
                if "/" in raw_id:
                    raw_id, res_branch_id = raw_id.split("/", 1)
                if "@v" in raw_id:
                    res_idea_id, ver_str = raw_id.split("@v", 1)
                    if ver_str.isdigit():
                        res_idea_ver = int(ver_str)
                else:
                    res_idea_id = raw_id
            return {
                "id": mid,
                "from": from_m.group(1).lower() if from_m else "",
                "kind": kind_m.group(1) if kind_m else "",
                "cycle": cycle_m.group(1) if cycle_m else "",
                "exp_id": exp_m.group(1).split("#")[0] if exp_m else "",
                "idea_id": res_idea_id,
                "idea_version": res_idea_ver,
                "branch_id": res_branch_id,
            }
    return None


def _suggest_reply_route(envelope: dict[str, Any], target: str) -> tuple[str, str, str]:
    """Return (reply_to_arg, extra_fyi_flag, kind_hint) for the pointer prompt."""
    sender = str(envelope.get("from") or "cat").strip().lstrip("@").lower()
    kind = str(envelope.get("kind") or "FYI")
    if target == "fish":
        reply_to_agent = sender if sender in ("cat", "dragon", "user") else "cat"
        fyi_flag = " --fyi cat" if reply_to_agent == "dragon" else ""
        if kind == "SURVEY_DISPATCH":
            return reply_to_agent, fyi_flag, "SURVEY_REPORT"
        if kind == "SPEC_DISPATCH" and reply_to_agent == "dragon":
            return reply_to_agent, fyi_flag, "<OBSERVATION_FEED|PHASE_A_REPORT|FYI>"
        return reply_to_agent, fyi_flag, "<KIND>"
    return "<cat|fish|dragon|user>", "", "<KIND>"


def build_pointer_prompt(project: pathlib.Path, envelope: dict[str, Any], target: str, synapse_py: pathlib.Path) -> str:
    board_path = posix_path(synapse_dir(project) / "BOARD.md")
    proj_str = posix_path(project)
    syn_str = posix_path(synapse_py.resolve())
    refs = ", ".join(posix_path(r) for r in (envelope.get("refs") or []))
    ref_part = f" Refs: {refs}." if refs else ""
    body_part = f" BodyFile: {posix_path(envelope['body_file'])}." if envelope.get("body_file") else ""
    preview = (envelope.get("body_preview") or "").strip()
    if preview and not body_part:
        if len(preview) > 350:
            preview = preview[:350] + "..."
        body_part = f" Details: {preview}"

    meta = [
        f"Kind {envelope.get('kind', 'FYI')}",
        f"Cycle {envelope.get('cycle', 'B')}",
        f"Priority {envelope.get('priority', 'P1')}",
    ]
    if envelope.get("exp_id"):
        meta.append(f"Exp {envelope['exp_id']} (rev {envelope.get('rev', 1)})")
    if envelope.get("idea_id"):
        iv = envelope.get("idea_version")
        br = envelope.get("branch_id")
        r_str = f"Idea {envelope['idea_id']}@v{iv}" if iv else f"Idea {envelope['idea_id']}"
        if br:
            r_str += f" Branch {br}"
        meta.append(r_str)
    if envelope.get("commit"):
        meta.append(f"Commit {envelope['commit']}")
    if envelope.get("verdict"):
        meta.append(f"Verdict {envelope['verdict']}")

    reply_to_agent, fyi_flag, reply_kind = _suggest_reply_route(envelope, target)
    idea_flags = ""
    if envelope.get("idea_id"):
        idea_flags += f" --idea-id \"{envelope['idea_id']}\""
    if envelope.get("idea_version"):
        idea_flags += f" --idea-version {envelope['idea_version']}"
    if envelope.get("branch_id"):
        idea_flags += f" --branch-id \"{envelope['branch_id']}\""
    ev_hint = ""
    if target == "fish" and envelope.get("idea_id") and envelope.get("kind") in ("SPEC_DISPATCH", "SURVEY_DISPATCH"):
        ev_hint = (
            f" ; record evidence via: python3.12 \"{syn_str}\" research add-evidence "
            f"--project \"{proj_str}\" --actor fish --exp-id \"{envelope.get('exp_id') or envelope['id']}\" "
            f"--idea-id \"{envelope['idea_id']}\""
            + (f" --branch-id \"{envelope['branch_id']}\"" if envelope.get("branch_id") else "")
            + " --outcome <positive|negative|anomaly|repro|literature> --conclusion \"...\""
        )
    return (
        f"[SYNAPSE-V2 {envelope['id']} | {' | '.join(meta)} | from @{envelope['from']}] "
        f"{envelope['summary']}{ref_part}{body_part} "
        f"(Board: {board_path} ; reply via: python3.12 \"{syn_str}\" post "
        f"--project \"{proj_str}\" --from {target} --to {reply_to_agent}{fyi_flag} --kind {reply_kind} "
        f"--cycle {envelope.get('cycle', 'B')} --exp \"{envelope.get('exp_id', '')}\"{idea_flags} "
        f"--reply-to \"{envelope['id']}\" --summary \"...\" --ref \"...\"{ev_hint})"
    )
