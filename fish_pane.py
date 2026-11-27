#!/usr/bin/env python3
"""@fish Herdr pane daemon v2: bridges DeepSeek Harness (`dsh headless` + `dsh-remote`) into Herdr.

Key v2 upgrades over v1:
1. Native `dsh-remote` awareness: verifies `.dsh-remote-meta.json` binding and tracks AutoDL `remote_epoch` switches.
2. Fixes Windows-vs-Linux PID bug: in `dsh_remote` mode, checks `status.json` heartbeat staleness & host match
   instead of running Windows `OpenProcess()` on a remote Linux PID.
3. Active Crash Watchdog: automatically posts a P0 `BLOCKED_ALERT` to `@cat` on training crash/stale timeout.
4. Priority-ordered inbox consumption with unified ACK tracking and live NDJSON bubbles.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT_DIR = pathlib.Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.profile import inspect_dsh_remote_binding, load_machine_profile
from core.protocol import (
    PRIORITY_RANK,
    ensure_project_dirs,
    find_herdr,
    load_ack_ids,
    load_state,
    mark_delivered,
    read_jsonl,
    record_dead_letter,
)
try:
    from core.research import (
        _load_active as load_research_active,
        is_research_initialized,
        load_idea_version,
    )
except Exception:  # pragma: no cover - backward compat if research module absent
    load_research_active = None  # type: ignore[assignment]
    is_research_initialized = None  # type: ignore[assignment]
    load_idea_version = None  # type: ignore[assignment]
from core.scheduler import is_local_pid_alive, parse_iso

CURRENT_PROC: subprocess.Popen[bytes] | None = None


def find_dsh() -> str:
    which = shutil.which("dsh") or shutil.which("dsh.cmd")
    if which:
        return which
    candidate = (
        pathlib.Path.home()
        / "AppData"
        / "Local"
        / "Programs"
        / "DeepSeek Harness"
        / "resources"
        / "runtime"
        / "cli"
        / "bin"
        / "dsh.cmd"
    )
    if candidate.exists():
        return str(candidate)
    return "dsh"


def inspect_training_heartbeats(
    workdir: pathlib.Path,
    *,
    backend_mode: str = "dsh_remote",
    active_remote_host: str = "",
    stale_sec: int = 300,
) -> tuple[str | None, list[dict[str, Any]]]:
    """Return (active_summary_or_None, list_of_newly_crashed_events).

    In `local` mode: verifies local OS PID liveness.
    In `dsh_remote` mode: NEVER calls Windows OpenProcess on a remote Linux PID; instead checks
    `updated_at` heartbeat freshness and whether the remote AutoDL host switched underneath the job.
    """
    runs_dir = workdir / "runs"
    if not runs_dir.exists():
        return None, []
    active_summary: str | None = None
    crashes: list[dict[str, Any]] = []
    now = dt.datetime.now().astimezone()

    for status_file in sorted(runs_dir.glob("*/status.json")):
        try:
            st = json.loads(status_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        state = st.get("state")
        exp = str(st.get("exp") or status_file.parent.name)
        if state == "crashed":
            crashes.append({"exp": exp, "reason": st.get("crash_reason") or "marked crashed", "status_file": str(status_file)})
            continue
        if state != "running":
            continue

        crash_reason = ""
        if backend_mode == "local":
            pid = int(st.get("pid") or 0)
            if pid and not is_local_pid_alive(pid):
                crash_reason = f"local pid {pid} exited unexpectedly"
        else:
            job_host = str(st.get("remote_host") or "")
            if active_remote_host and job_host and job_host != active_remote_host:
                crash_reason = f"AutoDL backend switched ({job_host} -> {active_remote_host}) while job was running"
            else:
                hb_dt = parse_iso(st.get("updated_at"))
                if hb_dt is not None:
                    age = (now - hb_dt).total_seconds()
                    if age > stale_sec:
                        crash_reason = f"remote heartbeat stale ({int(age)}s > {stale_sec}s) on {job_host or 'remote'}"

        if crash_reason:
            st["state"] = "crashed"
            st["crash_reason"] = crash_reason
            try:
                status_file.write_text(json.dumps(st, indent=2, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
            crashes.append({"exp": exp, "reason": crash_reason, "status_file": str(status_file)})
            continue

        if active_summary is None:
            epoch = st.get("epoch", "?")
            total = st.get("total", "?")
            loss = st.get("loss", "?")
            gpu = st.get("gpu_mem_mb", "?")
            host_tag = f" @{st['remote_host']}" if st.get("remote_host") else ""
            active_summary = f"training {exp}{host_tag} ep={epoch}/{total} loss={loss} gpu={gpu}MB"

    return active_summary, crashes


def session_bucket_tag(exp_tag: str, msg_kind: str, msg_id: str) -> str:
    """Isolate one-off surveys/FYI/speculative probes so they do not bloat an active experiment session."""
    kind_u = str(msg_kind or "").strip().upper()
    if kind_u in {"SURVEY_DISPATCH", "SPECULATIVE"}:
        return f"{exp_tag}-{sanitize_exp_id(msg_id or 'msg')}"
    if kind_u == "FYI":
        return f"{exp_tag}-fyi"
    return exp_tag


def build_fish_research_context(
    project: pathlib.Path,
    msg: dict[str, Any],
) -> tuple[str, str, str]:
    """Return read-only (research_section, idea_cli_flags, evidence_hint) for @fish prompts."""
    idea_id = str(msg.get("idea_id") or "").strip()
    branch_id = str(msg.get("branch_id") or "").strip()
    try:
        idea_ver = int(msg.get("idea_version") or 0)
    except (TypeError, ValueError):
        idea_ver = 0

    flags: list[str] = []
    if idea_id:
        flags.append(f'--idea-id "{idea_id}"')
        if idea_ver:
            flags.append(f"--idea-version {idea_ver}")
    if branch_id:
        flags.append(f'--branch-id "{branch_id}"')
    idea_cli_flags = (" " + " ".join(flags)) if flags else ""

    if not (is_research_initialized and is_research_initialized(project)):
        return "", idea_cli_flags, ""

    active_id = ""
    active_ver = 0
    if not idea_id and load_research_active:
        try:
            act = load_research_active(project)
            active_id = str(act.get("active_idea_id") or "").strip()
            active_ver = int(act.get("active_version") or 0)
        except Exception:
            active_id = ""
            active_ver = 0

    display_id = idea_id or active_id
    display_ver = idea_ver or active_ver
    research_section = ""
    if display_id:
        ver_num = display_ver or 1
        title = ""
        hyp = ""
        if load_idea_version:
            try:
                doc = load_idea_version(project, display_id, display_ver or None)
                ver_num = int(doc.get("version") or ver_num)
                title = str(doc.get("title") or "").strip()
                hyp = " ".join(str(doc.get("core_hypothesis") or "").split())
                if len(hyp) > 220:
                    hyp = hyp[:217] + "..."
            except Exception:
                pass
        scope_tag = "envelope-linked" if idea_id else "active-workspace read-only"
        lines = [
            f"Formal Idea ({scope_tag}): {display_id}@v{ver_num}" + (f" — {title}" if title else ""),
            f"Branch: {branch_id or '(unspecified)'}",
        ]
        if hyp:
            lines.append(f"Core Hypothesis: {hyp}")
        lines.append(
            "Immutability: `.synapse/research/` Formal Ideas are PI-owned (Read-Only for agents); "
            "record experimental or literature evidence ONLY via `synapse.py research add-evidence`."
        )
        research_section = "\n".join(lines)

    evidence_hint = ""
    msg_kind = str(msg.get("kind") or "").strip().upper()
    if display_id and msg_kind in {"SPEC_DISPATCH", "SURVEY_DISPATCH", "SPECULATIVE"}:
        syn_str = str(ROOT_DIR / "synapse.py").replace("\\", "/")
        proj_str = str(project).replace("\\", "/")
        exp_ref = str(msg.get("exp_id") or msg.get("id") or "exp")
        br_opt = f' --branch-id "{branch_id}"' if branch_id else ""
        ver_opt = f" --idea-version {idea_ver}" if idea_ver else ""
        evidence_hint = (
            f'Record factual evidence first: `python3.12 "{syn_str}" research add-evidence '
            f'--project "{proj_str}" --actor fish --exp-id "{exp_ref}" '
            f'--idea-id "{idea_id or display_id}"{ver_opt}{br_opt} '
            f'--outcome <positive|negative|anomaly|repro|literature> --conclusion "..."`.'
        )

    return research_section, idea_cli_flags, evidence_hint


def build_fish_turn_prompt(
    *,
    project: pathlib.Path,
    workdir: pathlib.Path,
    msg: dict[str, Any],
    role_text: str,
    live_bind: dict[str, Any],
    backend_mode: str,
    remote_epoch: int,
) -> str:
    """Build the complete headless prompt sent to @fish for an incoming Synapse envelope."""
    msg_id = str(msg["id"])
    refs = ", ".join(msg.get("refs") or [])
    msg_sender = str(msg.get("from") or "cat").strip().lstrip("@").lower()
    msg_kind = str(msg.get("kind") or "FYI")
    research_section, idea_cli_flags, evidence_hint = build_fish_research_context(project, msg)

    if msg_sender == "dragon":
        kind_hint = "SURVEY_REPORT" if msg_kind == "SURVEY_DISPATCH" else "<OBSERVATION_FEED|PHASE_A_REPORT|FYI>"
        reply_rule = (
            f"Direct Requester: @dragon (ZERO @cat relay!). Reply directly with "
            f"`--from fish --to dragon --fyi cat --kind {kind_hint}{idea_cli_flags} --reply-to {msg_id}`."
        )
    else:
        reply_rule = (
            f"Reply using `synapse.py post --from fish --to {msg_sender}{idea_cli_flags} --reply-to {msg_id}` with the proper `--kind`."
        )
    if evidence_hint:
        reply_rule = f"{reply_rule} {evidence_hint}"

    remote_ctx = (
        f"Active backend mode: {backend_mode} | Remote epoch: {remote_epoch} | "
        f"Remote binding: {live_bind.get('pool_key', 'local')} -> {live_bind.get('remote_path', str(workdir))} | "
        f"Local stable mirror: {workdir}"
    )
    research_block = f"--- RESEARCH CONTEXT ---\n{research_section}\n\n" if research_section else ""
    idea_meta = ""
    if msg.get("idea_id"):
        iv = msg.get("idea_version")
        br = msg.get("branch_id")
        idea_meta = f" | Idea: {msg.get('idea_id')}" + (f"@v{iv}" if iv else "") + (f" ({br})" if br else "")

    return (
        f"{role_text}\n\n"
        f"--- BACKEND CONTEXT ---\n{remote_ctx}\n\n"
        f"{research_block}"
        f"--- INCOMING ENVELOPE ({msg_id}) ---\n"
        f"Kind: {msg_kind} | Cycle: {msg.get('cycle')} | Priority: {msg.get('priority')} | Exp: {msg.get('exp_id') or '(none)'} | Rev: {msg.get('rev', 1)}{idea_meta}\n"
        f"From: @{msg_sender}\n"
        f"Summary: {msg.get('summary')}\n"
        f"Refs: {refs or '(none)'}\n"
        f"BodyFile: {msg.get('body_file') or '(none)'}\n"
        f"Preview:\n{msg.get('body_preview', '')}\n\n"
        f"Complete this envelope strictly inside `{workdir}` (and its bound dsh-remote host if remote). "
        f"{reply_rule}"
    )


class FishHerdrReporter:
    def __init__(self, session: str, pane_id: str | None) -> None:
        self.session = session
        self.pane_id = pane_id or os.environ.get("HERDR_PANE_ID")
        self.herdr = find_herdr()
        self.seq = 0
        self.source = f"dsh-fish-v2-{os.getpid()}"
        self.agent_label = "deepseek"
        self._lock = threading.Lock()
        self._last_working_report = 0.0

    def _emit_osc7501(self, state: str) -> None:
        try:
            sys.stdout.write(f"\x1b]7501;state={state}:app=dsh-fish-v2\x1b\\")
            sys.stdout.flush()
        except Exception:
            pass

    def _run(self, args: list[str]) -> None:
        if not self.pane_id:
            return
        try:
            subprocess.run(
                [self.herdr, "--session", self.session, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
        except Exception:
            pass

    def register(self, session_id: str | None = None) -> None:
        with self._lock:
            self.seq += 1
            seq = self.seq
        if self.pane_id:
            cmd = [
                "pane",
                "report-agent-session",
                "--source",
                self.source,
                "--agent",
                self.agent_label,
                "--seq",
                str(seq),
            ]
            if session_id:
                cmd += ["--agent-session-id", session_id]
            cmd.append(self.pane_id)
            self._run(cmd)
        self.report("idle", "Ready (@fish v2 / dsh-remote)")
        if self.pane_id:
            self._run(["agent", "rename", self.pane_id, "fish"])

    def report(self, state: str, message: str = "", session_id: str | None = None) -> None:
        self._emit_osc7501(state)
        if not self.pane_id:
            return
        with self._lock:
            self.seq += 1
            seq = self.seq
            if state == "working":
                self._last_working_report = time.monotonic()
        cmd = [
            "pane",
            "report-agent",
            "--source",
            self.source,
            "--agent",
            self.agent_label,
            "--state",
            state,
            "--seq",
            str(seq),
        ]
        if message:
            cmd += ["--message", message[:120]]
        if session_id:
            cmd += ["--agent-session-id", session_id]
        cmd.append(self.pane_id)
        self._run(cmd)

    def report_progress_throttled(self, message: str, min_interval_sec: float = 4.0) -> None:
        if not self.pane_id:
            return
        now = time.monotonic()
        with self._lock:
            if now - self._last_working_report < min_interval_sec:
                return
            self._last_working_report = now
        threading.Thread(target=self.report, args=("working", message), daemon=True).start()

    def release(self) -> None:
        if not self.pane_id:
            return
        self._run(["pane", "release-agent", "--source", self.source, self.pane_id])


def sanitize_exp_id(raw: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_.-]+", "_", (raw or "").strip())
    return clean[:48] or "general"


def build_child_env(v2_root: pathlib.Path) -> dict[str, str]:
    env = os.environ.copy()
    home = pathlib.Path.home()
    prepend = [str(v2_root / "bin"), str(home / ".local" / "bin")]
    env["PATH"] = os.pathsep.join(prepend) + os.pathsep + env.get("PATH", "")
    env.setdefault("DSH_HOME", str(v2_root / "dsh-home"))
    env.setdefault("DSH_PERMISSION_MODE", "danger-full-access")
    env.setdefault("HERDR_V2_ROOT", str(v2_root))
    return env


def compact_one_line(text: str, limit: int = 120) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    return (s[: limit - 3] + "...") if len(s) > limit else s


def format_dsh_bubble(ev: dict[str, Any]) -> tuple[str | None, str | None]:
    ev_type = ev.get("type")
    if ev_type == "status":
        phase = ev.get("phase", "")
        if phase == "turn_start":
            return f"[fish:turn_start] turn={ev.get('turn', 1)}", None
        if phase == "step_start":
            step = ev.get("step", "?")
            return f"[fish:step {step}] thinking...", f"step {step}"
        if phase == "step_end":
            step = ev.get("step", "?")
            usage = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}
            tot = usage.get("totalTokens")
            tok_str = f" (total={tot} tok)" if tot is not None else ""
            return f"[fish:step {step} done]{tok_str}", None
        if phase == "turn_end":
            reason = ev.get("reason")
            rkind = reason.get("kind") if isinstance(reason, dict) else reason
            return f"[fish:turn_end] reason={rkind or 'done'}", None
        return None, None
    if ev_type == "thinking":
        snippet = compact_one_line(str(ev.get("text", "")), 130)
        return (f"[fish:think] {snippet}", None) if snippet else (None, None)
    if ev_type in ("tool_call", "tool_use"):
        tname = ev.get("tool") or ev.get("toolName") or ev.get("name") or ev_type
        inp = compact_one_line(json.dumps(ev.get("input"), ensure_ascii=False), 90) if ev.get("input") else ""
        return (f"[fish:tool] {tname}: {inp}" if inp else f"[fish:tool] {tname}"), f"tool {tname}"
    if ev_type == "tool_result":
        st = ev.get("status", "done")
        res = compact_one_line(str(ev.get("result", "")), 110)
        return (f"[fish:result:{st}] {res}" if res else f"[fish:result:{st}]"), None
    if ev_type == "text":
        snippet = compact_one_line(str(ev.get("text", "")), 130)
        return (f"[fish:say] {snippet}", None) if snippet else (None, None)
    return None, None


class BubbleSink:
    def __init__(self, log_files: list[pathlib.Path]) -> None:
        self.log_files = log_files
        self._lock = threading.Lock()
        for lf in self.log_files:
            lf.parent.mkdir(parents=True, exist_ok=True)

    def emit(self, text: str) -> None:
        ts = dt.datetime.now().strftime("%H:%M:%S")
        print(f"  [{ts}] {text}", flush=True)
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            for lf in self.log_files:
                try:
                    with lf.open("a", encoding="utf-8") as f:
                        f.write(f"[{stamp}] {text}\n")
                except Exception:
                    pass


def is_transient_transport_error(rc: int, reply_text: str, stderr_tail: str) -> bool:
    if rc == 0:
        return False
    combined = f"{reply_text}\n{stderr_tail}".lower()
    markers = (
        "transport: connection error",
        "connection error",
        "econnreset",
        "etimedout",
        "socket hang up",
        "network error",
        "fetch failed",
        "502 bad gateway",
        "503 service unavailable",
        "504 gateway timeout",
        "ssh connection closed",
    )
    return any(m in combined for m in markers)


def post_blocked_alert(
    synapse_py: pathlib.Path,
    project: pathlib.Path,
    exp: str,
    reason: str,
    ref: str = "",
    targets: str = "cat",
    idea_id: str = "",
    branch_id: str = "",
) -> None:
    cmd = [
        sys.executable,
        str(synapse_py),
        "post",
        "--project",
        str(project),
        "--from",
        "fish",
        "--to",
        targets,
        "--kind",
        "BLOCKED_ALERT",
        "--cycle",
        "B",
        "--priority",
        "P0",
        "--exp",
        exp,
        "--summary",
        f"@fish watchdog alert ({exp}): {reason[:160]}",
    ]
    if idea_id:
        cmd += ["--idea-id", idea_id]
    if branch_id:
        cmd += ["--branch-id", branch_id]
    if ref:
        cmd += ["--ref", ref]
    subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def finalize_fish_turn(
    *,
    project: pathlib.Path,
    synapse_py: pathlib.Path,
    msg: dict[str, Any],
    exp_tag: str,
    rc: int,
    reply_text: str,
    stderr_tail: str,
    remote_epoch: int,
    alert_fn=post_blocked_alert,
) -> None:
    """Record artifacts/alerts on dsh failure and always mark the message delivered to prevent infinite retry."""
    msg_id = str(msg["id"])
    msg_sender = str(msg.get("from") or "cat").strip().lstrip("@").lower()
    if rc != 0:
        err_art = project / ".synapse" / "artifacts" / f"fish_error_{msg_id}.md"
        err_art.parent.mkdir(parents=True, exist_ok=True)
        err_art.write_text(
            f"# @fish Error on {msg_id} (rc={rc})\n\n## Output\n{reply_text}\n\n## Stderr\n```\n{stderr_tail}\n```\n",
            encoding="utf-8",
        )
        record_dead_letter(project, "fish", msg_id, f"dsh rc={rc}; see {err_art}")
        alert_targets = "cat,dragon" if msg_sender == "dragon" else "cat"
        alert_fn(
            synapse_py,
            project,
            exp_tag,
            f"dsh exited rc={rc} on {msg_id}",
            ref=str(err_art),
            targets=alert_targets,
            idea_id=str(msg.get("idea_id") or "").strip(),
            branch_id=str(msg.get("branch_id") or "").strip(),
        )
    mark_delivered(project, "fish", msg_id, extra={"rc": rc, "remote_epoch": remote_epoch})


def run_dsh_turn(
    workdir: pathlib.Path,
    patch: pathlib.Path,
    prompt: str,
    session_id_file: pathlib.Path,
    msg_id: str,
    reporter: FishHerdrReporter,
    sink: BubbleSink,
    v2_root: pathlib.Path,
) -> tuple[int, str, str | None, str]:
    global CURRENT_PROC
    dsh_bin = find_dsh()
    sid = session_id_file.read_text(encoding="utf-8").strip() if session_id_file.exists() else ""
    cmd = [
        dsh_bin,
        "headless",
        "--patch",
        str(patch),
        "--permission-mode",
        "danger-full-access",
        "--approval-policy",
        "never",
        "--json",
    ]
    if sid:
        cmd += ["--session-id", sid]
    cmd.append("-")

    proc = subprocess.Popen(
        cmd,
        cwd=str(workdir),
        env=build_child_env(v2_root),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    CURRENT_PROC = proc
    stderr_chunks: list[str] = []

    def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        while True:
            raw = proc.stderr.readline()
            if not raw:
                break
            stderr_chunks.append(raw.decode("utf-8", errors="replace"))
            if len(stderr_chunks) > 400:
                del stderr_chunks[:100]

    err_t = threading.Thread(target=_drain_stderr, daemon=True)
    err_t.start()

    assert proc.stdin is not None and proc.stdout is not None
    try:
        proc.stdin.write(prompt.encode("utf-8"))
        proc.stdin.close()
        final_text = ""
        collected: list[str] = []
        new_sid: str | None = sid or None

        while True:
            raw = proc.stdout.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                sink.emit(f"[dsh] {line}")
                continue
            ev_type = ev.get("type")
            if ev_type == "session" and ev.get("sessionId"):
                new_sid = ev["sessionId"]
                session_id_file.write_text(new_sid, encoding="utf-8")
                sink.emit(f"[fish:session] {new_sid}")
            elif ev_type == "text" and ev.get("text"):
                collected.append(ev["text"])
            elif ev_type == "final":
                if ev.get("sessionId"):
                    new_sid = ev["sessionId"]
                    session_id_file.write_text(new_sid, encoding="utf-8")
                final_text = ev.get("text", "") or "".join(collected)
            bubble, smsg = format_dsh_bubble(ev)
            if bubble:
                sink.emit(bubble)
            if smsg:
                reporter.report_progress_throttled(f"{msg_id} {smsg}", min_interval_sec=4.0)

        rc = proc.wait()
        err_t.join(timeout=2.0)
        return rc, final_text.strip(), new_sid, "".join(stderr_chunks)[-1200:]
    finally:
        CURRENT_PROC = None


def pick_next_fish_message(project: pathlib.Path) -> dict[str, Any] | None:
    rt = ensure_project_dirs(project)
    inbox = read_jsonl(rt / "inboxes" / "fish.jsonl")
    done = load_ack_ids(project, "fish")
    candidates: list[tuple[int, int, dict[str, Any]]] = []
    for idx, msg in enumerate(inbox):
        mid = str(msg.get("id") or "")
        if not mid or mid in done:
            continue
        rank = PRIORITY_RANK.get(str(msg.get("priority", "P1")), 1)
        candidates.append((rank, idx, msg))
    if not candidates:
        return None
    candidates.sort(key=lambda t: (t[0], t[1]))
    return candidates[0][2]


def main() -> int:
    ap = argparse.ArgumentParser(description="@fish v2 Herdr pane daemon (dsh-remote + AutoDL switch aware)")
    ap.add_argument("--session", default="research-v2")
    ap.add_argument("--project", required=True)
    ap.add_argument("--workdir", required=True, help="Stable local mirror workspace (dsh-remote) or local worktree")
    ap.add_argument("--patch", required=True)
    ap.add_argument("--pane-id", default=None)
    ap.add_argument("--v2-root", default=str(pathlib.Path.home() / ".herdr-research-v2"))
    args = ap.parse_args()

    project = pathlib.Path(args.project).resolve()
    workdir = pathlib.Path(args.workdir).resolve()
    patch = pathlib.Path(args.patch).resolve()
    v2_root = pathlib.Path(args.v2_root).resolve()
    dsh_home = pathlib.Path(os.environ.get("DSH_HOME") or (v2_root / "dsh-home"))
    synapse_py = ROOT_DIR / "synapse.py"
    rt = ensure_project_dirs(project)
    sessions_dir = rt / "sessions"
    logs_dir = rt / "logs"
    master_log = logs_dir / "fish_bubbles.log"
    role_prompt_path = project / ".synapse" / "prompts" / "fish.md"

    reporter = FishHerdrReporter(args.session, args.pane_id)
    reported_crashes: set[tuple[str, str]] = set()

    def _shutdown(*_a):
        proc = CURRENT_PROC
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
        reporter.release()
        raise SystemExit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)
    reporter.register()

    binding = inspect_dsh_remote_binding(workdir, dsh_home=dsh_home)
    print("=======================================================", flush=True)
    print(" @fish v2 (DeepSeek Harness + dsh-remote + Watchdog)", flush=True)
    print(f" Local Mirror : {workdir}", flush=True)
    print(f" Remote Bind  : {binding.get('pool_key', 'LOCAL/UNBOUND')} -> {binding.get('remote_path', '-')}", flush=True)
    print(f" Session/Pane : {args.session} | {reporter.pane_id}", flush=True)
    print("=======================================================", flush=True)

    last_hb = ""
    while True:
        try:
            prof = load_machine_profile(v2_root=v2_root, project=project)
            fb = prof.get("fish_backend", {})
            backend_mode = fb.get("mode", "dsh_remote")
            stale_sec = int(fb.get("heartbeat_stale_sec", 300))
            live_bind = inspect_dsh_remote_binding(workdir, dsh_home=dsh_home) if backend_mode == "dsh_remote" else {}
            active_host = str(live_bind.get("host") or fb.get("dsh_remote", {}).get("host") or "")

            hb_summary, crashes = inspect_training_heartbeats(
                workdir,
                backend_mode=backend_mode,
                active_remote_host=active_host,
                stale_sec=stale_sec,
            )
            for cr in crashes:
                key = (cr["exp"], cr["reason"])
                if key not in reported_crashes:
                    reported_crashes.add(key)
                    print(f"[@fish WATCHDOG] Crash detected for {cr['exp']}: {cr['reason']}", flush=True)
                    post_blocked_alert(synapse_py, project, cr["exp"], cr["reason"], ref=cr["status_file"])

            if hb_summary and hb_summary != last_hb:
                reporter.report("idle", hb_summary)
                last_hb = hb_summary
            elif not hb_summary and last_hb:
                reporter.report("idle", "Ready (@fish v2)")
                last_hb = ""

            msg = pick_next_fish_message(project)
            if msg is None:
                time.sleep(0.5)
                continue

            msg_id = str(msg["id"])
            st = load_state(project)
            remote_epoch = int(st.get("remote_epoch", 1))
            exp_tag = sanitize_exp_id(msg.get("exp_id") or "")
            msg_kind = str(msg.get("kind") or "FYI")
            bucket_tag = session_bucket_tag(exp_tag, msg_kind, msg_id)
            # Bind DSH session ID to (bucket_tag, remote_epoch) so AutoDL switches and surveys stay clean!
            sid_file = sessions_dir / f"fish-{bucket_tag}-e{remote_epoch}.id"
            sink = BubbleSink([master_log, logs_dir / f"fish_{msg_id}.log"])

            sink.emit(f">>> Received {msg_id} [{msg_kind}] exp={exp_tag} epoch={remote_epoch} from @{msg.get('from')}: {msg.get('summary')}")
            reporter.report("working", f"{msg_id} [{exp_tag}]: {msg.get('summary', '')}")

            role_text = role_prompt_path.read_text(encoding="utf-8") if role_prompt_path.exists() else ""
            prompt = build_fish_turn_prompt(
                project=project,
                workdir=workdir,
                msg=msg,
                role_text=role_text,
                live_bind=live_bind,
                backend_mode=backend_mode,
                remote_epoch=remote_epoch,
            )

            rc = 1
            reply_text = ""
            new_sid: str | None = None
            stderr_tail = ""
            for attempt in range(4):
                rc, reply_text, new_sid, stderr_tail = run_dsh_turn(
                    workdir, patch, prompt, sid_file, msg_id, reporter, sink, v2_root
                )
                if rc == 0 or not is_transient_transport_error(rc, reply_text, stderr_tail) or attempt >= 3:
                    break
                wait_s = 10 * (attempt + 1)
                sink.emit(f"[fish:retry] transient error on {msg_id} (attempt {attempt + 1}/3); retrying in {wait_s}s...")
                time.sleep(wait_s)
                prompt = f"Transient transport/SSH error interrupted {msg_id}. Inspect state in `{workdir}` and resume cleanly without repeating finished work."

            sink.emit(f"<<< Finished {msg_id} (rc={rc})")
            finalize_fish_turn(
                project=project,
                synapse_py=synapse_py,
                msg=msg,
                exp_tag=exp_tag,
                rc=rc,
                reply_text=reply_text,
                stderr_tail=stderr_tail,
                remote_epoch=remote_epoch,
            )
            reporter.report("idle", f"Done {msg_id} (rc={rc})", session_id=new_sid)
        except Exception as exc:
            print(f"[@fish ERROR] {exc}", flush=True)
            reporter.report("idle", f"Error: {exc}")
            time.sleep(1.0)


if __name__ == "__main__":
    raise SystemExit(main())
