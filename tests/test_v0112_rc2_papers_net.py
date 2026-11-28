"""TDD regression tests for RC2 Phase 3 (D13 arXiv stopwords, D11 arXiv fulltext label, D14 named target & multi-hop pinned redirects)."""

from __future__ import annotations

import csv
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
from pathlib import Path
import socket
import sys
import threading
import unittest
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "heurisma" / "scripts"
for _p in (str(TESTS_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import contracts  # noqa: E402
import fetch_lib  # noqa: E402
import papers  # noqa: E402
import papers_server  # noqa: E402
from checks import papers as checks_papers  # noqa: E402
from providers import arxiv, base  # noqa: E402
from test_v0112_papers import _ServerTestCase, _arxiv_feed_xml  # noqa: E402


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


class _RedirectHopHandler(BaseHTTPRequestHandler):
    server: _RedirectTestServer

    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:  # noqa: N802
        self.server.requests.append((self.path, {k: v for k, v in self.headers.items()}))
        status, body, headers = self.server.routes.get(
            self.path,
            (404, b"not found", {"Content-Type": "text/plain"}),
        )
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)


class _RedirectTestServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _RedirectHopHandler)
        self.routes: dict[str, tuple[int, bytes, dict[str, str]]] = {}
        self.requests: list[tuple[str, dict[str, str]]] = []
        self._thread = threading.Thread(target=lambda: self.serve_forever(poll_interval=0.01), daemon=True)
        self._thread.start()

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    def stop(self) -> None:
        self.shutdown()
        self.server_close()


class TestD13ArxivStopWords(_ServerTestCase):
    def test_query_strips_common_english_stopwords_and_fixes_q5_vs_q8(self) -> None:
        self.assertEqual(
            arxiv._query("Euclidean algorithms are Gaussian"),
            "all:Euclidean AND all:algorithms AND all:Gaussian",
        )
        self.assertEqual(
            arxiv._query("The effect of a model on the convergence in theory"),
            "all:effect AND all:model AND all:convergence AND all:theory",
        )
        arxiv.search(self.ctx(), "Euclidean algorithms are Gaussian", limit=2)
        queries = [q[1]["search_query"][0] for q in self.server.requests if q[0] == "/arxiv/api/query"]
        self.assertEqual(queries[-1], "all:Euclidean AND all:algorithms AND all:Gaussian")

    def test_query_preserves_quoted_phrases_even_with_stopwords(self) -> None:
        self.assertEqual(
            arxiv._query('remote "software engineers" and "to be or not to be" by teams'),
            'all:remote AND all:"software engineers" AND all:"to be or not to be" AND all:teams',
        )

    def test_query_all_stopwords_falls_back_to_original_tokens(self) -> None:
        self.assertEqual(
            arxiv._query("to be or is it"),
            "all:to AND all:be AND all:or AND all:is AND all:it",
        )
        self.assertEqual(arxiv._query("a"), "all:a")
        self.assertEqual(arxiv._query("   "), 'all:""')


