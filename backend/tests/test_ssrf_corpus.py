"""Table of known SSRF bypass classes (tests/data/ssrf_corpus.json): each row is allowed or refused with a stable error code."""

import json
from pathlib import Path

import pytest

from app.ssrf import SSRFError, system_resolver, validate_target

ROWS = json.loads((Path(__file__).parent / "data" / "ssrf_corpus.json").read_text(encoding="utf-8"))["rows"]
PUBLIC = "93.184.216.34"


@pytest.mark.parametrize("row", ROWS, ids=[r["id"] for r in ROWS])
def test_corpus_row(row):
    dns = row.get("dns", {})

    def resolver(host, port):
        if host in dns:
            return dns[host]
        if _is_literal(host):
            return [host.strip("[]")]
        if _numeric_spelling(host):
            return system_resolver(host, port)  # the OS expands 2130706433, 0x7f000001, 0177.0.0.1 and 127.1 without any network
        return [PUBLIC]

    if row["expect"] == "allow":
        target = validate_target(row["url"], resolver)
        assert target.ip  # an allowed target always carries the one vetted address that will be used
        return
    with pytest.raises(SSRFError) as caught:
        validate_target(row["url"], resolver)
    assert caught.value.code == row["expect"]


def _numeric_spelling(host: str) -> bool:
    import re

    return bool(re.fullmatch(r"(0x[0-9a-f]+|[0-9]+)(\.(0x[0-9a-f]+|[0-9]+)){0,3}", host, re.I))


def _is_literal(host: str) -> bool:
    import ipaddress

    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def test_corpus_is_big_enough_and_covers_both_outcomes():
    assert len(ROWS) >= 40
    assert {"allow", "blocked_address", "blocked_host", "bad_url", "unresolvable"} <= {r["expect"] for r in ROWS}
    assert len({r["id"] for r in ROWS}) == len(ROWS)
