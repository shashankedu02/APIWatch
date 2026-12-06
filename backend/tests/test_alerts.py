"""Alert rules and delivery. The webhook call is replaced, so nothing here touches the network."""

import json
from datetime import datetime, timezone

import pytest

from app import alerts, database, ssrf

NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)


def c(ok, status=200, error=None):
    return {"success": int(ok), "status_code": status, "error_message": error, "response_time_ms": 10.0, "timestamp": NOW.isoformat()}


def ev(kind, delivered=0, attempts=0, abandoned=0):
    return {"id": 1, "kind": kind, "delivered": delivered, "attempts": attempts, "abandoned": abandoned}


# ---------------------------------------------------------------- decide


def test_one_failure_is_not_an_alert_two_are():
    assert alerts.decide([c(False)], None) is None
    assert alerts.decide([c(False), c(True)], None) is None
    assert alerts.decide([c(False), c(False), c(True)], None) == ("down", None)


def test_no_second_down_alert_during_the_same_outage():
    assert alerts.decide([c(False), c(False), c(False)], ev("down", delivered=1)) is None


def test_recovery_follows_the_first_success_after_down():
    assert alerts.decide([c(True), c(False), c(False)], ev("down", delivered=1)) == ("recovered", None)
    assert alerts.decide([c(False), c(True)], ev("down", delivered=1)) is None  # still failing: nothing new to say


def test_a_new_outage_after_recovery_alerts_again():
    assert alerts.decide([c(False), c(False), c(True)], ev("recovered", delivered=1)) == ("down", None)


def test_healthy_with_no_history_is_silent():
    assert alerts.decide([c(True), c(True)], None) is None
    assert alerts.decide([], None) is None


def test_failed_delivery_is_retried_up_to_the_limit_then_dropped():
    pending = ev("down", delivered=0, attempts=1)
    assert alerts.decide([c(False), c(False)], pending) == ("retry", pending)
    exhausted = ev("down", delivered=0, attempts=alerts.MAX_ATTEMPTS)
    assert alerts.decide([c(False), c(False)], exhausted) is None
    abandoned = ev("down", delivered=0, attempts=3, abandoned=1)
    assert alerts.decide([c(False), c(False)], abandoned) is None


def test_stale_retry_is_not_sent_after_things_changed():
    pending_down = ev("down", delivered=0, attempts=1)
    # The endpoint came back before the down alert got through: do not retry the old message, send the recovery instead.
    assert alerts.decide([c(True), c(False)], pending_down) == ("recovered", None)


# ---------------------------------------------------------------- payload and delivery


def endpoint(**extra):
    return {"id": 1, "name": "Docs", "url": "https://example.com/health?token=SECRET#frag", "webhook_url": "https://hooks.example.com/T123/SECRETPATH", **extra}


def test_payload_has_no_query_string_or_webhook_url():
    body = alerts.build_payload(endpoint(), "down", [c(False, None, "timeout"), c(False, 500)], NOW)
    text = json.dumps(body)
    assert "SECRET" not in text and "frag" not in text and "hooks.example.com" not in text
    assert body["endpoint"]["url"] == "https://example.com/health"
    assert body["event"] == "endpoint_down" and body["consecutive_failures"] == 2 and body["last_error"] == "timeout"


def test_recovery_payload():
    body = alerts.build_payload(endpoint(), "recovered", [c(True), c(False)], NOW)
    assert body["event"] == "endpoint_recovered" and body["consecutive_failures"] == 0 and body["last_error"] is None


def test_webhook_url_is_masked_for_the_api():
    assert alerts.mask_webhook("https://hooks.example.com/T123/SECRETPATH?x=1") == "https://hooks.example.com/…"
    assert alerts.mask_webhook(None) is None


class FakeFetch:
    def __init__(self, status=200, error=None):
        self.calls, self.status, self.error = [], status, error

    def __call__(self, url, method, timeout, **kwargs):
        self.calls.append({"url": url, "method": method, "timeout": timeout, **kwargs})
        return ssrf.FetchResult(self.status, self.error, [], url)


