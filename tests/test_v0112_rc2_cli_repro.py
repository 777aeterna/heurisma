"""RC2 Phase 4 tests: CLI ergonomics (D7, D8), multi-step reproduce.json (D9), P2-PREREG wording (D16), P1-VERDICT formula indices (D18)."""

from __future__ import annotations

import ast
import csv
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import local_data  # noqa: E402
import mutations as M  # noqa: E402
import validate_report  # noqa: E402
from checks import codes, numeric  # noqa: E402


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


class TestD7OwnComputationDefaults(unittest.TestCase):
    def test_register_and_import_default_selection_and_utc_for_own_computation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            data_dir = app / "data"
            data_dir.mkdir(parents=True)
            src_csv = app / "sources.csv"

            grid = data_dir / "grid.csv"
            grid.write_text("n,val\n1,2\n", encoding="utf-8")
            raw = data_dir / "raw.csv"
            raw.write_text("n,val\n1,3\n", encoding="utf-8")
            ext_comp = root / "sim_ext.csv"
            ext_comp.write_text("n,val\n2,4\n", encoding="utf-8")
            ext_data = root / "user_ext.csv"
            ext_data.write_text("n,val\n2,5\n", encoding="utf-8")

            r_comp = local_data.register_local(
                grid, src_csv, tier="Tier 2", title="Computed grid",
                relative_to=root, kind="own-computation",
            )
            self.assertEqual(r_comp["selection"], "agent-fetched")
            self.assertRegex(r_comp["retrieved_utc"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

            r_data = local_data.register_local(
                raw, src_csv, tier="Tier 3", title="Raw user data",
                relative_to=root, kind="data",
            )
            self.assertEqual(r_data["selection"], "user-curated")
            self.assertEqual(r_data["retrieved_utc"], "unknown")

            # Explicit override on own-computation is respected
            override_file = data_dir / "override.csv"
            override_file.write_text("n,val\n3,6\n", encoding="utf-8")
            r_ovr = local_data.register_local(
                override_file, src_csv, tier="Tier 2", title="Explicit override",
                relative_to=root, kind="own-computation",
                selection="third-party", retrieved_utc="unknown",
            )
            self.assertEqual(r_ovr["selection"], "third-party")
            self.assertEqual(r_ovr["retrieved_utc"], "unknown")

            # import_local also defaults selection='agent-fetched' and UTC retrieved_utc for own-computation
            imp_comp = local_data.import_local(
                ext_comp, data_dir, src_csv, tier="Tier 2", title="Imported computation",
                kind="own-computation",
            )
            self.assertEqual(imp_comp["selection"], "agent-fetched")
            self.assertRegex(imp_comp["retrieved_utc"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

            imp_data = local_data.import_local(
                ext_data, data_dir, src_csv, tier="Tier 3", title="Imported user file",
                kind="data",
            )
            self.assertEqual(imp_data["selection"], "user-curated")
            self.assertEqual(imp_data["retrieved_utc"], "unknown")

    def test_cli_register_and_import_own_computation_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            data_dir = app / "data"
            data_dir.mkdir(parents=True)
            src_csv = app / "sources.csv"
            grid = data_dir / "grid.csv"
            grid.write_text("x,y\n1,2\n", encoding="utf-8")
            ext = root / "sim.csv"
            ext.write_text("x,y\n3,4\n", encoding="utf-8")

            with redirect_stdout(io.StringIO()):
                rc1 = local_data.main([
                    "register", str(grid), "--sources", str(src_csv),
                    "--kind", "own-computation", "--tier", "Tier 2", "--title", "Grid",
                ])
                rc2 = local_data.main([
                    "import", str(ext), "--into", str(data_dir), "--sources", str(src_csv),
                    "--kind", "own-computation", "--tier", "Tier 2", "--title", "Sim",
                ])
            self.assertEqual(rc1, 0)
            self.assertEqual(rc2, 0)
            rows = _read_csv(src_csv)
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertEqual(row["kind"], "own-computation")
                self.assertEqual(row["selection"], "agent-fetched")
                self.assertRegex(row["retrieved_utc"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class TestD8RegisterFromDownloadAndSourcesUpdate(unittest.TestCase):
    def test_register_from_download_populates_url_utc_sha_and_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            data_dir = app / "data" / "sub"
            data_dir.mkdir(parents=True)
            src_csv = app / "sources.csv"
            target = data_dir / "series.csv"
            target.write_text("date,val\n2026-01-01,42\n", encoding="utf-8")
            sha = local_data.sha256_file(target)

            # Write two rows for the same relative path; newest row MUST win
            dl_csv = app / "download_log.csv"
            dl_csv.write_text(
                "file,url,retrieved_utc,bytes,sha256\n"
                f"sub/series.csv,https://api.example.org/v1/old.csv,2026-11-01T00:00:00Z,10,{'0' * 64}\n"
                f"sub/series.csv,https://api.example.org/v2/series.csv,2026-11-20T14:30:00Z,21,{sha}\n",
                encoding="utf-8",
            )

            with redirect_stdout(io.StringIO()):
                rc = local_data.main([
                    "register", str(target),
                    "--sources", str(src_csv),
                    "--tier", "Tier 1",
                    "--title", "Official Series",
                    "--claim", "C1",
                    "--from-download",
                ])
            self.assertEqual(rc, 0)
            rows = _read_csv(src_csv)
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["claim_id"], "C1")
            self.assertEqual(row["url"], "https://api.example.org/v2/series.csv")
            self.assertEqual(row["retrieved_utc"], "2026-11-20T14:30:00Z")
            self.assertEqual(row["sha256"], sha)
            self.assertEqual(row["selection"], "agent-fetched")

            # Explicit --selection override with custom --download-log and SHA fallback match
            renamed = app / "data" / "renamed_copy.csv"
            renamed.write_text("date,val\n2026-01-02,99\n", encoding="utf-8")
            sha2 = local_data.sha256_file(renamed)
            custom_dl = root / "custom_dl.csv"
            custom_dl.write_text(
                "file,url,retrieved_utc,bytes,sha256\n"
                f"original_name.csv,https://data.example.org/mirror.csv,2026-11-21T09:00:00Z,21,{sha2}\n",
                encoding="utf-8",
            )
            with redirect_stdout(io.StringIO()):
                rc2 = local_data.main([
                    "register", str(renamed),
                    "--sources", str(src_csv),
                    "--tier", "Tier 2",
                    "--title", "Third-party mirror",
                    "--claim", "C2",
                    "--selection", "third-party",
                    "--from-download",
                    "--download-log", str(custom_dl),
                ])
            self.assertEqual(rc2, 0)
            rows2 = _read_csv(src_csv)
            self.assertEqual(rows2[1]["url"], "https://data.example.org/mirror.csv")
            self.assertEqual(rows2[1]["selection"], "third-party")
            self.assertEqual(rows2[1]["retrieved_utc"], "2026-11-21T09:00:00Z")
            self.assertEqual(rows2[1]["sha256"], sha2)

    def test_register_from_download_rejects_tampered_or_missing_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            data_dir = app / "data"
            data_dir.mkdir(parents=True)
            src_csv = app / "sources.csv"
            f = data_dir / "series.csv"
            f.write_text("a,b\n1,2\n", encoding="utf-8")
            old_sha = local_data.sha256_file(f)

            dl_csv = app / "download_log.csv"
            dl_csv.write_text(
                "file,url,retrieved_utc,bytes,sha256\n"
                f"series.csv,https://api.example.org/series.csv,2026-11-20T12:00:00Z,8,{old_sha}\n",
                encoding="utf-8",
            )
            # Tamper with on-disk file after download
            f.write_text("a,b\n1,999\n", encoding="utf-8")

            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc = local_data.main([
                    "register", str(f), "--sources", str(src_csv),
                    "--tier", "Tier 1", "--title", "Tampered", "--from-download",
                ])
            self.assertEqual(rc, 1)
            self.assertRegex(err_buf.getvalue().lower(), r"sha-?256|mismatch|changed")
            self.assertFalse(src_csv.exists())

            # Unlogged file must also fail
            unlogged = data_dir / "unknown.csv"
            unlogged.write_text("k\n1\n", encoding="utf-8")
            err_buf2 = io.StringIO()
            with redirect_stderr(err_buf2):
                rc2 = local_data.main([
                    "register", str(unlogged), "--sources", str(src_csv),
                    "--tier", "Tier 1", "--title", "Missing", "--from-download",
                ])
            self.assertEqual(rc2, 1)
            self.assertIn("Error:", err_buf2.getvalue())

    def test_sources_update_in_place_preserves_order_and_refreshes_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            data_dir = app / "data"
            data_dir.mkdir(parents=True)
            src_csv = app / "sources.csv"

            f1 = data_dir / "first.csv"
            f1.write_text("x\n1\n", encoding="utf-8")
            f2 = data_dir / "second.csv"
            f2.write_text("x\n2\n", encoding="utf-8")
            f3 = data_dir / "third.csv"
            f3.write_text("x\n3\n", encoding="utf-8")

            local_data.register_local(f1, src_csv, "Tier 3", "First", claim_id="C1", relative_to=root)
            local_data.register_local(f2, src_csv, "Tier 3", "Second", claim_id="C2", relative_to=root)
            local_data.register_local(f3, src_csv, "Tier 3", "Third", claim_id="C3", relative_to=root)

            # Modify second.csv on disk, then update C2 in-place via CLI
            f2.write_text("x\n222\n", encoding="utf-8")
            new_sha2 = local_data.sha256_file(f2)

            with redirect_stdout(io.StringIO()):
                rc = local_data.main([
                    "sources-update",
                    "--sources", str(src_csv),
                    "--claim", "C2",
                    "--tier", "Tier 2",
                    "--kind", "own-computation",
                    "--selection", "agent-fetched",
                    "--as-of", "2026-11-22",
                    "--retrieved-utc", "2026-11-22T10:00:00Z",
                    "--refresh-sha",
                ])
            self.assertEqual(rc, 0)

            raw_bytes = src_csv.read_bytes()
            self.assertNotIn(b"\r\n", raw_bytes)
            rows = _read_csv(src_csv)
            self.assertEqual([r["claim_id"] for r in rows], ["C1", "C2", "C3"])
            self.assertEqual(rows[1]["tier"], "Tier 2")
            self.assertEqual(rows[1]["kind"], "own-computation")
            self.assertEqual(rows[1]["selection"], "agent-fetched")
            self.assertEqual(rows[1]["data_as_of"], "2026-11-22")
            self.assertEqual(rows[1]["retrieved_utc"], "2026-11-22T10:00:00Z")
            self.assertEqual(rows[1]["sha256"], new_sha2)
            self.assertIn(new_sha2, rows[1]["source_title"])

            # Invalid tier / kind / selection / missing claim_id raise ValueError
            with self.assertRaises(ValueError):
                local_data.update_source_row(src_csv, "C2", tier="Tier 9")
            with self.assertRaises(ValueError):
                local_data.update_source_row(src_csv, "C2", kind="bogus")
            with self.assertRaises(ValueError):
                local_data.update_source_row(src_csv, "C2", selection="bogus")
            with self.assertRaises(ValueError):
                local_data.update_source_row(src_csv, "NO_SUCH_ID", tier="Tier 2")

            # CLI missing claim exits 1 without traceback
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_bad = local_data.main([
                    "sources-update", "--sources", str(src_csv), "--claim", "NO_SUCH_ID", "--tier", "Tier 1",
                ])
            self.assertEqual(rc_bad, 1)
            self.assertNotIn("Traceback", err_buf.getvalue())

    def test_sources_update_refresh_sha_blocks_relative_traversal_and_handles_padded_headers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outer = Path(tmp)
            outside_file = outer / "outside.txt"
            outside_file.write_text("secret\n", encoding="utf-8")

            root = outer / "report"
            app = root / "appendix"
            data_dir = app / "data"
            data_dir.mkdir(parents=True)
            inside_file = data_dir / "inside.csv"
            inside_file.write_text("a\n1\n", encoding="utf-8")
            src_csv = app / "sources.csv"

            # Hand-edited header with surrounding spaces around column names
            src_csv.write_text(
                " claim_id , source_title , url , tier , accessed_date , data_as_of , kind , sha256 , selection , retrieved_utc \n"
                "C1,Inside file,appendix/data/inside.csv,Tier 3,2026-11-20,,data,,user-curated,unknown\n",
                encoding="utf-8",
            )

            # Updating with relative path traversal MUST raise ValueError (confined to report root)
            with self.assertRaisesRegex(ValueError, r"Cannot refresh SHA-256"):
                local_data.update_source_row(
                    src_csv, "C1", url="../outside.txt", refresh_sha=True, report_dir=root
                )
            with self.assertRaisesRegex(ValueError, r"Cannot refresh SHA-256"):
                local_data.update_source_row(
                    src_csv, "C1", url="file://../outside.txt", refresh_sha=True, report_dir=root
                )
            # Explicit file:/// external URI still works when refreshing SHA
            ext_updated = local_data.update_source_row(
                src_csv, "C1", url=outside_file.resolve().as_uri(), refresh_sha=True, report_dir=root
            )
            self.assertEqual(ext_updated["sha256"], local_data.sha256_file(outside_file))
            # Restore inside path and verify padded header values are preserved on legitimate update
            updated = local_data.update_source_row(
                src_csv, "C1", url="appendix/data/inside.csv", tier="Tier 2", refresh_sha=True, report_dir=root
            )
            self.assertEqual(updated["tier"], "Tier 2")
            self.assertEqual(updated["source_title"], "Inside file")
            self.assertEqual(updated["sha256"], local_data.sha256_file(inside_file))
            saved = _read_csv(src_csv)
            self.assertEqual(saved[0]["source_title"], "Inside file")
            self.assertEqual(saved[0]["url"], "appendix/data/inside.csv")
            self.assertEqual(saved[0]["sha256"], local_data.sha256_file(inside_file))


class TestD9MultiStepReproduceJson(unittest.TestCase):
    def _make_multistep_report(self, root: Path) -> None:
        app = root / "appendix"
        data_dir = app / "data"
        data_dir.mkdir(parents=True)
        (root / "report.md").write_text("# Report\n", encoding="utf-8")
        (app / "generate_data.py").write_text(
            "from pathlib import Path\n"
            "Path('appendix/data/grid.csv').write_text('n,val\\n1,10\\n2,20\\n', encoding='utf-8')\n",
            encoding="utf-8",
        )
        (app / "analysis.py").write_text(
            "import csv, json\n"
            "from pathlib import Path\n"
            "with Path('appendix/data/grid.csv').open(encoding='utf-8', newline='') as fh:\n"
            "    total = sum(int(r['val']) for r in csv.DictReader(fh))\n"
            "Path('appendix/numbers.json').write_text(json.dumps({'total': total}) + '\\n', encoding='utf-8')\n"
            "print(f'total={total}')\n",
            encoding="utf-8",
        )
        (data_dir / "grid.csv").write_text("n,val\n1,10\n2,20\n", encoding="utf-8")
        (app / "numbers.json").write_text('{"total": 30}\n', encoding="utf-8")
        (app / "output.txt").write_text("total=30\n", encoding="utf-8")
        (app / "reproduce.json").write_text(
            json.dumps(
                {
                    "steps": [
                        "python3 -B appendix/generate_data.py",
                        "python3 -B appendix/analysis.py > appendix/output.txt",
                    ],
                    "outputs": ["appendix/data/grid.csv"],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    def test_multistep_happy_path_and_tamper_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_multistep_report(root)
            before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}

            errs = validate_report.reproduce(root, timeout=30)
            self.assertEqual(errs, [], errs)

            # Original files untouched
            after = {p: p.read_bytes() for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
            self.assertEqual(before, after)

            # Tamper declared output appendix/data/grid.csv -> MUST be detected
            (root / "appendix" / "data" / "grid.csv").write_text("n,val\n1,10\n2,999\n", encoding="utf-8")
            tamper_errs = validate_report.reproduce(root, timeout=30)
            self.assertTrue(
                any("appendix/data/grid.csv" in e and "differs" in e for e in tamper_errs),
                tamper_errs,
            )
            self.assertTrue(all(codes.classify_message(e)[0] == "REPRO" for e in tamper_errs), tamper_errs)

            # Restore grid.csv, tamper sealed conjectures_extra.json from a step -> MUST be detected
            (root / "appendix" / "data" / "grid.csv").write_text("n,val\n1,10\n2,20\n", encoding="utf-8")
            (root / "appendix" / "conjectures_extra.json").write_text('{"sealed": true}\n', encoding="utf-8")
            (root / "appendix" / "generate_data.py").write_text(
                "from pathlib import Path\n"
                "Path('appendix/data/grid.csv').write_text('n,val\\n1,10\\n2,20\\n', encoding='utf-8')\n"
                "Path('appendix/conjectures_extra.json').write_text('{\"sealed\": false}\\n', encoding='utf-8')\n",
                encoding="utf-8",
            )
            sealed_errs = validate_report.reproduce(root, timeout=30)
            self.assertTrue(
                any("conjectures_extra.json" in e and "sealed" in e for e in sealed_errs),
                sealed_errs,
            )

    def test_multistep_confinement_refusals_and_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_multistep_report(root)
            repro_json = root / "appendix" / "reproduce.json"

            # 1. Reject -c flag
            repro_json.write_text(
                json.dumps({"steps": ['python3 -c "print(1)" appendix/generate_data.py']}),
                encoding="utf-8",
            )
            errs_c = validate_report.reproduce(root)
            self.assertTrue(errs_c, "Expected -c in reproduce.json step to be rejected")

            # 2. Reject -m flag
            repro_json.write_text(
                json.dumps({"steps": ["python3 -m http.server appendix/generate_data.py"]}),
                encoding="utf-8",
            )
            errs_m = validate_report.reproduce(root)
            self.assertTrue(errs_m, "Expected -m in reproduce.json step to be rejected")

            # 3. Reject script path escaping appendix/
            (root / "outside.py").write_text("print('bad')\n", encoding="utf-8")
            repro_json.write_text(
                json.dumps({"steps": ["python3 -B outside.py"]}),
                encoding="utf-8",
            )
            errs_out = validate_report.reproduce(root)
            self.assertTrue(errs_out, "Expected script outside appendix/ to be rejected")

            # 4. Reject redirect escaping workspace
            repro_json.write_text(
                json.dumps({"steps": ["python3 -B appendix/analysis.py > ../escape.txt"]}),
                encoding="utf-8",
            )
            errs_red = validate_report.reproduce(root)
            self.assertTrue(errs_red, "Expected escaping redirect to be rejected")
            self.assertFalse((root.parent / "escape.txt").exists())

            # 5. Reject symlinked script pointing outside appendix/
            outside_py = root.parent / "evil_gen.py"
            outside_py.write_text("print('evil')\n", encoding="utf-8")
            sym_py = root / "appendix" / "sym_gen.py"
            sym_py.symlink_to(outside_py)
            repro_json.write_text(
                json.dumps({"steps": ["python3 -B appendix/sym_gen.py"]}),
                encoding="utf-8",
            )
            errs_sym = validate_report.reproduce(root)
            self.assertTrue(errs_sym, "Expected symlinked script outside appendix/ to be rejected")
            sym_py.unlink()
            outside_py.unlink()

            # 6. Reject outputs path escaping appendix/
            repro_json.write_text(
                json.dumps({
                    "steps": ["python3 -B appendix/generate_data.py"],
                    "outputs": ["../outside.csv"],
                }),
                encoding="utf-8",
            )
            errs_out_esc = validate_report.reproduce(root)
            self.assertTrue(errs_out_esc, "Expected escaping output path to be rejected")

            # 7. Enforce timeout on a hung pipeline step
            (root / "appendix" / "hang.py").write_text("import time\ntime.sleep(10)\n", encoding="utf-8")
            repro_json.write_text(
                json.dumps({"steps": ["python3 -B appendix/hang.py"]}),
                encoding="utf-8",
            )
            errs_to = validate_report.reproduce(root, timeout=1)
            self.assertTrue(any("timed out" in e for e in errs_to), errs_to)

    def test_multistep_rejects_directory_output_symlinked_manifest_and_midrun_redirect_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outer = Path(tmp)
            root = outer / "report"
            self._make_multistep_report(root)
            repro_json = root / "appendix" / "reproduce.json"

            # 1. Directory in "outputs" must return clean reproduce: error (never crash with IsADirectoryError)
            repro_json.write_text(
                json.dumps({
                    "steps": ["python3 -B appendix/generate_data.py"],
                    "outputs": ["appendix/data"],
                }),
                encoding="utf-8",
            )
            errs_dir = validate_report.reproduce(root)
            self.assertTrue(any("not a directory" in e for e in errs_dir), errs_dir)
            self.assertTrue(all(codes.classify_message(e)[0] == "REPRO" for e in errs_dir), errs_dir)

            # 2. Symlinked appendix/reproduce.json must be rejected cleanly
            outside_manifest = outer / "outside_repro.json"
            outside_manifest.write_text(
                json.dumps({"steps": ["python3 -B appendix/generate_data.py"]}),
                encoding="utf-8",
            )
            repro_json.unlink()
            repro_json.symlink_to(outside_manifest)
            errs_manifest_sym = validate_report.reproduce(root)
            self.assertTrue(any("reproduce.json" in e and "symlink" in e for e in errs_manifest_sym), errs_manifest_sym)
            repro_json.unlink()

            # 3. Step swapping a subsequent step's redirect target for a symlink must be rejected before write
            outside_target = outer / "pwned_redirect.txt"
            outside_target.unlink(missing_ok=True)
            (root / "appendix" / "swap_redir.py").write_text(
                "from pathlib import Path\n"
                "p = Path('appendix/output.txt')\n"
                "p.unlink(missing_ok=True)\n"
                f"p.symlink_to({str(outside_target)!r})\n",
                encoding="utf-8",
            )
            repro_json.write_text(
                json.dumps({
                    "steps": [
                        "python3 -B appendix/swap_redir.py",
                        "python3 -B appendix/analysis.py > appendix/output.txt",
                    ],
                }),
                encoding="utf-8",
            )
            errs_swap = validate_report.reproduce(root)
            self.assertTrue(any("symlink" in e or "escapes" in e for e in errs_swap), errs_swap)
            self.assertFalse(outside_target.exists(), "Redirect wrote through mid-run symlink outside workspace!")

            # 4. Normalized output path (appendix/./output.txt) deduplicates cleanly and diff uses reproduce.json wording
            (root / "appendix" / "output.txt").write_text("tampered\n", encoding="utf-8")
            repro_json.write_text(
                json.dumps({
                    "steps": [
                        "python3 -B appendix/generate_data.py",
                        "python3 -B appendix/analysis.py > appendix/output.txt",
                    ],
                    "outputs": ["appendix/./output.txt"],
                }),
                encoding="utf-8",
            )
            errs_norm = validate_report.reproduce(root)
            self.assertEqual(len(errs_norm), 1, errs_norm)
            self.assertIn("appendix/reproduce.json", errs_norm[0])

    def test_validate_report_has_zero_subprocess_and_readme_still_requires_analysis_py(self) -> None:
        src = (SCRIPTS_DIR / "validate_report.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotEqual(alias.name.split(".")[0], "subprocess")
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotEqual(node.module.split(".")[0], "subprocess")

        # Single-command mode (without reproduce.json) must STILL reject non-analysis.py scripts
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "appendix"
            app.mkdir()
            (app / "other.py").write_text("print('hi')\n", encoding="utf-8")
            errs = validate_report.reproduce(root, command="python3 -B appendix/other.py")
            self.assertTrue(any("analysis.py" in e for e in errs), errs)


class TestD16PreregWarningText(unittest.TestCase):
    def test_p2_prereg_warning_describes_all_accepted_channels_and_catches_m29(self) -> None:
        tmp, ws = M.fresh_workspace()
        try:
            M.m29_data_file_added_after_prereg(ws)
            M.rerender(ws)
            msgs = M.detect(ws)
            prereg_msgs = [m for m in msgs if "parameters.csv" in m and codes.classify_message(m)[0] == "P2-PREREG"]
            self.assertEqual(len(prereg_msgs), 1, msgs)
            msg = prereg_msgs[0]
            self.assertIn("was added after preregistration sealing (appendix/preregistration.json)", msg)
            self.assertIn("appendix/download_log.csv", msg)
            self.assertIn("appendix/intake.md", msg)
            self.assertIn("appendix/sources.csv", msg)
            self.assertIn("agent-fetched", msg)
            self.assertIn("own-computation", msg)
            self.assertIn("Section 3", msg)
        finally:
            tmp.cleanup()


class TestD18VerdictFormulaIndices(unittest.TestCase):
    def test_algebraic_function_indices_excluded_while_stats_and_m07_remain_counted(self) -> None:
        verdict = "The recurrence F(n+2) equals {{num:k}} [Strong]."
        n_sent, n_num = numeric._verdict_stats(verdict)
        self.assertEqual(n_sent, 1)
        self.assertEqual(n_num, 1, f"Expected 1 number (F(n+2) excluded), got {n_num}")

        verdict2 = "Both a(k-1), fib(n+1), and T(n − 3) converge with gain (12.5%) at N(50) [Moderate]."
        _, n_num2 = numeric._verdict_stats(verdict2)
        # Only 12.5% and 50 should count -> 2
        self.assertEqual(n_num2, 2, f"Expected 2 numbers (12.5% and 50), got {n_num2}")

        # M07 must remain caught with exact counts
        tmp, ws = M.fresh_workspace()
        try:
            M.m07_bloated_verdict(ws)
            M.rerender(ws)
            msgs = M.detect(ws)
            self.assertTrue(any("Calibrated Verdict has 7 sentences" in m for m in msgs), msgs)
            self.assertTrue(any("Calibrated Verdict has 15 numbers" in m for m in msgs), msgs)
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
