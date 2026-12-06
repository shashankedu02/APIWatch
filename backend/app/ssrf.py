"""SSRF guard and pinned fetch, standard library only.

The rule: the address that is checked is the address that is used. A hostname is resolved once per hop, every resolved address
must be public, and the connection is then made to that vetted IP address (the original hostname is still used for the Host
header and for TLS server-name and certificate checks). Nothing re-resolves the name between the check and the connection, so
a DNS answer that changes between the two (DNS rebinding) cannot redirect the request to a private address.

Redirects are followed by hand: every hop is parsed, resolved, checked and pinned again.

Limits (see the README): this guards the HTTP(S) request APIWatch itself makes. It does not defend against a vetted public
server that is itself malicious, does not restrict destination ports, and a network-level egress policy is still advised.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

BLOCKED_HOSTS = {"localhost", "metadata.google.internal", "instance-data", "metadata", "metadata.goog"}
MAX_BYTES = 1_000_000
MAX_REDIRECTS = 4
MAX_URL_CHARS = 2048
USER_AGENT = "APIWatch/1.1"

# Public-looking addresses that cloud platforms use for their own services (ipaddress calls them global, so they need an explicit entry).
PLATFORM_ADDRESSES = {ipaddress.ip_address("168.63.129.16")}  # Azure WireServer / host agent

Resolver = Callable[[str, int], list[str]]


class SSRFError(Exception):
    """The target is not allowed. `code` is stable; the message is safe to show the user."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def system_resolver(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise SSRFError("unresolvable", "Hostname could not be resolved.") from exc
    seen: list[str] = []
    for info in infos:
        address = info[4][0].split("%", 1)[0]  # drop an IPv6 zone id
        if address not in seen:
            seen.append(address)
    return seen


def is_public_ip(address: str) -> bool:
    """True only for a globally routable address. IPv6 forms that embed an IPv4 address are judged by the embedded address."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public_ip(str(ip.ipv4_mapped))
        if ip in ipaddress.ip_network("64:ff9b::/96"):  # NAT64: the low 32 bits are an IPv4 address
            return is_public_ip(str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)))
        if ip in ipaddress.ip_network("64:ff9b:1::/48"):  # local-use NAT64
            return False
        if ip in ipaddress.ip_network("2002::/16"):  # 6to4: bits 16..48 are an IPv4 address
            return is_public_ip(str(ipaddress.IPv4Address((int(ip) >> 80) & 0xFFFFFFFF)))
        if ip in ipaddress.ip_network("2001::/32"):  # Teredo
            return False
    return ip.is_global and not ip.is_multicast and ip not in PLATFORM_ADDRESSES


@dataclass(frozen=True)
class Target:
    url: str
    scheme: str
    host: str  # ASCII (IDNA) hostname without a trailing dot; used for Host header and TLS
    port: int
    path: str  # path and query
    ip: str  # the vetted address the connection will use


def _clean_host(parsed_host: str) -> str:
    host = parsed_host.rstrip(".").lower()
    if not host:
        raise SSRFError("bad_url", "The URL has no hostname.")
    try:
        return host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise SSRFError("bad_url", "The hostname is not valid.") from exc


def validate_target(url: str, resolver: Resolver = system_resolver, is_allowed: Callable[[str], bool] = is_public_ip) -> Target:
    """Parse, resolve once, and vet. Raises SSRFError. The returned Target carries the address to connect to.

    `is_allowed` exists so tests can permit loopback for a local test server; the production default is `is_public_ip`."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL_CHARS:
        raise SSRFError("bad_url", "The URL is empty or too long.")
    if any(ord(c) < 33 or ord(c) == 127 for c in url) or "\\" in url:
        raise SSRFError("bad_url", "The URL contains spaces, control characters or backslashes.")
    try:
        parts = urlsplit(url)
        port = parts.port
        raw_host = parts.hostname
    except ValueError as exc:
        raise SSRFError("bad_url", "The URL could not be parsed.") from exc
    if parts.scheme not in {"http", "https"} or not raw_host:
        raise SSRFError("bad_url", "Only absolute HTTP(S) URLs without credentials are supported.")
    if parts.username is not None or parts.password is not None or "@" in (parts.netloc or ""):
        raise SSRFError("bad_url", "Only absolute HTTP(S) URLs without credentials are supported.")
    host = _clean_host(raw_host)
    if host in BLOCKED_HOSTS or host.endswith(".localhost") or host.endswith(".internal"):
        raise SSRFError("blocked_host", "Localhost and cloud metadata targets are blocked.")
    port = (443 if parts.scheme == "https" else 80) if port is None else port
    if not 0 < port < 65536:
        raise SSRFError("bad_url", "The port is not valid.")
    addresses = resolver(host, port)
    if not addresses:
        raise SSRFError("unresolvable", "Hostname could not be resolved.")
    if not all(is_allowed(a) for a in addresses):
        raise SSRFError("blocked_address", "Private, loopback, link-local, reserved and non-public addresses are blocked.")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return Target(url=url, scheme=parts.scheme, host=host, port=port, path=path, ip=addresses[0])


