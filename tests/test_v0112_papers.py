"""TDD tests for Heurisma v0.11.2 Phase 2: Paper Connector multi-ID & multi-OA-URL (D5, D2, D3, D4)."""

from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, unquote, urlparse

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
for _p in (str(TESTS_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import contracts  # noqa: E402
import fetch_lib  # noqa: E402
import papers  # noqa: E402
from checks import papers as checks_papers  # noqa: E402
from checks import provenance as checks_provenance  # noqa: E402
from providers import base, openalex  # noqa: E402
import papers_server  # noqa: E402


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _arxiv_feed_xml(entries: list[dict[str, str]]) -> bytes:
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">',
    ]
    for e in entries:
        doi_el = f"<arxiv:doi>{e['doi']}</arxiv:doi>" if e.get("doi") else ""
        parts.append(
            "<entry>"
            f"<id>http://arxiv.org/abs/{e['id']}</id>"
            f"{doi_el}"
            f"<published>{e.get('published', '2022-06-07T00:00:00Z')}</published>"
            f"<title>{e['title']}</title>"
            f"<author><name>{e.get('author', 'Alice Example')}</name></author>"
            f"<summary>{e.get('summary', 'An abstract from arXiv.')}</summary>"
            f'<link title="pdf" href="http://arxiv.org/pdf/{e["id"]}" rel="related" type="application/pdf"/>'
            "</entry>"
        )
    parts.append("</feed>")
    return "".join(parts).encode("utf-8")


class _CustomHandler(papers_server._Handler):
    def do_GET(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        path, query = unquote(url.path), parse_qs(url.query)
        srv = self.server
        # Check custom routes first, recording request for assertions
        if path in srv.custom_routes:
            srv.requests.append((path, query, {k: v for k, v in self.headers.items()}))
            status = srv.take_failure(path)
            if status:
                self._send(status, b'{"error":"forced"}', extra={"Retry-After": "0"})
                return
            code, body, ctype = srv.custom_routes[path]
            self._send(code, body, ctype)
            return
        if path == "/openalex/works" and srv.search_payload is not None:
            srv.requests.append((path, query, {k: v for k, v in self.headers.items()}))
            status = srv.take_failure(path)
            if status:
                self._send(status, b'{"error":"forced"}', extra={"Retry-After": "0"})
                return
            self._send(200, srv.search_payload)
            return
        if path == "/arxiv/api/query" and "id_list" in query:
            wanted = query["id_list"][0].strip().lower()
            if wanted in srv.arxiv_by_id:
                srv.requests.append((path, query, {k: v for k, v in self.headers.items()}))
                status = srv.take_failure(path)
                if status:
                    self._send(status, b'{"error":"forced"}', extra={"Retry-After": "0"})
                    return
                self._send(200, srv.arxiv_by_id[wanted], "application/atom+xml")
                return
        super().do_GET()


class _LocalTestServer(papers_server.PapersServer):
    def __init__(self) -> None:
        ThreadingHTTPServer.__init__(self, ("127.0.0.1", 0), _CustomHandler)
        self.requests: list[tuple[str, dict[str, list[str]], dict[str, str]]] = []
        self._failures: list[list] = []
        self._lock = threading.Lock()
        self.openalex_index = papers_server._json("openalex_index.json")
        self.crossref = {
            "10.1038/s41586-024-07500-2": papers_server._json("crossref_work.json"),
            "10.9999/fake.preprint.1": papers_server._json("crossref_preprint.json"),
        }
        self.arxiv_by_id: dict[str, bytes] = {}
        self.search_payload: bytes | None = None
        self.custom_routes: dict[str, tuple[int, bytes, str]] = {}
        self._thread = threading.Thread(target=lambda: self.serve_forever(poll_interval=0.01), daemon=True)


class _ServerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        real = socket.socket.connect

        def guard(sock, address, *args, **kwargs):  # type: ignore[no-untyped-def]
            host = address[0] if isinstance(address, tuple) else ""
            if host not in ("127.0.0.1", "::1", "localhost"):
                raise AssertionError(f"a test tried to reach the real network: {address!r}")
            return real(sock, address, *args, **kwargs)

        patcher = mock.patch.object(socket.socket, "connect", guard)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.tmp = tempfile.TemporaryDirectory()
        self.appendix = Path(self.tmp.name) / "appendix"
        self.server = _LocalTestServer()
        self.server._thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.env = {
            "HEURISMA_OPENALEX_URL": self.url + "/openalex",
            "HEURISMA_CROSSREF_URL": self.url + "/crossref",
            "HEURISMA_EUROPEPMC_URL": self.url + "/europepmc",
            "HEURISMA_ARXIV_URL": self.url + "/arxiv",
            "HEURISMA_UNPAYWALL_URL": self.url + "/unpaywall",
        }
        self.clock = [100.0]

    def tearDown(self) -> None:
        self.server.stop()
        self.tmp.cleanup()

    def ctx(self, **extra: str) -> base.Context:
        def sleep(s: float) -> None:
            self.clock[0] += s

        return base.Context(
            self.appendix, env={**self.env, **extra}, sleep=sleep, clock=lambda: self.clock[0], backoff=0.0
        )


class TestD5ArxivLookup(_ServerTestCase):
    def test_lookup_arxiv_modern_id_without_published_doi_and_strips_version(self) -> None:
        rec = papers.lookup(self.ctx(), "arxiv:2401.08922v2")
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec["doi"], "arxiv:2401.08922")
        self.assertEqual(rec["work_type"], "preprint")
        alt = set(rec["alt_ids"].split(";"))
        self.assertIn("arxiv:2401.08922", alt)
        self.assertIn("10.48550/arxiv.2401.08922", alt)
        self.assertTrue(rec["oa_url"])
        self.assertIn(rec["oa_url"], rec["oa_urls"].split(";"))
        self.assertEqual(papers.replay(self.ctx()), [])

    def test_lookup_arxiv_with_published_doi_merges_openalex_and_crossref(self) -> None:
        pub_doi = "10.1007/s00208-022-02452-2"
        self.server.arxiv_by_id["2206.03214"] = _arxiv_feed_xml([
            {
                "id": "2206.03214v2",
                "doi": pub_doi,
                "title": "Sample Geometry Theorem",
                "author": "Jane Doe",
                "summary": "Detailed arXiv abstract for theorem.",
            }
        ])
        self.server.openalex_index[pub_doi] = {
            "id": "https://openalex.org/W9990001",
            "doi": f"https://doi.org/{pub_doi}",
            "title": "Sample Geometry Theorem",
            "publication_year": 2022,
            "type": "article",
            "is_retracted": False,
            "open_access": {"is_oa": True, "oa_url": f"https://doi.org/{pub_doi}"},
            "authorships": [{"author": {"display_name": "Jane Doe"}}],
            "primary_location": {"source": {"display_name": "Mathematische Annalen"}},
            "abstract_inverted_index": None,
        }
        self.server.crossref[pub_doi] = {
            "message": {
                "DOI": pub_doi,
                "title": ["Sample Geometry Theorem"],
                "author": [{"given": "Jane", "family": "Doe"}],
                "issued": {"date-parts": [[2022]]},
                "container-title": ["Mathematische Annalen"],
                "type": "journal-article",
            }
        }
        rec = papers.lookup(self.ctx(), "arxiv:2206.03214v2")
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec["doi"], pub_doi)
        self.assertEqual(rec["work_type"], "article")
        self.assertEqual(rec["venue"], "Mathematische Annalen")
        self.assertEqual(set(rec["providers"].split(";")), {"arxiv", "crossref", "openalex"})
        self.assertTrue(rec["abstract_sha256"])
        alt = set(rec["alt_ids"].split(";"))
        self.assertIn("arxiv:2206.03214", alt)
        self.assertIn("10.48550/arxiv.2206.03214", alt)
        self.assertEqual(papers.replay(self.ctx()), [])

    def test_lookup_arxiv_legacy_slash_id_keeps_arxiv_record_when_openalex_crossref_unavailable(self) -> None:
        pub_doi = "10.1016/j.jnt.2004.08.008"
        self.server.arxiv_by_id["cs/0307062"] = _arxiv_feed_xml([
            {
                "id": "cs/0307062v1",
                "doi": pub_doi,
                "title": "Euclidean algorithms are Gaussian",
                "author": "Brigitte Vallee",
                "summary": "Analysis of Euclidean algorithms.",
            }
        ])
        self.server.fail_next("/openalex", 503, times=10)
        self.server.fail_next("/crossref", 503, times=10)
        rec = papers.lookup(self.ctx(), "arxiv:cs/0307062")
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec["doi"], pub_doi)
        self.assertEqual(rec["providers"], "arxiv")
        alt = set(rec["alt_ids"].split(";"))
        self.assertIn("arxiv:cs/0307062", alt)
        self.assertIn("10.48550/arxiv.cs/0307062", alt)
        self.assertEqual(papers.replay(self.ctx()), [])

    def test_cli_lookup_arxiv_id_and_not_found(self) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("HEURISMA_")}
        env.update(self.env)
        env["HEURISMA_BACKOFF"] = "0"
        ok = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "papers.py"), "lookup", "arxiv:2401.08922", "--appendix", str(self.appendix)],
            capture_output=True, text=True, encoding="utf-8", env=env, check=False,
        )
        self.assertEqual(ok.returncode, 0, ok.stderr + ok.stdout)
        self.assertIn("arxiv:2401.08922", ok.stdout)

        self.server.arxiv_by_id["2999.99999"] = _arxiv_feed_xml([])
        nf = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "papers.py"), "lookup", "arxiv:2999.99999", "--appendix", str(self.appendix)],
            capture_output=True, text=True, encoding="utf-8", env=env, check=False,
        )
        self.assertEqual(nf.returncode, 1)
        self.assertIn("arXiv", nf.stderr)
        self.assertNotIn("Traceback", nf.stderr)


