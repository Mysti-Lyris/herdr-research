#!/usr/bin/env python3
"""Automated end-to-end verification suite for Herdr + Synapse v2 (pure stdlib, isolated temp dirs)."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

V2_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(V2_ROOT) not in sys.path:
    sys.path.insert(0, str(V2_ROOT))

from core.fsm import load_manifest, upsert_manifest
from core.profile import inspect_dsh_remote_binding
from core.protocol import build_pointer_prompt, load_state, mark_delivered, read_jsonl
from core.scheduler import acquire_lease, lease_path, release_lease
from core.speculative import load_pool, pool_summary
from fish_pane import inspect_training_heartbeats
from synapse_daemon import sweep_once


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(V2_ROOT / "synapse.py"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


class TestSynapseV2Contracts(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="synapse_v2_test_")
        self.root = pathlib.Path(self._tmp.name)
        self.project = self.root / "demo-project"
        self.project.mkdir(parents=True, exist_ok=True)
        self.mirror = self.root / "stable-fish-mirror"
        self.mirror.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_valid_spec(self, path: pathlib.Path) -> None:
        tpl = (V2_ROOT / "templates" / "synapse" / "docs" / "spec_template.md").read_text(encoding="utf-8")
        path.write_text(tpl, encoding="utf-8")

    def _write_valid_bridge(self, path: pathlib.Path) -> None:
        tpl = (V2_ROOT / "templates" / "synapse" / "docs" / "context_bridge_template.md").read_text(encoding="utf-8")
        path.write_text(tpl, encoding="utf-8")

    def test_01_dsh_remote_binding_and_autodl_switch_keeps_mirror_stable(self) -> None:
        # Initial AutoDL binding inside stable local mirror
        meta = {
            "host": "connect.old.seetacloud.com",
            "port": 40001,
            "username": "root",
            "remotePath": "/root/autodl-tmp/demo",
            "alias": "autodl-active",
        }
        (self.mirror / ".dsh-remote-meta.json").write_text(json.dumps(meta), encoding="utf-8")
        b1 = inspect_dsh_remote_binding(self.mirror)
        self.assertTrue(b1["bound"])
        self.assertEqual(b1["host"], "connect.old.seetacloud.com")
        self.assertEqual(b1["port"], 40001)

        # Switch AutoDL instance while keeping local mirror path identical
        prof_file = self.project / ".synapse" / "machine_profile.json"
        res = run_cli(
            "switch-remote",
            "--project", str(self.project),
            "--host", "connect.new.seetacloud.com",
            "--port", "51234",
            "--remote-path", "/root/autodl-tmp/demo",
            "--gpu-spec", "RTX 4090 24GB",
            "--mirror-dir", str(self.mirror),
            "--profile-file", str(prof_file),
            "--update-meta",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        b2 = inspect_dsh_remote_binding(self.mirror)
        self.assertTrue(b2["bound"])
        self.assertEqual(b2["host"], "connect.new.seetacloud.com")
        self.assertEqual(b2["port"], 51234)
        self.assertEqual(b2["mirror_dir"], b1["mirror_dir"])
        self.assertEqual(load_state(self.project)["remote_epoch"], 2)

        # Confirm REMOTE_SWITCH was queued to cat & fish (not dragon, dragon is fyi)
        fish_inbox = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "fish.jsonl")
        dragon_inbox = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "dragon.jsonl")
        self.assertEqual(len(fish_inbox), 1)
        self.assertEqual(fish_inbox[0]["kind"], "REMOTE_SWITCH")
        self.assertEqual(len(dragon_inbox), 0)

    def test_02_code_enforced_gates_and_single_command_authority(self) -> None:
        spec_bad = self.project / ".synapse" / "specs" / "exp_001_bad.md"
        spec_bad.parent.mkdir(parents=True, exist_ok=True)
        spec_bad.write_text("# Incomplete Spec\n## [INPUTS & DIGESTS]\nonly one section\n", encoding="utf-8")

        spec_ok = self.project / ".synapse" / "specs" / "exp_001_rev1.md"
        self._write_valid_spec(spec_ok)

        # 1) Single Command Authority: @dragon cannot send official T2 SPEC_DISPATCH to @fish
        r_auth = run_cli(
            "post", "--project", str(self.project),
            "--from", "dragon", "--to", "fish", "--kind", "SPEC_DISPATCH", "--tier", "T2",
            "--exp", "exp_001", "--summary", "unauthorized T2 dispatch", "--ref", str(spec_ok),
        )
        self.assertEqual(r_auth.returncode, 2)
        self.assertIn("Single Command Authority", r_auth.stderr)

        # 2) T2 SPEC_DISPATCH blocked before PI gate-approve
        r_nogate = run_cli(
            "post", "--project", str(self.project),
            "--from", "cat", "--to", "fish", "--kind", "SPEC_DISPATCH", "--tier", "T2",
            "--exp", "exp_001", "--summary", "dispatch before gate", "--ref", str(spec_ok),
        )
        self.assertEqual(r_nogate.returncode, 2)
        self.assertIn("gate_approved=false", r_nogate.stderr)

        # 3) Approve Gate, then test bad spec still blocked
        r_ga = run_cli("gate-approve", "--project", str(self.project), "--exp", "exp_001", "--note", "Approved for T2")
        self.assertEqual(r_ga.returncode, 0, r_ga.stderr)

        r_badspec = run_cli(
            "post", "--project", str(self.project),
            "--from", "cat", "--to", "fish", "--kind", "SPEC_DISPATCH", "--tier", "T2",
            "--exp", "exp_001", "--summary", "bad spec", "--ref", str(spec_bad),
        )
        self.assertEqual(r_badspec.returncode, 2)
        self.assertIn("6-section Spec check", r_badspec.stderr)

        # 4) Valid 6-section spec after Gate succeeds!
        r_ok = run_cli(
            "post", "--project", str(self.project),
            "--from", "cat", "--to", "fish", "--kind", "SPEC_DISPATCH", "--tier", "T2",
            "--exp", "exp_001", "--summary", "valid T2 dispatch", "--ref", str(spec_ok),
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertEqual(load_manifest(self.project, "exp_001")["stage"], "DISPATCHED_FISH")

        # 5) T2 AUDIT_HANDOFF blocked without metrics_sha256 & validator_rc == 0
        r_no_val = run_cli(
            "post", "--project", str(self.project),
            "--from", "fish", "--to", "dragon", "--kind", "AUDIT_HANDOFF", "--tier", "T2",
            "--exp", "exp_001", "--commit", "abcdef123456", "--summary", "premature handoff",
        )
        self.assertEqual(r_no_val.returncode, 2)
        self.assertIn("metrics_sha256", r_no_val.stderr)

        # Write metrics.json + record manifest with validator_rc=0 -> handoff passes!
        metrics_f = self.mirror / "metrics.json"
        metrics_f.write_text(json.dumps({"psnr": 33.4, "ssim": 0.96}), encoding="utf-8")
        r_mf = run_cli(
            "manifest", "--project", str(self.project), "--exp", "exp_001", "--tier", "T2",
            "--commit", "abcdef123456", "--metrics-file", str(metrics_f), "--validator-rc", "0", "--status", "completed",
        )
        self.assertEqual(r_mf.returncode, 0, r_mf.stderr)
        r_ho = run_cli(
            "post", "--project", str(self.project),
            "--from", "fish", "--to", "dragon", "--fyi", "cat", "--kind", "AUDIT_HANDOFF", "--tier", "T2",
            "--exp", "exp_001", "--commit", "abcdef123456", "--summary", "ready for audit",
        )
        self.assertEqual(r_ho.returncode, 0, r_ho.stderr)

        # 6) Dragon sends AUDIT_VERDICT --to cat,fish -> fish MUST be moved to fyi (never wakes fish inbox!)
        fish_before = len(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "fish.jsonl"))
        r_rev = run_cli(
            "post", "--project", str(self.project),
            "--from", "dragon", "--to", "cat,fish", "--kind", "AUDIT_VERDICT",
            "--exp", "exp_001", "--commit", "abcdef123456", "--verdict", "NEEDS_REVISION",
            "--summary", "fix minor bug",
        )
        self.assertEqual(r_rev.returncode, 0, r_rev.stderr)
        payload = json.loads(r_rev.stdout)
        self.assertEqual(payload["to"], ["cat"])
        self.assertIn("fish", payload["fyi"])
        fish_after = len(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "fish.jsonl"))
        self.assertEqual(fish_before, fish_after)

        # 7) LOOP_C_CLOSE blocked while NEEDS_REVISION, succeeds after LGTM
        r_lc_bad = run_cli(
            "post", "--project", str(self.project),
            "--from", "cat", "--to", "user", "--kind", "LOOP_C_CLOSE",
            "--exp", "exp_001", "--summary", "trying to close early",
        )
        self.assertEqual(r_lc_bad.returncode, 2)

        r_lgtm = run_cli(
            "post", "--project", str(self.project),
            "--from", "dragon", "--to", "cat", "--kind", "AUDIT_VERDICT",
            "--exp", "exp_001", "--commit", "abcdef123456", "--verdict", "LGTM",
            "--summary", "verified clean",
        )
        self.assertEqual(r_lgtm.returncode, 0, r_lgtm.stderr)
        r_lc_ok = run_cli(
            "post", "--project", str(self.project),
            "--from", "cat", "--to", "user", "--kind", "LOOP_C_CLOSE",
            "--exp", "exp_001", "--summary", "Loop C closed with LGTM", "--no-route",
        )
        self.assertEqual(r_lc_ok.returncode, 0, r_lc_ok.stderr)
        self.assertEqual(load_manifest(self.project, "exp_001")["stage"], "LOOP_C_CLOSED")

    def test_03_daemon_priority_cooldown_and_dynamic_agent_federation(self) -> None:
        # Dynamically attach a 4th specialist agent
        r_reg = run_cli(
            "register-agent", "--project", str(self.project),
            "--name", "lit_scout", "--harness", "claude-code", "--delivery", "herdr_daemon", "--role", "literature",
        )
        self.assertEqual(r_reg.returncode, 0, r_reg.stderr)

        # Queue P2 then P0 for @dragon + FYI for @lit_scout
        run_cli("post", "--project", str(self.project), "--from", "cat", "--to", "dragon", "--kind", "FYI", "--priority", "P2", "--summary", "low priority")
        run_cli("post", "--project", str(self.project), "--from", "cat", "--to", "dragon", "--kind", "FYI", "--priority", "P0", "--summary", "urgent priority")
        run_cli("post", "--project", str(self.project), "--from", "cat", "--to", "lit_scout", "--kind", "FYI", "--priority", "P1", "--summary", "check related work")

        # Put @dragon into future rate-limit cooldown
        future = (dt.datetime.now().astimezone() + dt.timedelta(hours=2)).isoformat(timespec="seconds")
        run_cli("cooldown", "set", "--project", str(self.project), "--agent", "dragon", "--until", future)

        delivered_order: list[tuple[str, str]] = []

        def fake_deliver(_session: str, target: str, prompt: str, _wait: int) -> tuple[bool, str, bool]:
            delivered_order.append((target, prompt))
            return True, "ok", False

        # First sweep: dragon skipped due to cooldown, lit_scout delivered!
        s1 = sweep_once(self.project, synapse_py=V2_ROOT / "synapse.py", deliver_cb=fake_deliver)
        self.assertEqual([x["agent"] for x in s1["delivered"]], ["lit_scout"])

        # Clear dragon cooldown -> next sweep MUST deliver P0 (MSG-002) BEFORE P2 (MSG-001)!
        run_cli("cooldown", "clear", "--project", str(self.project), "--agent", "dragon")
        s2 = sweep_once(self.project, synapse_py=V2_ROOT / "synapse.py", deliver_cb=fake_deliver)
        self.assertEqual(s2["delivered"], [{"agent": "dragon", "msg_id": "MSG-002"}])
        s3 = sweep_once(self.project, synapse_py=V2_ROOT / "synapse.py", deliver_cb=fake_deliver)
        self.assertEqual(s3["delivered"], [{"agent": "dragon", "msg_id": "MSG-001"}])

    def test_04_context_bridge_ab_dynamic_merge(self) -> None:
        bad_bridge = self.project / ".synapse" / "bridges" / "bad.md"
        bad_bridge.parent.mkdir(parents=True, exist_ok=True)
        bad_bridge.write_text("# Raw chat dump without structure\n", encoding="utf-8")
        r_bad = run_cli("bridge", "--project", str(self.project), "--file", str(bad_bridge), "--summary", "bad bridge")
        self.assertEqual(r_bad.returncode, 2)

        ok_bridge = self.project / ".synapse" / "bridges" / "ok.md"
        self._write_valid_bridge(ok_bridge)
        r_ok = run_cli("bridge", "--project", str(self.project), "--file", str(ok_bridge), "--summary", "merge math derivation A+B")
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        cat_inbox = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "cat.jsonl")
        self.assertEqual(cat_inbox[-1]["kind"], "CONTEXT_BRIDGE")

    def test_05_compute_leases_and_remote_heartbeat_watchdog(self) -> None:
        # Acquire exclusive lease for fish -> dragon blocked while fresh
        l1 = acquire_lease(self.project, backend_id="autodl_active", owner="fish", exp_id="exp_001", mode="dsh_remote", remote_host="hostA")
        self.assertTrue(l1["ok"])
        l2 = acquire_lease(self.project, backend_id="autodl_active", owner="dragon", exp_id="exp_001_audit", mode="dsh_remote", remote_host="hostA")
        self.assertFalse(l2["ok"])

        # Age lease heartbeat beyond stale_sec -> daemon automatically reclaims stale lease!
        lp = lease_path(self.project, "autodl_active")
        rec = json.loads(lp.read_text(encoding="utf-8"))
        rec["heartbeat_at"] = (dt.datetime.now().astimezone() - dt.timedelta(minutes=20)).isoformat(timespec="seconds")
        lp.write_text(json.dumps(rec), encoding="utf-8")
        sw = sweep_once(self.project, synapse_py=V2_ROOT / "synapse.py", stale_lease_sec=60, deliver_cb=lambda *a: (True, "ok", False))
        self.assertEqual(len(sw["reclaimed_leases"]), 1)
        self.assertFalse(lp.exists())

        # Remote heartbeat watchdog: Linux PID 999999 must NOT falsely trigger local Windows OpenProcess crash!
        st_dir = self.mirror / "runs" / "exp_remote"
        st_dir.mkdir(parents=True, exist_ok=True)
        st_file = st_dir / "status.json"
        st_file.write_text(
            json.dumps({
                "state": "running",
                "exp": "exp_remote",
                "pid": 999999,
                "remote_host": "connect.hostA.seetacloud.com",
                "epoch": 5,
                "total": 100,
                "loss": 0.12,
                "gpu_mem_mb": 14000,
                "updated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            }),
            encoding="utf-8",
        )
        summary, crashes = inspect_training_heartbeats(
            self.mirror, backend_mode="dsh_remote", active_remote_host="connect.hostA.seetacloud.com", stale_sec=300
        )
        self.assertIsNotNone(summary)
        self.assertEqual(crashes, [])

        # If AutoDL host switches underneath while job is still running -> watchdog detects crash immediately!
        summary2, crashes2 = inspect_training_heartbeats(
            self.mirror, backend_mode="dsh_remote", active_remote_host="connect.hostB.seetacloud.com", stale_sec=300
        )
        self.assertIsNone(summary2)
        self.assertEqual(len(crashes2), 1)
        self.assertIn("AutoDL backend switched", crashes2[0]["reason"])

    def test_06_survey_dispatch_and_speculative_offloading(self) -> None:
        # SURVEY_DISPATCH requires a --ref brief; succeeds from @cat to @fish without PI gate
        r_noref = run_cli(
            "post", "--project", str(self.project),
            "--from", "cat", "--to", "fish", "--kind", "SURVEY_DISPATCH", "--cycle", "A",
            "--summary", "missing brief",
        )
        self.assertEqual(r_noref.returncode, 2)

        brief = self.project / ".synapse" / "artifacts" / "survey_brief_demo.md"
        brief.parent.mkdir(parents=True, exist_ok=True)
        brief.write_text("# Survey Brief\n- https://arxiv.org/abs/2501.00001\n", encoding="utf-8")
        r_ok = run_cli(
            "post", "--project", str(self.project),
            "--from", "cat", "--to", "fish", "--kind", "SURVEY_DISPATCH", "--cycle", "A",
            "--summary", "digest 5 arXiv papers on watermarking", "--ref", str(brief),
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)

        # SPECULATIVE probe from @cat never wakes @dragon even if accidentally listed in --to
        dragon_before = len(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "dragon.jsonl"))
        r_spec = run_cli(
            "post", "--project", str(self.project),
            "--from", "cat", "--to", "fish,dragon", "--kind", "SPECULATIVE", "--cycle", "B", "--priority", "P2",
            "--summary", "idle anomaly visualization probe",
        )
        self.assertEqual(r_spec.returncode, 0, r_spec.stderr)
        payload = json.loads(r_spec.stdout)
        self.assertEqual(payload["to"], ["fish"])
        self.assertIn("dragon", payload["fyi"])
        dragon_after = len(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "dragon.jsonl"))
        self.assertEqual(dragon_before, dragon_after)

    def test_07_direct_cat_to_fish_survey_roundtrip(self) -> None:
        # 1-command direct @cat -> @fish Search-Digest Offload
        r_sv = run_cli(
            "survey", "--project", str(self.project),
            "--topic", "diffusion_wm_erasure",
            "--question", "Compare blind erasure attacks and detector robustness",
            "--url", "https://arxiv.org/abs/2501.00001",
            "--url", "https://github.com/example/wm-repo",
            "--extract", "Core mathematical formulation",
            "--extract", "Code vs paper discrepancies",
        )
        self.assertEqual(r_sv.returncode, 0, r_sv.stderr)
        brief_path = self.project / ".synapse" / "artifacts" / "survey_brief_diffusion_wm_erasure.md"
        self.assertTrue(brief_path.is_file())
        self.assertIn("https://arxiv.org/abs/2501.00001", brief_path.read_text(encoding="utf-8"))

        # Verify routed straight to fish, zero wake to dragon
        fish_inbox = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "fish.jsonl")
        dragon_inbox = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "dragon.jsonl")
        self.assertEqual(fish_inbox[-1]["kind"], "SURVEY_DISPATCH")
        self.assertEqual(len(dragon_inbox), 0)

        # Missing report file blocked by code gate
        missing_report = self.project / ".synapse" / "artifacts" / "survey_diffusion_wm_erasure.md"
        r_bad = run_cli(
            "post", "--project", str(self.project),
            "--from", "fish", "--to", "cat", "--kind", "SURVEY_REPORT", "--cycle", "A",
            "--summary", "nonexistent report", "--ref", str(missing_report),
        )
        self.assertEqual(r_bad.returncode, 2)

        # Valid report file returns ONLY to @cat even if dragon was passed in --to (protects T_GPT!)
        missing_report.write_text("# Survey Report\nKey findings...\n", encoding="utf-8")
        r_rep = run_cli(
            "post", "--project", str(self.project),
            "--from", "fish", "--to", "cat,dragon", "--kind", "SURVEY_REPORT", "--cycle", "A",
            "--summary", "3 key takeaways from 2 seeds", "--ref", str(missing_report),
        )
        self.assertEqual(r_rep.returncode, 0, r_rep.stderr)
        rep_out = json.loads(r_rep.stdout)
        self.assertEqual(rep_out["to"], ["cat"])
        self.assertIn("dragon", rep_out["fyi"])
        self.assertEqual(len(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "dragon.jsonl")), 0)

    def test_08_speculative_backfill_idea_catalysis_loop(self) -> None:
        # Enqueue 2 speculative probes into idle pool
        r1 = run_cli(
            "spec-pool", "add", "--project", str(self.project),
            "--id", "probe_001", "--category", "anomaly_audit",
            "--title", "Inspect worst-10 LPIPS collapse seeds across timesteps", "--cost-cap-min", "10",
        )
        r2 = run_cli(
            "spec-pool", "add", "--project", str(self.project),
            "--id", "probe_002", "--category", "boundary_scan",
            "--title", "Scan LoCon rank 8/16/32 phase boundary", "--cost-cap-min", "15",
        )
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertEqual(r2.returncode, 0, r2.stderr)

        # 1) While active GPU lease is held -> daemon MUST NOT backfill!
        acquire_lease(self.project, backend_id="autodl_active", owner="fish", exp_id="exp_main", mode="dsh_remote")
        sw_busy = sweep_once(self.project, synapse_py=V2_ROOT / "synapse.py", deliver_cb=lambda *a: (True, "ok", False))
        self.assertEqual(sw_busy["backfilled_probes"], [])

        # 2) Release lease -> daemon automatically backfills probe_001 into fish.jsonl (zero dragon wake!)
        release_lease(self.project, "autodl_active", force=True)
        sw_idle = sweep_once(self.project, synapse_py=V2_ROOT / "synapse.py", deliver_cb=lambda *a: (True, "ok", False))
        self.assertEqual(len(sw_idle["backfilled_probes"]), 1)
        self.assertEqual(sw_idle["backfilled_probes"][0]["probe_id"], "probe_001")
        dispatched_msg_id = sw_idle["backfilled_probes"][0]["msg_id"]
        self.assertEqual(pool_summary(self.project)["dispatched"], 1)
        self.assertEqual(pool_summary(self.project)["queued"], 1)

        # Mark fish message consumed, still must NOT dispatch probe_002 while probe_001 is dispatched!
        mark_delivered(self.project, "fish", dispatched_msg_id)
        sw_mid = sweep_once(self.project, synapse_py=V2_ROOT / "synapse.py", deliver_cb=lambda *a: (True, "ok", False))
        self.assertEqual(sw_mid["backfilled_probes"], [])

        # 3) Invalid IDEA_CATALYST card rejected; valid 4-section card closes probe_001 and feeds @cat!
        bad_card = self.project / ".synapse" / "artifacts" / "catalyst_bad.md"
        bad_card.parent.mkdir(parents=True, exist_ok=True)
        bad_card.write_text("# incomplete card\n", encoding="utf-8")
        r_bad = run_cli(
            "post", "--project", str(self.project),
            "--from", "fish", "--to", "cat", "--kind", "IDEA_CATALYST", "--exp", "probe_001",
            "--summary", "bad card", "--ref", str(bad_card),
        )
        self.assertEqual(r_bad.returncode, 2)

        ok_card = self.project / ".synapse" / "artifacts" / "catalyst_probe_001.md"
        tpl = (V2_ROOT / "templates" / "synapse" / "docs" / "idea_catalyst_card_template.md").read_text(encoding="utf-8")
        ok_card.write_text(tpl, encoding="utf-8")
        r_ok = run_cli(
            "post", "--project", str(self.project),
            "--from", "fish", "--to", "cat,dragon", "--kind", "IDEA_CATALYST", "--exp", "probe_001",
            "--summary", "Found deterministic collapse tied to 1x1 shortcut norms", "--ref", str(ok_card),
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertEqual(pool_summary(self.project)["completed"], 1)
        self.assertEqual(pool_summary(self.project)["dispatched"], 0)
        # Dragon was NOT woken by speculative loop!
        self.assertEqual(len(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "dragon.jsonl")), 0)

        # 4) Next idle sweep now automatically promotes probe_002!
        sw_next = sweep_once(self.project, synapse_py=V2_ROOT / "synapse.py", deliver_cb=lambda *a: (True, "ok", False))
        self.assertEqual(len(sw_next["backfilled_probes"]), 1)
        self.assertEqual(sw_next["backfilled_probes"][0]["probe_id"], "probe_002")

    def test_09_v22_continuous_exploration_and_unanchored_verify(self) -> None:
        # 1) @fish posts 3-layer OBSERVATION_FEED (discrete rigor on Fish's raw evidence output!)
        obs_bad = self.project / ".synapse" / "artifacts" / "obs_bad.md"
        obs_bad.parent.mkdir(parents=True, exist_ok=True)
        obs_bad.write_text("# Mixed guess and numbers\n", encoding="utf-8")
        self.assertEqual(
            run_cli(
                "post", "--project", str(self.project), "--from", "fish", "--to", "cat",
                "--kind", "OBSERVATION_FEED", "--summary", "bad obs", "--ref", str(obs_bad),
            ).returncode,
            2,
        )

        obs_ok = self.project / ".synapse" / "artifacts" / "obs_exp002.md"
        obs_tpl = (V2_ROOT / "templates" / "synapse" / "docs" / "observation_feed_template.md").read_text(encoding="utf-8")
        obs_ok.write_text(obs_tpl, encoding="utf-8")
        r_obs = run_cli(
            "post", "--project", str(self.project), "--from", "fish", "--to", "cat,dragon",
            "--kind", "OBSERVATION_FEED", "--summary", "10/15 edited layers are 1x1 shortcuts", "--ref", str(obs_ok),
        )
        self.assertEqual(r_obs.returncode, 0, r_obs.stderr)
        self.assertEqual(len(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "dragon.jsonl")), 0)

        # 2) Optional Shadow Idea Map: ZERO quantization (jumping phases & free-form lenses ALWAYS succeed with soft advisories!)
        r_init = run_cli(
            "explore", "init", "--project", str(self.project),
            "--id", "brain_001", "--topic", "Blind diffusion watermark erasure vs indistinguishability",
        )
        self.assertEqual(r_init.returncode, 0, r_init.stderr)

        # Free-form custom lens accepted without closed-enum errors
        self.assertEqual(
            run_cli(
                "explore", "add", "--project", str(self.project), "--id", "brain_001",
                "--idea-id", "I1", "--origin", "human", "--lens", "spectral_geometry_intuition",
                "--title", "Direct t=500 band DDPM fine-tuning", "--evidence-ref", str(obs_ok),
            ).returncode,
            0,
        )
        # Jumping directly EXPLORE -> EVALUATE is NEVER blocked; returns soft advisories only!
        r_jump = run_cli("explore", "advance", "--project", str(self.project), "--id", "brain_001", "--to-phase", "EVALUATE")
        self.assertEqual(r_jump.returncode, 0, r_jump.stderr)
        jump_data = json.loads(r_jump.stdout)
        self.assertTrue(jump_data["ok"])
        self.assertTrue(len(jump_data["advisories"]) >= 1)

        # Adding a preserved dissent branch & exporting bundle from shadow map works cleanly
        self.assertEqual(
            run_cli(
                "explore", "add", "--project", str(self.project), "--id", "brain_001",
                "--idea-id", "I2", "--origin", "cat", "--lens", "invert_assumption",
                "--title", "Certify statistical detectability instead of erasure",
                "--dissent", "--dissent-note", "Cat preserves H2 detectability branch",
                "--evidence-ref", str(obs_ok),
            ).returncode,
            0,
        )
        r_ver = run_cli(
            "explore", "export-verify", "--project", str(self.project),
            "--id", "brain_001", "--ideas", "I1,I2", "--dispatch",
        )
        self.assertEqual(r_ver.returncode, 0, r_ver.stderr)
        bundle_text = (self.project / ".synapse" / "artifacts" / "verify_bundle_brain_001.md").read_text(encoding="utf-8")
        self.assertIn("[RAW PROBLEM & CANDIDATE IDEAS]", bundle_text)
        self.assertIn("DISSENT PRESERVED", bundle_text)

        # 3) Zero-ceremony 1-command `synapse.py verify` (NO explore session required!)
        r_direct = run_cli(
            "verify", "--project", str(self.project),
            "--topic", "Quick spectral shortcut hypothesis",
            "--exp", "idea_quick",
            "--idea", "1x1 shortcut spectral norm jump predicts watermark collapse",
            "--dissent", "Alternatively, collapse is driven by timestep-500 noise variance alone",
            "--sibling", "Equivalent to local Lipschitz constant growth?",
            "--evidence", str(obs_ok),
            "--dispatch",
        )
        self.assertEqual(r_direct.returncode, 0, r_direct.stderr)
        dragon_inbox = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "dragon.jsonl")
        self.assertEqual(len(dragon_inbox), 2)
        self.assertEqual(dragon_inbox[-1]["kind"], "INDEPENDENT_VERIFY")

    def test_10_dragon_direct_support_and_survey_zero_relay(self) -> None:
        # Prepare a parent T2 manifest in LOOP_A_REVIEW (simulating active project state)
        upsert_manifest(self.project, "exp_parent", {"tier": "T2", "stage": "LOOP_A_REVIEW", "gate_approved": False})

        # 1) @dragon dispatches literature/codebase support directly via `survey` (with local-ref only, no @cat relay!)
        local_pdf = self.project / ".synapse" / "artifacts" / "paper_stub.md"
        local_pdf.parent.mkdir(parents=True, exist_ok=True)
        local_pdf.write_text("# Stub paper notes\n", encoding="utf-8")

        r_dsv = run_cli(
            "survey", "--project", str(self.project), "--from", "dragon", "--cycle", "A",
            "--topic", "dragon_ec24_check", "--exp", "exp_parent_survey",
            "--question", "Verify EC'24 §4.3 selector rank assumption against code",
            "--local-ref", str(local_pdf),
        )
        self.assertEqual(r_dsv.returncode, 0, r_dsv.stderr)
        sv_out = json.loads(r_dsv.stdout)
        sv_msg_id = sv_out["id"]
        self.assertEqual(sv_out["to"], ["fish"])
        self.assertIn("cat", sv_out["fyi"])
        # @cat inbox was NOT woken!
        self.assertEqual(len(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "cat.jsonl")), 0)

        # Pointer prompt generated for @fish suggests replying straight back to @dragon!
        fish_inbox = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "fish.jsonl")
        ptr = build_pointer_prompt(self.project, fish_inbox[-1], "fish", V2_ROOT / "synapse.py")
        self.assertIn("--to dragon --fyi cat", ptr)
        self.assertIn(f'--reply-to "{sv_msg_id}"', ptr)

        # @fish replies SURVEY_REPORT directly back to @dragon (even if --to cat,dragon was passed alongside --reply-to!)
        dsv_rep = self.project / ".synapse" / "artifacts" / "survey_dragon_ec24_check.md"
        dsv_rep.write_text("# Direct Dragon Survey Report\nVerified.\n", encoding="utf-8")
        r_drep = run_cli(
            "post", "--project", str(self.project),
            "--from", "fish", "--to", "dragon", "--fyi", "cat", "--kind", "SURVEY_REPORT",
            "--cycle", "A", "--reply-to", sv_msg_id,
            "--summary", "EC'24 selector rank confirmed", "--ref", str(dsv_rep),
        )
        self.assertEqual(r_drep.returncode, 0, r_drep.stderr)
        drep_out = json.loads(r_drep.stdout)
        self.assertEqual(drep_out["to"], ["dragon"])
        self.assertIn("cat", drep_out["fyi"])
        self.assertEqual(len(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "cat.jsonl")), 0)
        self.assertEqual(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "dragon.jsonl")[-1]["kind"], "SURVEY_REPORT")

        # 2) @dragon dispatches T0 support experiment via 1-command `synapse.py probe`
        r_prb = run_cli(
            "probe", "--project", str(self.project), "--from", "dragon",
            "--topic", "vae_grad_receptive", "--tier", "T0", "--cycle", "A",
            "--parent-exp", "exp_parent",
            "--goal", "Measure VAE decoder cross-spatial latent bleed",
            "--cmd", "python scripts/check_bleed.py --seed 42",
            "--pass-criterion", "texcorr >= 0.95", "--fail-criterion", "bleed > 0.25",
        )
        self.assertEqual(r_prb.returncode, 0, r_prb.stderr)
        prb_out = json.loads(r_prb.stdout)
        prb_msg_id = prb_out["id"]
        self.assertEqual(prb_out["to"], ["fish"])
        self.assertIn("cat", prb_out["fyi"])

        # 3) Direct SPEC_DISPATCH from @dragon (T0, T1, and omitted-tier referencing exp_parent) succeeds & preserves T2 manifest!
        for extra_args in (
            ["--tier", "T0", "--exp", "exp_parent"],
            ["--tier", "T1", "--exp", "exp_parent"],
            ["--exp", "exp_parent"],  # omitted tier defaults safely to T0 for @dragon
        ):
            r_ds = run_cli(
                "post", "--project", str(self.project),
                "--from", "dragon", "--to", "fish", "--kind", "SPEC_DISPATCH",
                *extra_args, "--summary", "direct dragon verification run", "--ref", str(local_pdf),
            )
            self.assertEqual(r_ds.returncode, 0, r_ds.stderr)
            # Parent T2 manifest MUST NOT be downgraded or clobbered!
            pm = load_manifest(self.project, "exp_parent")
            self.assertEqual(pm["tier"], "T2")
            self.assertEqual(pm["stage"], "LOOP_A_REVIEW")

        # 4) Explicit T2 SPEC_DISPATCH by @dragon is still blocked!
        r_t2_blk = run_cli(
            "post", "--project", str(self.project),
            "--from", "dragon", "--to", "fish", "--kind", "SPEC_DISPATCH", "--tier", "T2",
            "--exp", "exp_parent", "--summary", "attempt T2", "--ref", str(local_pdf),
        )
        self.assertEqual(r_t2_blk.returncode, 2)

        # 5) @fish returns OBSERVATION_FEED directly to @dragon (--reply-to probe msg) without bouncing to @cat!
        obs_tpl = (V2_ROOT / "templates" / "synapse" / "docs" / "observation_feed_template.md").read_text(encoding="utf-8")
        obs_dragon = self.project / ".synapse" / "artifacts" / "obs_vae_grad_receptive.md"
        obs_dragon.write_text(obs_tpl, encoding="utf-8")
        r_obs_d = run_cli(
            "post", "--project", str(self.project),
            "--from", "fish", "--to", "dragon", "--kind", "OBSERVATION_FEED",
            "--reply-to", prb_msg_id, "--exp", "probe_vae_grad_receptive",
            "--summary", "Measured bleed=0.41 across masked boundary", "--ref", str(obs_dragon),
        )
        self.assertEqual(r_obs_d.returncode, 0, r_obs_d.stderr)
        obs_out = json.loads(r_obs_d.stdout)
        self.assertEqual(obs_out["to"], ["dragon"])
        self.assertIn("cat", obs_out["fyi"])
        # Still ZERO messages delivered into @cat's actionable inbox across the entire dragon<->fish flow!
        self.assertEqual(len(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "cat.jsonl")), 0)
        self.assertEqual(read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "dragon.jsonl")[-1]["kind"], "OBSERVATION_FEED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
