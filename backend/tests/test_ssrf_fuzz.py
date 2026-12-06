"""Fuzzing the SSRF guard. Offline: IP-literal spellings are resolved by the real system resolver (no DNS needed), everything else by a
stub. Inputs come from fixed seeds. Evidence that these inputs do not get through, not a proof for all inputs."""

from __future__ import annotations

import ipaddress
import random
import time

import pytest

from app.ssrf import SSRFError, Target, is_public_ip, system_resolver, validate_target

PUBLIC = "93.184.216.34"
INTERNAL_V4 = [
    "127.0.0.1",
    "127.1.2.3",
    "10.0.0.1",
    "10.255.255.255",
    "172.16.0.1",
    "172.31.255.254",
    "192.168.1.1",
    "169.254.169.254",
    "100.64.0.1",
    "0.0.0.0",
    "192.0.0.1",
    "198.18.0.1",
    "224.0.0.1",
    "255.255.255.255",
]


def spellings(ip: str) -> list[str]:
    """Different ways a resolver may read the same IPv4 address."""
    n = int(ipaddress.IPv4Address(ip))
    a, b, c, d = (n >> 24) & 255, (n >> 16) & 255, (n >> 8) & 255, n & 255
    return [
        ip,
        str(n),  # one decimal number
        hex(n),  # 0x7f000001
        f"0{n:o}",  # octal
        f"{a}.{n & 0xFFFFFF}",  # a.b (last part is 24 bits)
        f"{a}.{b}.{n & 0xFFFF}",  # a.b.c
        f"0x{a:x}.0x{b:x}.0x{c:x}.0x{d:x}",
        f"0{a:o}.0{b:o}.0{c:o}.0{d:o}",
        f"{a}.{b}.{c}.{d}.",  # trailing dot
        f"[::ffff:{ip}]",
        f"[::ffff:{a:02x}{b:02x}:{c:02x}{d:02x}]",
        f"[64:ff9b::{a:02x}{b:02x}:{c:02x}{d:02x}]",
        f"[2002:{a:02x}{b:02x}:{c:02x}{d:02x}::]",
    ]


@pytest.mark.parametrize("ip", INTERNAL_V4)
def test_every_spelling_of_an_internal_address_is_refused_by_the_real_resolver(ip):
    for host in spellings(ip):
        for scheme_port in ("http://{}", "https://{}:8443/x?y=1", "http://{}:80/", "http://{}/%2e%2e/"):
            url = scheme_port.format(host)
            with pytest.raises(SSRFError):
                validate_target(url, resolver=system_resolver)


def test_random_url_fuzz_only_gives_safe_targets_or_ssrf_errors():
    rng = random.Random(20261209)
    pieces = [
        "http://",
        "https://",
        "ftp://",
        "//",
        "@",
        ":",
        "/",
        "?",
        "#",
        ".",
        "%2e",
        "%40",
        "%00",
        "[",
        "]",
        "::1",
        "localhost",
        "LOCALHOST",
        "metadata.google.internal",
        "169.254.169.254",
        "0x7f.1",
        "2130706433",
        "example.com",
        "xn--",
        "‥",
        "．",
        "。",
        "①",
        "a" * 70,
        "\x00",
        " ",
        "\\",
        "user:pw",
        "65536",
        "0",
        "99999999999",
    ]
    refused = accepted = 0
    slowest = 0.0
    for _ in range(6000):
        url = "".join(rng.choice(pieces) for _ in range(rng.randint(1, 10)))
        start = time.perf_counter()
        try:
            target = validate_target(url, resolver=lambda host, port: [PUBLIC])
        except SSRFError as exc:
            refused += 1
            assert exc.code and exc.message
        else:
            accepted += 1
            assert isinstance(target, Target)
            assert target.host.isascii() and "@" not in target.host and target.host == target.host.lower()
            assert target.scheme in {"http", "https"} and 0 < target.port < 65536
            assert is_public_ip(target.ip)
            assert target.host not in {"localhost", "metadata.google.internal"} and not target.host.endswith((".localhost", ".internal"))
        slowest = max(slowest, time.perf_counter() - start)
    assert accepted > 30 and refused > 1000, (accepted, refused)
    assert slowest < 0.25


def test_internal_names_are_blocked_whatever_the_resolver_says():
    for host in ["localhost", "LocalHost", "localhost.", "a.localhost", "metadata.google.internal", "foo.internal", "METADATA.GOOGLE.INTERNAL."]:
        with pytest.raises(SSRFError):
            validate_target(f"http://{host}/", resolver=lambda h, p: [PUBLIC])


def test_a_resolver_that_mixes_public_and_internal_addresses_is_refused():
    """DNS rebinding style answer: one public and one internal record. All must pass."""
    for internal in INTERNAL_V4 + ["::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1"]:
        with pytest.raises(SSRFError):
            validate_target("http://example.com/", resolver=lambda h, p, i=internal: [PUBLIC, i])
        with pytest.raises(SSRFError):
            validate_target("http://example.com/", resolver=lambda h, p, i=internal: [i, PUBLIC])


def test_is_public_ip_never_raises_and_never_accepts_junk():
    rng = random.Random(3)
    for _ in range(3000):
        junk = "".join(rng.choice("0123456789abcdefABCDEF.:%[]/ \x00xX-") for _ in range(rng.randint(0, 24)))
        result = is_public_ip(junk)
        if result:
            ipaddress.ip_address(junk)  # accepted values must be real addresses