class TestD11ArxivFulltextLabel(_ServerTestCase):
    def _setup_published_article_with_arxiv(self, *, pub_doi: str = "10.1016/j.jnt.2004.08.008", title: str = "Gaussian") -> None:
        self.server.openalex_index[pub_doi] = {
            "id": "https://openalex.org/W2018292170",
            "doi": f"https://doi.org/{pub_doi}",
            "title": title,
            "publication_year": 2005,
            "type": "article",
            "is_retracted": False,
            "open_access": {"is_oa": True, "oa_url": "https://arxiv.org/pdf/cs/0307062"},
            "authorships": [{"author": {"display_name": "Brigitte Vallee"}}],
            "primary_location": {"source": {"display_name": "Journal of Number Theory"}},
            "abstract_inverted_index": {"Euclidean": [0], "algorithms": [1]},
        }
        self.server.crossref[pub_doi] = {
            "message": {
                "DOI": pub_doi,
                "title": [title],
                "author": [{"given": "Brigitte", "family": "Vallee"}],
                "issued": {"date-parts": [[2005]]},
                "container-title": ["Journal of Number Theory"],
                "type": "journal-article",
            }
        }
        self.server.arxiv_by_id["cs/0307062"] = _arxiv_feed_xml([
            {
                "id": "cs/0307062v1",
                "doi": pub_doi,
                "title": title,
                "author": "Brigitte Vallee",
                "summary": "Analysis of Euclidean algorithms.",
            }
        ])

    def test_cite_published_doi_with_arxiv_fulltext_appends_label_and_passes_overlap_and_verify(self) -> None:
        pub_doi = "10.1016/j.jnt.2004.08.008"
        self._setup_published_article_with_arxiv(pub_doi=pub_doi, title="Gaussian")
        ctx = self.ctx()
        rec = papers.lookup(ctx, f"10.48550/arXiv.cs/0307062")
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec["doi"], pub_doi)
        self.assertEqual(rec["work_type"], "article")

        (self.appendix / "sources.csv").write_text(",".join(contracts.SOURCE_COLS) + "\n", encoding="utf-8")
        row = papers.cite(ctx, pub_doi, tier="Tier 1", claim_id="C8", fulltext=True)
        self.assertEqual(row["tier"], "Tier 1")
        self.assertEqual(row["source_title"], "Gaussian (arXiv preprint full text)")
        self.assertNotIn("(abstract only)", row["source_title"])
        self.assertGreaterEqual(base.title_overlap(row["source_title"], "Gaussian"), 0.99)
        self.assertEqual(papers.verify(ctx), [])

        e, w = checks_papers.check_papers(self.appendix.parent, [row], {"C8"}, level=3)
        self.assertFalse(any("does not match the title" in m for m in e + w), (e, w))

    def test_cite_published_doi_with_publisher_fulltext_has_no_arxiv_label(self) -> None:
        pub_doi = "10.1038/s41586-024-07500-2"
        ctx = self.ctx()
        rec = papers.lookup(ctx, pub_doi)
        self.assertIsNotNone(rec)
        rows = _read_csv(self.appendix / "papers.csv")
        rows[0]["is_oa"] = "true"
        rows[0]["oa_url"] = self.url + "/files/sample.pdf"
        rows[0]["oa_urls"] = self.url + "/files/sample.pdf"
        papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, rows)
        (self.appendix / "sources.csv").write_text(",".join(contracts.SOURCE_COLS) + "\n", encoding="utf-8")

        row = papers.cite(ctx, pub_doi, tier="Tier 1", claim_id="C1", fulltext=True)
        self.assertNotIn("(arXiv preprint full text)", row["source_title"])
        self.assertNotIn("(abstract only)", row["source_title"])

    def test_cite_preprint_work_type_keeps_preprint_label_without_arxiv_fulltext_duplicate(self) -> None:
        ctx = self.ctx()
        papers.lookup(ctx, "arxiv:2401.08922")
        (self.appendix / "sources.csv").write_text(",".join(contracts.SOURCE_COLS) + "\n", encoding="utf-8")
        row = papers.cite(ctx, "arxiv:2401.08922", tier="Tier 2", claim_id="C2", fulltext=True)
        self.assertTrue(row["source_title"].endswith("(preprint)"), row["source_title"])
        self.assertNotIn("(arXiv preprint full text)", row["source_title"])

    def test_cite_checks_newest_download_log_row_for_fulltext_origin(self) -> None:
        pub_doi = "10.1038/s41586-024-07500-2"
        ctx = self.ctx()
        papers.lookup(ctx, pub_doi)
        rel = papers.fulltext_filename(pub_doi, "pdf")
        dest = self.appendix / "data" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        pdf = (papers_server.FIXTURES / "sample.pdf").read_bytes()
        dest.write_bytes(pdf)
        sha = hashlib.sha256(pdf).hexdigest()
        rows = _read_csv(self.appendix / "papers.csv")
        rows[0]["fulltext_file"] = f"appendix/data/{rel}"
        rows[0]["fulltext_sha256"] = sha
        papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, rows)

        # Older publisher row followed by newer arXiv row -> gets arXiv preprint full text label
        papers._write_atomic(
            self.appendix / "download_log.csv",
            fetch_lib.DOWNLOAD_COLS,
            [
                {"file": rel, "url": "https://publisher.example/old.pdf", "retrieved_utc": "2026-11-26T00:00:00Z", "bytes": str(len(pdf)), "sha256": sha},
                {"file": rel, "url": "https://arxiv.org/pdf/2401.08922.pdf", "retrieved_utc": "2026-11-27T00:00:00Z", "bytes": str(len(pdf)), "sha256": sha},
            ],
        )
        (self.appendix / "sources.csv").write_text(",".join(contracts.SOURCE_COLS) + "\n", encoding="utf-8")
        row = papers.cite(ctx, pub_doi, tier="Tier 1", claim_id="C1")
        self.assertIn("(arXiv preprint full text)", row["source_title"])

    def test_is_arxiv_download_url_rejects_spoofed_domains_and_paths(self) -> None:
        ctx = self.ctx()
        for spoof in (
            "https://evil.com/arxiv.org/pdf/1234",
            "https://notarxiv.org/pdf/1234",
            "https://evil.com/arxiv/pdf/1234",
            "https://evil.com/10.48550/arxiv.2401.08922",
            "https://arxiv.org.evil.com/pdf/2401.08922.pdf",
            self.url + "/arxiv-other/2401.08922.pdf",
            "https://evil.com:badport/arxiv.org/pdf/1234",
        ):
            with self.subTest(spoof=spoof):
                self.assertFalse(papers._is_arxiv_download_url(ctx, spoof))

        for legit in (
            "https://arxiv.org/pdf/2401.08922.pdf",
            "https://export.arxiv.org/pdf/cs/0307062v1",
            "https://doi.org/10.48550/arxiv.2401.08922",
            "https://dx.doi.org/10.48550/arXiv.2401.08922",
            self.url + "/arxiv/pdf/2401.08922.pdf",
        ):
            with self.subTest(legit=legit):
                self.assertTrue(papers._is_arxiv_download_url(ctx, legit))

        # End-to-end cite() must not label a spoofed download_log URL as arXiv preprint full text
        pub_doi = "10.1038/s41586-024-07500-2"
        papers.lookup(ctx, pub_doi)
        rel = papers.fulltext_filename(pub_doi, "pdf")
        dest = self.appendix / "data" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        pdf = (papers_server.FIXTURES / "sample.pdf").read_bytes()
        dest.write_bytes(pdf)
        sha = hashlib.sha256(pdf).hexdigest()
        rows = _read_csv(self.appendix / "papers.csv")
        rows[0]["fulltext_file"] = f"appendix/data/{rel}"
        rows[0]["fulltext_sha256"] = sha
        papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, rows)
        papers._write_atomic(
            self.appendix / "download_log.csv",
            fetch_lib.DOWNLOAD_COLS,
            [{"file": rel, "url": "https://evil.com/arxiv/pdf/2401.08922.pdf", "retrieved_utc": "2026-11-27T00:00:00Z", "bytes": str(len(pdf)), "sha256": sha}],
        )
        (self.appendix / "sources.csv").write_text(",".join(contracts.SOURCE_COLS) + "\n", encoding="utf-8")
        row = papers.cite(ctx, pub_doi, tier="Tier 1", claim_id="C9")
        self.assertNotIn("(arXiv preprint full text)", row["source_title"])


