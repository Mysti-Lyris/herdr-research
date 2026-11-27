#!/usr/bin/env python3
"""Contract test suite for Herdr + Synapse v2.3 Phase 1 (PI-Owned Research State & Provenance)."""

from __future__ import annotations

import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest

V2_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(V2_ROOT) not in sys.path:
    sys.path.insert(0, str(V2_ROOT))

from core.protocol import file_sha256
from core.research import build_research_summary, load_idea_version, verify_integrity


def clean_pi_env(home_dir: pathlib.Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Build a clean environment (simulating PI's external terminal without Herdr agent pane markers)."""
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


class TestSynapseV23ResearchState(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="synapse_v23_res_")
        self.root = pathlib.Path(self._tmp.name)
        self.fake_home = self.root / "pi_home"
        self.fake_home.mkdir(parents=True, exist_ok=True)
        self.project = self.root / "repo"
        self.project.mkdir(parents=True, exist_ok=True)
        self.pi_env = clean_pi_env(self.fake_home)

    def tearDown(self) -> None:
        # Clear Windows read-only attributes so TemporaryDirectory cleanup never hits PermissionError
        for p in self.root.rglob("*"):
            try:
                os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
        self._tmp.cleanup()

    def _init_seal_and_idea(self) -> None:
        r_seal = run_cli("research", "init-pi-seal", "--project", str(self.project), env=self.pi_env)
        self.assertEqual(r_seal.returncode, 0, r_seal.stderr)
        r_init = run_cli(
            "research", "init-idea",
            "--project", str(self.project), "--actor", "pi", "--id", "idea_dir2",
            "--title", "R2 Joint Enc*/Dec-VAE*",
            "--problem", "Protect confidential high-res details while supporting local diffusion editing.",
            "--hypothesis", "Jointly tuned Enc*/Dec-VAE* with private residual bypass bounds G1 leakage.",
            "--assumption", "A1: Public training set has gamma_train=0 wrt test images",
            "--assumption", "A2: GroupNorm does not leak locked compartment stats",
            "--threat-model", "M2-3 compartmental confidentiality + post-decode accountability",
            "--note", "Initial PI v1 baseline",
            "--confirm", "CONFIRM idea_dir2 v1",
            env=self.pi_env,
        )
        self.assertEqual(r_init.returncode, 0, r_init.stderr)

    def test_01_pi_seal_and_agent_impersonation_hard_blocks(self) -> None:
        # 1) Cannot init-idea before PI seal is initialized
        r_no_seal = run_cli(
            "research", "init-idea", "--project", str(self.project),
            "--id", "idea_x", "--title", "t", "--problem", "p", "--hypothesis", "h",
            "--confirm", "CONFIRM idea_x v1",
            env=self.pi_env,
        )
        self.assertEqual(r_no_seal.returncode, 2)
        self.assertIn("PI Seal not initialized", r_no_seal.stderr)

        # 2) Agent pane environment CANNOT init-pi-seal
        cat_env = dict(self.pi_env)
        cat_env["HERDR_PANE_ID"] = "w1:p1"
        r_agent_seal = run_cli("research", "init-pi-seal", "--project", str(self.project), env=cat_env)
        self.assertEqual(r_agent_seal.returncode, 2)
        self.assertIn("agent pane environment", r_agent_seal.stderr)

        # Init seal & idea cleanly as PI
        self._init_seal_and_idea()

        # 3) @cat / @dragon / @fish cannot mutate Formal Idea or forge PI actions
        for actor in ("cat", "dragon", "fish"):
            r_bad = run_cli(
                "research", "pi-construct", "--project", str(self.project),
                "--actor", actor, "--id", "idea_dir2", "--note", "hijack",
                "--hypothesis", "Cat overwrote hypothesis",
                "--confirm", "CONSTRUCT idea_dir2 v2",
                env=self.pi_env,
            )
            self.assertEqual(r_bad.returncode, 2)
            self.assertIn("PI Ownership violation", r_bad.stderr)

        # 4) Even if an agent inside a Herdr/Codex/DSH pane spoofs `--actor pi`, env markers block it!
        for marker_key, marker_val in (
            ("HERDR_PANE_ID", "w1:p1"),
            ("CODEX_HOME", "C:\\tmp\\codex"),
            ("DSH_HOME", "C:\\tmp\\dsh"),
            ("ANTIGRAVITY_CLI_CONFIG_DIR", "C:\\tmp\\agy"),
        ):
            spoof_env = dict(self.pi_env)
            spoof_env[marker_key] = marker_val
            r_spoof = run_cli(
                "research", "pi-construct", "--project", str(self.project),
                "--actor", "pi", "--id", "idea_dir2", "--note", "spoof attempt",
                "--confirm", "CONSTRUCT idea_dir2 v2",
                env=spoof_env,
            )
            self.assertEqual(r_spoof.returncode, 2)
            self.assertIn("agent pane environment", r_spoof.stderr)

        # 5) PI without matching seal token (wrong HOME) is also rejected
        wrong_home = self.root / "wrong_home"
        wrong_home.mkdir()
        r_wrong = run_cli(
            "research", "pi-construct", "--project", str(self.project),
            "--actor", "pi", "--id", "idea_dir2", "--note", "missing seal",
            "--confirm", "CONSTRUCT idea_dir2 v2",
            env=clean_pi_env(wrong_home),
        )
        self.assertEqual(r_wrong.returncode, 2)
        self.assertIn("PI Seal token not found", r_wrong.stderr)

    def test_02_strict_split_state_update_proposals_and_pi_construction(self) -> None:
        self._init_seal_and_idea()
        v1_file = self.project / ".synapse" / "research" / "ideas" / "idea_dir2" / "versions" / "v001.json"
        v1_sha_before = file_sha256(v1_file)

        # State Update by @cat (annotate contested assumption & question) + @fish (append-only evidence incl negative)
        r_ann = run_cli(
            "research", "annotate", "--project", str(self.project),
            "--actor", "cat", "--id", "idea_dir2",
            "--assumption-id", "A2", "--assumption-status", "contested",
            "--note", "Global GroupNorm leaks variance across compartments (R-B warning).",
            "--question", "Does Compartment-Isolated Norm bound 2AFC <= 60%?",
            env=self.pi_env,
        )
        self.assertEqual(r_ann.returncode, 0, r_ann.stderr)

        raw_res = self.project / ".synapse" / "artifacts" / "t0_bleed.json"
        raw_res.parent.mkdir(parents=True, exist_ok=True)
        raw_res.write_text('{"bleed": 0.42}\n', encoding="utf-8")
        r_ev1 = run_cli(
            "research", "add-evidence", "--project", str(self.project),
            "--actor", "fish", "--exp-id", "exp_r2_bleed_probe", "--idea-id", "idea_dir2",
            "--outcome", "negative", "--confidence", "high",
            "--commit", "abc123def", "--git-branch", "feat/fish-exp",
            "--raw-results", str(raw_res),
            "--conclusion", "Raw AutoencoderKL GroupNorm caused 0.42 cross-region bleed.",
            env=self.pi_env,
        )
        self.assertEqual(r_ev1.returncode, 0, r_ev1.stderr)

        # Append-only second evidence (does NOT overwrite EV-0001)
        r_ev2 = run_cli(
            "research", "add-evidence", "--project", str(self.project),
            "--actor", "dragon", "--exp-id", "exp_r2_bleed_probe", "--idea-id", "idea_dir2",
            "--outcome", "anomaly", "--confidence", "medium",
            "--commit", "abc123def",
            "--conclusion", "Even zero Jacobian yields 90% 2AFC leakage under correlated priors.",
            env=self.pi_env,
        )
        self.assertEqual(r_ev2.returncode, 0, r_ev2.stderr)
        ev_files = list((self.project / ".synapse" / "research" / "evidence").glob("EV-*.json"))
        self.assertEqual(len(ev_files), 2)

        # Formal Idea v1 was NEVER mutated by State Updates!
        self.assertEqual(file_sha256(v1_file), v1_sha_before)
        self.assertEqual(load_idea_version(self.project, "idea_dir2")["version"], 1)

        # @cat creates 2 Candidate Proposals (multi-candidate), @dragon reviews PROP-0001
        r_p1 = run_cli(
            "research", "propose", "--project", str(self.project),
            "--actor", "cat", "--id", "idea_dir2", "--type", "pivot",
            "--motivation", "Switch to S-CPABE-Diff hierarchical image complements to eliminate R-B.",
            "--candidate-hypothesis", "Prefix-stratified CP-ABE AEAD complements + stock U-Net bounds G1.",
            "--support", "EV-0001", "--conflict", "EV-0002",
            "--alt", "Option A: Pixel/wavelet complements; Option B: Hybrid learned detail head",
            "--question", "Whether CSW-Off pure semantic control already suffices without Tardos embedding?",
            "--submit",
            env=self.pi_env,
        )
        self.assertEqual(r_p1.returncode, 0, r_p1.stderr)
        p1_id = json.loads(r_p1.stdout)["proposal"]["proposal_id"]

        r_p2 = run_cli(
            "research", "propose", "--project", str(self.project),
            "--actor", "cat", "--id", "idea_dir2", "--type", "refine",
            "--motivation", "Alternative: keep latent-only R2 without CP-ABE.",
            "--candidate-hypothesis", "Pure latent adversarial disentanglement suffices.",
            "--submit",
            env=self.pi_env,
        )
        self.assertEqual(r_p2.returncode, 0, r_p2.stderr)
        p2_id = json.loads(r_p2.stdout)["proposal"]["proposal_id"]

        r_rev = run_cli(
            "research", "review-proposal", "--project", str(self.project),
            "--actor", "dragon", "--prop-id", p1_id,
            "--stance", "red_team",
            "--assessment", "REVISE: adopt pixel complements as CSW-Off T0 baseline first; public nonce cannot hide Gaussian noise.",
            "--counterexample", "Known L XOR R leakage pair if slots overlap without prefix closure.",
            "--mde", "Compare pixel-complement vs multi-PNG snapshots at 8/16/32 KiB budgets.",
            env=self.pi_env,
        )
        self.assertEqual(r_rev.returncode, 0, r_rev.stderr)

        # PI rejects PROP-0002 cleanly without creating v2 yet -> I_1 stays intact!
        r_rej = run_cli(
            "research", "resolve-proposals", "--project", str(self.project),
            "--actor", "pi", "--id", "idea_dir2", "--reject-prop", p2_id,
            "--note", "Latent-only branch lacks compartmental AEAD proof; rejecting P2 while shaping v2.",
            "--confirm", "KEEP idea_dir2 v1",
            env=self.pi_env,
        )
        self.assertEqual(r_rej.returncode, 0, r_rej.stderr)
        self.assertEqual(load_idea_version(self.project, "idea_dir2")["version"], 1)

        # PI constructs custom I_2 (partial adoption of PROP-0001 + PI's own hypothesis wording!)
        r_con = run_cli(
            "research", "pi-construct", "--project", str(self.project),
            "--actor", "pi", "--id", "idea_dir2",
            "--title", "S-CPABE-Diff with CSW-Off T0 Baseline",
            "--hypothesis", "Prefix-closed pixel/wavelet CP-ABE+AEAD complements decouple privilege before stock U-Net; CSW tested orthogonally.",
            "--accept-prop", p1_id, "--commit", "abc123def",
            "--note", "Constructed I_2 by adopting prefix pixel-complement from PROP-0001 and isolating CSW as ablation.",
            "--confirm", "CONSTRUCT idea_dir2 v2",
            env=self.pi_env,
        )
        self.assertEqual(r_con.returncode, 0, r_con.stderr)

        # Both v1 (untouched!) and v2 exist and are immutable & verified
        self.assertEqual(file_sha256(v1_file), v1_sha_before)
        v1 = load_idea_version(self.project, "idea_dir2", version=1)
        v2 = load_idea_version(self.project, "idea_dir2", version=2)
        self.assertEqual(v1["title"], "R2 Joint Enc*/Dec-VAE*")
        self.assertEqual(v2["title"], "S-CPABE-Diff with CSW-Off T0 Baseline")
        self.assertEqual(v2["parent_version"], 1)
        self.assertTrue(verify_integrity(self.project)["ok"])

    def test_03_logical_branches_and_mde_decoupled_from_git(self) -> None:
        self._init_seal_and_idea()
        # Propose 2 logical branches without creating any Git worktrees
        for bid, title, hyp in (
            ("br_native_tpe", "Native TPE Baseline", "DRPE thumbnail-preserving encryption with intra-block AC watermark"),
            ("br_cpabe_diff", "S-CPABE-Diff Route", "CP-ABE KEM + prefix pixel complements before U-Net edit"),
        ):
            r_bp = run_cli(
                "research", "branch-propose", "--project", str(self.project),
                "--actor", "cat", "--idea-id", "idea_dir2", "--branch-id", bid,
                "--title", title, "--hypothesis", hyp,
                "--eval", "security_assumptions=strong_ind_cpa", "--eval", "reversibility=high",
                env=self.pi_env,
            )
            self.assertEqual(r_bp.returncode, 0, r_bp.stderr)

        # @cat & @dragon CANNOT select or prune branches!
        for bad_actor in ("cat", "dragon"):
            r_fail = run_cli(
                "research", "branch-decide", "--project", str(self.project),
                "--actor", bad_actor, "--branch-id", "br_cpabe_diff", "--decision", "SELECT",
                "--confirm", "DECIDE br_cpabe_diff SELECT",
                env=self.pi_env,
            )
            self.assertEqual(r_fail.returncode, 2)

        # PI selects EXPERIMENT (MDE) first -> Fish records evidence -> PI SELECTs cpabe & KEEP-ALIVEs native_tpe
        r_mde = run_cli(
            "research", "branch-decide", "--project", str(self.project),
            "--actor", "pi", "--branch-id", "br_cpabe_diff", "--decision", "EXPERIMENT",
            "--mde-exp", "mde_tpe_vs_cpabe",
            "--note", "Run MDE comparing byte overhead & silhouette bleed first.",
            "--confirm", "DECIDE br_cpabe_diff EXPERIMENT",
            env=self.pi_env,
        )
        self.assertEqual(r_mde.returncode, 0, r_mde.stderr)

        r_sel = run_cli(
            "research", "branch-decide", "--project", str(self.project),
            "--actor", "pi", "--branch-id", "br_cpabe_diff", "--decision", "SELECT",
            "--git-branch", "feat/fish-exp",
            "--note", "Primary implementation route selected; mapped to feat/fish-exp.",
            "--confirm", "DECIDE br_cpabe_diff SELECT",
            env=self.pi_env,
        )
        self.assertEqual(r_sel.returncode, 0, r_sel.stderr)

        r_keep = run_cli(
            "research", "branch-decide", "--project", str(self.project),
            "--actor", "pi", "--branch-id", "br_native_tpe", "--decision", "KEEP-ALIVE",
            "--reopen", "Revisit if S-CPABE-Diff fails previewless M1 bandwidth constraint.",
            "--note", "Keep alive as lower-bound baseline.",
            "--confirm", "DECIDE br_native_tpe KEEP-ALIVE",
            env=self.pi_env,
        )
        self.assertEqual(r_keep.returncode, 0, r_keep.stderr)

        summary = build_research_summary(self.project, "idea_dir2")
        self.assertEqual(summary["active"]["selected_branches"], ["br_cpabe_diff"])
        self.assertEqual(len(summary["branches"]), 2)

    def test_04_split_merge_tamper_detection_and_git_hook(self) -> None:
        # Init a real temp Git repository so we test install-git-hook & pre-commit end-to-end
        subprocess.run(["git", "-C", str(self.project), "init"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.project), "config", "user.email", "pi@example.com"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.project), "config", "user.name", "PI"], check=True, capture_output=True)

        self._init_seal_and_idea()
        split_spec = self.root / "split.json"
        split_spec.write_text(
            json.dumps({
                "children": [
                    {"idea_id": "idea_csw_off", "title": "CSW-Off Semantics", "core_hypothesis": "Pure CP-ABE access control"},
                    {"idea_id": "idea_csw_on", "title": "CSW-On Attribution", "core_hypothesis": "Post-diffusion Tardos CSW"},
                ]
            }),
            encoding="utf-8",
        )
        r_sp = run_cli(
            "research", "split-idea", "--project", str(self.project),
            "--actor", "pi", "--id", "idea_dir2", "--spec-file", str(split_spec),
            "--confirm", "SPLIT idea_dir2 v1",
            env=self.pi_env,
        )
        self.assertEqual(r_sp.returncode, 0, r_sp.stderr)

        r_mg = run_cli(
            "research", "merge-ideas", "--project", str(self.project),
            "--actor", "pi", "--source-id", "idea_csw_off", "--source-id", "idea_csw_on",
            "--target-id", "idea_unified", "--title", "Unified S-CPABE-Diff",
            "--problem", "Unified access control + attribution", "--hypothesis", "Combined pipeline",
            "--confirm", "MERGE idea_unified",
            env=self.pi_env,
        )
        self.assertEqual(r_mg.returncode, 0, r_mg.stderr)

        # Install pre-commit hook & verify clean git commit passes!
        r_hk = run_cli("research", "install-git-hook", "--project", str(self.project), env=self.pi_env)
        self.assertEqual(r_hk.returncode, 0, r_hk.stderr)
        subprocess.run(["git", "-C", str(self.project), "add", ".synapse"], check=True, capture_output=True)
        cm_ok = subprocess.run(["git", "-C", str(self.project), "commit", "-m", "research: record I_1 split and merge"], capture_output=True, text=True)
        self.assertEqual(cm_ok.returncode, 0, cm_ok.stderr)

        # Now tamper directly with immutable v001.json on disk -> MUST trigger integrity failure & block T2 FSM & git commit!
        v1_p = self.project / ".synapse" / "research" / "ideas" / "idea_dir2" / "versions" / "v001.json"
        os.chmod(v1_p, stat.S_IWRITE | stat.S_IREAD)
        v1_p.write_text(v1_p.read_text(encoding="utf-8") + " ", encoding="utf-8")

        r_vi = run_cli("research", "verify-integrity", "--project", str(self.project), env=self.pi_env)
        self.assertEqual(r_vi.returncode, 2)
        self.assertIn("TAMPER DETECTED", r_vi.stdout)

        # T2 gate in fsm.py is also blocked by tampered research integrity!
        spec_tpl = (V2_ROOT / "templates" / "synapse" / "docs" / "spec_template.md").read_text(encoding="utf-8")
        spec_f = self.project / ".synapse" / "specs" / "t2_test.md"
        spec_f.parent.mkdir(parents=True, exist_ok=True)
        spec_f.write_text(spec_tpl, encoding="utf-8")
        run_cli("gate-approve", "--project", str(self.project), "--exp", "exp_tamper", "--note", "test", env=self.pi_env)
        r_t2 = run_cli(
            "post", "--project", str(self.project), "--from", "cat", "--to", "fish",
            "--kind", "SPEC_DISPATCH", "--tier", "T2", "--exp", "exp_tamper",
            "--summary", "blocked due to tampered research state", "--ref", str(spec_f),
            env=self.pi_env,
        )
        self.assertEqual(r_t2.returncode, 2)
        self.assertIn("Research Integrity violation", r_t2.stderr)

        # Git commit pre-commit hook also blocks tampered commit!
        subprocess.run(["git", "-C", str(self.project), "add", str(v1_p)], check=True, capture_output=True)
        cm_bad = subprocess.run(["git", "-C", str(self.project), "commit", "-m", "tamper"], capture_output=True, text=True)
        self.assertNotEqual(cm_bad.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
