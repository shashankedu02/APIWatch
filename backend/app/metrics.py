"""Prometheus text exposition for APIWatch itself. Labels carry the endpoint id only: names and URLs can be sensitive and are never exposed here."""

from __future__ import annotations

from typing import Any

from . import database


def render(endpoints: list[dict[str, Any]], checks_total: int, undelivered_alerts: int) -> str:
    up = sum(1 for e in endpoints if e.get("success") == 1)
    down = sum(1 for e in endpoints if e.get("success") == 0)
    lines = [
        "# HELP apiwatch_endpoints Monitored endpoints by latest result.",
        "# TYPE apiwatch_endpoints gauge",
        f'apiwatch_endpoints{{state="up"}} {up}',
        f'apiwatch_endpoints{{state="down"}} {down}',
        f'apiwatch_endpoints{{state="unchecked"}} {len(endpoints) - up - down}',
        "# HELP apiwatch_checks_total Checks stored (after any retention pruning).",
        "# TYPE apiwatch_checks_total gauge",
        f"apiwatch_checks_total {checks_total}",
        "# HELP apiwatch_alerts_undelivered Alert events not yet delivered and not abandoned.",
        "# TYPE apiwatch_alerts_undelivered gauge",
        f"apiwatch_alerts_undelivered {undelivered_alerts}",
        "# HELP apiwatch_endpoint_up 1 if the latest check succeeded, 0 if it failed; absent if never checked.",
        "# TYPE apiwatch_endpoint_up gauge",
    ]
    lines += [f'apiwatch_endpoint_up{{endpoint_id="{int(e["id"])}"}} {int(e["success"])}' for e in endpoints if e.get("success") in (0, 1)]
    return "\n".join(lines) + "\n"


def collect() -> str:
    with database.connect() as db:
        checks = db.execute("SELECT COUNT(*) FROM checks").fetchone()[0]
        pending = db.execute("SELECT COUNT(*) FROM alert_events WHERE delivered=0 AND abandoned=0").fetchone()[0]
    return render(database.endpoints(), checks, pending)