class TestD14NamedAttemptAndPinnedRedirects(_ServerTestCase):
    def test_failed_fulltext_attempts_log_doi_in_target_series(self) -> None:
        doi = "10.1007/s00208-022-02452-2"
        self.server.custom_routes["/pub/missing.pdf"] = (404, b"missing", "text/plain")
        self.server.custom_routes["/pub/landing"] = (200, b"<html>cookie wall</html>", "text/html")
        rec = {
            **base.empty_record(),
            "doi": doi,
            "title": "Sample Paper",
            "is_oa": "true",
            "oa_url": self.url + "/pub/missing.pdf",
            "oa_urls": ";".join([
                self.url + "/pub/missing.pdf",
                "http://10.0.0.1/internal.pdf",
                self.url + "/pub/landing",
            ]),
            "providers": "openalex",
        }
        self.assertIsNone(papers.fulltext(self.ctx(), rec))
        attempts = _read_csv(self.appendix / "data_attempts.csv")
        self.assertGreaterEqual(len(attempts), 3)
        for att in attempts:
            self.assertEqual(att["target_series"], f"{doi} full text")
            self.assertNotIn("publisher request", att["target_series"])

        # Offline Context.download with target preserves target; without target defaults to "<provider> request"
        with self.assertRaises(base.ProviderUnavailable):
            self.ctx(HEURISMA_OFFLINE="1").download("publisher", "https://pub.example/x.pdf", "x.pdf", target=f"{doi} full text")
        self.assertEqual(_read_csv(self.appendix / "data_attempts.csv")[-1]["target_series"], f"{doi} full text")

        with self.assertRaises(base.ProviderUnavailable):
            self.ctx(HEURISMA_OFFLINE="1").download("openalex", "https://api.openalex.org/works", "y.json")
        self.assertEqual(_read_csv(self.appendix / "data_attempts.csv")[-1]["target_series"], "openalex request")

    def _run_with_pinned_routing(
        self,
        dns_map: dict[str, list[str]],
        port_map: dict[tuple[str, int], int],
        fn: object,
    ) -> list[tuple[str, int]]:
        """Intercept getaddrinfo + socket.create_connection so public test IPs route cleanly to local test servers."""
        connected: list[tuple[str, int]] = []
        real_create = socket.create_connection

        def fake_getaddrinfo(host: object, port: object, *args: object, **kwargs: object) -> list[tuple[object, ...]]:
            h = str(host)
            if h in dns_map:
                out = []
                for ip in dns_map[h]:
                    fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
                    sa = (ip, int(port or 0), 0, 0) if fam == socket.AF_INET6 else (ip, int(port or 0))
                    out.append((fam, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sa))
                return out
            try:
                ipaddress.ip_address(h)
            except ValueError as exc:
                raise socket.gaierror(f"unmocked host {h!r}") from exc
            fam = socket.AF_INET6 if ":" in h else socket.AF_INET
            sa = (h, int(port or 0), 0, 0) if fam == socket.AF_INET6 else (h, int(port or 0))
            return [(fam, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sa)]

        def fake_create_connection(address: tuple[str, int], *args: object, **kwargs: object) -> socket.socket:
            ip, port = address[0], int(address[1])
            connected.append((ip, port))
            if (ip, port) in port_map:
                return real_create(("127.0.0.1", port_map[(ip, port)]), *args, **kwargs)
            raise AssertionError(f"unexpected socket.create_connection target: {address!r}")

        with mock.patch.object(socket, "getaddrinfo", side_effect=fake_getaddrinfo), mock.patch.object(
            socket, "create_connection", side_effect=fake_create_connection
        ):
            fn()  # type: ignore[operator]
        return connected

    def test_cross_host_public_redirect_repins_each_hop_and_strips_sensitive_headers(self) -> None:
        srv1 = _RedirectTestServer()
        srv2 = _RedirectTestServer()
        self.addCleanup(srv1.stop)
        self.addCleanup(srv2.stop)

        pdf = (papers_server.FIXTURES / "sample.pdf").read_bytes()
        srv1.routes["/10.1007/paper"] = (
            302,
            b"",
            {"Location": f"http://pub.example:{srv2.port}/article.pdf"},
        )
        srv2.routes["/article.pdf"] = (200, pdf, {"Content-Type": "application/pdf"})

        dns_map = {
            "doi.example": ["93.184.216.34"],
            "pub.example": ["93.184.216.35"],
        }
        port_map = {
            ("93.184.216.34", srv1.port): srv1.port,
            ("93.184.216.35", srv2.port): srv2.port,
        }

        result: list[Path | None] = []

        def act() -> None:
            result.append(
                fetch_lib.fetch(
                    "10.1007/paper full text",
                    "publisher",
                    f"http://doi.example:{srv1.port}/10.1007/paper",
                    "papers/paper.pdf",
                    self.appendix,
                    headers={"Authorization": "Bearer secret", "Cookie": "sid=xyz", "Accept": "application/pdf"},
                    allow_private=False,
                    allowed_hosts=("127.0.0.1",),
                    backoff=0.0,
                )
            )

        connected = self._run_with_pinned_routing(dns_map, port_map, act)
        self.assertIsNotNone(result[0])
        assert result[0] is not None
        self.assertEqual(result[0].read_bytes(), pdf)
        self.assertEqual(connected, [("93.184.216.34", srv1.port), ("93.184.216.35", srv2.port)])

        self.assertEqual(srv1.requests[0][1].get("Host"), f"doi.example:{srv1.port}")
        self.assertEqual(srv1.requests[0][1].get("Authorization"), "Bearer secret")
        self.assertEqual(srv2.requests[0][1].get("Host"), f"pub.example:{srv2.port}")
        self.assertIsNone(srv2.requests[0][1].get("Authorization"))
        self.assertIsNone(srv2.requests[0][1].get("Cookie"))
        self.assertEqual(srv2.requests[0][1].get("Accept"), "application/pdf")

    def test_four_redirect_hops_succeed_and_five_redirect_hops_are_refused(self) -> None:
        srv = _RedirectTestServer()
        self.addCleanup(srv.stop)
        pdf = (papers_server.FIXTURES / "sample.pdf").read_bytes()
        hosts = ["h0.example", "h1.example", "h2.example", "h3.example", "h4.example", "h5.example"]
        ips = [f"93.184.216.{30 + i}" for i in range(6)]
        dns_map = {h: [ip] for h, ip in zip(hosts, ips)}
        port_map = {(ip, srv.port): srv.port for ip in ips}

        for i in range(5):
            srv.routes[f"/hop{i}"] = (302, b"", {"Location": f"http://{hosts[i + 1]}:{srv.port}/hop{i + 1}"})
        srv.routes["/hop4_ok"] = (200, pdf, {"Content-Type": "application/pdf"})
        srv.routes["/hop5"] = (200, pdf, {"Content-Type": "application/pdf"})
        # 4 hops: h0 -> h1 -> h2 -> h3 -> h4 (/hop4_ok)
        srv.routes["/hop3_ok"] = (302, b"", {"Location": f"http://{hosts[4]}:{srv.port}/hop4_ok"})
        srv.routes["/hop2_ok"] = (302, b"", {"Location": f"http://{hosts[3]}:{srv.port}/hop3_ok"})
        srv.routes["/hop1_ok"] = (302, b"", {"Location": f"http://{hosts[2]}:{srv.port}/hop2_ok"})
        srv.routes["/hop0_ok"] = (302, b"", {"Location": f"http://{hosts[1]}:{srv.port}/hop1_ok"})

        res_ok: list[Path | None] = []
        res_too_many: list[Path | None] = []

        def act_ok() -> None:
            res_ok.append(
                fetch_lib.fetch(
                    "4-hop", "pub", f"http://h0.example:{srv.port}/hop0_ok", "papers/ok4.pdf",
                    self.appendix, allow_private=False, backoff=0.0,
                )
            )

        def act_too_many() -> None:
            res_too_many.append(
                fetch_lib.fetch(
                    "5-hop", "pub", f"http://h0.example:{srv.port}/hop0", "papers/bad5.pdf",
                    self.appendix, allow_private=False, backoff=0.0, retries=2,
                )
            )

        self._run_with_pinned_routing(dns_map, port_map, act_ok)
        self.assertIsNotNone(res_ok[0])

        srv.requests.clear()
        self._run_with_pinned_routing(dns_map, port_map, act_too_many)
        self.assertIsNone(res_too_many[0])
        last = _read_csv(self.appendix / "data_attempts.csv")[-1]
        self.assertEqual(last["outcome"], "rejected")
        self.assertRegex(last["failure_reason"], r"(?i)redirect")
        # Not retried and /hop5 never fetched
        self.assertEqual([r[0] for r in srv.requests], ["/hop0", "/hop1", "/hop2", "/hop3", "/hop4"])

    def test_redirect_to_private_loopback_metadata_or_non_http_is_refused_without_connecting(self) -> None:
        srv = _RedirectTestServer()
        self.addCleanup(srv.stop)
        dns_map = {
            "doi.example": ["93.184.216.34"],
            "rebind.example": ["93.184.216.35", "127.0.0.1"],
        }
        port_map = {("93.184.216.34", srv.port): srv.port}

        bad_targets = [
            f"http://127.0.0.1:{srv.port}/secret",
            f"http://[::1]:{srv.port}/secret",
            "http://10.0.0.1/secret",
            "http://169.254.169.254/latest/meta-data/",
            f"http://localhost:{srv.port}/secret",
            f"http://rebind.example:{srv.port}/secret",
            "ftp://doi.example/x.pdf",
            "file:///etc/passwd",
            "javascript:alert(1)",
        ]
        for idx, target in enumerate(bad_targets):
            route = f"/bad{idx}"
            srv.routes[route] = (302, b"", {"Location": target})
            with self.subTest(target=target):
                srv.requests.clear()
                res: list[Path | None] = []

                def act() -> None:
                    res.append(
                        fetch_lib.fetch(
                            "bad-redir", "pub", f"http://doi.example:{srv.port}{route}",
                            f"papers/bad{idx}.pdf", self.appendix, allow_private=False, retries=2, backoff=0.0,
                        )
                    )

                connected = self._run_with_pinned_routing(dns_map, port_map, act)
                self.assertIsNone(res[0])
                self.assertEqual(connected, [("93.184.216.34", srv.port)])
                self.assertEqual(len(srv.requests), 1)
                last = _read_csv(self.appendix / "data_attempts.csv")[-1]
                self.assertEqual(last["outcome"], "rejected", last)
                self.assertRegex(last["failure_reason"], r"(?i)redirect", last)

    def test_pinned_https_handler_uses_bare_hostname_for_sni_and_formats_host_header(self) -> None:
        import urllib.request

        h = fetch_lib._PinnedHTTPSHandler("93.184.216.35")
        req = urllib.request.Request("https://pub.example:8443/article.pdf")
        seen: dict[str, object] = {}

        def fake_do_open(make_conn: object, request: object) -> None:
            conn = make_conn(request.host, timeout=5)  # type: ignore[operator, attr-defined]
            seen["host"] = conn.host
            seen["port"] = conn.port
            seen["pinned_host"] = conn._pinned_host
            fake_sock = mock.MagicMock()
            wrapped_sock = mock.MagicMock()
            fake_ctx = mock.MagicMock()
            fake_ctx.wrap_socket.return_value = wrapped_sock
            conn._context = fake_ctx
            with mock.patch.object(socket, "create_connection", return_value=fake_sock):
                conn.connect()
            seen["sni"] = fake_ctx.wrap_socket.call_args.kwargs.get("server_hostname")
            hdrs: list[tuple[str, str]] = []
            with mock.patch.object(conn, "putheader", side_effect=lambda k, v: hdrs.append((k, str(v)))):
                with mock.patch.object(fetch_lib.http.client.HTTPConnection, "putrequest", return_value=None):
                    conn.putrequest("GET", "/article.pdf")
            seen["host_header"] = dict(hdrs).get("Host")
            return None

        with mock.patch.object(h, "do_open", side_effect=fake_do_open):
            h.https_open(req)

        self.assertEqual(seen["host"], "93.184.216.35")
        self.assertEqual(seen["port"], 8443)
        self.assertEqual(seen["pinned_host"], "pub.example")
        self.assertEqual(seen["sni"], "pub.example")
        self.assertEqual(seen["host_header"], "pub.example:8443")

    def test_papers_fulltext_follows_doi_org_cross_host_redirect(self) -> None:
        srv_doi = _RedirectTestServer()
        srv_pub = _RedirectTestServer()
        self.addCleanup(srv_doi.stop)
        self.addCleanup(srv_pub.stop)

        pdf = (papers_server.FIXTURES / "sample.pdf").read_bytes()
        srv_doi.routes["/10.1007/paper"] = (302, b"", {"Location": f"http://pub.example:{srv_pub.port}/paper.pdf"})
        srv_pub.routes["/paper.pdf"] = (200, pdf, {"Content-Type": "application/pdf"})

        dns_map = {"doi.example": ["93.184.216.34"], "pub.example": ["93.184.216.35"]}
        port_map = {
            ("93.184.216.34", srv_doi.port): srv_doi.port,
            ("93.184.216.35", srv_pub.port): srv_pub.port,
        }

        rec = {
            **base.empty_record(),
            "doi": "10.1007/paper",
            "title": "Redirected Paper",
            "work_type": "article",
            "is_oa": "true",
            "oa_url": f"http://doi.example:{srv_doi.port}/10.1007/paper",
            "oa_urls": f"http://doi.example:{srv_doi.port}/10.1007/paper",
            "providers": "openalex",
        }
        papers._write_atomic(self.appendix / "papers.csv", contracts.PAPER_COLS, [rec])

        saved: list[Path | None] = []

        def act() -> None:
            saved.append(papers.fulltext(self.ctx(), rec))

        connected = self._run_with_pinned_routing(dns_map, port_map, act)
        self.assertIsNotNone(saved[0])
        assert saved[0] is not None
        self.assertEqual(saved[0].read_bytes(), pdf)
        self.assertEqual(connected, [("93.184.216.34", srv_doi.port), ("93.184.216.35", srv_pub.port)])

    def test_ipv6_pinned_ip_on_default_port_works_and_avoids_invalid_url(self) -> None:
        conn_http = fetch_lib._PinnedHTTPConnection("ipv6.example", "2606:4700:4700::abcd", port=None)
        self.assertEqual(conn_http.host, "2606:4700:4700::abcd")
        self.assertEqual(conn_http.port, 80)

        conn_https = fetch_lib._PinnedHTTPSConnection("ipv6.example", "2606:4700:4700::abcd", port=None)
        self.assertEqual(conn_https.host, "2606:4700:4700::abcd")
        self.assertEqual(conn_https.port, 443)

        srv = _RedirectTestServer()
        self.addCleanup(srv.stop)
        pdf = (papers_server.FIXTURES / "sample.pdf").read_bytes()
        srv.routes["/paper.pdf"] = (200, pdf, {"Content-Type": "application/pdf"})

        dns_map = {"ipv6.example": ["2606:4700:4700::abcd"]}
        port_map = {("2606:4700:4700::abcd", 80): srv.port}
        res: list[Path | None] = []

        def act() -> None:
            res.append(
                fetch_lib.fetch(
                    "ipv6",
                    "pub",
                    "http://ipv6.example/paper.pdf",
                    "papers/ipv6.pdf",
                    self.appendix,
                    headers={"Host": "spoofed.example"},
                    allow_private=False,
                    backoff=0.0,
                )
            )

        connected = self._run_with_pinned_routing(dns_map, port_map, act)
        self.assertIsNotNone(res[0])
        assert res[0] is not None
        self.assertEqual(res[0].read_bytes(), pdf)
        self.assertEqual(connected, [("2606:4700:4700::abcd", 80)])
        self.assertEqual(srv.requests[0][1].get("Host"), "ipv6.example")

    def test_malformed_initial_and_redirect_urls_are_refused_without_crashing(self) -> None:
        srv = _RedirectTestServer()
        self.addCleanup(srv.stop)
        dns_map = {"doi.example": ["93.184.216.34"]}
        port_map = {("93.184.216.34", srv.port): srv.port}

        # Initial malformed URLs return None cleanly instead of raising ValueError/InvalidURL
        for bad_init in ("http://127.0.0.1:badport/ok", "http://[::1/ok"):
            with self.subTest(bad_init=bad_init):
                self.assertIsNone(
                    fetch_lib.fetch(
                        "bad-init", "pub", bad_init, "papers/bad_init.pdf",
                        self.appendix, allow_private=False, retries=1, backoff=0.0,
                    )
                )
                last = _read_csv(self.appendix / "data_attempts.csv")[-1]
                self.assertEqual(last["outcome"], "rejected", last)

        # Malformed redirect Location targets return None cleanly and log rejected + redirect
        for idx, bad_loc in enumerate(("http://pub.example:badport/x", "http://[::1/x")):
            route = f"/malformed{idx}"
            srv.routes[route] = (302, b"", {"Location": bad_loc})
            with self.subTest(bad_loc=bad_loc):
                res: list[Path | None] = []

                def act() -> None:
                    res.append(
                        fetch_lib.fetch(
                            "bad-loc", "pub", f"http://doi.example:{srv.port}{route}",
                            f"papers/mal{idx}.pdf", self.appendix, allow_private=False, retries=1, backoff=0.0,
                        )
                    )

                connected = self._run_with_pinned_routing(dns_map, port_map, act)
                self.assertIsNone(res[0])
                self.assertEqual(connected, [("93.184.216.34", srv.port)])
                last = _read_csv(self.appendix / "data_attempts.csv")[-1]
                self.assertEqual(last["outcome"], "rejected", last)
                self.assertRegex(last["failure_reason"], r"(?i)redirect", last)

    def test_cgnat_mapped_unspecified_redirects_refused_and_relative_307_308_and_404_clean(self) -> None:
        srv = _RedirectTestServer()
        self.addCleanup(srv.stop)
        pdf = (papers_server.FIXTURES / "sample.pdf").read_bytes()
        dns_map = {
            "doi.example": ["93.184.216.34"],
            "cgnat.example": ["100.64.0.1"],
            "mapped.example": ["::ffff:127.0.0.1"],
        }
        port_map = {("93.184.216.34", srv.port): srv.port}

        blocked_locs = [
            "http://100.64.0.1/secret",
            f"http://cgnat.example:{srv.port}/secret",
            "http://[::ffff:127.0.0.1]/secret",
            f"http://mapped.example:{srv.port}/secret",
            "http://0.0.0.0/secret",
        ]
        for idx, loc in enumerate(blocked_locs):
            route = f"/cgnat{idx}"
            srv.routes[route] = (307, b"", {"Location": loc})
            with self.subTest(loc=loc):
                res: list[Path | None] = []

                def act() -> None:
                    res.append(
                        fetch_lib.fetch(
                            "cgnat", "pub", f"http://doi.example:{srv.port}{route}",
                            f"papers/cg{idx}.pdf", self.appendix, allow_private=False, retries=0, backoff=0.0,
                        )
                    )

                connected = self._run_with_pinned_routing(dns_map, port_map, act)
                self.assertIsNone(res[0])
                self.assertEqual(connected, [("93.184.216.34", srv.port)])
                last = _read_csv(self.appendix / "data_attempts.csv")[-1]
                self.assertEqual(last["outcome"], "rejected", last)
                self.assertRegex(last["failure_reason"], r"(?i)redirect", last)

        # Relative redirect chain across 307 -> 308 -> 200 succeeds cleanly
        srv.routes["/dir/start"] = (307, b"", {"Location": "sub/mid"})
        srv.routes["/dir/sub/mid"] = (308, b"", {"Location": "../final.pdf"})
        srv.routes["/dir/final.pdf"] = (200, pdf, {"Content-Type": "application/pdf"})
        res_rel: list[Path | None] = []

        def act_rel() -> None:
            res_rel.append(
                fetch_lib.fetch(
                    "rel", "pub", f"http://doi.example:{srv.port}/dir/start",
                    "papers/rel.pdf", self.appendix, allow_private=False, backoff=0.0,
                )
            )

        self._run_with_pinned_routing(dns_map, port_map, act_rel)
        self.assertIsNotNone(res_rel[0])
        assert res_rel[0] is not None
        self.assertEqual(res_rel[0].read_bytes(), pdf)

        # Non-redirect 404 closes HTTPError.fp cleanly (verified under -W error::ResourceWarning)
        srv.routes["/missing.pdf"] = (404, b"not here", {"Content-Type": "text/plain"})
        res_404: list[Path | None] = []

        def act_404() -> None:
            res_404.append(
                fetch_lib.fetch(
                    "nf", "pub", f"http://doi.example:{srv.port}/missing.pdf",
                    "papers/nf.pdf", self.appendix, allow_private=False, backoff=0.0,
                )
            )

        self._run_with_pinned_routing(dns_map, port_map, act_404)
        self.assertIsNone(res_404[0])
        self.assertEqual(_read_csv(self.appendix / "data_attempts.csv")[-1]["outcome"], "HTTP 404")

    def test_pinned_http_wire_sends_single_host_header(self) -> None:
        import urllib.request

        def capture_request(target_url: str, via_fetch: bool) -> bytes:
            raw_chunks: list[bytes] = []
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(5.0)
            port = int(listener.getsockname()[1])

            def serve_once() -> None:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                with conn:
                    conn.settimeout(5.0)
                    buf = b""
                    while b"\r\n\r\n" not in buf:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        buf += chunk
                    raw_chunks.append(buf)
                    body = b"%PDF-1.4 wire test"
                    conn.sendall(
                        b"HTTP/1.1 200 OK\r\n"
                        b"Content-Type: application/pdf\r\n"
                        + f"Content-Length: {len(body)}\r\n".encode("ascii")
                        + b"Connection: close\r\n\r\n"
                        + body
                    )

            srv_thread = threading.Thread(target=serve_once, daemon=True)
            srv_thread.start()
            try:
                dns_map = {"pub.example": ["93.184.216.35"]}
                port_map = {("93.184.216.35", port): port}
                url = target_url.format(port=port)
                if via_fetch:
                    res: list[Path | None] = []

                    def act() -> None:
                        res.append(
                            fetch_lib.fetch(
                                "wire-host",
                                "pub",
                                url,
                                "papers/wire.pdf",
                                self.appendix,
                                headers={"Host": "spoofed.example"},
                                allow_private=False,
                                backoff=0.0,
                            )
                        )

                    self._run_with_pinned_routing(dns_map, port_map, act)
                    self.assertIsNotNone(res[0])
                else:
                    def act_handler() -> None:
                        opener = urllib.request.build_opener(fetch_lib._PinnedHTTPHandler("93.184.216.35"))
                        req = urllib.request.Request(url, headers={"Host": "spoofed.example"})
                        with opener.open(req, timeout=5) as resp:
                            self.assertEqual(resp.read(), b"%PDF-1.4 wire test")

                    self._run_with_pinned_routing(dns_map, port_map, act_handler)
            finally:
                srv_thread.join(timeout=5.0)
                listener.close()

            self.assertEqual(len(raw_chunks), 1)
            raw_req = raw_chunks[0]
            raw_lower = raw_req.lower()
            self.assertEqual(raw_lower.count(b"\r\nhost:"), 1, raw_req)
            self.assertIn(f"Host: pub.example:{port}\r\n".encode("ascii"), raw_req)
            self.assertNotIn(b"spoofed.example", raw_lower)
            return raw_req

        capture_request("http://pub.example:{port}/paper.pdf", via_fetch=True)
        capture_request("http://pub.example:{port}/direct.pdf", via_fetch=False)

    def test_allow_private_redirect_with_malformed_ipv6_location_is_refused_cleanly(self) -> None:
        srv = _RedirectTestServer()
        self.addCleanup(srv.stop)
        for code in (302, 307):
            route = f"/bad_ipv6_{code}"
            srv.routes[route] = (code, b"", {"Location": "http://[::1/x"})
            with self.subTest(code=code):
                res = fetch_lib.fetch(
                    "bad-redir-priv",
                    "pub",
                    f"http://127.0.0.1:{srv.port}{route}",
                    f"papers/bad_priv_{code}.pdf",
                    self.appendix,
                    allow_private=True,
                    retries=1,
                    backoff=0.0,
                )
                self.assertIsNone(res)
                last = _read_csv(self.appendix / "data_attempts.csv")[-1]
                self.assertEqual(last["outcome"], "rejected", last)
                self.assertRegex(last["failure_reason"], r"(?i)redirect", last)


if __name__ == "__main__":
    unittest.main()