def test_delivery_is_a_post_with_json_no_redirects_and_a_short_timeout():
    fake = FakeFetch()
    ok, error = alerts.deliver("https://hooks.example.com/x", {"a": 1}, fake)
    assert ok and error is None
    call = fake.calls[0]
    assert call["method"] == "POST" and call["content_type"] == "application/json" and call["max_redirects"] == 0
    assert json.loads(call["body"]) == {"a": 1} and call["timeout"] == alerts.WEBHOOK_TIMEOUT


@pytest.mark.parametrize(
    "status,error,expected", [(200, None, True), (204, None, True), (301, None, False), (404, None, False), (500, None, False), (None, "blocked", False), (200, "Too many redirects.", False)]
)
def test_delivery_success_rules(status, error, expected):
    assert alerts.deliver("https://h.example/x", {}, FakeFetch(status, error))[0] is expected


def test_delivery_to_a_private_address_is_refused_by_the_real_guard():
    # The real fetch with a resolver that returns a private address: the webhook is never contacted.
    ok, error = alerts.deliver("https://hooks.example.com/x", {}, ssrf.fetch, resolver=lambda host, port: ["10.0.0.5"])
    assert not ok and error


# ---------------------------------------------------------------- process (database + fake delivery)


def seed(webhook="https://hooks.example.com/x"):
    with database.connect() as db:
        db.execute("INSERT INTO endpoints(id,name,url,method,timeout,created_at,webhook_url) VALUES(1,'Docs','https://example.com/health','GET',5,'t',?)", (webhook,))


def add_check(minute, ok):
    with database.connect() as db:
        db.execute(
            "INSERT INTO checks(endpoint_id,timestamp,status_code,response_time_ms,success,error_message) VALUES(1,?,?,?,?,?)",
            (datetime(2026, 12, 6, 11, minute, tzinfo=timezone.utc).isoformat(), 200 if ok else None, 10.0, int(ok), None if ok else "timeout"),
        )


def test_process_sends_down_once_then_recovered_once():
    seed()
    fake = FakeFetch()
    ep = database.endpoint(1)
    add_check(1, False)
    assert alerts.process(ep, NOW, fake) is None  # one failure: nothing
    add_check(2, False)
    assert alerts.process(ep, NOW, fake) == "down:delivered"
    add_check(3, False)
    assert alerts.process(ep, NOW, fake) is None  # same outage: no second alert
    add_check(4, True)
    assert alerts.process(ep, NOW, fake) == "recovered:delivered"
    assert [json.loads(call["body"])["event"] for call in fake.calls] == ["endpoint_down", "endpoint_recovered"]
    assert [a["kind"] for a in database.alerts_for(1)] == ["recovered", "down"]


def test_process_without_a_webhook_does_nothing():
    seed(webhook=None)
    add_check(1, False)
    add_check(2, False)
    fake = FakeFetch()
    assert alerts.process(database.endpoint(1), NOW, fake) is None and fake.calls == []


def test_failed_delivery_retries_then_gives_up():
    seed()
    add_check(1, False)
    add_check(2, False)
    fake = FakeFetch(status=500)
    ep = database.endpoint(1)
    results = [alerts.process(ep, NOW, fake) for _ in range(5)]
    assert results[:3] == ["down:failed"] * 3 and results[3:] == [None, None]
    assert len(fake.calls) == alerts.MAX_ATTEMPTS
    (event,) = database.alerts_for(1)
    assert event["attempts"] == 3 and event["delivered"] == 0 and event["abandoned"] == 1 and "500" in event["last_error"]


def test_process_never_raises(monkeypatch):
    seed()
    add_check(1, False)
    add_check(2, False)

    def boom(*a, **k):
        raise RuntimeError("boom")

    assert alerts.process(database.endpoint(1), NOW, boom) is None  # delivery crashed: swallowed
