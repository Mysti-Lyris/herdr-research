#!/usr/bin/env python3
"""Backend bridge and security primitives for hosting Herdr + Synapse v2.3 on a localhost TCP port.

Zero external dependencies: relies solely on Python stdlib, `herdr.exe` CLI, and `synapse.py`.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import pathlib
import re
import secrets
import subprocess
import sys
import time
from typing import Any, Callable

from .fsm import load_manifest
from .profile import inspect_dsh_remote_binding, load_machine_profile
from .protocol import (
    atomic_write_text,
    ensure_project_dirs,
    find_herdr,
    load_state,
    posix_path,
    queue_metrics,
    read_jsonl,
    run_herdr,
    synapse_dir,
)
from .research import build_research_summary, is_research_initialized
from .scheduler import is_agent_in_cooldown, list_leases

RunnerFn = Callable[[str, list[str], float], subprocess.CompletedProcess[str]]

LOCAL_BIND_HOSTS = {"127.0.0.1", "localhost", "::1"}
ALLOWED_PANES_ACTIONS = {"prompt", "send_keys", "send_text", "focus"}
NAMED_KEYS = {
    "Enter",
    "Escape",
    "Esc",
    "Tab",
    "BackTab",
    "Backspace",
    "Space",
    "Up",
    "Down",
    "Left",
    "Right",
    "Home",
    "End",
    "PageUp",
    "PageDown",
    "C-c",
    "C-d",
    "C-z",
    "C-l",
}
_AGENT_ENV_MARKERS = (
    "HERDR_PANE_ID",
    "HERDR_WORKSPACE_ID",
    "HERDR_TAB_ID",
    "HERDR_ENV",
    "DSH_HOME",
    "CODEX_HOME",
    "ANTIGRAVITY_CLI_CONFIG_DIR",
    "HERDR_AGENT_NAME",
)

_SGR_RE = re.compile(r"\x1b\[([0-9;?]*)m")
_OTHER_ESC_RE = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[A-LN-Za-ln-z~@]|\x1b[()][A-Za-z0-9]|\x1b[=><]"
)

_ANSI_FG = {
    30: "#45475a",
    31: "#f38ba8",
    32: "#a6e3a1",
    33: "#f9e2af",
    34: "#89b4fa",
    35: "#cba6f7",
    36: "#94e2d5",
    37: "#cdd6f4",
    90: "#6c7086",
    91: "#f38ba8",
    92: "#a6e3a1",
    93: "#f9e2af",
    94: "#89b4fa",
    95: "#f5c2e7",
    96: "#94e2d5",
    97: "#ffffff",
}
_ANSI_BG = {
    40: "#1e1e2e",
    41: "#5c2633",
    42: "#244732",
    43: "#544727",
    44: "#25395c",
    45: "#472c59",
    46: "#214b47",
    47: "#585b70",
    100: "#45475a",
    101: "#753344",
    102: "#2e5e41",
    103: "#6b5a30",
    104: "#314c7a",
    105: "#5d3a75",
    106: "#2c635d",
    107: "#7f849c",
}


def default_web_token_path() -> pathlib.Path:
    """Store host bearer token next to PI seal outside the project repository."""
    return pathlib.Path.home() / ".herdr-pi-seal" / "web_host.token"


def load_or_create_web_token(
    token_path: pathlib.Path | None = None,
    *,
    rotate: bool = False,
    password: str = "",
) -> tuple[pathlib.Path, str]:
    """Load, set, or generate a persistent access token/password stored with owner-only permissions."""
    tp = token_path or default_web_token_path()
    tp.parent.mkdir(parents=True, exist_ok=True)
    custom_pw = (password or "").strip()
    if custom_pw:
        token = custom_pw
    elif tp.is_file() and not rotate:
        existing = tp.read_text(encoding="utf-8-sig").strip().lstrip("\ufeff")
        if existing:
            return tp, existing
        token = secrets.token_urlsafe(32)
    else:
        token = secrets.token_urlsafe(32)

    atomic_write_text(tp, token + "\n")
    try:
        os.chmod(tp, 0o600)
    except OSError:
        pass
    return tp, token


def verify_token(candidate: str, expected: str) -> bool:
    """Constant-time token comparison."""
    if not candidate or not expected:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def _cookie_signing_key(token: str) -> bytes:
    return hashlib.sha256(("herdr-web-cookie-v1:" + token).encode("utf-8")).digest()


def make_session_cookie(token: str, *, ttl_sec: int = 30 * 86400, now_ts: int | None = None) -> str:
    """Create a signed session cookie without embedding the raw bearer token."""
    exp = int((now_ts if now_ts is not None else time.time()) + ttl_sec)
    nonce = secrets.token_hex(8)
    payload = f"{exp}.{nonce}"
    sig = hmac.new(_cookie_signing_key(token), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session_cookie(cookie_val: str, token: str, *, now_ts: int | None = None) -> bool:
    """Verify HMAC signature and expiry of a session cookie."""
    if not cookie_val or not token:
        return False
    parts = cookie_val.strip().split(".")
    if len(parts) != 3:
        return False
    exp_str, nonce, sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    cur = int(now_ts if now_ts is not None else time.time())
    if cur > exp or not nonce:
        return False
    expected_sig = hmac.new(_cookie_signing_key(token), f"{exp_str}.{nonce}".encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected_sig)


def validate_bind_host(host: str, *, allow_non_local: bool = False) -> str:
    """Prevent accidental public LAN/WAN exposure unless explicitly opted in."""
    clean = (host or "127.0.0.1").strip()
    if clean.lower() not in LOCAL_BIND_HOSTS and not allow_non_local:
        raise ValueError(
            f"Refusing to bind non-loopback address {clean!r} without allow_non_local=True. "
            "Bind 127.0.0.1 and use a forwarding agent / tunnel."
        )
    return clean


def strip_ansi(text: str) -> str:
    """Remove terminal escape sequences cleanly."""
    no_other = _OTHER_ESC_RE.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    return _SGR_RE.sub("", no_other)


def ansi_to_safe_html(text: str) -> str:
    """Convert ANSI SGR sequences into safe HTML spans while escaping all terminal text."""
    cleaned = _OTHER_ESC_RE.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    out: list[str] = []
    pos = 0
    fg = ""
    bg = ""
    bold = False
    dim = False
    open_span = False

    def _emit_segment(chunk: str) -> None:
        if not chunk:
            return
        out.append(html.escape(chunk, quote=False))

    def _sync_span() -> None:
        nonlocal open_span
        if open_span:
            out.append("</span>")
            open_span = False
        styles: list[str] = []
        if fg:
            styles.append(f"color:{fg}")
        if bg:
            styles.append(f"background:{bg}")
        if bold:
            styles.append("font-weight:700")
        if dim:
            styles.append("opacity:0.72")
        if styles:
            out.append(f'<span style="{";".join(styles)}">')
            open_span = True

    for m in _SGR_RE.finditer(cleaned):
        _emit_segment(cleaned[pos : m.start()])
        pos = m.end()
        raw_codes = m.group(1)
        codes = [int(c) for c in raw_codes.split(";") if c.isdigit()] if raw_codes else [0]
        i = 0
        while i < len(codes):
            c = codes[i]
            if c == 0:
                fg = ""
                bg = ""
                bold = False
                dim = False
            elif c == 1:
                bold = True
            elif c == 2:
                dim = True
            elif c == 22:
                bold = False
                dim = False
            elif c == 39:
                fg = ""
            elif c == 49:
                bg = ""
            elif c in _ANSI_FG:
                fg = _ANSI_FG[c]
            elif c in _ANSI_BG:
                bg = _ANSI_BG[c]
            elif c in (38, 48) and i + 2 < len(codes):
                is_fg = c == 38
                mode = codes[i + 1]
                if mode == 2 and i + 4 < len(codes):
                    r, g, b = codes[i + 2 : i + 5]
                    color = f"rgb({max(0, min(255, r))},{max(0, min(255, g))},{max(0, min(255, b))})"
                    if is_fg:
                        fg = color
                    else:
                        bg = color
                    i += 4
                elif mode == 5 and i + 2 < len(codes):
                    # Approximate xterm-256 basic/grayscale cleanly
                    n = codes[i + 2]
                    if n < 16:
                        palette16 = (
                            "#1e1e2e", "#f38ba8", "#a6e3a1", "#f9e2af",
                            "#89b4fa", "#cba6f7", "#94e2d5", "#cdd6f4",
                            "#6c7086", "#f38ba8", "#a6e3a1", "#f9e2af",
                            "#89b4fa", "#f5c2e7", "#94e2d5", "#ffffff",
                        )
                        color = palette16[n]
                    elif n >= 232:
                        gray = 8 + (n - 232) * 10
                        color = f"rgb({gray},{gray},{gray})"
                    else:
                        n -= 16
                        r = (n // 36) * 51
                        g = ((n // 6) % 6) * 51
                        b = (n % 6) * 51
                        color = f"rgb({r},{g},{b})"
                    if is_fg:
                        fg = color
                    else:
                        bg = color
                    i += 2
            i += 1
        _sync_span()

    _emit_segment(cleaned[pos:])
    if open_span:
        out.append("</span>")
    return "".join(out)


def _default_herdr_runner(session: str, args: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess[str]:
    return run_herdr(session, args, timeout=timeout)


def _parse_json_stdout(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    if proc.returncode != 0:
        return {}
    try:
        return json.loads((proc.stdout or "").strip() or "{}")
    except json.JSONDecodeError:
        return {}


def _sanitize_keys(keys: list[str] | str) -> list[str]:
    raw_list = [keys] if isinstance(keys, str) else list(keys or [])
    out: list[str] = []
    for k in raw_list:
        ks = str(k).strip()
        if not ks or len(ks) > 24:
            raise ValueError(f"Invalid key specification: {k!r}")
        if ks in NAMED_KEYS or len(ks) == 1:
            out.append(ks)
        else:
            raise ValueError(f"Unsupported key token {ks!r}; allowed single characters or {sorted(NAMED_KEYS)}")
    if not out:
        raise ValueError("Provide at least one key to send.")
    return out


def read_pane_screen(
    session: str,
    pane_id: str,
    *,
    lines: int = 120,
    source: str = "recent",
    runner: RunnerFn = _default_herdr_runner,
) -> dict[str, Any]:
    """Read terminal output from a Herdr pane and return both stripped text and ANSI-rendered HTML."""
    clean_pane = str(pane_id or "").strip()
    if not re.fullmatch(r"w\d+:p\d+", clean_pane):
        raise ValueError(f"Invalid pane_id {pane_id!r}")
    src = source if source in ("visible", "recent", "recent-unwrapped", "detection") else "recent"
    n_lines = max(10, min(int(lines or 120), 600))
    proc = runner(session, ["pane", "read", clean_pane, "--lines", str(n_lines), "--source", src, "--ansi"], 8.0)
    if proc.returncode != 0:
        return {
            "ok": False,
            "pane_id": clean_pane,
            "error": (proc.stderr or proc.stdout or f"herdr pane read exited {proc.returncode}").strip(),
            "text": "",
            "html": "",
        }
    raw_ansi = proc.stdout or ""
    return {
        "ok": True,
        "pane_id": clean_pane,
        "text": strip_ansi(raw_ansi),
        "html": ansi_to_safe_html(raw_ansi),
        "error": "",
    }


def send_pane_action(
    session: str,
    *,
    action: str,
    target: str,
    text: str = "",
    keys: list[str] | str | None = None,
    runner: RunnerFn = _default_herdr_runner,
) -> dict[str, Any]:
    """Execute a safe Herdr pane/agent control command."""
    act = (action or "").strip()
    tgt = (target or "").strip()
    if act not in ALLOWED_PANES_ACTIONS:
        raise ValueError(f"Unsupported pane action {act!r}")
    if not re.fullmatch(r"(w\d+:p\d+|[a-z][a-z0-9_-]{0,31})", tgt):
        raise ValueError(f"Invalid target identifier {tgt!r}")

    if act == "focus":
        args = ["pane", "focus", tgt]
    elif act == "send_keys":
        key_tokens = _sanitize_keys(keys or [])
        args = ["pane", "send-keys", tgt, *key_tokens]
    elif act == "send_text":
        if not text:
            raise ValueError("Text payload cannot be empty.")
        args = ["pane", "send-text", tgt, text]
    else:  # "prompt"
        if not text.strip():
            raise ValueError("Prompt text cannot be empty.")
        args = ["agent", "prompt", tgt, text]

    proc = runner(session, args, 15.0)
    return {
        "ok": proc.returncode == 0,
        "action": act,
        "target": tgt,
        "returncode": proc.returncode,
        "stdout": (proc.stdout or "").strip(),
        "stderr": (proc.stderr or "").strip(),
    }


def _clean_pi_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Strip any inherited Herdr/Codex/Agy/DSH pane markers so external host acts as genuine PI environment."""
    env = os.environ.copy()
    for m in _AGENT_ENV_MARKERS:
        env.pop(m, None)
    if extra:
        env.update(extra)
    return env


