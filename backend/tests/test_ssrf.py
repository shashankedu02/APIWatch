"""SSRF guard and pinned fetch (app/ssrf.py). Offline: only loopback test servers and injected resolvers are used."""

from __future__ import annotations

import shutil
import socket
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import ssrf
from app.ssrf import SSRFError, fetch, is_public_ip, validate_target

PUBLIC = "93.184.216.34"


def fixed(*addresses):
    return lambda host, port: list(addresses)


# ------------------------------------------------------------------ addresses
@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.255.255.254",
        "10.0.0.1",
        "172.16.0.1",
        "172.31.255.255",
        "192.168.1.1",
        "169.254.169.254",
        "169.254.0.1",
        "100.64.0.1",
        "0.0.0.0",
        "192.0.0.1",
        "198.18.0.1",
        "224.0.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fe80::1",
        "fc00::1",
        "fd00::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "::ffff:169.254.169.254",
        "64:ff9b::7f00:1",
        "64:ff9b::a00:1",
        "64:ff9b:1::1",
        "2002:7f00:1::",
        "2002:0a00:1::",
        "2001:0:4136:e378:8000:63bf:3fff:fdd2",
        "not-an-ip",
        "",
    ],
)
def test_non_public_addresses_are_refused(address):
    assert not is_public_ip(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "1.1.1.1", PUBLIC, "2606:4700:4700::1111", "::ffff:8.8.8.8", "64:ff9b::808:808", "2002:808:808::"])
def test_public_addresses_are_allowed(address):
    assert is_public_ip(address)


# ------------------------------------------------------------------ URLs
@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("", "bad_url"),
        ("ftp://example.com/", "bad_url"),
        ("file:///etc/passwd", "bad_url"),
        ("gopher://example.com", "bad_url"),
        ("//example.com", "bad_url"),
        ("example.com", "bad_url"),
        ("http://", "bad_url"),
        ("javascript:alert(1)", "bad_url"),
        ("http://user:pw@example.com/", "bad_url"),
        ("http://user@example.com/", "bad_url"),
        ("http://example.com@127.0.0.1/", "bad_url"),
        ("http://example.com\\@127.0.0.1/", "bad_url"),
        ("http://exa mple.com/", "bad_url"),
        ("http://example.com/\r\nHost: x", "bad_url"),
        ("http://example.com:0/", "bad_url"),
        ("http://example.com:99999/", "bad_url"),
        ("http://[::1/", "bad_url"),
        ("http://" + "a" * 3000 + ".com", "bad_url"),
        ("http://localhost/", "blocked_host"),
        ("http://LOCALHOST/", "blocked_host"),
        ("http://localhost./", "blocked_host"),
        ("http://app.localhost/", "blocked_host"),
        ("http://metadata.google.internal/", "blocked_host"),
        ("http://foo.internal/", "blocked_host"),
        ("http://instance-data/", "blocked_host"),
        ("http://metadata/", "blocked_host"),
    ],
)
def test_bad_urls_and_hosts_are_refused_before_any_lookup(url, code):
    calls = []
    with pytest.raises(SSRFError) as caught:
        validate_target(url, lambda h, p: calls.append(h) or [PUBLIC])
    assert caught.value.code == code
    assert calls == [], "a refused URL must not even be resolved"


@pytest.mark.parametrize(
    "resolved",
    [["127.0.0.1"], ["10.1.2.3"], ["169.254.169.254"], ["::1"], ["::ffff:127.0.0.1"], [PUBLIC, "10.0.0.1"], ["10.0.0.1", PUBLIC]],
)
def test_any_non_public_answer_blocks_the_target(resolved):
    with pytest.raises(SSRFError) as caught:
        validate_target("https://example.com/", fixed(*resolved))
    assert caught.value.code == "blocked_address"


def test_unresolvable_and_empty_answers_are_refused():
    def boom(host, port):
        raise SSRFError("unresolvable", "Hostname could not be resolved.")

    with pytest.raises(SSRFError, match="could not be resolved"):
        validate_target("https://example.com/", boom)
    with pytest.raises(SSRFError, match="could not be resolved"):
        validate_target("https://example.com/", fixed())


