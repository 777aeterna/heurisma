"""Shared layer of the paper connector: DOI normalisation, credential redaction, one request context for all providers.

Every call goes through ``Context.get`` -> ``fetch_lib.fetch``: retries with backoff, a size limit, an atomic write, a
SHA-256 row in ``download_log.csv`` and a dated failure row in ``data_attempts.csv``. The raw response is kept under
``appendix/data/papers/raw/`` so the run can be replayed offline. Credentials are redacted from everything logged.
"""

from __future__ import annotations

import hashlib
import html
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import unquote, urlparse, urlsplit

_SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
import fetch_lib  # noqa: E402
import local_data  # noqa: E402
from contracts import PAPER_COLS  # noqa: E402

Record = dict[str, str]

# arXiv answers a burst with 429 and recovers slowly: wait three times longer between retries than for other providers
DEFAULT_BACKOFF_SCALE: dict[str, float] = {"arxiv": 3.0}
DEFAULT_MIN_INTERVAL: dict[str, float] = {"arxiv": 3.0, "crossref": 0.2, "openalex": 0.1, "europepmc": 0.1, "unpaywall": 0.1}
_CONSERVATIVE_ORDER = ("preprint", "report", "other", "conference", "dataset", "book", "article")
_TYPE_MAP = {
    "article": "article", "journal-article": "article", "review": "article", "letter": "article",
    "preprint": "preprint", "posted-content": "preprint",
    "report": "report", "working-paper": "report", "report-component": "report",
    "conference-paper": "conference", "proceedings-article": "conference", "proceedings": "conference",
    "book": "book", "book-chapter": "book", "monograph": "book", "edited-book": "book", "reference-book": "book",
    "dataset": "dataset",
}


class ProviderUnavailable(Exception):
    """A provider could not be reached or answered with an error; the cause is logged in data_attempts.csv."""


class NotFound(ProviderUnavailable):
    """The provider answered 404: the work is not in its catalogue."""