def run_synapse_user_action(
    project: pathlib.Path,
    synapse_py: pathlib.Path,
    *,
    action: str,
    params: dict[str, Any],
    read_only: bool = False,
    allow_pi_evolve: bool = True,
) -> dict[str, Any]:
    """Execute an allowlisted Synapse CLI action from the external PI host."""
    act = (action or "").strip()
    if read_only:
        raise PermissionError("Server is running in --read-only mode; mutating actions are disabled.")

    cmd = [sys.executable, str(synapse_py)]
    env = _clean_pi_env()

    if act == "post":
        to_agent = str(params.get("to") or "").strip()
        kind = str(params.get("kind") or "FYI").strip()
        summary = str(params.get("summary") or "").strip()
        if not to_agent or not summary:
            raise ValueError("'to' and 'summary' are required for Synapse post.")
        cmd += [
            "post",
            "--project", str(project),
            "--from", "user",
            "--to", to_agent,
            "--kind", kind,
            "--cycle", str(params.get("cycle") or "A").strip(),
            "--priority", str(params.get("priority") or "P1").strip(),
            "--summary", summary,
        ]
        if params.get("fyi"):
            cmd += ["--fyi", str(params["fyi"]).strip()]
        if params.get("exp"):
            cmd += ["--exp", str(params["exp"]).strip()]
        if params.get("idea_id"):
            cmd += ["--idea-id", str(params["idea_id"]).strip()]
        if params.get("branch_id"):
            cmd += ["--branch-id", str(params["branch_id"]).strip()]
        if params.get("reply_to"):
            cmd += ["--reply-to", str(params["reply_to"]).strip()]
        if params.get("body"):
            cmd += ["--body", str(params["body"])]
    elif act == "gate_approve":
        exp_id = str(params.get("exp") or "").strip()
        if not exp_id:
            raise ValueError("'exp' is required for gate_approve.")
        cmd += ["gate-approve", "--project", str(project), "--exp", exp_id]
        if params.get("note"):
            cmd += ["--note", str(params["note"]).strip()]
    elif act == "compare_view":
        cmd += ["research", "compare-view", "--project", str(project)]
        if params.get("idea_id"):
            cmd += ["--id", str(params["idea_id"]).strip()]
    elif act in ("branch_decide", "pi_construct", "resolve_proposals"):
        if not allow_pi_evolve:
            raise PermissionError("PI evolution actions via Web Host are disabled (--no-pi-evolve).")
        confirm = str(params.get("confirm") or "").strip()
        if not confirm:
            raise ValueError("Explicit PI confirmation phrase ('confirm') is required.")
        if act == "branch_decide":
            cmd += [
                "research", "branch-decide",
                "--project", str(project),
                "--actor", "pi",
                "--branch-id", str(params.get("branch_id") or "").strip(),
                "--decision", str(params.get("decision") or "").strip(),
                "--note", str(params.get("note") or "").strip(),
                "--confirm", confirm,
            ]
        elif act == "resolve_proposals":
            cmd += ["research", "resolve-proposals", "--project", str(project), "--actor", "pi", "--id", str(params.get("idea_id") or "").strip(), "--confirm", confirm]
            for pid in params.get("reject_props") or []:
                cmd += ["--reject-prop", str(pid).strip()]
            for pid in params.get("defer_props") or []:
                cmd += ["--defer-prop", str(pid).strip()]
            if params.get("note"):
                cmd += ["--note", str(params["note"]).strip()]
        else:  # pi_construct
            cmd += [
                "research", "pi-construct",
                "--project", str(project),
                "--actor", "pi",
                "--id", str(params.get("idea_id") or "").strip(),
                "--note", str(params.get("note") or "").strip(),
                "--confirm", confirm,
            ]
            for fld, flag in (("title", "--title"), ("problem", "--problem"), ("hypothesis", "--hypothesis"), ("threat_model", "--threat-model")):
                if params.get(fld):
                    cmd += [flag, str(params[fld])]
            for pid in params.get("accept_props") or []:
                cmd += ["--accept-prop", str(pid).strip()]
            for pid in params.get("reject_props") or []:
                cmd += ["--reject-prop", str(pid).strip()]
            for assump in params.get("assumptions") or []:
                if str(assump).strip():
                    cmd += ["--assumption", str(assump).strip()]
    else:
        raise ValueError(f"Unsupported Synapse action: {act!r}")

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=20.0)
    return {
        "ok": proc.returncode == 0,
        "action": act,
        "returncode": proc.returncode,
        "stdout": (proc.stdout or "").strip(),
        "stderr": (proc.stderr or "").strip(),
    }


