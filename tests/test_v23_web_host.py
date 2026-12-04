#!/usr/bin/env python3
"""Unit & loopback HTTP integration tests for herdr_web_host.py + core/web_bridge.py."""

from __future__ import annotations

import http.client
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

V2_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(V2_ROOT) not in sys.path:
    sys.path.insert(0, str(V2_ROOT))

from core.protocol import ensure_project_dirs, read_jsonl
from core.web_bridge import (
    ansi_to_safe_html,
    load_or_create_web_token,
    make_session_cookie,
    validate_bind_host,
    verify_session_cookie,
)
from herdr_web_host import create_web_host_server


def clean_pi_env(home_dir: pathlib.Path) -> dict[str, str]:
    env = os.environ.copy()
    for marker in ("HERDR_PANE_ID", "DSH_HOME", "CODEX_HOME", "ANTIGRAVITY_CLI_CONFIG_DIR", "HERDR_AGENT_NAME"):
        env.pop(marker, None)
    env["HOME"] = str(home_dir)
    env["USERPROFILE"] = str(home_dir)
    return env


class TestHerdrWebHost(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="herdr_web_host_")
        self.root = pathlib.Path(self._tmp.name)
        self.fake_home = self.root / "home"
        self.fake_home.mkdir(parents=True, exist_ok=True)
        self.project = self.root / "repo"
        self.project.mkdir(parents=True, exist_ok=True)
        self._old_home = os.environ.get("HOME")
        self._old_userprofile = os.environ.get("USERPROFILE")
        os.environ["HOME"] = str(self.fake_home)
        os.environ["USERPROFILE"] = str(self.fake_home)

        subprocess.run(["git", "-C", str(self.project), "init"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.project), "config", "user.name", "PI"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.project), "config", "user.email", "pi@test"], check=True, capture_output=True)
        (self.project / "README.md").write_text("# Test\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.project), "add", "README.md"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.project), "commit", "-m", "init"], check=True, capture_output=True)
        ensure_project_dirs(self.project)
        (self.project / ".synapse" / "artifacts" / "sample_report.md").write_text("# Report\nHello remote PI\n", encoding="utf-8")
        (self.project / ".synapse" / "specs" / "exp_t2_rev1.md").write_text(
            "[INPUTS & DIGESTS]\n[ENV & REPRO CONTRACT]\n[PHASE A: FALSIFYING SMOKE GATE]\n"
            "[STAGES & FREEZE POINTS]\n[ANTI-SHORTCUT & VALIDATOR]\n[BUDGET CAP & DEFER ORDER]\n",
            encoding="utf-8",
        )
        (self.project / ".synapse" / "manifests" / "exp_t2.yaml").write_text(
            "experiment_id: exp_t2\ntier: T2\nstage: LOOP_A_REVIEW\ngate_approved: false\n",
            encoding="utf-8",
        )

        pi_env = clean_pi_env(self.fake_home)
        subprocess.run(
            [sys.executable, str(V2_ROOT / "synapse.py"), "research", "init-pi-seal", "--project", str(self.project)],
            check=True, capture_output=True, env=pi_env,
        )
        subprocess.run(
            [
                sys.executable, str(V2_ROOT / "synapse.py"), "research", "init-idea",
                "--project", str(self.project), "--actor", "pi", "--id", "idea_demo",
                "--title", "Demo I1", "--problem", "Remote control", "--hypothesis", "Localhost web console",
                "--assumption", "A1: Auth blocks anonymous access", "--confirm", "CONFIRM idea_demo v1",
            ],
            check=True, capture_output=True, env=pi_env,
        )
        subprocess.run(
            [
                sys.executable, str(V2_ROOT / "synapse.py"), "research", "branch-propose",
                "--project", str(self.project), "--actor", "cat", "--idea-id", "idea_demo",
                "--branch-id", "br_web", "--title", "HTTP+SSE", "--hypothesis", "Zero dep stdlib UI",
            ],
            check=True, capture_output=True, env=pi_env,
        )

        self.calls: list[tuple[str, list[str]]] = []

        def fake_runner(session: str, args: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess[str]:
            self.calls.append((session, list(args)))
            cmd0 = args[0] if args else ""
            if args[:2] == ["pane", "list"]:
                payload = {
                    "result": {
                        "panes": [
                            {"pane_id": "w1:p1", "label": "cat-v2", "agent": "agy", "agent_status": "idle"},
                            {"pane_id": "w1:p3", "label": "fish-v2", "agent": "deepseek", "agent_status": "working"},
                        ]
                    }
                }
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps(payload), stderr="")
            if args[:2] == ["agent", "list"]:
                payload = {
                    "result": {
                        "agents": [
                            {"name": "cat", "pane_id": "w1:p1", "agent_status": "idle"},
                            {"name": "fish", "pane_id": "w1:p3", "agent_status": "working"},
                        ]
                    }
                }
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps(payload), stderr="")
            if args[:2] == ["pane", "read"]:
                txt = "\x1b[32mok\x1b[0m <script>alert(1)</script>\nline2"
                return subprocess.CompletedProcess(args, 0, stdout=txt, stderr="")
            if cmd0 in ("pane", "agent"):
                return subprocess.CompletedProcess(args, 0, stdout='{"ok": true}', stderr="")
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="unknown")

        self.fake_runner = fake_runner

    def tearDown(self) -> None:
        if self._old_home is not None:
            os.environ["HOME"] = self._old_home
        if self._old_userprofile is not None:
            os.environ["USERPROFILE"] = self._old_userprofile
        for p in self.root.rglob("*"):
            try:
                os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
        self._tmp.cleanup()

    def test_01_token_cookie_bind_guard_and_ansi_xss(self) -> None:
        with self.assertRaises(ValueError):
            validate_bind_host("0.0.0.0")
        self.assertEqual(validate_bind_host("127.0.0.1"), "127.0.0.1")
        self.assertEqual(validate_bind_host("0.0.0.0", allow_non_local=True), "0.0.0.0")

        tp = self.root / "custom.token"
        p1, t1 = load_or_create_web_token(tp)
        p2, t2 = load_or_create_web_token(tp)
        self.assertEqual(p1, p2)
        self.assertEqual(t1, t2)
        self.assertGreaterEqual(len(t1), 32)
        _, t3 = load_or_create_web_token(tp, rotate=True)
        self.assertNotEqual(t1, t3)

        ck = make_session_cookie(t3, ttl_sec=60, now_ts=1000)
        self.assertTrue(verify_session_cookie(ck, t3, now_ts=1010))
        self.assertFalse(verify_session_cookie(ck, t3, now_ts=2000))
        self.assertFalse(verify_session_cookie(ck + "tamper", t3, now_ts=1010))

        rendered = ansi_to_safe_html("\x1b[32mPASS\x1b[0m <script>evil()</script>")
        self.assertIn('<span style="color:#a6e3a1">PASS</span>', rendered)
        self.assertIn("&lt;script&gt;evil()&lt;/script&gt;", rendered)
        self.assertNotIn("<script>", rendered)

    def test_02_http_endpoints_auth_actions_and_sse(self) -> None:
        srv = create_web_host_server(
            project=self.project,
            host="127.0.0.1",
            port=0,
            session="test-session",
            token_path=self.fake_home / ".herdr-pi-seal" / "web_host.token",
            runner=self.fake_runner,
            sse_interval_sec=0.05,
        )
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            token = srv.config.token

            # Health is unauthenticated & non-sensitive
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                hdata = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(hdata["auth_required"])
                self.assertNotIn("token", hdata)

            # Snapshot without auth -> 401
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/snapshot", timeout=5)
            self.assertEqual(ctx.exception.code, 401)

            # Login via POST /api/login sets HttpOnly cookie
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/login",
                data=json.dumps({"token": token}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                set_cookie = resp.headers.get("Set-Cookie", "")
                self.assertIn("HttpOnly", set_cookie)
                cookie_pair = set_cookie.split(";", 1)[0]

            # Cookie auth WITHOUT CSRF X-Requested-With MUST fail on POST mutations
            req_nocsrf = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/pane/action",
                data=json.dumps({"action": "send_keys", "target": "w1:p1", "keys": ["Enter"]}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Cookie": cookie_pair},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                urllib.request.urlopen(req_nocsrf, timeout=5)
            self.assertEqual(ctx2.exception.code, 401)

            # Cookie + CSRF works for snapshot, pane read, artifact read, and actions
            req_snap = urllib.request.Request(f"http://127.0.0.1:{port}/api/snapshot", headers={"Cookie": cookie_pair})
            with urllib.request.urlopen(req_snap, timeout=5) as resp:
                snap = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(snap["herdr_online"])
                self.assertEqual(snap["research"]["active_idea"]["idea_id"], "idea_demo")
                self.assertEqual(snap["manifests"][0]["experiment_id"], "exp_t2")

            req_pane = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/pane?pane_id=w1:p1&lines=50",
                headers={"Authorization": f"Bearer {token}"},
            )
            with urllib.request.urlopen(req_pane, timeout=5) as resp:
                pdata = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(pdata["ok"])
                self.assertIn("&lt;script&gt;", pdata["html"])
                self.assertNotIn("<script>", pdata["html"])

            # Path traversal blocked, valid artifact allowed
            req_bad_art = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/artifact?path=../../outside.txt",
                headers={"Authorization": f"Bearer {token}"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx3:
                urllib.request.urlopen(req_bad_art, timeout=5)
            self.assertEqual(ctx3.exception.code, 403)

            req_ok_art = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/artifact?path=.synapse/artifacts/sample_report.md",
                headers={"Authorization": f"Bearer {token}"},
            )
            with urllib.request.urlopen(req_ok_art, timeout=5) as resp:
                art = json.loads(resp.read().decode("utf-8"))
                self.assertIn("Hello remote PI", art["content"])

            # Pane action + Synapse user post + gate approve + branch decide
            for endpoint, body in (
                ("/api/pane/action", {"action": "send_keys", "target": "w1:p1", "keys": ["Enter"]}),
                ("/api/pane/action", {"action": "prompt", "target": "cat", "text": "Hello @cat"}),
                (
                    "/api/synapse/action",
                    {"action": "post", "params": {"to": "fish", "kind": "FYI", "summary": "Remote FYI check"}},
                ),
                (
                    "/api/synapse/action",
                    {"action": "gate_approve", "params": {"exp": "exp_t2", "note": "Remote approval"}},
                ),
                (
                    "/api/synapse/action",
                    {
                        "action": "branch_decide",
                        "params": {"branch_id": "br_web", "decision": "SELECT", "confirm": "DECIDE br_web SELECT"},
                    },
                ),
            ):
                r = urllib.request.Request(
                    f"http://127.0.0.1:{port}{endpoint}",
                    data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
                    method="POST",
                )
                with urllib.request.urlopen(r, timeout=15) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(res["ok"], res)

            self.assertTrue(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "fish.jsonl"))
            self.assertIn("gate_approved: true", (self.project / ".synapse" / "manifests" / "exp_t2.yaml").read_text(encoding="utf-8"))

            # SSE stream emits tick event cleanly
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/api/stream", headers={"Authorization": f"Bearer {token}"})
            sse_resp = conn.getresponse()
            self.assertEqual(sse_resp.status, 200)
            chunk = sse_resp.read(64).decode("utf-8", errors="replace")
            self.assertIn("event: tick", chunk)
            conn.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_03_read_only_mode_blocks_mutations(self) -> None:
        srv = create_web_host_server(
            project=self.project,
            host="127.0.0.1",
            port=0,
            session="ro-session",
            token_path=self.fake_home / ".herdr-pi-seal" / "ro.token",
            read_only=True,
            runner=self.fake_runner,
        )
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            token = srv.config.token
            r = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/pane/action",
                data=json.dumps({"action": "send_keys", "target": "w1:p1", "keys": ["Enter"]}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(r, timeout=5)
            self.assertEqual(ctx.exception.code, 403)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_04_custom_short_password_preserved_and_no_auth_mode(self) -> None:
        # 1) Setting a short custom password persists across reloads without being overwritten
        tp = self.fake_home / ".herdr-pi-seal" / "custom_short.token"
        srv = create_web_host_server(
            project=self.project,
            host="127.0.0.1",
            port=0,
            session="pw-session",
            token_path=tp,
            password="cat123",
            runner=self.fake_runner,
        )
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            self.assertEqual(tp.read_text(encoding="utf-8").strip(), "cat123")
            # Re-loading without password= must keep "cat123" intact (even with Windows UTF-8 BOM)!
            tp.write_bytes(b"\xef\xbb\xbfcat123\r\n")
            _, reloaded = load_or_create_web_token(tp)
            self.assertEqual(reloaded, "cat123")

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/login",
                data=json.dumps({"token": "cat123"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("Max-Age=2592000", resp.headers.get("Set-Cookie", ""))
        finally:
            srv.shutdown()
            srv.server_close()

        # 2) Explicit --no-auth mode allows WireGuard-isolated access without login
        srv2 = create_web_host_server(
            project=self.project,
            host="127.0.0.1",
            port=0,
            session="wg-session",
            token_path=tp,
            no_auth=True,
            runner=self.fake_runner,
        )
        t2 = threading.Thread(target=srv2.serve_forever, daemon=True)
        t2.start()
        try:
            port2 = srv2.server_address[1]
            with urllib.request.urlopen(f"http://127.0.0.1:{port2}/api/health", timeout=5) as resp:
                self.assertFalse(json.loads(resp.read().decode("utf-8"))["auth_required"])
            with urllib.request.urlopen(f"http://127.0.0.1:{port2}/api/snapshot", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
        finally:
            srv2.shutdown()
            srv2.server_close()


if __name__ == "__main__":
    unittest.main()