class TestD2MultiIdAndReplay(_ServerTestCase):
    def test_all_record_keys_expands_doi_alt_ids_and_oa_urls(self) -> None:
        rec = {
            "doi": "10.1007/s00208-022-02452-2",
            "alt_ids": "arxiv:2206.03214",
            "oa_url": "https://link.springer.com/article/10.1007/s00208-022-02452-2",
            "oa_urls": "https://arxiv.org/abs/cs/0307062v1",
        }
        self.assertEqual(
            base.all_record_keys(rec),
            {
                "10.1007/s00208-022-02452-2",
                "arxiv:2206.03214",
                "10.48550/arxiv.2206.03214",
                "arxiv:cs/0307062",
                "10.48550/arxiv.cs/0307062",
            },
        )

    def test_robust3_search_then_lookup_datacite_arxiv_doi_passes_replay(self) -> None:
        pub_doi = "10.1016/j.jnt.2004.08.008"
        dc_doi = "10.48550/arxiv.cs/0307062"
        oa_work = {
            "id": "https://openalex.org/W2018292170",
            "doi": f"https://doi.org/{pub_doi}",
            "title": "Euclidean algorithms are Gaussian",
            "publication_year": 2005,
            "type": "article",
            "is_retracted": False,
            "open_access": {"is_oa": False, "oa_url": None},
            "authorships": [{"author": {"display_name": "Brigitte Vallee"}}],
            "primary_location": {"source": {"display_name": "Journal of Number Theory"}},
            "abstract_inverted_index": None,
        }
        self.server.search_payload = json.dumps({"results": [oa_work]}).encode("utf-8")
        self.server.openalex_index[dc_doi] = oa_work
        self.server.openalex_index[pub_doi] = oa_work
        self.server.arxiv_by_id["cs/0307062"] = _arxiv_feed_xml([
            {
                "id": "cs/0307062v1",
                "doi": pub_doi,
                "title": "Euclidean algorithms are Gaussian",
                "author": "Brigitte Vallee",
                "summary": "Analysis of Euclidean algorithms over intervals.",
            }
        ])

        qid, _ = papers.search(self.ctx(), "openalex", "Euclidean algorithms are Gaussian")
        self.assertEqual(qid, "Q1")
        merged = papers.lookup(self.ctx(), "10.48550/arXiv.cs/0307062")
        self.assertIsNotNone(merged)
        assert merged is not None
        self.assertEqual(merged["doi"], pub_doi)

        rows = _read_csv(self.appendix / "papers.csv")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["doi"], pub_doi)
        self.assertEqual(row["query_id"], "Q1")
        self.assertEqual(row["work_type"], "article")
        self.assertTrue(row["abstract_sha256"])
        self.assertIn("arxiv", row["providers"].split(";"))
        self.assertIn("openalex", row["providers"].split(";"))
        self.assertIn("arxiv:cs/0307062", row["alt_ids"].split(";"))
        self.assertIn(dc_doi, row["alt_ids"].split(";"))
        self.assertEqual(papers.replay(self.ctx()), [])

        # Citing via DataCite DOI or arxiv:<id> resolves the single canonical published row
        (self.appendix / "sources.csv").write_text(",".join(contracts.SOURCE_COLS) + "\n", encoding="utf-8")
        cited = papers.cite(self.ctx(), "10.48550/arXiv.cs/0307062", tier="Tier 1", claim_id="C1")
        self.assertEqual(cited["url"], f"https://doi.org/{pub_doi}")

    def test_lookup_datacite_arxiv_without_arxiv_doi_keeps_openalex_published_doi_and_replays(self) -> None:
        pub_doi = "10.1016/j.jnt.2004.08.008"
        dc_doi = "10.48550/arxiv.cs/0307062"
        oa_work = {
            "id": "https://openalex.org/W2018292170",
            "doi": f"https://doi.org/{pub_doi}",
            "title": "Euclidean algorithms are Gaussian",
            "publication_year": 2005,
            "type": "article",
            "is_retracted": False,
            "open_access": {"is_oa": True, "oa_url": "https://arxiv.org/pdf/cs/0307062"},
            "authorships": [{"author": {"display_name": "Brigitte Vallee"}}],
            "primary_location": {"source": {"display_name": "Journal of Number Theory"}},
            "abstract_inverted_index": {"Euclidean": [0], "algorithms": [1]},
        }
        self.server.openalex_index[dc_doi] = oa_work
        self.server.arxiv_by_id["cs/0307062"] = _arxiv_feed_xml([
            {
                "id": "cs/0307062v1",
                "title": "Euclidean algorithms are Gaussian",
                "author": "Brigitte Vallee",
                "summary": "Analysis of Euclidean algorithms.",
            }
        ])
        rec = papers.lookup(self.ctx(), "10.48550/arXiv.cs/0307062")
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec["doi"], pub_doi)
        alt = set(rec["alt_ids"].split(";"))
        self.assertIn("arxiv:cs/0307062", alt)
        self.assertIn(dc_doi, alt)
        self.assertEqual(papers.replay(self.ctx()), [])

    def test_tampered_alt_ids_or_oa_urls_caught_by_replay(self) -> None:
        papers.lookup(self.ctx(), "arxiv:2401.08922")
        original = (self.appendix / "papers.csv").read_bytes()

        rows = _read_csv(self.appendix / "papers.csv")
        rows[0]["alt_ids"] = "10.9999/forged.doi"
        papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, rows)
        probs = papers.replay(self.ctx())
        self.assertTrue(any("alt_ids" in p for p in probs), probs)

        (self.appendix / "papers.csv").write_bytes(original)
        rows = _read_csv(self.appendix / "papers.csv")
        rows[0]["oa_urls"] = "https://evil.example/forged.pdf"
        papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, rows)
        probs2 = papers.replay(self.ctx())
        self.assertTrue(any("oa_urls" in p for p in probs2), probs2)

    def test_forged_row_doi_with_valid_alt_ids_and_oa_url_is_caught_by_replay(self) -> None:
        pub_doi = "10.1016/j.jnt.2004.08.008"
        dc_doi = "10.48550/arxiv.cs/0307062"
        self.server.openalex_index[dc_doi] = {
            "id": "https://openalex.org/W2018292170",
            "doi": f"https://doi.org/{pub_doi}",
            "title": "Euclidean algorithms are Gaussian",
            "publication_year": 2005,
            "type": "article",
            "is_retracted": False,
            "open_access": {"is_oa": True, "oa_url": "https://arxiv.org/pdf/cs/0307062"},
            "authorships": [{"author": {"display_name": "Brigitte Vallee"}}],
            "primary_location": {"source": {"display_name": "Journal of Number Theory"}},
            "abstract_inverted_index": {"Euclidean": [0]},
        }
        self.server.arxiv_by_id["cs/0307062"] = _arxiv_feed_xml([
            {
                "id": "cs/0307062v1",
                "doi": pub_doi,
                "title": "Euclidean algorithms are Gaussian",
                "author": "Brigitte Vallee",
                "summary": "Analysis of Euclidean algorithms.",
            }
        ])
        papers.lookup(self.ctx(), dc_doi)
        original = (self.appendix / "papers.csv").read_bytes()

        for forged in ("10.1038/forged.nature.doi", ""):
            with self.subTest(forged=forged):
                (self.appendix / "papers.csv").write_bytes(original)
                rows = _read_csv(self.appendix / "papers.csv")
                rows[0]["doi"] = forged
                papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, rows)
                probs = papers.replay(self.ctx())
                self.assertTrue(probs, f"replay failed to catch forged doi {forged!r}")

    def test_cross_record_tampering_same_provider_alt_ids_or_oa_url_caught_by_replay(self) -> None:
        papers.search(self.ctx(), "openalex", "hybrid work attrition")
        rows = _read_csv(self.appendix / "papers.csv")
        # Ensure we have two distinct OpenAlex rows in the cache; pick an article row A and another article row B
        row_a = rows[0]
        row_b = next(r for r in rows[1:] if r["doi"] != row_a["doi"] and r["work_type"] == "article")
        # Inject an arXiv key onto row B in the cache via a second cached OpenAlex lookup for row B's DOI
        self.server.openalex_index[row_b["doi"]] = {
            "id": "https://openalex.org/W777777",
            "doi": f"https://doi.org/{row_b['doi']}",
            "title": row_b["title"],
            "publication_year": int(row_b["year"] or 2024),
            "type": row_b["work_type"] or "article",
            "is_retracted": row_b["is_retracted"] == "true",
            "open_access": {"is_oa": True, "oa_url": "https://arxiv.org/pdf/2312.00001"},
            "authorships": [{"author": {"display_name": row_b["first_author"]}}],
            "primary_location": {"source": {"display_name": row_b["venue"]}},
            "abstract_inverted_index": None,
        }
        papers.lookup(self.ctx(), row_b["doi"], providers=("openalex",))
        original = (self.appendix / "papers.csv").read_bytes()

        # Tamper row A's alt_ids to point at row B's arXiv key -> must be caught, not circularly validated via row B
        rows = _read_csv(self.appendix / "papers.csv")
        rows[0]["alt_ids"] = "arxiv:2312.00001"
        papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, rows)
        probs_alt = papers.replay(self.ctx())
        self.assertTrue(any("alt_ids" in p for p in probs_alt), probs_alt)

        # Tamper row A's oa_url to point at row B's arXiv OA URL -> must be caught, not circularly validated via row B
        (self.appendix / "papers.csv").write_bytes(original)
        rows = _read_csv(self.appendix / "papers.csv")
        rows[0]["oa_url"] = "https://arxiv.org/pdf/2312.00001"
        papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, rows)
        probs_oa = papers.replay(self.ctx())
        self.assertTrue(any("oa_url" in p for p in probs_oa), probs_oa)

    def test_same_doi_provider_removal_cannot_hide_retraction_in_replay(self) -> None:
        doi = "10.9999/retracted.multi.1"
        self.server.crossref[doi] = {
            "message": {
                "DOI": doi,
                "title": ["A Retracted Paper"],
                "author": [{"given": "Ada", "family": "Lovelace"}],
                "issued": {"date-parts": [[2023]]},
                "container-title": ["Journal of Testing"],
                "type": "journal-article",
            }
        }
        self.server.openalex_index[doi] = {
            "id": "https://openalex.org/W888888",
            "doi": f"https://doi.org/{doi}",
            "title": "A Retracted Paper",
            "publication_year": 2023,
            "type": "article",
            "is_retracted": True,
            "open_access": {"is_oa": False, "oa_url": None},
            "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
            "primary_location": {"source": {"display_name": "Journal of Testing"}},
            "abstract_inverted_index": None,
        }
        rec = papers.lookup(self.ctx(), doi)
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec["is_retracted"], "true")
        self.assertEqual(rec["providers"], "crossref;openalex")
        self.assertEqual(papers.replay(self.ctx()), [])

        for hidden_val in ("", "false"):
            with self.subTest(is_retracted=hidden_val):
                rows = _read_csv(self.appendix / "papers.csv")
                rows[0]["providers"] = "crossref"
                rows[0]["is_retracted"] = hidden_val
                papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, rows)
                probs = papers.replay(self.ctx())
                text = "\n".join(probs)
                self.assertIn("is_retracted", text, probs)
                self.assertIn("providers", text, probs)

    def test_upsert_upgrades_existing_arxiv_row_when_lookup_discovers_published_doi(self) -> None:
        pub_doi = "10.1016/j.jnt.2004.08.008"
        dc_doi = "10.48550/arxiv.cs/0307062"
        self.server.arxiv_by_id["cs/0307062"] = _arxiv_feed_xml([
            {
                "id": "cs/0307062v1",
                "title": "Euclidean algorithms are Gaussian",
                "author": "Brigitte Vallee",
                "summary": "Analysis of Euclidean algorithms.",
            }
        ])
        self.server.openalex_index[dc_doi] = {
            "id": "https://openalex.org/W2018292170",
            "doi": f"https://doi.org/{pub_doi}",
            "title": "Euclidean algorithms are Gaussian",
            "publication_year": 2005,
            "type": "article",
            "is_retracted": False,
            "open_access": {"is_oa": True, "oa_url": "https://arxiv.org/pdf/cs/0307062"},
            "authorships": [{"author": {"display_name": "Brigitte Vallee"}}],
            "primary_location": {"source": {"display_name": "Journal of Number Theory"}},
            "abstract_inverted_index": {"Euclidean": [0]},
        }
        # First populate papers.csv with an arxiv-only row from lookup
        first = papers.lookup(self.ctx(), "arxiv:cs/0307062")
        self.assertIsNotNone(first)
        self.assertEqual(_read_csv(self.appendix / "papers.csv")[0]["doi"], "arxiv:cs/0307062")
        # Now lookup via DataCite DOI where OpenAlex reveals the published DOI
        second = papers.lookup(self.ctx(), dc_doi)
        self.assertIsNotNone(second)
        rows = _read_csv(self.appendix / "papers.csv")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["doi"], pub_doi)
        self.assertIn("arxiv:cs/0307062", rows[0]["alt_ids"].split(";"))
        self.assertIn(dc_doi, rows[0]["alt_ids"].split(";"))
        self.assertEqual(papers.replay(self.ctx()), [])

    def test_europepmc_uppercase_pmcid_record_passes_replay(self) -> None:
        epmc_payload = {
            "resultList": {
                "result": [
                    {
                        "source": "PMC",
                        "id": "PMC13800363",
                        "title": "Euclidean Algorithm Empirical Study",
                        "authorString": "Jane Doe, John Smith.",
                        "pubYear": "2026",
                        "journalInfo": {"journal": {"title": "PMC Open Research"}},
                        "pubTypeList": {"pubType": ["research-article"]},
                        "isOpenAccess": "Y",
                        "pmcid": "PMC13800363",
                        "abstractText": "Empirical analysis of Euclidean step counts.",
                    }
                ]
            }
        }
        self.server.custom_routes["/europepmc/search"] = (
            200,
            json.dumps(epmc_payload).encode("utf-8"),
            "application/json",
        )
        qid, recs = papers.search(self.ctx(), "europepmc", "euclidean algorithm")
        self.assertEqual(qid, "Q1")
        self.assertEqual(len(recs), 1)
        rows = _read_csv(self.appendix / "papers.csv")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["doi"], "epmc:pmc:PMC13800363")
        self.assertEqual(papers.replay(self.ctx()), [])

        # Forged EPMC ID must still be caught by replay
        rows[0]["doi"] = "epmc:pmc:PMC99999999"
        papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, rows)
        probs = papers.replay(self.ctx())
        self.assertTrue(probs, "replay failed to catch forged Europe PMC ID")