def test_allowed_target_keeps_host_port_path_and_pins_the_first_address():
    t = validate_target("https://Example.COM./a/b?x=1#frag", fixed(PUBLIC, "8.8.8.8"))
    assert (t.scheme, t.host, t.port, t.path, t.ip) == ("https", "example.com", 443, "/a/b?x=1", PUBLIC)
    assert validate_target("http://example.com:8080", fixed(PUBLIC)).path == "/"
    assert validate_target("http://example.com:8080", fixed(PUBLIC)).port == 8080


def test_idn_host_is_converted_before_the_blocklist_and_resolution():
    seen = []
    validate_target("http://bücher.example/", lambda h, p: seen.append(h) or [PUBLIC])
    assert seen == ["xn--bcher-kva.example"]


@pytest.mark.skipif(not hasattr(socket, "inet_aton"), reason="needs the platform's address parser")
@pytest.mark.parametrize("url", ["http://2130706433/", "http://0x7f000001/", "http://0177.0.0.1/", "http://127.1/", "http://[::1]/", "http://[::ffff:127.0.0.1]/", "http://0/"])
def test_odd_address_spellings_resolve_to_blocked_addresses(url):
    """Uses the real resolver: IP literals need no network. Skipped spellings the platform rejects raise 'unresolvable', also a refusal."""
    with pytest.raises(SSRFError):
        validate_target(url)


# ------------------------------------------------------------------ DNS rebinding
def test_connection_uses_the_vetted_address_and_never_resolves_again():
    """A resolver that answers public first and private afterwards must not be able to redirect the connection."""
    answers = [[PUBLIC], ["127.0.0.1"], ["127.0.0.1"]]
    calls = []
    connected = []

    def rebinding(host, port):
        calls.append(host)
        return answers[min(len(calls) - 1, len(answers) - 1)]

    def opener(ip, port, timeout):
        connected.append((ip, port))
        raise ConnectionRefusedError("test: stop here")

    result = fetch("http://rebind.test/", resolver=rebinding, opener=opener)
    assert connected == [(PUBLIC, 80)], "the connection must go to the address that was checked"
    assert calls == ["rebind.test"], "one resolution per hop"
    assert "ConnectionRefusedError" in (result.error or "")
    assert result.hops == [f"rebind.test -> {PUBLIC}"]


def test_every_redirect_hop_is_resolved_checked_and_pinned_again():
    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://second.test:%d/next" % self.server.server_port)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    server, port = serve(Redirect)
    try:
        table = {"first.test": ["127.0.0.1"], "second.test": ["10.0.0.5"]}  # second hop is private
        result = fetch(f"http://first.test:{port}/", resolver=lambda h, p: table[h], is_allowed=lambda a: a == "127.0.0.1")
        assert result.status == 302
        assert "Private, loopback" in (result.error or "")
        assert len(result.hops) == 1, "the private hop must never be connected to"
    finally:
        server.shutdown()


# ------------------------------------------------------------------ real local servers
def serve(handler, tls=None):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    if tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(*tls)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def loopback_only(address):
    return address == "127.0.0.1"


def local(host="app.test"):
    return {"resolver": lambda h, p: ["127.0.0.1"], "is_allowed": loopback_only}


class Echo(BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):
        Echo.seen.append(self.headers.get("Host"))
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_HEAD = do_GET

    def log_message(self, *a):
        pass


def test_plain_http_request_reaches_the_pinned_ip_with_the_original_host_header():
    Echo.seen = []
    server, port = serve(Echo)
    try:
        result = fetch(f"http://app.test:{port}/x", **local())
        assert (result.status, result.error) == (200, None)
        assert Echo.seen == [f"app.test:{port}"]
        assert result.hops == ["app.test -> 127.0.0.1"]
    finally:
        server.shutdown()


def test_response_over_the_cap_is_an_error():
    class Big(Echo):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2000000")
            self.end_headers()
            try:
                self.wfile.write(b"x" * 2_000_000)
            except OSError:
                pass

    server, port = serve(Big)
    try:
        result = fetch(f"http://app.test:{port}/", **local())
        assert result.error == "Response exceeded the 1 MB safety limit."
    finally:
        server.shutdown()


def test_slow_server_times_out_within_the_budget():
    class Slow(Echo):
        def do_GET(self):
            time.sleep(3)

    server, port = serve(Slow)
    try:
        started = time.monotonic()
        result = fetch(f"http://app.test:{port}/", timeout=1.0, **local())
        assert time.monotonic() - started < 2.5
        assert result.error and result.status is None
    finally:
        server.shutdown()


