#!/usr/bin/env python3
"""Zero-dependency download helper for ``appendix/fetch_data.py``: retries with exponential backoff, a configurable
User-Agent, a size limit, an optional expected checksum, a ``download_log.csv`` row on success and a canonical,
tool-dated ``data_attempts.csv`` row on failure.

    import sys; sys.path.insert(0, "<skill-dir>/scripts")
    from fetch_lib import fetch
    fetch("Wholesale FX", "Central Bank API v4", "https://api.example.org/v4/series.csv", "series.csv", Path("appendix"))

``HEURISMA_OFFLINE=1`` skips the network and logs ``offline mode`` (rehearse the local-data rung);
``HEURISMA_UA`` overrides the default User-Agent. Only http(s) URLs are fetched.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import http.client
import ipaddress
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
from contracts import __version__ as __version__  # noqa: E402
import local_data  # noqa: E402

DEFAULT_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) research-script (+reproducible appendix)"
DOWNLOAD_COLS = ("file", "url", "retrieved_utc", "bytes", "sha256")
RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}
MAX_BYTES_DEFAULT = 50 * 1024 * 1024
# A credential in a query string (an API key, a contact address) must never reach a log: the connector passes its own
# redacted ``log_url``; for any other caller the same pattern is the default.
QUERY_SECRET = re.compile(r"(?i)\b(api_key|apikey|mailto|email)=([^&\s\"']+)")


def scrub_url(url: str) -> str:
    """``url`` with any userinfo credentials and the value of every credential-like query parameter replaced by ``REDACTED``."""
    url = QUERY_SECRET.sub(lambda m: f"{m.group(1)}=REDACTED", url)
    try:
        parts = urlparse(url)
        host = parts.hostname
    except ValueError:
        return url
    if host and "@" in parts.netloc:
        url = parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl()
    return url


class Refused(urllib.error.URLError):
    """A request the guard refuses (a private address, a redirect to another scheme): final, never retried."""


def _is_private_addr(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if (
        not addr.is_global
        or addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_multicast
        or addr.is_unspecified
    ):
        return True
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        return _is_private_addr(mapped)
    return False


def _is_private_host(host: str) -> bool:
    """True when ``host`` is, or resolves to, a loopback, private, link-local, reserved, multicast or unspecified address."""
    if host.lower().endswith((".invalid", ".test", ".example")):  # reserved names that never resolve: no lookup needed
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except (OSError, UnicodeError):
        return False  # it does not resolve: the request will fail on its own and be logged as such
    for info in infos:
        try:
            addr = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        except ValueError:
            continue
        if _is_private_addr(addr):
            return True
    return False


def _blocked(host: str | None, allowed_hosts: tuple[str, ...]) -> bool:
    if not host:
        return True
    if host.lower() in {h.lower() for h in allowed_hosts}:
        return False
    return _is_private_host(host)


def _addr_is_private(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return _is_private_addr(addr)


def _resolve_public_ips(host: str) -> list[str]:
    """Public IP addresses ``host`` resolves to (deduped, stable order); empty if it does not resolve or resolves to any private address."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return []
    ips: list[str] = []
    for info in infos:
        ip = str(info[4][0]).split("%", 1)[0]
        if ip in ips:
            continue
        if _addr_is_private(ip):
            return []
        ips.append(ip)
    return ips


def _bracket_ip(ip: str) -> str:
    return f"[{ip}]" if ":" in ip and not ip.startswith("[") else ip


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """Connect to a pre-resolved IP while keeping the original host in the Host header (DNS-rebinding defence)."""

    def __init__(self, host: str, ip: str, port: int | None = None, **kwargs: Any) -> None:
        super().__init__(_bracket_ip(ip), port, **kwargs)
        self._pinned_host = host
        self._host_header_sent = False

    def putrequest(self, method: str, url: str, skip_host: bool = False, skip_accept_encoding: bool = False) -> None:
        self._host_header_sent = False
        super().putrequest(method, url, skip_host=True, skip_accept_encoding=skip_accept_encoding)
        netloc = _bracket_ip(self._pinned_host)
        if self.port is not None and self.port != self.default_port:
            netloc = f"{netloc}:{self.port}"
        self.putheader("Host", netloc)
        self._host_header_sent = True

    def putheader(self, header: str | bytes, *values: Any) -> None:
        hdr = header.decode("ascii", "ignore") if isinstance(header, bytes) else header
        if hdr.lower() == "host" and self._host_header_sent:
            return
        super().putheader(header, *values)

    def connect(self) -> None:
        self.sock = socket.create_connection((self.host, self.port), self.timeout, self.source_address)  # type: ignore[attr-defined]
        if self._tunnel_host:  # type: ignore[attr-defined]
            self._tunnel()  # type: ignore[attr-defined]