class TestD3CheckPapersMultiKey(unittest.TestCase):
    def test_sources_with_arxiv_url_for_doi_keyed_paper_passes_p3_paper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            app.mkdir()
            row = {**base.empty_record(), "doi": "10.1007/s00208-022-02452-2", "alt_ids": "arxiv:2206.03214", "title": "Sample Geometry Theorem", "work_type": "article", "via": "api"}
            papers._write_atomic(app / "papers.csv", contracts.PAPER_COLS, [row])
            sources = [
                {
                    "claim_id": "C1",
                    "source_title": "Sample Geometry Theorem",
                    "url": "https://arxiv.org/pdf/2206.03214",
                    "tier": "Tier 1",
                    "kind": "literature",
                    "selection": "agent-fetched",
                }
            ]
            # Filter out unrelated replay error (no raw cache in this isolated check) — check ONLY the P3-PAPER lookup message
            e, w = checks_papers.check_papers(ws, sources, {"C1"}, level=3)
            self.assertFalse(any("not in appendix/papers.csv" in m for m in e + w), (e, w))

    def test_mixed_case_primary_doi_in_papers_csv_matches_lowercase_source_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            app.mkdir()
            row = {**base.empty_record(), "doi": "10.1007/S00208-022-02452-2", "title": "Mixed Case DOI", "work_type": "article", "via": "api"}
            papers._write_atomic(app / "papers.csv", contracts.PAPER_COLS, [row])
            sources = [
                {
                    "claim_id": "C1",
                    "source_title": "Mixed Case DOI",
                    "url": "https://doi.org/10.1007/s00208-022-02452-2",
                    "tier": "Tier 1",
                    "kind": "literature",
                    "selection": "agent-fetched",
                }
            ]
            e, w = checks_papers.check_papers(ws, sources, {"C1"}, level=3)
            self.assertFalse(any("not in appendix/papers.csv" in m for m in e + w), (e, w))

    def test_sources_with_arxiv_url_matching_oa_urls_also_passes_and_enforces_preprint_ceiling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            app.mkdir()
            row = {
                **base.empty_record(),
                "doi": "10.1007/s00208-022-02452-2",
                "oa_urls": "https://arxiv.org/abs/2206.03214",
                "title": "Preprint Geometry Theorem",
                "work_type": "preprint",
                "via": "api",
            }
            papers._write_atomic(app / "papers.csv", contracts.PAPER_COLS, [row])
            sources = [
                {
                    "claim_id": "C1",
                    "source_title": "Preprint Geometry Theorem",
                    "url": "https://arxiv.org/pdf/2206.03214",
                    "tier": "Tier 1",
                    "kind": "literature",
                    "selection": "agent-fetched",
                }
            ]
            e, w = checks_papers.check_papers(ws, sources, {"C1"}, level=3)
            self.assertFalse(any("not in appendix/papers.csv" in m for m in e + w), (e, w))
            self.assertTrue(any("preprint" in m and "Tier 1" in m for m in e), (e, w))

    def test_tier1_arxiv_url_for_doi_keyed_paper_with_saved_fulltext_has_no_provenance_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            app = ws / "appendix"
            papers_dir = app / "data" / "papers"
            papers_dir.mkdir(parents=True)
            pdf = papers_dir / "sample.pdf"
            pdf.write_bytes(b"%PDF-1.4\nfixture")
            sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
            papers._write_atomic(
                app / "download_log.csv",
                fetch_lib.DOWNLOAD_COLS,
                [{"file": "papers/sample.pdf", "url": "https://arxiv.org/pdf/2206.03214.pdf", "retrieved_utc": "2026-11-27T00:00:00Z", "bytes": str(pdf.stat().st_size), "sha256": sha}],
            )
            papers._write_atomic(
                app / "data_attempts.csv",
                contracts.ATTEMPT_COLS,
                [{"target_series": "C1 Sample", "source_tried": "arxiv+openalex", "query_or_endpoint": "lookup doi:10.1007/s00208-022-02452-2", "outcome": "used", "failure_reason": "", "fallback_used": "full text", "attempted_utc": "2026-11-27T00:00:00Z"}],
            )
            row = {
                **base.empty_record(),
                "doi": "10.1007/s00208-022-02452-2",
                "alt_ids": "arxiv:2206.03214",
                "title": "Sample Geometry Theorem",
                "work_type": "article",
                "fulltext_file": "appendix/data/papers/sample.pdf",
                "fulltext_sha256": sha,
                "via": "api",
            }
            papers._write_atomic(app / "papers.csv", contracts.PAPER_COLS, [row])
            sources = [
                {
                    "claim_id": "C1",
                    "source_title": "Sample Geometry Theorem",
                    "url": "https://arxiv.org/pdf/2206.03214",
                    "tier": "Tier 1",
                    "kind": "literature",
                    "sha256": "",
                    "selection": "agent-fetched",
                    "retrieved_utc": "2026-11-27T00:00:00Z",
                }
            ]
            e, w = checks_provenance.check_selection(sources, list(contracts.SOURCE_COLS), "2026-11-27T12:00:00Z", 3, report_dir=ws)
            self.assertEqual(e, [])
            self.assertFalse(any("no downloaded primary document" in m for m in w), w)


