"""Tests for v0.12.0 offline paginated-document contract (documents.csv + index.json + P3-PAGE)."""

from __future__ import annotations

import csv
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "skills" / "heurisma" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_doc_fixture(
    ws: Path,
    *,
    claim_id: str = "C3",
    doc_id: str = "doc1",
    page_text: str = "Across all regimes, scaling holds across regimes with constant slope.",
    printed_label: str = "412",
    chapters: list[dict[str, object]] | None = None,
    withhold_pdf: bool = False,
) -> tuple[Path, Path]:
    app = ws / "appendix"
    texts_dir = app / "data" / "texts" / doc_id
    texts_dir.mkdir(parents=True, exist_ok=True)
    corpus_dir = app / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)

    pdf_bytes = b"%PDF-1.4 sample paginated document"
    pdf_sha = _sha256_bytes(pdf_bytes)
    pdf_path = corpus_dir / f"{doc_id}.pdf"
    if withhold_pdf:
        excl = app / "data" / "papers" / "EXCLUDED.csv"
        excl.parent.mkdir(parents=True, exist_ok=True)
        with excl.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["file", "sha256", "reason"])
            w.writeheader()
            w.writerow({"file": f"corpus/{doc_id}.pdf", "sha256": pdf_sha, "reason": "copyright"})
    else:
        pdf_path.write_bytes(pdf_bytes)

    page_file = texts_dir / "p0001.txt"
    page_bytes = page_text.encode("utf-8")
    page_file.write_bytes(page_bytes)
    page_sha = _sha256_bytes(page_bytes)

    idx_obj: dict[str, object] = {
        "doc_id": doc_id,
        "pages": [
            {
                "pdf_page": 1,
                "printed_label": printed_label,
                "file": "p0001.txt",
                "sha256": page_sha,
            }
        ],
    }
    if chapters is not None:
        idx_obj["chapters"] = chapters
    (texts_dir / "index.json").write_text(json.dumps(idx_obj, indent=2), encoding="utf-8")

    docs_csv = app / "documents.csv"
    with docs_csv.open("w", encoding="utf-8", newline="") as fh:
        cols = ["doc_id", "source_claim_id", "title", "sha256", "pages_dir", "page_count", "extractor", "extracted_utc"]
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerow(
            {
                "doc_id": doc_id,
                "source_claim_id": claim_id,
                "title": "Sample Book",
                "sha256": pdf_sha,
                "pages_dir": f"appendix/data/texts/{doc_id}",
                "page_count": "1",
                "extractor": "pypdf",
                "extracted_utc": "2026-04-01T00:00:00Z",
            }
        )
    return page_file, pdf_path


class TestV0120DocumentsPage(unittest.TestCase):
    def test_p3_page_valid_printed_label_and_quote_passes(self) -> None:
        from checks.documents import check_documents, extract_located_citations
        import render_report

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            _write_doc_fixture(ws, printed_label="412")
            report = 'As noted in the monograph, "scaling holds across regimes" [@C3, p. 412].\n'
            cites = extract_located_citations(report)
            self.assertEqual(len(cites), 1)
            self.assertEqual(cites[0]["claim_id"], "C3")
            self.assertEqual(cites[0]["kind"], "page")
            self.assertEqual(str(cites[0]["start"]), "412")
            self.assertIn("scaling holds", cites[0]["preceding_quote"] or "")

            errs, warns = check_documents(ws, report, [{"claim_id": "C3", "url": "appendix/corpus/doc1.pdf"}], level=3)
            self.assertEqual(errs, [])
            self.assertEqual(warns, [])

            # render_report preserves locator in rendered HTML
            html_out = render_report.render_html(
                "# Title\n\n## 1. Executive Summary\n\n" + report,
                appendix_dir=ws / "appendix",
            )
            self.assertIn("p. 412", html_out)

    def test_p3_page_inverted_range_and_out_of_bounds_error(self) -> None:
        from checks.documents import check_documents

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            # Inverted range errors even without documents.csv
            errs_inv, _ = check_documents(ws, "See discussion [@C3, pp. 120-110].\n", [], level=2)
            self.assertTrue(any("inverted" in e.lower() or "range" in e.lower() for e in errs_inv), errs_inv)

            _write_doc_fixture(ws, printed_label="412")
            errs_oob, _ = check_documents(ws, "See discussion [@C3, p. 999].\n", [], level=2)
            self.assertTrue(any("999" in e for e in errs_oob), errs_oob)

    def test_p3_page_quote_mismatch_warns_and_unindexed_source_skips(self) -> None:
        from checks.codes import classify_message
        from checks.documents import check_documents

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            _write_doc_fixture(ws, printed_label="412")
            report_bad_q = 'They claim "completely fabricated quotation" [@C3, p. 412].\n'
            errs, warns = check_documents(ws, report_bad_q, [], level=3)
            self.assertEqual(errs, [])
            self.assertTrue(len(warns) >= 1)
            self.assertEqual(classify_message(warns[0])[0], "P3-PAGE")

            # Unindexed claim_id skips silently
            errs_u, warns_u = check_documents(ws, "Unindexed source [@C99, p. 10].\n", [], level=3)
            self.assertEqual(errs_u, [])
            self.assertEqual(warns_u, [])

    def test_p3_page_withheld_pdf_allowed_but_tampered_page_errors(self) -> None:
        from checks.documents import check_documents

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            page_file, _ = _write_doc_fixture(ws, printed_label="412", withhold_pdf=True)
            report = 'Confirmed: "scaling holds across regimes" [@C3, p. 412].\n'
            errs, warns = check_documents(ws, report, [], level=3)
            self.assertEqual(errs, [])
            self.assertEqual(warns, [])

            # Tamper 1 byte of p0001.txt -> hard error
            page_file.write_text(page_file.read_text(encoding="utf-8") + "!", encoding="utf-8")
            errs_t, _ = check_documents(ws, report, [], level=3)
            self.assertTrue(any("sha256" in e.lower() or "digest" in e.lower() or "changed" in e.lower() for e in errs_t), errs_t)

    def test_p3_page_chapter_locator_and_hyphenated_quote_normalization(self) -> None:
        from checks.documents import check_documents

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            _write_doc_fixture(
                ws,
                printed_label="12",
                page_text="In this chapter, non-\nlinear scaling holds across all regimes.",
                chapters=[{"number": 4, "title": "Scaling", "start_page": 1, "end_page": 1}],
            )
            # Hyphenated line-break normalized and [...] ellipsis handled
            report_ok = 'They show "nonlinear scaling [...] all regimes" [@C3, p. 12]. Also see [@C3, ch. 4].\n'
            errs, warns = check_documents(ws, report_ok, [], level=3)
            self.assertEqual(errs, [])
            self.assertEqual(warns, [])

            # Out-of-bounds chapter errors
            errs_ch, _ = check_documents(ws, "See [@C3, cap. 99].\n", [], level=3)
            self.assertTrue(any("99" in e for e in errs_ch), errs_ch)


if __name__ == "__main__":
    unittest.main()