_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s?#]+")
_DOI_PREFIX_OK = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:?\s*|[(\[<])?$", re.IGNORECASE)


def normalize_doi(text: Any) -> str | None:
    """One canonical (lower-case, bare) DOI from any common spelling, or None.

    Accepts ``https://doi.org/…``, ``doi:…``, bracketed or punctuated DOIs; parentheses, ``<``/``>`` and ``;`` inside
    a DOI (old SICI DOIs) survive, while an unbalanced trailing bracket or punctuation is dropped."""
    if not isinstance(text, str) or not text.strip():
        return None
    s = re.sub(r"^<(.+)>$", r"\1", text.strip())
    m = _DOI_RE.search(s)
    if not m or not _DOI_PREFIX_OK.match(s[: m.start()].strip()):
        return None
    doi = m.group(0)
    while doi:
        if doi[-1] in ".,;:":
            doi = doi[:-1]
        elif doi[-1] in ")]>" and doi.count({")": "(", "]": "[", ">": "<"}[doi[-1]]) < doi.count(doi[-1]):
            doi = doi[:-1]
        else:
            break
    return doi.lower() if _DOI_RE.fullmatch(doi) else None


_PMC_HOSTS = frozenset({
    "pmc.ncbi.nlm.nih.gov",
    "www.ncbi.nlm.nih.gov",
    "ncbi.nlm.nih.gov",
    "europepmc.org",
    "www.europepmc.org",
})
_BARE_PMCID_RE = re.compile(r"^PMC(\d{1,12})$", re.IGNORECASE | re.ASCII)
_NCBI_PMC_PATH_RE = re.compile(r"^/pmc/articles/(?:PMC)?(\d{1,12})(?:/|$)", re.IGNORECASE | re.ASCII)
_PMC_SUBDOMAIN_PATH_RE = re.compile(r"^/(?:pmc/)?articles/(?:PMC)?(\d{1,12})(?:/|$)", re.IGNORECASE | re.ASCII)
_EPMC_PATH_RE = re.compile(r"^/(?:(?:pmc/)?articles/PMC|article/PMC/)(\d{1,12})(?:/|$)", re.IGNORECASE | re.ASCII)


def normalize_pmcid(raw: Any) -> str:
    """Canonical ``PMC<digits>`` from a bare PMCID or a trusted NCBI/Europe PMC article URL, else ``""``."""
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    if not s:
        return ""
    if m := _BARE_PMCID_RE.fullmatch(s):
        return f"PMC{m.group(1)}"
    try:
        parsed = urlparse(s)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in ("http", "https"):
        return ""
    host = (parsed.hostname or "").lower()
    if host not in _PMC_HOSTS:
        return ""
    path = parsed.path or ""
    if host == "pmc.ncbi.nlm.nih.gov":
        m = _PMC_SUBDOMAIN_PATH_RE.match(path)
    elif host in ("ncbi.nlm.nih.gov", "www.ncbi.nlm.nih.gov"):
        m = _NCBI_PMC_PATH_RE.match(path)
    else:
        m = _EPMC_PATH_RE.match(path)
    return f"PMC{m.group(1)}" if m else ""


def record_key(text: Any) -> str | None:
    """The registry key of a work: its DOI, or ``arxiv:<id>`` / ``openalex:<id>`` for works that have none."""
    doi = normalize_doi(text)
    if doi:
        return doi
    if isinstance(text, str):
        m = re.match(r"^(arxiv|openalex|epmc):(\S+)$", text.strip(), re.IGNORECASE)
        if m:
            prefix, ident = m.group(1).lower(), m.group(2).lower()
            if prefix == "arxiv":
                ident = re.sub(r"v\d+$", "", ident)
                if not ident:
                    return None
            return f"{prefix}:{ident}"
    return None


# Publisher view and file suffixes that follow a DOI inside a URL and are not part of it.
_DOI_URL_SUFFIX = re.compile(r"(?:(?:/(?:full(?:text)?|pdf|epdf|abstract))|\.(?:pdf|html?|xml|epub|full))+$", re.IGNORECASE)
# new style (2401.08922) and old style (cond-mat/0407717, math.GT/0309136) identifiers; nothing else reaches a URL
ARXIV_ID_RE = re.compile(r"^(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?$", re.IGNORECASE | re.ASCII)
_ARXIV_HOSTS = frozenset({"arxiv.org", "www.arxiv.org", "export.arxiv.org"})
_ARXIV_PATH = re.compile(r"^/(?:abs|pdf|html)/(.+?)(?:v\d+)?(?:\.pdf)?$", re.IGNORECASE)
_HAS_SCHEME = re.compile(r"^(?:[a-z][a-z0-9+.-]*:)?//", re.IGNORECASE)
_ARXIV_DOI = re.compile(r"^(?:10\.48550/arxiv\.|arxiv:)(.+?)(?:v\d+)?$", re.IGNORECASE)
_OPENALEX_URL = re.compile(r"openalex\.org/(W\d+)", re.IGNORECASE)
_EPMC_URL = re.compile(r"europepmc\.org/article/([A-Za-z]+)/([^\s?#/]+)", re.IGNORECASE)


def _split_url(url: str) -> tuple[str, str]:
    """``(hostname, path)`` of a URL, also when it is written without a scheme; two empty strings when it cannot be parsed."""
    text = url.strip()
    try:
        parts = urlsplit(text if _HAS_SCHEME.match(text) else f"//{text}")
        return parts.hostname or "", parts.path
    except ValueError:
        return "", ""


def is_arxiv_host(url: str) -> bool:
    """True when the host of ``url`` is arXiv itself; ``arxiv.org`` elsewhere in the URL does not count."""
    return _split_url(url)[0] in _ARXIV_HOSTS


def _arxiv_url_id(url: str) -> str | None:
    """The identifier part (not yet validated) of an arXiv ``abs``/``pdf``/``html`` URL, without version or ``.pdf``."""
    if not is_arxiv_host(url):
        return None
    m = _ARXIV_PATH.match(_split_url(url)[1])
    return m.group(1).lower() if m else None


def arxiv_id_from_doi(text: Any) -> str | None:
    """Return bare arXiv identifier (e.g. '2312.09766') when ``text`` is an arXiv DataCite DOI (10.48550/arXiv.<id>),
    an ``arxiv:<id>`` key, or an ``arxiv.org/abs|pdf/<id>`` URL; else None."""
    if not isinstance(text, str) or not text.strip():
        return None
    key = record_key(text) or key_from_url(text) or text.strip()
    m = _ARXIV_DOI.match(key)
    if m and ARXIV_ID_RE.fullmatch(m.group(1)):
        return m.group(1).lower()
    bare = re.split(r"[?#]", text.strip(), maxsplit=1)[0].rstrip("/")
    ident = _arxiv_url_id(bare)
    if ident and ARXIV_ID_RE.fullmatch(ident):
        return ident
    return None


def url_for_key(key: str) -> str:
    """The link ``sources.csv`` carries for a registry key: doi.org for a DOI, and the database's own page for a work without one."""
    if key.startswith("arxiv:"):
        return f"https://arxiv.org/abs/{key[len('arxiv:'):]}"
    if key.startswith("openalex:"):
        return f"https://openalex.org/{key[len('openalex:'):].upper()}"
    if key.startswith("epmc:"):
        source, _, ident = key[len("epmc:"):].partition(":")
        return f"https://europepmc.org/article/{source.upper()}/{ident}"
    return f"https://doi.org/{key}" if normalize_doi(key) else key


def key_from_url(url: Any) -> str | None:
    """The registry key a source URL stands for: the inverse of ``url_for_key``, but a DOI is found *anywhere* in the URL
    (a publisher link such as ``https://publisher.example/articles/10.1234/x`` names the same work as ``doi.org/10.1234/x``)."""
    text = unquote(str(url or "")).strip()
    if not text:
        return None
    bare = re.split(r"[?#]", text, maxsplit=1)[0].rstrip("/")
    if ident := _arxiv_url_id(bare):
        return f"arxiv:{ident}"  # a malformed id keeps its key, so `verify` still reports the reference as unresolved
    if m := _OPENALEX_URL.search(text):
        return f"openalex:{m.group(1).lower()}"
    if m := _EPMC_URL.search(text):
        return f"epmc:{m.group(1).lower()}:{m.group(2).lower()}"
    if m := _DOI_RE.search(text):
        found = re.split(r"[?#]", m.group(0), maxsplit=1)[0].rstrip("/")
        if "?" in text[: m.start()]:  # a DOI inside a query string ends where the next parameter starts
            found = found.split("&", 1)[0]
        return normalize_doi(_DOI_URL_SUFFIX.sub("", found))
    return None


def key_from_row(row: Mapping[str, Any]) -> str | None:
    """The registry key of a ``sources.csv`` row: a valid explicit ``doi`` column wins over whatever the URL spells."""
    return normalize_doi(row.get("doi")) or key_from_url(row.get("url") or "")


def join_tokens(*groups: str, sort: bool = False) -> str:
    """Deduplicate semicolon-separated tokens across ``groups``, preserving order (or sorting)."""
    seen: list[str] = []
    seen_set: set[str] = set()
    for group in groups:
        for raw in (group or "").split(";"):
            tok = raw.strip()
            if tok and tok not in seen_set:
                seen_set.add(tok)
                seen.append(tok)
    return ";".join(sorted(seen) if sort else seen)


def all_record_keys(rec: Mapping[str, str]) -> set[str]:
    """Return every canonical registry key for ``rec`` (primary ``doi``, ``alt_ids``, and arXiv equivalents)."""
    keys: set[str] = set()
    raw_tokens: list[str] = []
    doi = (rec.get("doi") or "").strip()
    if doi:
        raw_tokens.append(doi)
    for tok in (rec.get("alt_ids") or "").split(";"):
        tok = tok.strip()
        if tok:
            raw_tokens.append(tok)
    for item in raw_tokens:
        k = record_key(item) or item.lower()
        if k:
            keys.add(k)
    url_tokens: list[str] = []
    oa_url = (rec.get("oa_url") or "").strip()
    if oa_url:
        url_tokens.append(oa_url)
    for tok in (rec.get("oa_urls") or "").split(";"):
        tok = tok.strip()
        if tok:
            url_tokens.append(tok)
    for item in [*list(keys), *url_tokens]:
        aid = arxiv_id_from_doi(item)
        if aid:
            keys.add(f"arxiv:{aid}")
            keys.add(f"10.48550/arxiv.{aid}")
    return keys


_SECRET_ENV = ("HEURISMA_OPENALEX_KEY", "HEURISMA_MAILTO")
HEURISMA_ENV_KEYS = (
    "HEURISMA_OPENALEX_KEY",
    "HEURISMA_MAILTO",
    "HEURISMA_OFFLINE",
    "HEURISMA_BACKOFF",
    "HEURISMA_OPENALEX_URL",
    "HEURISMA_CROSSREF_URL",
    "HEURISMA_EUROPEPMC_URL",
    "HEURISMA_ARXIV_URL",
    "HEURISMA_UNPAYWALL_URL",
)


def heurisma_env() -> dict[str, str]:
    """Read only the explicit allowlist of HEURISMA_* configuration variables from the environment."""
    out: dict[str, str] = {}
    for key in HEURISMA_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            out[key] = val
    return out


def redact(text: str, env: Mapping[str, str] | None = None) -> str:
    """Remove credentials from a string that is about to be logged: query parameters, URL userinfo and the env values themselves."""
    env = heurisma_env() if env is None else env
    out = fetch_lib.scrub_text(text)  # credential-like query values, and userinfo of any scheme up to its last "@"
    for name in _SECRET_ENV:
        value = (env.get(name) or "").strip()
        if len(value) >= 4:
            out = out.replace(value, "REDACTED")
    return out


def as_dict(value: Any) -> dict[str, Any]:
    """``value`` if it is a dict, else ``{}``: a field of the wrong type in an API payload is a missing field, not a crash."""
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list[Any]:
    """``value`` if it is a list, a one-item list for a lone string or dict, else ``[]``."""
    if isinstance(value, list):
        return value
    return [value] if isinstance(value, (str, dict)) and value else []


def clean_text(value: Any, limit: int = 500) -> str:
    """Text that came from an API, made safe to write to a CSV and to print: non-printable control and bidi-override
    characters collapse to a space, the length is capped, and a leading ``=``, ``+``, ``-`` or ``@`` is neutralised
    with an apostrophe (spreadsheet formula injection)."""
    raw = value if isinstance(value, str) else ""
    printable = "".join(ch if ch.isprintable() else " " for ch in raw)
    text = re.sub(r"\s+", " ", printable).strip()[:limit]
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def backoff_seconds(env: Mapping[str, str]) -> float:
    """``HEURISMA_BACKOFF`` as a non-negative number of seconds; a missing, empty or unusable value means 1.0."""
    raw = (env.get("HEURISMA_BACKOFF") or "").strip()
    try:
        value = float(raw) if raw else 1.0
    except ValueError:
        return 1.0
    if value != value or value in (float("inf"), float("-inf")):
        return 1.0
    return max(0.0, value)


def empty_record() -> Record:
    """A record with every registry column plus ``abstract`` (kept in the raw cache, never written to papers.csv)."""
    rec = {c: "" for c in PAPER_COLS}
    rec["abstract"] = ""
    return rec


_TITLE_STOP = {"the", "and", "for", "with", "from", "that", "this", "are", "was", "were", "into", "its", "their", "than", "then"}
_LABEL_RE = re.compile(
    r"\((?:abstract only|preprint|report|web summary|metadata only|arXiv preprint full text)\)",
    re.IGNORECASE,
)


def _title_words(title: str) -> set[str]:
    cleaned = _LABEL_RE.sub(" ", title.lower())
    return {w for w in re.findall(r"[^\W_]{3,}", cleaned) if w not in _TITLE_STOP}


def title_overlap(a: str, b: str) -> float:
    """Share of the shorter title's words that the other title has (labels such as "(abstract only)" are ignored)."""
    wa, wb = _title_words(a), _title_words(b)
    return len(wa & wb) / min(len(wa), len(wb)) if wa and wb else 0.0


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def map_work_type(raw: Any) -> str:
    """The registry work type of a database's ``type``: ``""`` when it gave none (unknown), ``other`` when it gave one we do not map."""
    text = str(raw or "").strip().lower()
    return _TYPE_MAP.get(text, "other") if text else ""


def most_conservative_type(types: list[str]) -> str:
    present = [t for t in types if t]
    for t in _CONSERVATIVE_ORDER:
        if t in present:
            return t
    return present[0] if present else ""


def abstract_from_inverted_index(index: Any) -> str:
    """Rebuild an abstract from OpenAlex's ``{word: [positions]}`` (the only form it publishes)."""
    if not isinstance(index, dict) or not index:
        return ""
    slots: dict[int, str] = {}
    for word, positions in index.items():
        for pos in positions if isinstance(positions, list) else []:
            if isinstance(pos, int):
                slots[pos] = str(word)
    return " ".join(slots[i] for i in sorted(slots)).strip()


def jats_to_text(markup: Any) -> str:
    """Plain text of a Crossref/Europe PMC abstract (JATS or HTML markup)."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", str(markup or "")))
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"^Abstract\s+", "", text)


def parse_xml(payload: bytes) -> ET.Element:
    """Parse an API's XML, refusing a DOCTYPE or entity declaration (entity-expansion bombs) as local_data does."""
    # look for the declaration in every encoding an XML parser would accept, not only the one the bytes happen to look like
    for encoding in ("utf-8", "utf-16", "utf-16-le", "utf-16-be", "utf-32"):
        if re.search(r"<!(?:DOCTYPE|ENTITY)\b", payload.decode(encoding, errors="ignore"), re.IGNORECASE):
            raise ProviderUnavailable("the response contains a DOCTYPE or ENTITY declaration and was refused")
    try:
        return ET.fromstring(payload)
    except ET.ParseError as exc:
        raise ProviderUnavailable(f"the response is not valid XML ({exc})") from exc


@dataclass
class Context:
    """Everything one connector call needs: where the appendix is, the environment, and injectable time for tests."""

    appendix: Path
    env: Mapping[str, str] = field(default_factory=heurisma_env)
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    backoff: float = -1.0
    min_interval: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_MIN_INTERVAL))
    backoff_scale: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_BACKOFF_SCALE))
    warnings: list[str] = field(default_factory=list)
    last_raw: str = ""
    _last_call: dict[str, float] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if self.backoff < 0.0:
            self.backoff = backoff_seconds(self.env)

    def base_url(self, provider: str, default: str) -> str:
        return (self.env.get(f"HEURISMA_{provider.upper()}_URL") or default).rstrip("/")

    @property
    def key(self) -> str:
        return (self.env.get("HEURISMA_OPENALEX_KEY") or "").strip()

    @property
    def mailto(self) -> str:
        return (self.env.get("HEURISMA_MAILTO") or "").strip()

    @property
    def offline(self) -> bool:
        return (self.env.get("HEURISMA_OFFLINE") or "").strip().lower() in {"1", "true", "yes", "on"}

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def _attempts(self) -> Path:
        return self.appendix / "data_attempts.csv"

    def configured_hosts(self) -> tuple[str, ...]:
        """Hosts the user pointed a provider at (``HEURISMA_<PROVIDER>_URL``): trusted even if they are local, as in the tests."""
        hosts = (urlparse(self.env.get(f"HEURISMA_{name}_URL") or "").hostname for name in ("OPENALEX", "CROSSREF", "EUROPEPMC", "ARXIV", "UNPAYWALL"))
        return tuple(h for h in hosts if h)

    def _reserve(self, raw_dir: Path, stem: str, ext: str) -> tuple[int, Path]:
        """Claim the next free cache file name by creating it exclusively, so two commands never write to the same one."""
        raw_dir.mkdir(parents=True, exist_ok=True)
        n = len(list(raw_dir.glob(f"{stem}-*"))) + 1
        while True:
            path = raw_dir / f"{stem}-{n:03d}.{ext}"
            try:
                os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return n, path
            except FileExistsError:
                n += 1

    def get(self, provider: str, url: str, *, ext: str = "json", headers: dict[str, str] | None = None) -> bytes:
        """GET ``url`` through ``fetch_lib.fetch`` and return the body; the credentialed URL is never logged."""
        raw_dir = self.appendix / "data" / "papers" / "raw"
        stem = f"{provider}-{sha256_text(redact(url, self.env))}"
        n, placeholder = self._reserve(raw_dir, stem, ext)
        try:
            path = self.download(provider, url, f"papers/raw/{stem}-{n:03d}.{ext}", headers=headers)
        except BaseException:
            placeholder.unlink(missing_ok=True)  # a failed request leaves no empty file behind
            raise
        self.last_raw = f"appendix/data/papers/raw/{stem}-{n:03d}.{ext}"
        return path.read_bytes()

    def download(
        self,
        provider: str,
        url: str,
        filename: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float = 20,
        target: str | None = None,
    ) -> Path:
        """Fetch ``url`` into ``appendix/data/<filename>`` (hashed and logged by ``fetch_lib``); raise on failure or offline mode."""
        shown = redact(url, self.env)
        target_name = target or f"{provider} request"
        if self.offline:
            local_data.append_attempt(self._attempts(), target_name, provider, f"GET {shown}", "offline mode", "network disabled by HEURISMA_OFFLINE=1")
            raise ProviderUnavailable("offline mode: HEURISMA_OFFLINE=1 blocks every connector request")
        wait = self.min_interval.get(provider, 0.0) - (self.clock() - self._last_call[provider]) if provider in self._last_call else 0.0
        if wait > 0:
            self.sleep(wait)
        failure: list[str] = []
        path = fetch_lib.fetch(
            target_name, provider, url, filename, self.appendix,
            backoff=self.backoff * self.backoff_scale.get(provider, 1.0), sleep=self.sleep, headers=headers, log_url=shown, timeout=timeout,
            allow_private=False, allowed_hosts=self.configured_hosts(), on_fail=lambda outcome, _reason: failure.append(outcome),
        )
        self._last_call[provider] = self.clock()
        if path is None:
            status = failure[-1] if failure else ""
            if status == "HTTP 404":
                raise NotFound(f"{provider}: not found")
            raise ProviderUnavailable(f"{provider} is unavailable ({status or 'error'}); see appendix/data_attempts.csv")
        return path

    def store(self, name: str, payload: bytes, ext: str, source_url: str) -> str:
        """Keep a response obtained elsewhere (an import) in the raw cache, hashed in download_log.csv; return its project path."""
        digest = hashlib.sha256(payload).hexdigest()
        filename = f"papers/raw/{name}-{digest[:12]}.{ext}"
        dest = self.appendix / "data" / filename
        local_data.refuse_symlink(self.appendix / "download_log.csv")
        local_data.refuse_symlink(dest)
        if not dest.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            fetch_lib.write_atomic(dest, payload)
            fetch_lib._log_download(
                self.appendix / "download_log.csv",
                {"file": filename, "url": source_url, "retrieved_utc": local_data.utc_now(), "bytes": len(payload), "sha256": digest},
            )
        return f"appendix/data/{filename}"