class TestD4MultiOaUrlsAndFulltext(_ServerTestCase):
    def test_openalex_selects_locations_and_extracts_oa_urls_and_arxiv_alt_ids(self) -> None:
        self.assertIn("best_oa_location", openalex.SELECT)
        self.assertIn("locations", openalex.SELECT)
        work = {
            "id": "https://openalex.org/W42",
            "doi": "https://doi.org/10.1007/s00208-022-02452-2",
            "title": "Multi-Location Work",
            "publication_year": 2022,
            "type": "article",
            "is_retracted": False,
            "open_access": {"is_oa": True, "oa_url": "https://link.springer.com/article/10.1007/s00208-022-02452-2"},
            "primary_location": {"is_oa": False, "pdf_url": None, "landing_page_url": "https://link.springer.com/closed", "source": {"display_name": "Math Ann"}},
            "best_oa_location": {"is_oa": True, "pdf_url": "https://repo.example/best.pdf", "landing_page_url": "https://repo.example/landing"},
            "locations": [
                {"is_oa": False, "pdf_url": "https://paywalled.example/locked.pdf", "landing_page_url": "https://paywalled.example/abs"},
                {"is_oa": True, "pdf_url": "https://other-oa.example/paper.pdf", "landing_page_url": "https://other-oa.example/abs"},
                {"is_oa": False, "pdf_url": None, "landing_page_url": "https://arxiv.org/abs/2206.03214v1"},
            ],
            "authorships": [{"author": {"display_name": "Jane Doe"}}],
            "abstract_inverted_index": {"test": [0]},
        }
        rec = openalex.normalize(work)
        urls = rec["oa_urls"].split(";")
        self.assertIn("https://link.springer.com/article/10.1007/s00208-022-02452-2", urls)
        self.assertIn("https://repo.example/best.pdf", urls)
        self.assertIn("https://repo.example/landing", urls)
        self.assertIn("https://other-oa.example/paper.pdf", urls)
        self.assertIn("https://arxiv.org/abs/2206.03214v1", urls)
        self.assertNotIn("https://paywalled.example/locked.pdf", urls)
        self.assertNotIn("https://paywalled.example/abs", urls)
        self.assertIn("arxiv:2206.03214", rec["alt_ids"].split(";"))

    def test_fulltext_tries_arxiv_pdf_before_broken_publisher_landing_url(self) -> None:
        self.server.custom_routes["/pub/landing"] = (200, b"<html>cookie wall</html>", "text/html")
        rec = {
            **base.empty_record(),
            "doi": "10.1007/s00208-022-02452-2",
            "alt_ids": "arxiv:2206.03214",
            "title": "Multi-Location Work",
            "is_oa": "true",
            "oa_url": self.url + "/pub/landing",
            "oa_urls": self.url + "/pub/landing;https://arxiv.org/abs/2206.03214",
            "providers": "openalex",
        }
        papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, [rec])
        path = papers.fulltext(self.ctx(), rec)
        self.assertIsNotNone(path)
        assert path is not None
        self.assertTrue(path.read_bytes().startswith(b"%PDF"))
        # arXiv PDF succeeded directly without hitting /pub/landing
        self.assertEqual([r[0] for r in self.server.requests], ["/arxiv/pdf/2206.03214.pdf"])

    def test_fulltext_prefers_pdf_urls_over_landing_pages_and_falls_back(self) -> None:
        self.server.custom_routes["/repo/landing"] = (200, b"<html>landing page</html>", "text/html")
        self.server.custom_routes["/repo/broken.pdf"] = (404, b"missing", "text/plain")
        sample_pdf = (papers_server.FIXTURES / "sample.pdf").read_bytes()
        self.server.custom_routes["/repo/good.pdf"] = (200, sample_pdf, "application/pdf")
        rec = {
            **base.empty_record(),
            "doi": "10.9999/multi.oa.1",
            "title": "Repository Multi-URL",
            "is_oa": "true",
            "oa_url": self.url + "/repo/landing",
            "oa_urls": ";".join([
                self.url + "/repo/landing",
                self.url + "/repo/broken.pdf",
                self.url + "/repo/good.pdf",
            ]),
            "providers": "openalex",
        }
        papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, [rec])
        path = papers.fulltext(self.ctx(), rec)
        self.assertIsNotNone(path)
        assert path is not None
        self.assertTrue(path.read_bytes().startswith(b"%PDF"))
        # PDFs tried before landing page!
        requested_paths = [r[0] for r in self.server.requests]
        self.assertEqual(requested_paths, ["/repo/broken.pdf", "/repo/good.pdf"])

    def test_fetch_lib_cross_host_redirect_guard_intact(self) -> None:
        guard = fetch_lib._GuardedRedirects(block_private=True, allowed_hosts=(), pinned_host="example.org")
        with self.assertRaises(fetch_lib.Refused):
            guard.redirect_request(None, None, 302, "Found", {}, "https://other.org/paper.pdf")

    def test_merge_combines_oa_urls_and_prefers_arxiv_pdf(self) -> None:
        a = {
            **base.empty_record(),
            "doi": "10.1007/s00208-022-02452-2",
            "oa_url": "https://publisher.example/landing",
            "oa_urls": "https://publisher.example/landing;https://repo.example/a.pdf",
            "providers": "openalex",
        }
        b = {
            **base.empty_record(),
            "doi": "10.1007/s00208-022-02452-2",
            "alt_ids": "arxiv:2206.03214",
            "oa_url": "https://arxiv.org/pdf/2206.03214v1",
            "oa_urls": "https://arxiv.org/pdf/2206.03214v1",
            "providers": "arxiv",
        }
        m = papers.merge([a, b])
        self.assertEqual(m["oa_url"], "https://arxiv.org/pdf/2206.03214v1")
        self.assertEqual(
            m["oa_urls"].split(";"),
            ["https://publisher.example/landing", "https://repo.example/a.pdf", "https://arxiv.org/pdf/2206.03214v1"],
        )
        self.assertEqual(m["alt_ids"], "arxiv:2206.03214")