def test_redirect_loop_stops():
    class Loop(Echo):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "/again")
            self.send_header("Content-Length", "0")
            self.end_headers()

    server, port = serve(Loop)
    try:
        result = fetch(f"http://app.test:{port}/", **local())
        assert result.error == "Too many redirects." and len(result.hops) == ssrf.MAX_REDIRECTS + 1
    finally:
        server.shutdown()


def test_redirect_without_location_is_a_plain_result():
    class NoLoc(Echo):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Content-Length", "0")
            self.end_headers()

    server, port = serve(NoLoc)
    try:
        result = fetch(f"http://app.test:{port}/", **local())
        assert (result.status, result.error) == (302, None)
    finally:
        server.shutdown()


def test_refused_connection_is_reported_not_raised():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    result = fetch(f"http://app.test:{port}/", **local())
    assert result.status is None and "Error" in (result.error or "")


# ------------------------------------------------------------------ TLS: name verified against the ORIGINAL host, connection to the pinned IP
@pytest.fixture(scope="module")
def certs(tmp_path_factory):
    if not shutil.which("openssl"):
        pytest.skip("openssl not installed")
    d = tmp_path_factory.mktemp("certs")
    made = {}
    for name in ("app.test", "other.test"):
        key, crt = d / f"{name}.key", d / f"{name}.crt"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(crt), "-days", "2", "-subj", f"/CN={name}", "-addext", f"subjectAltName=DNS:{name}"],
            check=True,
            capture_output=True,
        )
        made[name] = (str(crt), str(key))
    return made


def client_context(*trusted):
    ctx = ssl.create_default_context()
    for crt in trusted:
        ctx.load_verify_locations(crt)
    return ctx


def test_https_verifies_the_original_hostname_while_connecting_to_the_pinned_ip(certs):
    server, port = serve(Echo, tls=certs["app.test"])
    try:
        result = fetch(f"https://app.test:{port}/", ssl_context=client_context(certs["app.test"][0]), **local())
        assert (result.status, result.error) == (200, None), result
    finally:
        server.shutdown()


def test_https_rejects_a_certificate_for_a_different_name(certs):
    server, port = serve(Echo, tls=certs["other.test"])  # valid for other.test only
    try:
        result = fetch(f"https://app.test:{port}/", ssl_context=client_context(certs["other.test"][0]), **local())
        assert result.status is None and "SSLCertVerificationError" in (result.error or ""), result
    finally:
        server.shutdown()


def test_https_rejects_an_untrusted_certificate(certs):
    server, port = serve(Echo, tls=certs["app.test"])
    try:
        result = fetch(f"https://app.test:{port}/", ssl_context=ssl.create_default_context(), **local())
        assert result.status is None and "SSL" in (result.error or ""), result
    finally:
        server.shutdown()


class PostEcho(BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        PostEcho.seen.append((self.headers.get("Host"), self.headers.get("Content-Type"), self.rfile.read(length)))
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a):
        pass


def test_post_body_and_content_type_reach_the_pinned_ip_with_the_original_host_header():
    PostEcho.seen = []
    server, port = serve(PostEcho)
    try:
        result = fetch(f"http://hook.test:{port}/in", "POST", body=b'{"a":1}', content_type="application/json", **local())
        assert (result.status, result.error) == (204, None)
        assert PostEcho.seen == [(f"hook.test:{port}", "application/json", b'{"a":1}')]
        assert result.hops == ["hook.test -> 127.0.0.1"]
    finally:
        server.shutdown()


def test_post_redirect_is_not_followed_when_redirects_are_off():
    class Redirect(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(307)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    server, port = serve(Redirect)
    try:
        result = fetch(f"http://hook.test:{port}/in", "POST", body=b"{}", content_type="application/json", max_redirects=0, **local())
        assert result.error == "Too many redirects." and result.hops == ["hook.test -> 127.0.0.1"]  # the metadata address was never contacted
    finally:
        server.shutdown()


def test_a_body_to_a_private_address_is_never_sent():
    result = fetch("http://hook.test/in", "POST", body=b"secret", content_type="application/json", resolver=lambda h, p: ["10.0.0.5"])
    assert result.error and result.hops == []
