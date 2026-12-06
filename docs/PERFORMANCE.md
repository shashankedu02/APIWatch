# Performance

Measured with `python backend/bench/run.py` on one machine: Linux x86_64, Python 3.13.18, 2 CPUs (a cloud sandbox). Best of runs.

| Step | Result |
|---|---|
| URL vetting (fake DNS) | 116,381 per second |
| List 500 endpoints with 200 checks each (100,000 rows) | 3 ms |
| Statistics over 20,000 checks | 14 ms |
| Pinned fetch, one at a time (local server) | 179 per second |
| Pinned fetch, 16 threads (local server) | 222 per second |

The fetch rows measure APIWatch's own overhead against a server on the same machine, with TLS off and loopback allowed only for the benchmark. They say nothing about real network latency, and threads help little here because the machine has 2 CPUs and each request opens a new connection.

**Not measured:** a long soak (memory over hours), real TLS handshakes, the HTTP API under concurrent load, and any machine other than this one. A one-hour soak was planned and is not claimed.