# ---------------------------------------------------------------- pinned connections
OpenSocket = Callable[[str, int, float], socket.socket]


def _open_socket(ip: str, port: int, timeout: float) -> socket.socket:
    return socket.create_connection((ip, port), timeout=timeout)


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, target: Target, timeout: float, opener: OpenSocket):
        super().__init__(target.host, target.port, timeout=timeout)
        self._target, self._opener, self._timeout_s = target, opener, timeout

    def connect(self) -> None:
        self.sock = self._opener(self._target.ip, self._target.port, self._timeout_s)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, target: Target, timeout: float, opener: OpenSocket, context: ssl.SSLContext):
        super().__init__(target.host, target.port, timeout=timeout, context=context)
        self._target, self._opener, self._timeout_s, self._ctx = target, opener, timeout, context

    def connect(self) -> None:
        raw = self._opener(self._target.ip, self._target.port, self._timeout_s)
        # server_hostname is the ORIGINAL name: SNI and certificate verification use it, while the TCP connection uses the pinned IP.
        self.sock = self._ctx.wrap_socket(raw, server_hostname=self._target.host)


@dataclass
class FetchResult:
    status: int | None
    error: str | None
    hops: list[str]  # "host -> ip" for every hop actually connected, for the record and for tests
    final_url: str


def fetch(
    url: str,
    method: str = "GET",
    timeout: float = 5.0,
    *,
    resolver: Resolver = system_resolver,
    is_allowed: Callable[[str], bool] = is_public_ip,
    opener: OpenSocket = _open_socket,
    ssl_context: ssl.SSLContext | None = None,
    max_bytes: int = MAX_BYTES,
    max_redirects: int = MAX_REDIRECTS,
    body: bytes | None = None,
    content_type: str | None = None,
) -> FetchResult:
    """Request `url` with the address pinned at every hop. Never raises for network or policy problems: they come back as `error`."""
    deadline = time.monotonic() + timeout
    context = ssl_context or ssl.create_default_context()
    hops: list[str] = []
    current = url
    status: int | None = None
    for _ in range(max_redirects + 1):
        try:
            target = validate_target(current, resolver, is_allowed)
        except SSRFError as exc:
            return FetchResult(status, exc.message, hops, current)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return FetchResult(status, "The check timed out.", hops, current)
        hops.append(f"{target.host} -> {target.ip}")
        conn: http.client.HTTPConnection
        conn = _PinnedHTTPS(target, remaining, opener, context) if target.scheme == "https" else _PinnedHTTP(target, remaining, opener)
        try:
            headers = {"User-Agent": USER_AGENT, "Accept": "*/*", "Connection": "close"}
            if body is not None and content_type:
                headers["Content-Type"] = content_type  # the only caller-supplied header: Host and the like cannot be overridden
            conn.request(method, target.path, body=body, headers=headers)
            response = conn.getresponse()
            status = response.status
            total = 0
            while True:
                if time.monotonic() > deadline:
                    return FetchResult(status, "The check timed out.", hops, current)
                chunk = response.read(16384)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    return FetchResult(status, "Response exceeded the 1 MB safety limit.", hops, current)
            if status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location")
                if not location:
                    return FetchResult(status, None, hops, current)
                current = urljoin(current, location)
                continue
            return FetchResult(status, None, hops, current)
        except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
            return FetchResult(status, f"{type(exc).__name__}: {str(exc)[:200]}", hops, current)
        finally:
            conn.close()
    return FetchResult(status, "Too many redirects.", hops, current)
