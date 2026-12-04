#!/usr/bin/env python3
"""End-to-end integration tests for Herdr + Synapse v2.3 Phase 2 (Workflow Integration)."""

from __future__ import annotations

import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

V2_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(V2_ROOT) not in sys.path:
    sys.path.insert(0, str(V2_ROOT))

from core.protocol import (
    append_jsonl,
    atomic_write_text,
    build_pointer_prompt,
    ensure_project_dirs,
    load_ack_ids,
    load_state,
    lookup_message_meta,
    read_jsonl,
    save_state,
)
from core.research import build_research_summary, load_idea_version, verify_integrity
from fish_pane import build_fish_turn_prompt, finalize_fish_turn, session_bucket_tag
from synapse_daemon import sweep_once, write_heartbeat


def clean_pi_env(home_dir: pathlib.Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Build a clean PI terminal environment without Herdr agent pane markers."""
    env = os.environ.copy()
    for marker in ("HERDR_PANE_ID", "DSH_HOME", "CODEX_HOME", "ANTIGRAVITY_CLI_CONFIG_DIR", "HERDR_AGENT_NAME"):
        env.pop(marker, None)
    env["HOME"] = str(home_dir)
    env["USERPROFILE"] = str(home_dir)
    if extra:
        env.update(extra)
    return env


def run_cli(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(V2_ROOT / "synapse.py"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


class TestSynapseV23Workflow(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="synapse_v23_wf_")
        self.root = pathlib.Path(self._tmp.name)
        self.fake_home = self.root / "pi_home"
        self.fake_home.mkdir(parents=True, exist_ok=True)
        self.project = self.root / "repo"
        self.project.mkdir(parents=True, exist_ok=True)
        self.pi_env = clean_pi_env(self.fake_home)
        self.cat_env = clean_pi_env(self.fake_home, {"HERDR_PANE_ID": "w1:p1", "HERDR_AGENT_NAME": "cat"})
        self.dragon_env = clean_pi_env(self.fake_home, {"HERDR_PANE_ID": "w1:p2", "HERDR_AGENT_NAME": "dragon"})
        self.fish_env = clean_pi_env(self.fake_home, {"HERDR_PANE_ID": "w1:p3", "HERDR_AGENT_NAME": "fish"})
        self._init_git_and_research()

    def tearDown(self) -> None:
        for p in self.root.rglob("*"):
            try:
                os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
        self._tmp.cleanup()

    def _run_git(self, *args: str) -> str:
        res = subprocess.run(
            ["git", "-C", str(self.project), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
        return res.stdout.strip()

    def _init_git_and_research(self) -> None:
        self._run_git("init")
        self._run_git("config", "user.name", "Test PI")
        self._run_git("config", "user.email", "pi@example.test")
        (self.project / "README.md").write_text("# Test Repo\n", encoding="utf-8")
        self._run_git("add", "README.md")
        self._run_git("commit", "-m", "initial commit")
        ensure_project_dirs(self.project)

        res_seal = run_cli("research", "init-pi-seal", "--project", str(self.project), env=self.pi_env)
        self.assertEqual(res_seal.returncode, 0, res_seal.stderr)

        res_idea = run_cli(
            "research",
            "init-idea",
            "--project",
            str(self.project),
            "--actor",
            "pi",
            "--id",
            "idea_main",
            "--title",
            "v1 Mainline CPE",
            "--problem",
            "Authorized multi-party encrypted latent editing",
            "--hypothesis",
            "Dual-key latent gating isolates unauthorized inference",
            "--assumption",
            "A1: Latent space remains approximately additive under edit direction",
            "--confirm",
            "CONFIRM idea_main v1",
            env=self.pi_env,
        )
        self.assertEqual(res_idea.returncode, 0, res_idea.stderr)

        res_bp = run_cli(
            "research",
            "branch-propose",
            "--project",
            str(self.project),
            "--actor",
            "cat",
            "--idea-id",
            "idea_main",
            "--branch-id",
            "br_alt",
            "--title",
            "Structural S-CPABE",
            "--hypothesis",
            "Replace parametric decoder gating with structural secret sharing",
            "--diff",
            "Eliminates per-user decoder fine-tuning",
            env=self.cat_env,
        )
        self.assertEqual(res_bp.returncode, 0, res_bp.stderr)

        res_bd = run_cli(
            "research",
            "branch-decide",
            "--project",
            str(self.project),
            "--actor",
            "pi",
            "--branch-id",
            "br_alt",
            "--decision",
            "KEEP-ALIVE",
            "--note",
            "Preserve as non-trivial alternative line",
            "--confirm",
            "DECIDE br_alt KEEP-ALIVE",
            env=self.pi_env,
        )
        self.assertEqual(res_bd.returncode, 0, res_bd.stderr)

    def test_full_v23_phase2_workflow_loop(self) -> None:
        """Loop-0 -> export-proposal -> verify --idea-id -> dragon MDE probe -> fish add-evidence -> compare-view -> PI construct."""
        # 1. Loop 0 lightweight brainstorm map + export-proposal (without modifying I_1)
        r = run_cli("explore", "init", "--project", str(self.project), "--id", "s01", "--topic", "R2 vs S-CPABE", env=self.cat_env)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_cli(
            "explore",
            "add",
            "--project",
            str(self.project),
            "--id",
            "s01",
            "--idea-id",
            "I1",
            "--origin",
            "cat",
            "--title",
            "VAE residual normalization",
            "--summary",
            "Normalize VAE variance before attribute injection",
            env=self.cat_env,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_cli(
            "explore",
            "add",
            "--project",
            str(self.project),
            "--id",
            "s01",
            "--idea-id",
            "I2",
            "--origin",
            "human",
            "--title",
            "Structural CP-ABE share splitting",
            "--summary",
            "Split latent subspace via verifiable shares rather than decoder tuning",
            "--dissent",
            "--dissent-note",
            "Avoids per-user decoder fine-tuning bottleneck",
            env=self.cat_env,
        )
        self.assertEqual(r.returncode, 0, r.stderr)

        r_exp = run_cli(
            "explore",
            "export-proposal",
            "--project",
            str(self.project),
            "--id",
            "s01",
            "--ideas",
            "I1,I2",
            "--base-idea",
            "idea_main",
            "--by",
            "cat",
            "--submit",
            env=self.cat_env,
        )
        self.assertEqual(r_exp.returncode, 0, r_exp.stderr + r_exp.stdout)
        prop_json = self.project / ".synapse" / "research" / "proposals" / "PROP-0001" / "proposal.json"
        self.assertTrue(prop_json.is_file())
        prop_data = json.loads(prop_json.read_text(encoding="utf-8"))
        self.assertEqual(prop_data["status"], "PENDING_PI")
        self.assertEqual(prop_data["base_idea_id"], "idea_main")
        self.assertEqual(load_idea_version(self.project, "idea_main")["version"], 1)

        # 2. Unanchored verify --idea-id directly dispatches INDEPENDENT_VERIFY to @dragon
        r_ver = run_cli(
            "verify",
            "--project",
            str(self.project),
            "--idea-id",
            "idea_main",
            "--prop-id",
            "PROP-0001",
            "--dissent",
            "Structural sharing could preserve privacy without per-user VAE fine-tuning",
            "--sibling",
            "Check equivalence between VAE rescaling and subspace projection",
            "--by",
            "cat",
            "--dispatch",
            env=self.cat_env,
        )
        self.assertEqual(r_ver.returncode, 0, r_ver.stderr + r_ver.stdout)
        verify_files = list((self.project / ".synapse" / "artifacts").glob("verify_bundle_idea_main*.md"))
        self.assertTrue(verify_files, "Expected unanchored verify artifact from verify --idea-id")
        verify_text = verify_files[0].read_text(encoding="utf-8")
        self.assertIn("idea_main", verify_text)
        self.assertIn("PROP-0001", verify_text)
        self.assertIn("br_alt", verify_text)

        dragon_inbox = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "dragon.jsonl")
        self.assertTrue(dragon_inbox)
        verify_env = dragon_inbox[-1]
        self.assertEqual(verify_env["kind"], "INDEPENDENT_VERIFY")
        self.assertEqual(verify_env["idea_id"], "idea_main")
        self.assertEqual(verify_env["idea_version"], 1)

        # 3. @dragon reviews proposal and dispatches direct MDE probe to @fish (--mde)
        r_rev = run_cli(
            "research",
            "review-proposal",
            "--project",
            str(self.project),
            "--actor",
            "dragon",
            "--prop-id",
            "PROP-0001",
            "--assessment",
            "Linear VAE rescaling risks cross-attribute diffusion leakage",
            "--stance",
            "red_team",
            "--counterexample",
            "Zero-mean isotropic gaussian perturbation leaks 0.41 cosine similarity",
            "--mde",
            "Compare cross-share cosine leak vs R2 baseline on 16 held-out latents",
            "--steelman",
            "Split only top-k singular subspace via structured threshold shares",
            env=self.dragon_env,
        )
        self.assertEqual(r_rev.returncode, 0, r_rev.stderr)

        r_probe = run_cli(
            "probe",
            "--project",
            str(self.project),
            "--from",
            "dragon",
            "--topic",
            "mde_share_leak",
            "--goal",
            "Discriminate additive normalization vs structural share leak on 16 latents",
            "--tier",
            "T0",
            "--cycle",
            "A",
            "--idea-id",
            "idea_main",
            "--branch-id",
            "br_alt",
            "--mde",
            "--cmd",
            "python run_mde.py --n 16",
            "--pass-criterion",
            "cosine_leak <= 0.10",
            "--fail-criterion",
            "cosine_leak >= 0.30",
            env=self.dragon_env,
        )
        self.assertEqual(r_probe.returncode, 0, r_probe.stderr + r_probe.stdout)

        fish_inbox = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "fish.jsonl")
        self.assertTrue(fish_inbox)
        mde_msg = fish_inbox[-1]
        self.assertEqual(mde_msg["from"], "dragon")
        self.assertEqual(mde_msg["fyi"], ["cat"])
        self.assertEqual(mde_msg["idea_id"], "idea_main")
        self.assertEqual(mde_msg["idea_version"], 1)
        self.assertEqual(mde_msg["branch_id"], "br_alt")
        self.assertIn("[MDE]", mde_msg["summary"])
        exp_reg = self.project / ".synapse" / "research" / "experiments" / "probe_mde_share_leak.json"
        self.assertTrue(exp_reg.is_file())

        # 4. fish_pane prompt injection + DSH session bucket isolation
        self.assertEqual(session_bucket_tag("idea_main", "SPEC_DISPATCH", mde_msg["id"]), "idea_main")
        self.assertEqual(
            session_bucket_tag("idea_main", "SURVEY_DISPATCH", "MSG-010"),
            "idea_main-MSG-010",
        )
        self.assertNotEqual(
            session_bucket_tag("idea_main", "SURVEY_DISPATCH", "MSG-010"),
            session_bucket_tag("idea_main", "SURVEY_DISPATCH", "MSG-011"),
        )
        self.assertEqual(session_bucket_tag("idea_main", "FYI", "MSG-012"), "idea_main-fyi")

        fish_prompt = build_fish_turn_prompt(
            project=self.project,
            workdir=self.project,
            msg=mde_msg,
            role_text="ROLE_FISH",
            live_bind={"pool_key": "local", "remote_path": str(self.project)},
            backend_mode="local",
            remote_epoch=1,
        )
        self.assertIn("--- RESEARCH CONTEXT ---", fish_prompt)
        self.assertIn("idea_main@v1", fish_prompt)
        self.assertIn("Branch: br_alt", fish_prompt)
        self.assertIn("Direct Requester: @dragon (ZERO @cat relay!)", fish_prompt)
        self.assertIn('--idea-id "idea_main" --idea-version 1 --branch-id "br_alt"', fish_prompt)
        self.assertIn("research add-evidence", fish_prompt)

        # 5. @fish records negative + positive evidence and replies with --reply-to inheritance
        head_sha = self._run_git("rev-parse", "HEAD")
        r_ev1 = run_cli(
            "research",
            "add-evidence",
            "--project",
            str(self.project),
            "--actor",
            "fish",
            "--exp-id",
            "probe_mde_share_leak",
            "--idea-id",
            "idea_main",
            "--branch-id",
            "br_alt",
            "--commit",
            head_sha,
            "--outcome",
            "negative",
            "--conclusion",
            "Linear normalization alone gave cosine_leak=0.41 (falsifies naive R2 fix)",
            env=self.fish_env,
        )
        self.assertEqual(r_ev1.returncode, 0, r_ev1.stderr)
        r_ev2 = run_cli(
            "research",
            "add-evidence",
            "--project",
            str(self.project),
            "--actor",
            "fish",
            "--exp-id",
            "probe_mde_share_leak",
            "--idea-id",
            "idea_main",
            "--branch-id",
            "br_alt",
            "--commit",
            head_sha,
            "--outcome",
            "positive",
            "--conclusion",
            "Top-k SVD share split achieved cosine_leak=0.06",
            env=self.fish_env,
        )
        self.assertEqual(r_ev2.returncode, 0, r_ev2.stderr)

        # I_1 must remain untouched after negative evidence!
        self.assertEqual(load_idea_version(self.project, "idea_main")["version"], 1)

        obs_memo = self.project / ".synapse" / "artifacts" / "obs_mde_leak.md"
        obs_memo.write_text(
            "# MDE Observation Memo\n\n"
            "[OBSERVATION]\nNaive normalization cosine_leak=0.41; SVD share split cosine_leak=0.06.\n\n"
            "[INTERPRETATION]\nIsotropic normalization fails to separate cross-share subspace correlation.\n\n"
            "[OPEN QUESTIONS]\nDoes SVD rank k=8 remain stable under non-linear activation shifts?\n",
            encoding="utf-8",
        )

        # Reply without explicit --idea-id/--branch-id must inherit them from mde_msg via --reply-to
        r_rep = run_cli(
            "post",
            "--project",
            str(self.project),
            "--from",
            "fish",
            "--to",
            "dragon",
            "--fyi",
            "cat",
            "--kind",
            "OBSERVATION_FEED",
            "--cycle",
            "A",
            "--exp",
            "probe_mde_share_leak",
            "--reply-to",
            mde_msg["id"],
            "--summary",
            "MDE falsified naive normalization; SVD share split passed <=0.10",
            "--ref",
            str(obs_memo),
            env=self.fish_env,
        )
        self.assertEqual(r_rep.returncode, 0, r_rep.stderr + r_rep.stdout)
        reply_env = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "dragon.jsonl")[-1]
        self.assertEqual(reply_env["idea_id"], "idea_main")
        self.assertEqual(reply_env["idea_version"], 1)
        self.assertEqual(reply_env["branch_id"], "br_alt")

        # 6. PI comparison workbench card & PI partial construction of I_2
        r_cmp = run_cli("research", "compare-view", "--project", str(self.project), "--id", "idea_main", env=self.cat_env)
        self.assertEqual(r_cmp.returncode, 0, r_cmp.stderr + r_cmp.stdout)
        cmp_card = self.project / ".synapse" / "artifacts" / "pi_comparison_idea_main.md"
        self.assertTrue(cmp_card.is_file())
        cmp_text = cmp_card.read_text(encoding="utf-8")
        self.assertIn("PROP-0001", cmp_text)
        self.assertIn("EV-0001", cmp_text)
        self.assertIn("EV-0002", cmp_text)
        self.assertIn("PI Construction Workbench", cmp_text)
        self.assertIn("pi-construct", cmp_text)

        # Agent @cat MUST be blocked from pi-construct
        r_cat_evo = run_cli(
            "research",
            "pi-construct",
            "--project",
            str(self.project),
            "--actor",
            "cat",
            "--id",
            "idea_main",
            "--accept-prop",
            "PROP-0001",
            "--note",
            "Agent attempt",
            "--confirm",
            "CONSTRUCT idea_main v2",
            env=self.cat_env,
        )
        self.assertNotEqual(r_cat_evo.returncode, 0)

        # PI constructs I_2 via partial synthesis
        r_pi_evo = run_cli(
            "research",
            "pi-construct",
            "--project",
            str(self.project),
            "--actor",
            "pi",
            "--id",
            "idea_main",
            "--accept-prop",
            "PROP-0001",
            "--title",
            "v2 Structural SVD Share CPE",
            "--problem",
            "Authorized multi-party encrypted latent editing without per-user decoder tuning",
            "--hypothesis",
            "Structural top-k SVD share splitting isolates unauthorized inference (cosine_leak <= 0.10)",
            "--note",
            "PI adopted SVD share split from PROP-0001 + MDE EV-0002",
            "--confirm",
            "CONSTRUCT idea_main v2",
            env=self.pi_env,
        )
        self.assertEqual(r_pi_evo.returncode, 0, r_pi_evo.stderr + r_pi_evo.stdout)
        v2 = load_idea_version(self.project, "idea_main")
        self.assertEqual(v2["version"], 2)
        self.assertEqual(load_idea_version(self.project, "idea_main", 1)["version"], 1)

        integ = verify_integrity(self.project)
        self.assertTrue(integ["ok"], integ)

    def test_research_post_gates_pointer_prompt_and_backward_compat(self) -> None:
        """Invalid idea/branch IDs fail fast on post, while unlinked T0 probes remain frictionless."""
        # Invalid idea_id blocked
        r_bad_idea = run_cli(
            "post",
            "--project",
            str(self.project),
            "--from",
            "cat",
            "--to",
            "fish",
            "--kind",
            "SPEC_DISPATCH",
            "--tier",
            "T0",
            "--exp",
            "probe_bad_idea",
            "--idea-id",
            "no_such_idea",
            "--summary",
            "Should fail on unknown idea_id",
            env=self.cat_env,
        )
        self.assertNotEqual(r_bad_idea.returncode, 0)

        # Invalid branch_id blocked
        r_bad_br = run_cli(
            "post",
            "--project",
            str(self.project),
            "--from",
            "cat",
            "--to",
            "fish",
            "--kind",
            "SPEC_DISPATCH",
            "--tier",
            "T0",
            "--exp",
            "probe_bad_br",
            "--idea-id",
            "idea_main",
            "--branch-id",
            "no_such_branch",
            "--summary",
            "Should fail on unknown branch_id",
            env=self.cat_env,
        )
        self.assertNotEqual(r_bad_br.returncode, 0)

        # Unlinked T0 debug probe succeeds without idea_id
        r_unlinked = run_cli(
            "post",
            "--project",
            str(self.project),
            "--from",
            "cat",
            "--to",
            "fish",
            "--kind",
            "SPEC_DISPATCH",
            "--tier",
            "T0",
            "--exp",
            "probe_adhoc_cuda",
            "--summary",
            "Check PyTorch CUDA allocator free memory",
            env=self.cat_env,
        )
        self.assertEqual(r_unlinked.returncode, 0, r_unlinked.stderr + r_unlinked.stdout)

        # Valid linked post updates BOARD.md + lookup_message_meta + build_pointer_prompt
        r_ok = run_cli(
            "post",
            "--project",
            str(self.project),
            "--from",
            "cat",
            "--to",
            "fish",
            "--kind",
            "SPEC_DISPATCH",
            "--tier",
            "T0",
            "--exp",
            "probe_linked_check",
            "--idea-id",
            "idea_main",
            "--branch-id",
            "br_alt",
            "--summary",
            "Verify SVD share orthogonality",
            env=self.cat_env,
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr + r_ok.stdout)
        linked_env = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "fish.jsonl")[-1]
        meta = lookup_message_meta(self.project, linked_env["id"])
        self.assertIsNotNone(meta)
        assert meta is not None
        self.assertEqual(meta["idea_id"], "idea_main")
        self.assertEqual(meta["idea_version"], 1)
        self.assertEqual(meta["branch_id"], "br_alt")

        ptr = build_pointer_prompt(self.project, linked_env, "fish", V2_ROOT / "synapse.py")
        self.assertIn("Idea idea_main@v1 Branch br_alt", ptr)
        self.assertIn('--idea-id "idea_main" --idea-version 1 --branch-id "br_alt"', ptr)
        self.assertIn("research add-evidence", ptr)

    def test_survey_links_idea_and_branch(self) -> None:
        """survey --idea-id --branch-id routes to @fish with research context intact."""
        local_pdf = self.project / "README.md"
        r = run_cli(
            "survey",
            "--project",
            str(self.project),
            "--from",
            "dragon",
            "--topic",
            "tpe_vae_compat",
            "--question",
            "Does VAE latent whitening commute with structured CP-ABE shares?",
            "--idea-id",
            "idea_main",
            "--branch-id",
            "br_alt",
            "--local-ref",
            str(local_pdf),
            env=self.dragon_env,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        env = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "fish.jsonl")[-1]
        self.assertEqual(env["kind"], "SURVEY_DISPATCH")
        self.assertEqual(env["fyi"], ["cat"])
        self.assertEqual(env["idea_id"], "idea_main")
        self.assertEqual(env["branch_id"], "br_alt")

    def test_fish_turn_failure_marks_delivered_and_routes_alert(self) -> None:
        """dsh rc!=0 must not raise NameError on msg_sender and must mark_delivered to avoid retry loops."""
        alerts: list[dict[str, str]] = []

        def fake_alert(_syn_py, _proj, exp, reason, ref="", targets="cat", idea_id="", branch_id="") -> None:
            alerts.append({"exp": exp, "reason": reason, "ref": ref, "targets": targets, "idea_id": idea_id, "branch_id": branch_id})

        for msg_id, sender, expected_targets in (("MSG-901", "dragon", "cat,dragon"), ("MSG-902", "cat", "cat")):
            finalize_fish_turn(
                project=self.project,
                synapse_py=V2_ROOT / "synapse.py",
                msg={"id": msg_id, "from": sender, "idea_id": "idea_main", "branch_id": "br_alt"},
                exp_tag="probe_fail",
                rc=1,
                reply_text="partial output",
                stderr_tail="CUDA OOM",
                remote_epoch=1,
                alert_fn=fake_alert,
            )
            self.assertTrue((self.project / ".synapse" / "artifacts" / f"fish_error_{msg_id}.md").is_file())
            self.assertIn(msg_id, load_ack_ids(self.project, "fish"))
            self.assertEqual(alerts[-1]["targets"], expected_targets)
            self.assertEqual(alerts[-1]["idea_id"], "idea_main")

        dead_letters = read_jsonl(self.project / ".synapse" / "runtime" / "inboxes" / "fish.failed.jsonl")
        self.assertEqual({d["id"] for d in dead_letters} >= {"MSG-901", "MSG-902"}, True)

    def test_assumption_status_isolation_across_versions_and_compare_view_latex(self) -> None:
        """Rewritten or new assumptions in I_2 must not inherit falsified status from I_1, and compare-view renders I_2 cleanly."""
        r_init = run_cli(
            "research",
            "init-idea",
            "--project",
            str(self.project),
            "--actor",
            "pi",
            "--id",
            "idea_iso",
            "--title",
            "v1 R2",
            "--problem",
            "Encrypted editing",
            "--hypothesis",
            "Joint VAE modulation",
            "--assumption",
            "A1: Public fine-tuning only (gamma_train=0)",
            "--assumption",
            "A2: Native VAE leaks insignificantly",
            "--assumption",
            "A3: M2 per-user watermarking survives white-box attacks",
            "--confirm",
            "CONFIRM idea_iso v1",
            env=self.pi_env,
        )
        self.assertEqual(r_init.returncode, 0, r_init.stderr)

        # Annotate v1: A1 supported (identical text kept in v2), A3 falsified (replaced in v2)
        self.assertEqual(
            run_cli(
                "research", "annotate", "--project", str(self.project), "--actor", "cat",
                "--id", "idea_iso", "--assumption-id", "A1", "--assumption-status", "supported",
                "--note", "Confirmed public split", env=self.cat_env,
            ).returncode,
            0,
        )
        self.assertEqual(
            run_cli(
                "research", "annotate", "--project", str(self.project), "--actor", "dragon",
                "--id", "idea_iso", "--assumption-id", "A3", "--assumption-status", "falsified",
                "--note", "Broken under M2 white-box key extraction", env=self.dragon_env,
            ).returncode,
            0,
        )

        # Evolve to v2: A1 unchanged statement, A2 rewritten, A3 completely replaced by AEAD, A4 added
        r_con = run_cli(
            "research",
            "pi-construct",
            "--project",
            str(self.project),
            "--actor",
            "pi",
            "--id",
            "idea_iso",
            "--title",
            "v2 S-CPABE-Diff",
            "--hypothesis",
            "Prefix CP-ABE + AEAD complements",
            "--assumption",
            "A1: Public fine-tuning only (gamma_train=0)",
            "--assumption",
            "A2: Two-sided Isolated-GN bounds far32 leak",
            "--assumption",
            "A3: Per-slot 32B AEAD blocks cross-packet forgery",
            "--assumption",
            "A4: Post-decode CSW stays modular",
            "--note",
            "Pivot M2 watermark -> prefix AEAD",
            "--confirm",
            "CONSTRUCT idea_iso v2",
            env=self.pi_env,
        )
        self.assertEqual(r_con.returncode, 0, r_con.stderr + r_con.stdout)

        s_v2 = build_research_summary(self.project, idea_id="idea_iso", idea_version=2)
        s_v1 = build_research_summary(self.project, idea_id="idea_iso", idea_version=1)
        # Identical A1 inherits supported; rewritten A2/A3 & new A4 reset cleanly to untested!
        self.assertEqual(s_v2["assumptions_status"]["A1"]["status"], "supported")
        self.assertEqual(s_v2["assumptions_status"]["A2"]["status"], "untested")
        self.assertEqual(s_v2["assumptions_status"]["A3"]["status"], "untested")
        self.assertEqual(s_v2["assumptions_status"]["A4"]["status"], "untested")
        # Meanwhile v1 keeps historical falsified record!
        self.assertEqual(s_v1["assumptions_status"]["A3"]["status"], "falsified")

        # compare-view with 0 open proposals must render $I_{2}$, not literal $I_{cur_v}$ or [falsified] for v2 A3
        r_cmp = run_cli("research", "compare-view", "--project", str(self.project), "--id", "idea_iso", env=self.cat_env)
        self.assertEqual(r_cmp.returncode, 0, r_cmp.stderr)
        cmp_text = (self.project / ".synapse" / "artifacts" / "pi_comparison_idea_iso.md").read_text(encoding="utf-8")
        self.assertNotIn("$I_{cur_v}$", cmp_text)
        self.assertIn("$I_{2}$", cmp_text)
        self.assertIn("`A3` [**untested**]", cmp_text)

        # Defensive guard: even if an unmigrated legacy flat assumptions_status.json has v1 statement text, v2 never shows falsified
        apath = self.project / ".synapse" / "research" / "ideas" / "idea_iso" / "annotations" / "assumptions_status.json"
        apath.write_text(
            json.dumps({
                "A3": {
                    "statement": "A3: M2 per-user watermarking survives white-box attacks",
                    "status": "falsified",
                    "notes": [],
                }
            }),
            encoding="utf-8",
        )
        s_legacy_guard = build_research_summary(self.project, idea_id="idea_iso", idea_version=2)
        self.assertEqual(s_legacy_guard["assumptions_status"]["A3"]["status"], "untested")

    def test_daemon_sweep_falls_back_to_pane_id_on_agent_not_found(self) -> None:
        """If Herdr drops agent name alias (e.g. 'cat'), daemon must fall back to state['panes']['cat'] (w1:p1)."""
        st = load_state(self.project)
        st["panes"]["cat"] = "w1:p1"
        save_state(self.project, st)
        rt = ensure_project_dirs(self.project)
        append_jsonl(
            rt / "inboxes" / "cat.jsonl",
            {
                "id": "MSG-777",
                "from": "dragon",
                "to": ["cat"],
                "kind": "AUDIT_VERDICT",
                "cycle": "A",
                "priority": "P0",
                "exp_id": "exp_demo",
                "summary": "Audit verdict ready",
            },
        )
        seen_targets: list[str] = []

        def fake_deliver(session: str, target: str, prompt: str, wait_ms: int) -> tuple[bool, str, bool]:
            seen_targets.append(target)
            if target == "cat":
                return False, '{"error":{"code":"agent_not_found","message":"agent target cat not found"}}', True
            if target == "w1:p1":
                return True, "delivered", False
            return False, "unexpected", False

        res = sweep_once(
            self.project,
            synapse_py=V2_ROOT / "synapse.py",
            deliver_cb=fake_deliver,
            enable_backfill=False,
        )
        self.assertEqual(seen_targets, ["cat", "w1:p1"])
        self.assertEqual(res["delivered"], [{"agent": "cat", "msg_id": "MSG-777"}])
        self.assertIn("MSG-777", load_ack_ids(self.project, "cat"))


class TestAtomicWriteWindowsResilience(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_atomic_write_text_retries_transient_permission_error(self) -> None:
        target = self.root / "state.json"
        orig_replace = pathlib.Path.replace
        calls = {"count": 0}

        def flaky_replace(src: pathlib.Path, dst: pathlib.Path) -> pathlib.Path:
            calls["count"] += 1
            if calls["count"] <= 2:
                err = PermissionError(13, "Access denied")
                err.winerror = 5
                raise err
            return orig_replace(src, dst)

        with mock.patch.object(pathlib.Path, "replace", new=flaky_replace):
            atomic_write_text(target, '{"ok": true}\n', retries=5, initial_delay=0.0)

        self.assertEqual(calls["count"], 3)
        self.assertEqual(target.read_text(encoding="utf-8"), '{"ok": true}\n')
        leftovers = [p.name for p in self.root.iterdir() if ".tmp." in p.name]
        self.assertEqual(leftovers, [])

    def test_atomic_write_text_cleans_temp_on_permanent_error(self) -> None:
        target = self.root / "locked.json"

        def always_locked(src: pathlib.Path, dst: pathlib.Path) -> pathlib.Path:
            err = PermissionError(13, "Locked")
            err.winerror = 5
            raise err

        with mock.patch.object(pathlib.Path, "replace", new=always_locked):
            with self.assertRaises(PermissionError):
                atomic_write_text(target, "data", retries=2, initial_delay=0.0)

        self.assertFalse(target.exists())
        leftovers = [p.name for p in self.root.iterdir() if ".tmp." in p.name]
        self.assertEqual(leftovers, [])

    def test_write_heartbeat_survives_transient_sharing_violation(self) -> None:
        ensure_project_dirs(self.root)
        orig_replace = pathlib.Path.replace
        calls = {"count": 0}

        def sharing_violation_once(src: pathlib.Path, dst: pathlib.Path) -> pathlib.Path:
            calls["count"] += 1
            if calls["count"] == 1:
                err = OSError(13, "Sharing violation")
                err.winerror = 32
                raise err
            return orig_replace(src, dst)

        with mock.patch.object(pathlib.Path, "replace", new=sharing_violation_once):
            write_heartbeat(self.root, {"delivered": []})

        self.assertEqual(calls["count"], 2)
        hb_path = self.root / ".synapse" / "runtime" / "daemon.heartbeat.json"
        data = json.loads(hb_path.read_text(encoding="utf-8"))
        self.assertEqual(data["pid"], os.getpid())
        self.assertEqual(data["last_sweep"], {"delivered": []})


if __name__ == "__main__":
    unittest.main()