class _PinnedHTTPSConnection(_PinnedHTTPConnection, http.client.HTTPSConnection):
    """TLS variant: performs the handshake with the original host for SNI and certificate validation."""

    default_port = http.client.HTTPSConnection.default_port

    def __init__(self, host: str, ip: str, port: int | None = None, **kwargs: Any) -> None:
        http.client.HTTPSConnection.__init__(self, _bracket_ip(ip), port, **kwargs)
        self._pinned_host = host
        self._host_header_sent = False

    def connect(self) -> None:
        self.sock = socket.create_connection((self.host, self.port), self.timeout, self.source_address)  # type: ignore[attr-defined]
        if self._tunnel_host:  # type: ignore[attr-defined]
            self._tunnel()  # type: ignore[attr-defined]
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self._pinned_host)  # type: ignore[attr-defined]


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, ip: str) -> None:
        super().__init__()
        self._ip = ip
        self._req_host: str | None = None
        self._req_port: int | None = None

    def https_open(self, req):  # type: ignore[no-untyped-def]
        parsed = urlparse(req.full_url)
        self._req_host = parsed.hostname
        self._req_port = parsed.port
        return self.do_open(self._make_connection, req)

    def _make_connection(self, host: str, timeout: float | None = None, **kwargs: Any):  # type: ignore[no-untyped-def]
        target_host = self._req_host or host
        return _PinnedHTTPSConnection(target_host, self._ip, port=self._req_port, timeout=timeout, context=self._context)  # type: ignore[attr-defined]


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, ip: str) -> None:
        super().__init__()
        self._ip = ip
        self._req_host: str | None = None
        self._req_port: int | None = None

    def http_open(self, req):  # type: ignore[no-untyped-def]
        parsed = urlparse(req.full_url)
        self._req_host = parsed.hostname
        self._req_port = parsed.port
        return self.do_open(self._make_connection, req)

    def _make_connection(self, host: str, timeout: float | None = None, **kwargs: Any):  # type: ignore[no-untyped-def]
        target_host = self._req_host or host
        return _PinnedHTTPConnection(target_host, self._ip, port=self._req_port, timeout=timeout)