class TestLegacyCompatibility(unittest.TestCase):
    def test_legacy_example_appendices_replay_and_check_papers_cleanly(self) -> None:
        for rel in ("examples/level3-emergence-in-physics", "examples/level3-euclid-lame"):
            rdir = REPO_ROOT / rel
            app = rdir / "appendix"
            self.assertEqual(papers.replay(base.Context(app)), [], rel)
            srows = _read_csv(app / "sources.csv")
            cited = {r["claim_id"] for r in srows if r.get("claim_id")}
            e, w = checks_papers.check_papers(rdir, srows, cited, level=3)
            self.assertEqual((e, w), ([], []), rel)

    def test_contracts_paper_cols_synced_with_data_protocol(self) -> None:
        self.assertIn("alt_ids", contracts.PAPER_COLS)
        self.assertIn("oa_urls", contracts.PAPER_COLS)
        dp = (REPO_ROOT / "skills" / "heurisma" / "references" / "data-protocol.md").read_text(encoding="utf-8")
        self.assertIn(", ".join(contracts.PAPER_COLS), dp)

    def test_legacy_papers_csv_without_new_columns_reads_empty_strings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "appendix"
            app.mkdir()
            old_cols = [c for c in contracts.PAPER_COLS if c not in ("alt_ids", "oa_urls")]
            with (app / "papers.csv").open("w", encoding="utf-8", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=old_cols)
                w.writeheader()
                w.writerow({"doi": "10.1/x", "title": "Legacy Paper"})
            rows = papers.read_papers(app)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["alt_ids"], "")
            self.assertEqual(rows[0]["oa_urls"], "")


if __name__ == "__main__":
    unittest.main()
