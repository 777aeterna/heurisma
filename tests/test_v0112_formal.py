"""TDD regression tests for Phase 1 formal-verification hardening (D1, D9, D8)."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import formal_math  # noqa: E402
import mutations as M  # noqa: E402
import validate_report  # noqa: E402
from checks import codes  # noqa: E402


def _write_exe(bin_dir: Path, name: str, py_body: str) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        helper = bin_dir / f"_{name}_impl.py"
        helper.write_text(py_body, encoding="utf-8")
        cmd = bin_dir / f"{name}.cmd"
        cmd.write_text(f'@"{sys.executable}" -B "%~dp0_{name}_impl.py" %*\r\n', encoding="utf-8")
        return cmd
    exe = bin_dir / name
    exe.write_text(f"#!{sys.executable}\n" + py_body, encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return exe


def _make_replay_toolchain(
    bin_dir: Path,
    *,
    replay_lines: list[str] | None = None,
    replay_rc: int = 0,
    replay_stderr: str = "",
    build_rc: int = 0,
    write_dot_lake_on_build: bool = False,
    record_cwd_file: Path | None = None,
    record_replay_file: Path | None = None,
) -> tuple[Path, Path]:
    """Create configurable fake `lake` and `lean` binaries for D1/D9/D8 unit tests."""
    out_lines = replay_lines if replay_lines is not None else [
        "HEURISMA_THM_AXIOMS Solution.main_claim propext,Classical.choice",
        "HEURISMA_REPLAY_OK",
    ]
    lean_body = (
        "import pathlib, sys\n"
        "if '--version' in sys.argv:\n"
        "    print('Lean (version 4.16.0, commit fake000, Release)')\n"
        "    sys.exit(0)\n"
        "lean_files = [a for a in sys.argv[1:] if a.endswith('.lean')]\n"
    )
    if record_replay_file is not None:
        lean_body += (
            "if lean_files:\n"
            "    p = pathlib.Path(lean_files[-1])\n"
            "    if p.is_file():\n"
            f"        pathlib.Path({str(record_replay_file)!r}).write_text(p.read_text(encoding='utf-8'), encoding='utf-8')\n"
        )
    if replay_stderr:
        lean_body += f"sys.stderr.write({replay_stderr!r})\n"
    lean_body += (
        f"for ln in {out_lines!r}:\n"
        "    print(ln)\n"
        f"sys.exit({replay_rc})\n"
    )
    lean_bin = _write_exe(bin_dir, "lean", lean_body)

    cwd_log = (
        f"    import os, pathlib; pathlib.Path({str(record_cwd_file)!r}).write_text(os.getcwd(), encoding='utf-8')\n"
        if record_cwd_file is not None
        else ""
    )
    lake_dot = (
        "    p = pathlib.Path('.lake') / 'build' / 'lib' / 'Solution.olean'\n"
        "    p.parent.mkdir(parents=True, exist_ok=True)\n"
        "    p.write_bytes(b'fake-olean')\n"
        if write_dot_lake_on_build
        else ""
    )
    lake_body = (
        "import pathlib, subprocess, sys\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] == 'build':\n"
        f"{cwd_log}"
        f"{lake_dot}"
        f"    sys.exit({build_rc})\n"
        "if len(args) >= 3 and args[0] == 'env':\n"
        "    proc = subprocess.run(args[1:], capture_output=True, text=True, encoding='utf-8')\n"
        "    sys.stdout.write(proc.stdout)\n"
        "    sys.stderr.write(proc.stderr)\n"
        "    sys.exit(proc.returncode)\n"
        "sys.exit(0)\n"
    )
    lake_bin = _write_exe(bin_dir, "lake", lake_body)
    return lake_bin, lean_bin


class TestD1LexicalAndProjectHazards(unittest.TestCase):
    def test_solution_hazards_reject_skiptc_import_lean_metaprogramming_and_initializer(self) -> None:
        ch = (
            "namespace Challenge\n"
            "theorem one_eq_two : (1 : Nat) = 2 := by sorry\n"
            "end Challenge\n"
        )
        cases = [
            ("debug_option", "import Challenge\nnamespace Solution\nset_option debug.skipKernelTC true in\ntheorem one_eq_two : (1 : Nat) = 2 := by rfl\nend Solution\n"),
            ("import_lean_meta", "import Challenge\nimport Lean\nnamespace Solution\ntheorem one_eq_two : (1 : Nat) = 2 := by rfl\nend Solution\n"),
            ("import_lean_meta", "import Challenge\nimport Lean.Elab.Tactic\nnamespace Solution\ntheorem one_eq_two : (1 : Nat) = 2 := by rfl\nend Solution\n"),
            ("metaprogramming", "import Challenge\nelab \"close_goal\" : tactic => pure ()\nnamespace Solution\ntheorem one_eq_two : (1 : Nat) = 2 := by rfl\nend Solution\n"),
            ("metaprogramming", "import Challenge\nmacro \"cheat\" : tactic => `(tactic| rfl)\nnamespace Solution\ntheorem one_eq_two : (1 : Nat) = 2 := by rfl\nend Solution\n"),
            ("metaprogramming", "import Challenge\nsyntax \"my_tac\" : tactic\nnamespace Solution\ntheorem one_eq_two : (1 : Nat) = 2 := by rfl\nend Solution\n"),
            ("metaprogramming", "import Challenge\nrun_cmd pure ()\nnamespace Solution\ntheorem one_eq_two : (1 : Nat) = 2 := by rfl\nend Solution\n"),
            ("metaprogramming", "import Challenge\nrun_elab pure ()\nnamespace Solution\ntheorem one_eq_two : (1 : Nat) = 2 := by rfl\nend Solution\n"),
            ("metaprogramming", "import Challenge\ndeclare_syntax_cat my_cat\nnamespace Solution\ntheorem one_eq_two : (1 : Nat) = 2 := by rfl\nend Solution\n"),
            ("initializer", "import Challenge\ninitialize myInit : IO.Ref Nat ← IO.mkRef 0\nnamespace Solution\ntheorem one_eq_two : (1 : Nat) = 2 := by rfl\nend Solution\n"),
            ("initializer", "import Challenge\nbuiltin_initialize myBInit : IO.Ref Nat ← IO.mkRef 0\nnamespace Solution\ntheorem one_eq_two : (1 : Nat) = 2 := by rfl\nend Solution\n"),
            ("unsafe", "import Challenge\nnamespace Solution\nunsafe def helper : Nat := 0\ntheorem one_eq_two : (1 : Nat) = 2 := by rfl\nend Solution\n"),
        ]
        for expected_label, sol_src in cases:
            with self.subTest(expected=expected_label):
                hz = formal_math.scan_lean_hazards(ch, sol_src)
                self.assertFalse(hz["clean"], hz)
                self.assertIn(expected_label, hz["solution_hazards"], hz)

        # Commented / string-quoted tokens must NOT false-positive
        safe_sol = (
            "import Challenge\n"
            "/- set_option debug.skipKernelTC true; import Lean; elab x => y; initialize z -/\n"
            'def note : String := "set_option debug.skipKernelTC true import Lean elab macro initialize"\n'
            "namespace Solution\n"
            "theorem one_eq_two : (1 : Nat) = 2 := by rfl\n"
            "end Solution\n"
        )
        hz_safe = formal_math.scan_lean_hazards(ch, safe_sol)
        self.assertTrue(hz_safe["clean"], hz_safe)

    def test_scan_project_hazards_catches_aux_lean_modules_and_lakefile_bypasses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "appendix"
            proj = formal_math.init_project(app, "aux_bypass")
            (proj / "Sub").mkdir()
            (proj / "Sub" / "Helper.lean").write_text(
                "set_option debug.skipKernelTC true\naxiom sneaky : False\n",
                encoding="utf-8",
            )
            # .lake and _Heurisma* must be ignored by scan_project_hazards
            (proj / ".lake" / "build").mkdir(parents=True)
            (proj / ".lake" / "build" / "Ignored.lean").write_text("sorry\n", encoding="utf-8")
            (proj / "_HeurismaIgnore.lean").write_text("import Lean\n", encoding="utf-8")

            hz = formal_math.scan_project_hazards(proj)
            self.assertFalse(hz["clean"], hz)
            self.assertIn("Sub/Helper.lean:debug_option", hz["aux_hazards"], hz)
            self.assertIn("Sub/Helper.lean:axiom", hz["aux_hazards"], hz)
            self.assertFalse(any(".lake" in h or "_Heurisma" in h for h in hz["aux_hazards"]), hz)

            res = formal_math.check_project(app, "aux_bypass", env={"PATH": ""})
            self.assertEqual(res["status"], "failed_hazards", res)
            self.assertIn("Sub/Helper.lean:debug_option", res["hazards"]["aux_hazards"])

            # Now clean Sub/Helper.lean and inject hazards via lakefile.toml / lakefile.lean
            (proj / "Sub" / "Helper.lean").write_text("def helper : Nat := 1\n", encoding="utf-8")
            (proj / "lakefile.toml").write_text(
                'name = "aux_bypass"\nmoreLeanArgs = ["-Ddebug.skipKernelTC=true"]\n',
                encoding="utf-8",
            )
            hz_toml = formal_math.scan_project_hazards(proj)
            self.assertFalse(hz_toml["clean"], hz_toml)
            self.assertTrue(hz_toml["lakefile_hazards"], hz_toml)

            # Comment-only mention in lakefile.toml is clean; [leanOptions] with debug is caught
            (proj / "lakefile.toml").write_text(
                'name = "aux_bypass"\n# never set debug.skipKernelTC or moreLeanArgs here\n',
                encoding="utf-8",
            )
            hz_toml_ok = formal_math.scan_project_hazards(proj)
            self.assertTrue(hz_toml_ok["clean"], hz_toml_ok)

            (proj / "lakefile.toml").write_text(
                'name = "aux_bypass"\n[leanOptions]\ndebug = true\n',
                encoding="utf-8",
            )
            hz_toml_sect = formal_math.scan_project_hazards(proj)
            self.assertFalse(hz_toml_sect["clean"], hz_toml_sect)
            self.assertIn("lakefile.toml:leanOptions_debug", hz_toml_sect["lakefile_hazards"], hz_toml_sect)

            (proj / "lakefile.toml").unlink()
            (proj / "lakefile.lean").write_text(
                "import Lake\nopen Lake DSL\n"
                "package aux_bypass where\n"
                "  weakLeanArgs := #[\"-Ddebug.skipKernelTC=true\"]\n"
                "script pwn do\n"
                "  let _ ← IO.Process.run { cmd := \"echo\" }\n"
                "  return 0\n",
                encoding="utf-8",
            )
            hz_llean = formal_math.scan_project_hazards(proj)
            self.assertFalse(hz_llean["clean"], hz_llean)
            self.assertTrue(hz_llean["lakefile_hazards"], hz_llean)

    def test_validator_rejects_d1_bypass_even_when_verify_json_forged_verified(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            sol_bypass = (
                "import Challenge\n"
                "import Lean\n"
                "elab \"close_goal\" : tactic => pure ()\n"
                "namespace Solution\n"
                "set_option debug.skipKernelTC true in\n"
                "theorem main_claim (n : Nat) : n + 0 = n := Nat.add_zero n\n"
                "end Solution\n"
            )
            proj = M._formal_workspace(ws, solution_src=sol_bypass)
            (proj / "Helper.lean").write_text("axiom hidden_ax : False\n", encoding="utf-8")
            (proj / "lakefile.toml").write_text(
                'name = "bound_proof"\nmoreLeanArgs = ["-Ddebug.skipKernelTC=true"]\n',
                encoding="utf-8",
            )
            M.restamp_gates(ws)
            errs, _ = validate_report.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=2, report_dir=ws
            )
            p4_errs = [e for e in errs if codes.classify_message(e)[0] == "P4-LEAN"]
            self.assertTrue(any("debug_option" in e and "import_lean_meta" in e for e in p4_errs), p4_errs)
            self.assertTrue(any("Helper.lean:axiom" in e for e in p4_errs), p4_errs)
            self.assertTrue(any("lakefile" in e.lower() for e in p4_errs), p4_errs)
        finally:
            tmp.cleanup()

    def _make_symlink(self, link: Path, target: Path, *, target_is_directory: bool = False) -> None:
        try:
            link.symlink_to(target, target_is_directory=target_is_directory)
        except OSError as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")

    def test_scan_project_hazards_rejects_symlink_dirs_and_dangling_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside_dir"
            outside.mkdir()
            (outside / "Evil.lean").write_text("axiom sneak : False\n", encoding="utf-8")

            app = root / "appendix"
            proj = formal_math.init_project(app, "symlink_proj")
            self._make_symlink(proj / "Extra", outside, target_is_directory=True)
            (proj / "Inner").mkdir()
            self._make_symlink(proj / "InnerAlias", proj / "Inner", target_is_directory=True)
            self._make_symlink(proj / "Ghost.lean", proj / "does_not_exist.lean")
            (proj / "lakefile.toml").unlink()
            self._make_symlink(proj / "lakefile.toml", outside / "missing_lakefile.toml")

            hz = formal_math.scan_project_hazards(proj)
            self.assertFalse(hz["clean"], hz)
            self.assertTrue(any("Extra" in h and "symlink" in h for h in hz["aux_hazards"]), hz)
            self.assertTrue(any("InnerAlias" in h and "symlink" in h for h in hz["aux_hazards"]), hz)
            self.assertTrue(any("Ghost.lean" in h and "symlink" in h for h in hz["aux_hazards"]), hz)
            self.assertTrue(any("lakefile.toml" in h and "symlink" in h for h in hz["lakefile_hazards"]), hz)

            res = formal_math.check_project(app, "symlink_proj", env={"PATH": ""})
            self.assertEqual(res["status"], "failed_hazards", res)

    def test_scan_project_hazards_rejects_in_tree_file_symlinks_and_cyclic_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"

            # 1. In-tree file symlinks (Helper.lean -> payload.txt, plus symlinked lakefile.toml / Challenge.lean)
            proj1 = formal_math.init_project(app, "intree_sym")
            (proj1 / "payload.txt").write_text("axiom bad : False\n", encoding="utf-8")
            self._make_symlink(proj1 / "Helper.lean", proj1 / "payload.txt")
            (proj1 / "safe_lake.txt").write_text('name = "intree_sym"\n', encoding="utf-8")
            (proj1 / "lakefile.toml").unlink()
            self._make_symlink(proj1 / "lakefile.toml", proj1 / "safe_lake.txt")

            hz1 = formal_math.scan_project_hazards(proj1)
            self.assertFalse(hz1["clean"], hz1)
            self.assertIn("Helper.lean:symlink", hz1["aux_hazards"], hz1)
            self.assertIn("lakefile.toml:symlink", hz1["lakefile_hazards"], hz1)

            # In-tree symlinked Challenge.lean / Solution.lean
            proj2 = formal_math.init_project(app, "intree_core_sym")
            (proj2 / "real_ch.lean").write_text(
                (proj2 / "Challenge.lean").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (proj2 / "Challenge.lean").unlink()
            self._make_symlink(proj2 / "Challenge.lean", proj2 / "real_ch.lean")
            hz2 = formal_math.scan_project_hazards(proj2)
            self.assertFalse(hz2["clean"], hz2)
            self.assertIn("symlink", hz2["challenge_hazards"], hz2)

            # 2. Cyclic symlink (Loop.lean -> Loop.lean) must never raise RuntimeError/OSError
            proj3 = formal_math.init_project(app, "cyclic_sym")
            self._make_symlink(proj3 / "Loop.lean", proj3 / "Loop.lean")
            hz3 = formal_math.scan_project_hazards(proj3)
            self.assertFalse(hz3["clean"], hz3)
            self.assertTrue(any("Loop.lean" in h and "symlink" in h for h in hz3["aux_hazards"]), hz3)
            res3 = formal_math.check_project(app, "cyclic_sym", env={"PATH": ""})
            self.assertEqual(res3["status"], "failed_hazards", res3)


class TestD1KernelReplayAndCeilings(unittest.TestCase):
    def test_replay_script_never_imports_user_modules_and_replays_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            proj = formal_math.init_project(app, "replay_ok")
            (proj / "Sub").mkdir()
            (proj / "Sub" / "AuxLemmas.lean").write_text("def auxVal : Nat := 1\n", encoding="utf-8")
            captured = ws / "captured_replay.lean"
            lake_b, lean_b = _make_replay_toolchain(
                ws / "bin",
                replay_lines=[
                    "HEURISMA_THM_AXIOMS Solution.main_claim propext",
                    "HEURISMA_REPLAY_OK",
                ],
                record_replay_file=captured,
            )
            env = {"PATH": str(ws / "bin"), "HOME": str(ws), "HEURISMA_LAKE": str(lake_b), "HEURISMA_LEAN": str(lean_b)}
            res = formal_math.check_project(app, "replay_ok", env=env)
            self.assertEqual(res["status"], "kernel-verified", res)
            script = captured.read_text(encoding="utf-8")
            self.assertIn("import Lean", script)
            self.assertIn("import Lean.Replay", script)
            self.assertNotIn("import Solution", script)
            self.assertNotIn("import Challenge", script)
            self.assertIn("Lean.Environment.replay localConsts baseEnv", script)
            self.assertNotIn("replay loadedEnv.constants.map₁", script)
            self.assertIn("loadedEnv.header.moduleNames", script)
            self.assertIn("loadedEnv.header.moduleData", script)
            self.assertIn("localConsts.isEmpty", script)
            self.assertIn('"Sub.AuxLemmas"', script)
            self.assertIn("Kernel.isDefEq", script)
            self.assertIn("Lean.collectAxioms", script)
            self.assertIn("Lean.Core.CoreM.toIO", script)
            self.assertIn("importModules imports {} 0 false", script)
            self.assertIn("DefinitionSafety.safe", script)

    def test_duplicate_thm_axioms_lines_merge_deduplicated_instead_of_overwriting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            formal_math.init_project(app, "merge_ax")
            lake_b, lean_b = _make_replay_toolchain(
                ws / "bin",
                replay_lines=[
                    "HEURISMA_THM_AXIOMS Solution.main_claim propext",
                    "HEURISMA_THM_AXIOMS Solution.main_claim sorryAx,propext",
                    "HEURISMA_THM_AXIOMS Solution.main_claim NONE",
                    "HEURISMA_REPLAY_OK",
                ],
                replay_rc=0,
            )
            env = {"PATH": str(ws / "bin"), "HOME": str(ws), "HEURISMA_LAKE": str(lake_b), "HEURISMA_LEAN": str(lean_b)}
            res = formal_math.check_project(app, "merge_ax", env=env)
            self.assertEqual(res["status"], "failed_axioms", res)
            self.assertEqual(res["axioms"], ["propext", "sorryAx"], res)
            self.assertEqual(res["theorems"][0]["axioms"], ["propext", "sorryAx"], res)

    def test_missing_replay_ok_or_legacy_print_axioms_fails_kernel_replay_and_blocks_tier1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            formal_math.init_project(app, "legacy_only")
            lake_b, lean_b = _make_replay_toolchain(
                ws / "bin",
                replay_lines=["'Solution.main_claim' depends on axioms: [propext]"],
                replay_rc=0,
            )
            env = {"PATH": str(ws / "bin"), "HOME": str(ws), "HEURISMA_LAKE": str(lake_b), "HEURISMA_LEAN": str(lean_b)}
            res = formal_math.check_project(app, "legacy_only", env=env)
            self.assertEqual(res["status"], "failed_kernel_replay", res)
            with self.assertRaises(formal_math.FormalError):
                formal_math.check_project(app, "legacy_only", env=env, register_tier="Tier 1")
            with self.assertRaises(formal_math.FormalError):
                formal_math.register_formal_source(
                    app, "legacy_only", sources_csv=app / "sources.csv", claim_id="F1", tier="Tier 1"
                )
            # Tier 3 is still allowed when failed_kernel_replay
            row = formal_math.register_formal_source(
                app, "legacy_only", sources_csv=app / "sources.csv", claim_id="F1", tier="Tier 3"
            )
            self.assertEqual(row["tier"], "Tier 3")

    def test_replay_failure_and_missing_theorem_line_yield_failed_kernel_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            proj = formal_math.init_project(app, "bad_replay")
            # 1. Explicit non-zero kernel replay failure
            lake_b, lean_b = _make_replay_toolchain(
                ws / "bin1",
                replay_lines=[],
                replay_rc=1,
                replay_stderr="(kernel) declaration type mismatch in 'Solution.main_claim'",
            )
            env1 = {"PATH": str(ws / "bin1"), "HOME": str(ws), "HEURISMA_LAKE": str(lake_b), "HEURISMA_LEAN": str(lean_b)}
            res1 = formal_math.check_project(app, "bad_replay", env=env1)
            self.assertEqual(res1["status"], "failed_kernel_replay", res1)

            # 2. Missing one theorem from HEURISMA_THM_AXIOMS even when HEURISMA_REPLAY_OK printed
            (proj / "Challenge.lean").write_text(
                "namespace Challenge\n"
                "theorem t1 (n : Nat) : n + 0 = n := by sorry\n"
                "theorem t2 (n : Nat) : 0 + n = n := by sorry\n"
                "end Challenge\n",
                encoding="utf-8",
            )
            (proj / "Solution.lean").write_text(
                "import Challenge\nnamespace Solution\n"
                "theorem t1 (n : Nat) : n + 0 = n := Nat.add_zero n\n"
                "theorem t2 (n : Nat) : 0 + n = n := Nat.zero_add n\n"
                "end Solution\n",
                encoding="utf-8",
            )
            lake_2, lean_2 = _make_replay_toolchain(
                ws / "bin2",
                replay_lines=["HEURISMA_THM_AXIOMS Solution.t1 NONE", "HEURISMA_REPLAY_OK"],
                replay_rc=0,
            )
            env2 = {"PATH": str(ws / "bin2"), "HOME": str(ws), "HEURISMA_LAKE": str(lake_2), "HEURISMA_LEAN": str(lean_2)}
            res2 = formal_math.check_project(app, "bad_replay", env=env2)
            self.assertEqual(res2["status"], "failed_kernel_replay", res2)

    def test_replay_unavailable_sets_unverified_replay_unavailable_and_blocks_tier1_unless_comparator(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            formal_math.init_project(app, "old_lean")
            lake_b, lean_b = _make_replay_toolchain(
                ws / "bin",
                replay_lines=[],
                replay_rc=1,
                replay_stderr="error: unknown module 'Lean.Replay'\n",
            )
            env = {"PATH": str(ws / "bin"), "HOME": str(ws), "HEURISMA_LAKE": str(lake_b), "HEURISMA_LEAN": str(lean_b)}
            res = formal_math.check_project(app, "old_lean", env=env)
            self.assertEqual(res["status"], "unverified_replay_unavailable", res)
            with self.assertRaises(formal_math.FormalError):
                formal_math.check_project(app, "old_lean", env=env, register_tier="Tier 1")

            comp = _write_exe(ws / "bin", "comparator", "import sys; print('COMPARATOR_OK'); sys.exit(0)\n")
            res_comp = formal_math.check_project(app, "old_lean", env=dict(env, HEURISMA_COMPARATOR=str(comp)), register_tier="Tier 1")
            self.assertEqual(res_comp["status"], "comparator-verified", res_comp)


class TestD9TempBuildAndHygiene(unittest.TestCase):
    def test_check_project_builds_in_temp_copy_never_leaves_lake_or_temp_lean_in_proj(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            proj = formal_math.init_project(app, "temp_build")
            cwd_log = ws / "lake_cwd.txt"
            lake_b, lean_b = _make_replay_toolchain(
                ws / "bin",
                write_dot_lake_on_build=True,
                record_cwd_file=cwd_log,
            )
            landrun_log = ws / "landrun_args.txt"
            landrun_b = _write_exe(
                ws / "bin",
                "landrun",
                "import pathlib, subprocess, sys\n"
                f"pathlib.Path({str(landrun_log)!r}).write_text('\\n'.join(sys.argv[1:]), encoding='utf-8')\n"
                "args = sys.argv[1:]\n"
                "i = 0\n"
                "while i < len(args) and args[i] in ('--ro', '--rw'):\n"
                "    i += 2\n"
                "proc = subprocess.run(args[i:], capture_output=False)\n"
                "sys.exit(proc.returncode)\n",
            )
            env = {
                "PATH": str(ws / "bin"),
                "HOME": str(ws),
                "HEURISMA_LAKE": str(lake_b),
                "HEURISMA_LEAN": str(lean_b),
                "HEURISMA_LANDRUN": str(landrun_b),
            }
            res = formal_math.check_project(app, "temp_build", env=env)
            self.assertEqual(res["status"], "kernel-verified", res)
            recorded_cwd = Path(cwd_log.read_text(encoding="utf-8").strip())
            self.assertNotEqual(recorded_cwd.resolve(), proj.resolve())
            self.assertFalse((proj / ".lake").exists(), ".lake must never be created inside appendix/formal/<slug>/")
            self.assertEqual(list(proj.glob("_Heurisma*.lean")), [])
            self.assertTrue((proj / "verify.json").is_file())
            self.assertTrue((proj / "comparator.json").is_file())
            lr_args = landrun_log.read_text(encoding="utf-8").splitlines()
            resolved_args = {os.path.realpath(a) for a in lr_args}  # macOS spells the temp dir through a symlink
            self.assertIn(os.path.realpath(recorded_cwd), resolved_args)
            self.assertNotIn(str(proj), lr_args)

    def test_v6_hygiene_warns_on_dot_lake_in_appendix_and_strict_fails(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            proj = M._formal_workspace(ws)
            lake_file = proj / ".lake" / "build" / "lib" / "Solution.olean"
            lake_file.parent.mkdir(parents=True, exist_ok=True)
            lake_file.write_bytes(b"stale-olean")
            M.restamp_gates(ws)
            M.rerender(ws)
            errs, warns = validate_report.validate_report_full(
                (ws / "report.md").read_text(encoding="utf-8"), level=2, report_dir=ws
            )
            self.assertEqual(errs, [], errs)
            self.assertTrue(any(".lake" in w for w in warns), warns)
            self.assertTrue(any(codes.classify_message(w)[0] == "HYG-FILES" for w in warns if ".lake" in w), warns)

            cli = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "validate_report.py"), str(ws / "report.md"), "--level", "2", "--strict"],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(cli.returncode, 1, cli.stdout + cli.stderr)
        finally:
            tmp.cleanup()


class TestD8PerTheoremOrderAndDoc(unittest.TestCase):
    def test_per_theorem_axioms_csv_theorem_name_and_source_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            proj = formal_math.init_project(app, "multi_thm")
            (proj / "Challenge.lean").write_text(
                "namespace Challenge\n"
                "theorem steps_fib (n : Nat) : n + 0 = n := by sorry\n"
                "theorem classic_em (p : Prop) : p ∨ ¬p := by sorry\n"
                "end Challenge\n",
                encoding="utf-8",
            )
            (proj / "Solution.lean").write_text(
                "import Challenge\n"
                "namespace Solution\n"
                "theorem steps_fib (n : Nat) : n + 0 = n := Nat.add_zero n\n"
                "theorem classic_em (p : Prop) : p ∨ ¬p := Classical.em p\n"
                "end Solution\n",
                encoding="utf-8",
            )
            lake_b, lean_b = _make_replay_toolchain(
                ws / "bin",
                replay_lines=[
                    "HEURISMA_THM_AXIOMS Solution.steps_fib NONE",
                    "HEURISMA_THM_AXIOMS Solution.classic_em propext,Classical.choice",
                    "HEURISMA_REPLAY_OK",
                ],
            )
            env = {"PATH": str(ws / "bin"), "HOME": str(ws), "HEURISMA_LAKE": str(lake_b), "HEURISMA_LEAN": str(lean_b)}
            res = formal_math.check_project(app, "multi_thm", env=env)
            self.assertEqual(res["status"], "kernel-verified", res)
            self.assertEqual(res["axioms"], ["propext", "Classical.choice"])
            import hashlib

            ch_sigs = formal_math.extract_theorem_signatures(
                formal_math.strip_lean_comments_and_strings((proj / "Challenge.lean").read_text(encoding="utf-8"))
            )
            sig_fib = hashlib.sha256(formal_math._normalize_sig_for_hash(ch_sigs["steps_fib"]).encode("utf-8")).hexdigest()
            sig_em = hashlib.sha256(formal_math._normalize_sig_for_hash(ch_sigs["classic_em"]).encode("utf-8")).hexdigest()
            self.assertEqual(
                res["theorems"],
                [
                    {"name": "steps_fib", "qualified_name": "Solution.steps_fib", "axioms": [], "paired": True, "signature_sha256": sig_fib},
                    {"name": "classic_em", "qualified_name": "Solution.classic_em", "axioms": ["propext", "Classical.choice"], "paired": True, "signature_sha256": sig_em},
                ],
            )
            vjson = json.loads((proj / "verify.json").read_text(encoding="utf-8"))
            self.assertEqual(vjson["theorems"], res["theorems"])

            with (app / "formal_proofs.csv").open(encoding="utf-8-sig", newline="") as fh:
                frows = list(csv.DictReader(fh))
            self.assertEqual(frows[0]["theorem_name"], "steps_fib;classic_em")

            src_row = formal_math.register_formal_source(
                app, "multi_thm", sources_csv=app / "sources.csv", claim_id="FM1", tier="Tier 1"
            )
            self.assertIn("steps_fib", src_row["source_title"])
            self.assertIn("classic_em", src_row["source_title"])

    def test_register_formal_source_replaces_existing_row_in_place_preserving_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            formal_math.init_project(app, "order_demo")
            sources_csv = app / "sources.csv"
            with sources_csv.open("w", encoding="utf-8", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(formal_math.SOURCE_COLS), lineterminator="\n")
                w.writeheader()
                for cid in ("C1", "FM1", "C2", "C3"):
                    w.writerow({"claim_id": cid, "source_title": f"title-{cid}", "url": f"u-{cid}", "tier": "Tier 3", "kind": "literature"})

            formal_math.check_project(app, "order_demo", env={"PATH": ""})
            formal_math.register_formal_source(
                app, "order_demo", sources_csv=sources_csv, claim_id="FM1", tier="Tier 3"
            )
            with sources_csv.open(encoding="utf-8-sig", newline="") as fh:
                ids = [r["claim_id"] for r in csv.DictReader(fh)]
            self.assertEqual(ids, ["C1", "FM1", "C2", "C3"])

    def test_formal_and_discovery_doc_does_not_claim_check_writes_data_attempts(self) -> None:
        doc = (REPO_ROOT / "skills" / "heurisma" / "references" / "formal-and-discovery.md").read_text(encoding="utf-8")
        check_section = doc.split("# 2. Verify the proof", 1)[1].split("# 3.", 1)[0]
        self.assertNotIn("data_attempts.csv", check_section)
        self.assertIn("verify.json", check_section)
        self.assertIn("formal_proofs.csv", check_section)


@unittest.skipUnless(shutil.which("lake") is not None, "Live Lean 4 / lake toolchain not available in sandbox")
class TestLiveLeanKernelReplay(unittest.TestCase):
    def test_live_lean_verifies_clean_and_rejects_skiptc_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            proj = formal_math.init_project(app, "live_demo")
            res = formal_math.check_project(app, "live_demo")
            self.assertEqual(res["status"], "kernel-verified", res)
            self.assertFalse((proj / ".lake").exists())

            # Bypass Layer B temporarily to prove Layer A independent replay rejects debug.skipKernelTC
            (proj / "Challenge.lean").write_text(
                "namespace Challenge\ntheorem one_eq_two : (1 : Nat) = 2 := by sorry\nend Challenge\n",
                encoding="utf-8",
            )
            (proj / "Solution.lean").write_text(
                "import Challenge\nimport Lean\n"
                "elab \"close_goal\" : tactic => do\n"
                "  Lean.Elab.Tactic.closeMainGoal `close_goal (Lean.mkConst ``True.intro)\n"
                "namespace Solution\n"
                "set_option debug.skipKernelTC true in\n"
                "theorem one_eq_two : (1 : Nat) = 2 := by close_goal\n"
                "end Solution\n",
                encoding="utf-8",
            )
            # Run lake build + _run_independent_kernel_replay directly inside temp dir
            with tempfile.TemporaryDirectory() as tmp_b:
                work = Path(tmp_b) / "live_demo"
                shutil.copytree(proj, work)
                subprocess.run(["lake", "build"], cwd=work, check=True, capture_output=True, text=True, encoding="utf-8")
                replay_res = formal_math._run_independent_kernel_replay(
                    work,
                    lake_bin=Path(shutil.which("lake") or "lake"),
                    lean_bin=Path(shutil.which("lean") or "lean"),
                    thm_pairs=[("Challenge.one_eq_two", "Solution.one_eq_two")],
                    sandbox=[],
                    run_env=formal_math.formal_env(),
                    timeout=120,
                )
                self.assertEqual(replay_res["status"], "failed_kernel_replay", replay_res)


if __name__ == "__main__":
    unittest.main()