def read_allowed_project_file(project: pathlib.Path, rel_path: str, *, max_bytes: int = 128_000) -> dict[str, Any]:
    """Safely read a markdown/text/json artifact strictly confined inside `.synapse/` or `paper/`."""
    proj_resolved = project.resolve()
    raw = str(rel_path or "").strip().lstrip("/\\")
    if not raw:
        raise ValueError("Path cannot be empty.")
    target = (proj_resolved / raw).resolve()
    allowed_roots = [(proj_resolved / ".synapse").resolve(), (proj_resolved / "paper").resolve()]
    if not any(target.is_relative_to(r) for r in allowed_roots):
        raise PermissionError("Access denied: path must reside inside .synapse/ or paper/.")
    if not target.is_file():
        raise FileNotFoundError(f"File not found: {raw}")
    text = target.read_text(encoding="utf-8", errors="replace")
    truncated = len(text.encode("utf-8", errors="replace")) > max_bytes
    if truncated:
        text = text[: max_bytes // 2] + "\n\n... [truncated for web view] ..."
    return {"ok": True, "path": posix_path(target.relative_to(proj_resolved)), "content": text, "truncated": truncated}


def _parse_recent_board(board_path: pathlib.Path, limit: int = 20) -> list[dict[str, Any]]:
    if not board_path.is_file():
        return []
    blocks = board_path.read_text(encoding="utf-8", errors="replace").split("\n### [")
    items: list[dict[str, Any]] = []
    for raw_blk in blocks[1:][-limit:]:
        lines = raw_blk.splitlines()
        header = "[" + lines[0].strip() if lines else ""
        summary = ""
        refs = ""
        for ln in lines[1:]:
            s = ln.strip()
            if s.startswith("- **Summary**:"):
                summary = s.split(":", 1)[1].strip()
            elif s.startswith("- **Refs**:"):
                refs = s.split(":", 1)[1].strip()
        items.append({"header": header, "summary": summary, "refs": refs})
    items.reverse()
    return items


def collect_host_snapshot(
    project: pathlib.Path,
    *,
    session: str = "",
    runner: RunnerFn = _default_herdr_runner,
    read_only: bool = False,
    allow_pi_evolve: bool = True,
) -> dict[str, Any]:
    """Collect combined Herdr pane/agent telemetry + Synapse v2.3 queues & Research State."""
    ensure_project_dirs(project)
    st = load_state(project)
    eff_session = session or str(st.get("session") or "root-research-v2")
    prof = load_machine_profile(project=project)

    panes_raw = _parse_json_stdout(runner(eff_session, ["pane", "list"], 6.0))
    agents_raw = _parse_json_stdout(runner(eff_session, ["agent", "list"], 6.0))
    panes = list((panes_raw.get("result") or {}).get("panes") or [])
    agents = list((agents_raw.get("result") or {}).get("agents") or [])
    herdr_online = bool(panes or agents)

    hb_path = ensure_project_dirs(project) / "daemon.heartbeat.json"
    daemon_hb: dict[str, Any] = {}
    if hb_path.is_file():
        try:
            daemon_hb = json.loads(hb_path.read_text(encoding="utf-8"))
        except Exception:
            daemon_hb = {}

    fb = prof.get("fish_backend") or {}
    dr = fb.get("dsh_remote") or {}
    mirror = dr.get("local_mirror_dir") or (st.get("worktrees") or {}).get("fish", "")
    binding = inspect_dsh_remote_binding(pathlib.Path(mirror)) if mirror else {"bound": False}

    members = list((st.get("agents") or {}).keys()) + ["user"]
    queues: dict[str, Any] = {}
    for m in members:
        qm = queue_metrics(project, m)
        in_cd, cd_msg = is_agent_in_cooldown(st, m)
        qm["cooldown"] = cd_msg if in_cd else ""
        queues[m] = qm

    sd = synapse_dir(project)
    art_dir = sd / "artifacts"
    recent_artifacts: list[dict[str, Any]] = []
    if art_dir.is_dir():
        md_files = sorted(art_dir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:18]
        for p in md_files:
            recent_artifacts.append(
                {
                    "name": p.name,
                    "rel_path": posix_path(p.relative_to(project)),
                    "mtime": int(p.stat().st_mtime),
                }
            )

    mdir = sd / "manifests"
    manifests: list[dict[str, Any]] = []
    if mdir.is_dir():
        for mf in sorted(mdir.glob("*.yaml"), key=lambda p: p.stat().st_mtime, reverse=True)[:12]:
            d = load_manifest(project, mf.stem)
            manifests.append(
                {
                    "experiment_id": d.get("experiment_id", mf.stem),
                    "tier": d.get("tier", "-"),
                    "stage": d.get("stage", "-"),
                    "gate_approved": bool(d.get("gate_approved")),
                    "audit_verdict": d.get("audit_verdict", "pending"),
                    "git_commit": str(d.get("git_commit") or "")[:12],
                }
            )

    research_summary: dict[str, Any] = {"initialized": False}
    if is_research_initialized(project):
        try:
            research_summary = build_research_summary(project)
        except Exception as exc:
            research_summary = {"initialized": True, "error": str(exc)}

    return {
        "ok": True,
        "ts": int(time.time()),
        "project": posix_path(project),
        "session": eff_session,
        "herdr_bin": find_herdr(),
        "herdr_online": herdr_online,
        "remote_epoch": int(st.get("remote_epoch") or 1),
        "panes": panes,
        "agents": agents,
        "daemon_heartbeat": daemon_hb,
        "dsh_binding": binding,
        "leases": list_leases(project),
        "queues": queues,
        "manifests": manifests,
        "board_recent": _parse_recent_board(sd / "BOARD.md", limit=20),
        "recent_artifacts": recent_artifacts,
        "research": research_summary,
        "host_capabilities": {
            "read_only": read_only,
            "allow_pi_evolve": allow_pi_evolve and not read_only,
        },
    }
