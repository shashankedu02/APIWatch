"""Measure APIWatch's own work with the standard library only. Prints a Markdown table; nothing is written.

    python bench/run.py

What is measured: URL vetting, statistics over 20,000 checks, listing 500 endpoints that each have 200 checks, and the pinned fetch
against a local HTTP server (sequential and 16 threads). Numbers depend on the machine: the table says which one.
"""

from __future__ import annotations

import os
import platform
import sqlite3
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import database, ssrf, stats  # noqa: E402


def best(fn, repeat=3):
    times = []
    for _ in range(repeat):
        start = time.perf_counter()
        fn()
        times.append(time.perf_counter() - start)
    return min(times)


class Quiet(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def main() -> None:
    rows = []
    n = 20000
    t = best(lambda: [ssrf.validate_target("https://example.com/a?b=1", lambda h, p: ["93.184.216.34"]) for _ in range(n)])
    rows.append(("URL vetting (fake DNS)", f"{n / t:,.0f} per second"))

    with tempfile.TemporaryDirectory() as tmp:
        os.environ["APIWATCH_DB_PATH"] = str(Path(tmp) / "bench.db")
        db = database.connect()
        for i in range(500):
            db.execute("INSERT INTO endpoints(name,url,method,timeout,created_at) VALUES(?,?,?,?,?)", (f"e{i}", "https://example.com", "GET", 5, "2026-01-01T00:00:00+00:00"))
        db.executemany(
            "INSERT INTO checks(endpoint_id,timestamp,status_code,response_time_ms,success) VALUES(?,?,?,?,?)",
            [(1 + i % 500, f"2026-01-01T00:{(i // 500) % 60:02d}:{i % 60:02d}+00:00", 200, 50 + i % 90, 1) for i in range(100000)],
        )
        db.commit()
        db.close()
        t = best(lambda: database.endpoints())
        rows.append(("List 500 endpoints with 200 checks each (100,000 rows)", f"{t * 1000:,.0f} ms"))
        checks = database.checks_for(1, 20000)
        with sqlite3.connect(os.environ["APIWATCH_DB_PATH"]) as conn:
            conn.row_factory = sqlite3.Row
            sample = [dict(r) for r in conn.execute("SELECT * FROM checks LIMIT 20000")]
        t = best(lambda: stats.summarize(sample))
        rows.append((f"Statistics over {len(sample):,} checks", f"{t * 1000:,.0f} ms"))
        del checks

    server = ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    allow = lambda _a: True  # noqa: E731  (loopback is allowed here only so the benchmark can run against itself)
    one = lambda: ssrf.fetch(url, is_allowed=allow, resolver=lambda h, p: ["127.0.0.1"])  # noqa: E731
    count = 300
    t = best(lambda: [one() for _ in range(count)], repeat=2)
    rows.append(("Pinned fetch, one at a time (local server)", f"{count / t:,.0f} per second"))
    with ThreadPoolExecutor(16) as pool:
        t = best(lambda: list(pool.map(lambda _: one(), range(count * 4))), repeat=2)
    rows.append(("Pinned fetch, 16 threads (local server)", f"{count * 4 / t:,.0f} per second"))
    server.shutdown()

    print(f"Machine: {platform.platform()}, Python {platform.python_version()}, {os.cpu_count()} CPUs. Best of runs.\n")
    print("| Step | Result |\n|---|---|")
    for name, value in rows:
        print(f"| {name} | {value} |")


if __name__ == "__main__":
    main()