class _GuardedRedirects(urllib.request.HTTPRedirectHandler):
    """Follow only http(s) redirects and, when asked, never to a private or local address (a public link can redirect inwards)."""

    def __init__(self, *, block_private: bool, allowed_hosts: tuple[str, ...], pinned_host: str | None = None) -> None:
        self.block_private, self.allowed_hosts, self.pinned_host = block_private, allowed_hosts, pinned_host

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        try:
            parts = urlparse(newurl)
            _ = parts.port
        except ValueError as exc:
            raise Refused(f"malformed redirect URL ({exc})") from exc
        if parts.scheme not in ("http", "https"):
            raise Refused(f"redirect to '{parts.scheme}:' refused (only http and https are followed)")
        if self.pinned_host is not None and (parts.hostname or "").lower() != self.pinned_host.lower():
            raise Refused(f"redirect to a different host ({parts.hostname}) refused while the connection is pinned")
        if self.block_private and _blocked(parts.hostname, self.allowed_hosts):
            raise Refused(f"redirect to a private or local address ({parts.hostname}) refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

    def http_error_302(self, req, fp, code, msg, headers):  # type: ignore[no-untyped-def]
        try:
            return super().http_error_302(req, fp, code, msg, headers)
        except ValueError as exc:
            with contextlib.suppress(Exception):
                if fp is not None:
                    fp.close()
            raise Refused(f"malformed redirect URL ({exc})") from exc
        except Refused:
            with contextlib.suppress(Exception):
                if fp is not None:
                    fp.close()
            raise

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Disable automatic redirects so pinned fetch() can validate, re-resolve, and re-pin every hop."""

    def http_error_302(self, req, fp, code, msg, headers):  # type: ignore[no-untyped-def]
        return None

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_SENSITIVE_REDIRECT_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie", "host"})
MAX_REDIRECTS_DEFAULT = 4


def _resolve_public(host: str | None, allowed_hosts: tuple[str, ...], *, is_redirect: bool = False) -> str | None:
    """Validate ``host`` and resolve a public IP unless ``host`` is allowlisted; raise Refused on private or unstable hosts."""
    if not host:
        raise Refused("redirect host is empty" if is_redirect else "the URL has no host")
    if host.lower() in {h.lower() for h in allowed_hosts}:
        return None
    if _blocked(host, allowed_hosts):
        if is_redirect:
            raise Refused(f"redirect to a private or local address ({host}) refused")
        raise Refused("the URL points to a private or local address; a link taken from a response is fetched only if it is public")
    ips = _resolve_public_ips(host)
    if not ips:
        if is_redirect:
            raise Refused(f"redirect host ({host}) could not be resolved to a stable public address")
        raise Refused("the URL host could not be resolved to a stable public address")
    return ips[0]


def _parse_http_url(
    raw_url: str, *, base_url: str | None = None, is_redirect: bool = False
) -> tuple[str, Any, int | None]:
    """Parse (and optionally urljoin) an http(s) URL safely; raise Refused on malformed syntax, invalid port, control chars, or non-http(s)."""
    if any(ch in raw_url for ch in ("\r", "\n", chr(0))):
        raise Refused("redirect URL contains invalid control characters" if is_redirect else "URL contains invalid control characters")
    try:
        resolved = urljoin(base_url, raw_url) if base_url is not None else raw_url
        parts = urlparse(resolved)
        port = parts.port
    except ValueError as exc:
        raise Refused(
            f"malformed redirect URL ({exc})" if is_redirect else f"malformed URL ({exc})"
        ) from exc
    if parts.scheme not in ("http", "https"):
        if is_redirect:
            raise Refused(f"redirect to '{parts.scheme}:' refused (only http and https are followed)")
        raise Refused(f"unsupported URL scheme '{parts.scheme}:' (only http and https are fetched)")
    return resolved, parts, port


def _origin_key(parts: Any, port: int | None) -> tuple[str, str, int]:
    eff_port = (443 if parts.scheme == "https" else 80) if port is None else port
    return (parts.scheme.lower(), (parts.hostname or "").lower(), eff_port)


def _fetch_pinned(
    url: str,
    req_headers: dict[str, str],
    timeout: float,
    max_bytes: int,
    allowed_hosts: tuple[str, ...],
    *,
    max_redirects: int = MAX_REDIRECTS_DEFAULT,
) -> bytes:
    """Fetch ``url`` in pinned mode, re-validating scheme/host/DNS and re-pinning every redirect hop."""
    current_url = url
    current_headers = {k: v for k, v in req_headers.items() if k.lower() != "host"}
    hops = 0
    while True:
        current_url, parts, port = _parse_http_url(current_url, is_redirect=hops > 0)
        pinned_ip = _resolve_public(parts.hostname, allowed_hosts, is_redirect=hops > 0)
        handlers: list[Any] = [_NoRedirectHandler()]
        if pinned_ip is not None:
            handlers.insert(0, _PinnedHTTPSHandler(pinned_ip) if parts.scheme == "https" else _PinnedHTTPHandler(pinned_ip))
        hop_opener = urllib.request.build_opener(*handlers).open
        req = urllib.request.Request(current_url, headers=current_headers)
        try:
            with hop_opener(req, timeout=timeout) as resp:
                return resp.read(max_bytes + 1)
        except urllib.error.HTTPError as exc:
            if exc.code not in _REDIRECT_CODES:
                with contextlib.suppress(Exception):
                    exc.close()
                raise
            location = (exc.headers.get("location") or exc.headers.get("uri") or "") if exc.headers else ""
            with contextlib.suppress(Exception):
                exc.close()
            if not location.strip():
                raise
            hops += 1
            if hops > max_redirects:
                raise Refused(f"too many redirects (limit {max_redirects})")
            cleaned_loc = location.strip().replace(" ", "%20")
            next_url, next_parts, next_port = _parse_http_url(cleaned_loc, base_url=current_url, is_redirect=True)
            if _origin_key(next_parts, next_port) != _origin_key(parts, port):
                current_headers = {
                    k: v for k, v in current_headers.items() if k.lower() not in _SENSITIVE_REDIRECT_HEADERS
                }
            current_url = next_url


_LOG_LOCK = threading.Lock()


def _log_download(path: Path, row: dict[str, object]) -> None:
    with _LOG_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists() or path.stat().st_size == 0
        with path.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(DOWNLOAD_COLS), lineterminator="\n")
            if new:
                writer.writeheader()
            writer.writerow(row)


def fetch(
    target: str,
    source: str,
    url: str,
    filename: str,
    appendix: str | Path = "appendix",
    *,
    retries: int = 3,
    backoff: float = 1.0,
    timeout: float = 20,
    user_agent: str | None = None,
    expected_sha256: str | None = None,
    max_bytes: int = MAX_BYTES_DEFAULT,
    opener: Callable[..., Any] = urllib.request.urlopen,
    sleep: Callable[[float], None] = time.sleep,
    headers: dict[str, str] | None = None,
    log_url: str | None = None,
    allow_private: bool = True,
    allowed_hosts: tuple[str, ...] = (),
    on_fail: Callable[[str, str], None] | None = None,
) -> Path | None:
    """Download ``url`` into ``<appendix>/data/<filename>``; return the path, or None after logging why it failed.

    Network errors and HTTP 408/425/429/5xx are retried (``retries`` times, waiting ``backoff * 2**n`` seconds);
    other 4xx errors are not. Success appends to ``download_log.csv`` (with the SHA-256); failure appends a dated
    row to ``data_attempts.csv`` via ``local_data.append_attempt``.

    ``headers`` are sent along with the User-Agent. ``log_url`` is what both logs record instead of ``url``: pass the
    URL with its API key and contact address redacted so that no credential is ever written to the appendix.

    ``allow_private=False`` refuses a URL (and any redirect) whose host is a private, loopback or link-local address, except the
    hosts in ``allowed_hosts``: use it for a link that came out of a response, which an attacker can point at the user's network.
    The default keeps the old behaviour so that a user's own ``fetch_data.py`` can read an intranet source. The host is resolved
    before the request and again by the HTTP client, so this is a guard against careless links, not against a hostile DNS server.
    Redirects to any scheme but http(s) are always refused. ``on_fail(outcome, reason)`` is called with what was logged when the
    download fails (so a caller can tell a 404 from an outage without rereading ``data_attempts.csv``).
    """
    appendix = Path(appendix)
    data_dir = (appendix / "data").resolve()
    dest = (data_dir / filename).resolve()
    if data_dir not in dest.parents:
        raise ValueError(f"filename {filename!r} escapes {data_dir}")
    attempts_csv = appendix / "data_attempts.csv"

    shown = log_url or scrub_url(url)

    def fail(outcome: str, reason: str) -> None:
        with _LOG_LOCK:
            local_data.append_attempt(attempts_csv, target, source, f"GET {shown}", outcome, failure_reason=reason)
        if on_fail is not None:
            on_fail(outcome, reason)

    if local_data.offline_enabled():
        fail("offline mode", "network disabled by HEURISMA_OFFLINE=1")
        return None
    try:
        _, parsed_init, _ = _parse_http_url(url, is_redirect=False)
    except Refused as exc:
        fail("rejected", str(exc))
        return None

    pinned_mode = opener is urllib.request.urlopen and not allow_private
    if not allow_private and not pinned_mode and _blocked(parsed_init.hostname, allowed_hosts):
        fail("rejected", "the URL points to a private or local address; a link taken from a response is fetched only if it is public")
        return None

    if opener is urllib.request.urlopen and allow_private:
        opener = urllib.request.build_opener(_GuardedRedirects(block_private=False, allowed_hosts=allowed_hosts)).open

    ua = user_agent or os.environ.get("HEURISMA_UA") or DEFAULT_USER_AGENT
    req_headers = {"User-Agent": ua, **(headers or {})}
    last_outcome, last_reason = "error", "no attempt made"
    for n in range(retries + 1):
        try:
            if pinned_mode:
                payload = _fetch_pinned(url, req_headers, timeout, max_bytes, allowed_hosts)
            else:
                with opener(urllib.request.Request(url, headers=req_headers), timeout=timeout) as resp:
                    payload = resp.read(max_bytes + 1)
            break
        except Refused as exc:
            fail("rejected", str(exc))
            return None
        except http.client.InvalidURL as exc:
            fail("rejected", str(exc))
            return None
        except urllib.error.HTTPError as exc:
            with contextlib.suppress(Exception):
                exc.close()
            last_outcome, last_reason = f"HTTP {exc.code}", str(exc)
            if exc.code not in RETRY_STATUS:
                fail(last_outcome, last_reason)
                return None
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError, OSError) as exc:
            last_outcome, last_reason = type(exc).__name__, str(getattr(exc, "reason", exc))
        if n < retries:
            sleep(backoff * (2 ** n))
    else:
        fail(last_outcome, f"{last_reason} (after {retries + 1} attempts)")
        return None

    if len(payload) > max_bytes:
        fail("rejected", f"response larger than {max_bytes} bytes")
        return None
    digest = hashlib.sha256(payload).hexdigest()
    if expected_sha256 and not digest.startswith(expected_sha256.lower()):
        fail("rejected", f"checksum mismatch: got {digest[:16]}, expected {expected_sha256[:16]}")
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(payload)
    tmp.replace(dest)
    _log_download(
        appendix / "download_log.csv",
        {"file": filename, "url": shown, "retrieved_utc": local_data.utc_now(), "bytes": len(payload), "sha256": digest},
    )
    return dest
