# APIWatch

> Local API health and performance monitoring for development teams.

APIWatch registers public HTTP(S) endpoints, runs on-demand health checks, records availability/status/latency in SQLite, and presents live dashboard analytics. It does not require an account, API key, or cloud service.

## Architecture

```mermaid
flowchart LR
 UI[React + Vite] -->|localhost API| API[FastAPI]
 API --> Guard[URL parse + resolve once + vet every address]
 Guard --> Client[Pinned client: connects to the vetted IP]
 API --> DB[(SQLite endpoints and checks)]
```

## Features

- Endpoint registration (`GET`, `HEAD`, `POST`) with adjustable 1-30 second timeout.
- Manual individual and bulk checks; failures do not stop bulk checks.
- Availability, status, latency, error, check history, and dashboard statistics.
- Response-time charts and history based entirely on recorded checks.
- An SSRF guard that checks the address it connects to (next section).

## Run with Docker

```bash
docker compose up --build        # then open http://127.0.0.1:8000
```

One image builds the web UI and serves it together with the API; the SQLite file lives in the `apiwatch-data` volume. The port is published on `127.0.0.1` only because **APIWatch has no login**: do not expose it to a network. Set `APIWATCH_SCHEDULER=1` in `docker-compose.yml` for automatic checks. The container runs as a non-root user with a health check, a read-only root filesystem (only `/data` and `/tmp` are writable), all Linux capabilities dropped and `no-new-privileges`.

Verification: `backend/tests/test_static.py` tests the UI serving (the API keeps priority over the UI; off unless `APIWATCH_STATIC_DIR` is set), and the `docker` job in CI builds the image, starts it, and checks `/api/health`, the UI page, a 404 for an unknown API path, a non-root user, and that the database still accepts a write under those restrictions (read-only filesystem, no capabilities). I could not run Docker where this was written (no Docker daemon), and FastAPI was not installed there, so the API, static-serving and Docker results are CI's, not a local run (the alert and scheduler tests did run locally). Not tested: a real `docker compose up` on a desktop, ARM images.

## How the SSRF guard works

APIWatch makes requests to URLs a user types in, so the destination must be public. `backend/app/ssrf.py` (standard library only):

1. **Parse strictly.** Only `http`/`https`; no credentials in the URL; no spaces, control characters or backslashes; port 1-65535; internationalised hostnames converted to ASCII first; a trailing dot ignored. The same parse is used for the request, so a differently-parsing URL trick cannot make the checker and the client disagree.
2. **Refuse known names** before any lookup: `localhost` and `*.localhost`, `*.internal`, `metadata`, `metadata.google.internal`, `instance-data`.
3. **Resolve once, check every answer.** Every address returned must be globally routable. Refused: loopback, private, link-local (including `169.254.169.254`), carrier-grade NAT, reserved, multicast, unspecified; IPv4-mapped IPv6 (`::ffff:127.0.0.1`), NAT64, 6to4 and Teredo forms are judged by the IPv4 address they embed or refused. Odd spellings such as `2130706433`, `0x7f000001`, `0177.0.0.1` and `127.1` are caught because the check is on the resolved address, not the text.
4. **Connect to the address that was checked.** The TCP connection goes to the vetted IP. The original hostname is still used for the `Host` header and for TLS server name and certificate verification. Nothing looks the name up again between the check and the connection, so a DNS answer that changes in between (DNS rebinding) cannot send the request to a private address.
5. **Redirects are followed by hand**, at most 4, and each hop goes through steps 1-4 again.
6. Responses are capped at 1 MB, there is an overall time budget, and response content is never executed.

**What this does not do:** it does not restrict destination ports; it cannot make a malicious *public* server harmless; it does not cover other software on the same machine; and it is not a substitute for network egress controls. Run it on a trusted network.

**Tested** (`backend/tests/test_ssrf.py`, offline): 93 cases, including a table of blocked and allowed addresses, URL tricks, odd IP spellings resolved by the real resolver, a resolver that answers public then private (the connection must use the first, and resolve once), redirects to private addresses, redirect loops, size cap, timeout, and real local HTTP and HTTPS servers (self-signed certificates) proving the Host header and certificate name check use the original hostname while the connection uses the pinned IP. A mutation check (connecting by hostname instead of the pinned IP) makes 7 of those tests fail.

**Fuzzed** (`backend/tests/test_ssrf_fuzz.py`, fixed seeds): every spelling of 14 internal IPv4 addresses (decimal, hex, octal, shortened, trailing dot, IPv4-mapped, NAT64 and 6to4 IPv6) is refused through the real system resolver; 6,000 random hostile URLs only ever give a refusal or a public, ASCII-hosted target and each takes under 0.25 s; mixed public/internal DNS answers are refused in either order. It found no bypass. This is evidence for those inputs, not a proof.
**Not tested:** against real internet hosts, other operating systems' resolvers for odd IP spellings, or IPv6-only networks.

## API

`GET /api/health`, `GET/POST /api/endpoints`, `GET/DELETE /api/endpoints/{id}`, `POST /api/endpoints/{id}/check`, `POST /api/check-all`, `GET /api/endpoints/{id}/history`, `GET /api/endpoints/{id}/stats`, `GET /api/endpoints/{id}/alerts`, `GET /api/dashboard/stats`.

## Scheduled checks and alerts (opt-in)

The Endpoints form has optional fields for the check interval and the alert webhook (the list shows the interval and only the webhook's host). Nothing runs in the background by default. To check automatically, start the server with `APIWATCH_SCHEDULER=1` and give an endpoint an `interval_seconds` (30 to 86,400):

- Only endpoints with an interval are scheduled. At most 5 are checked per 5-second tick, most overdue first, and an endpoint is never checked twice at once.
- Scheduled checks use the same pinned, SSRF-guarded client as manual checks. A check that cannot run (for example a stored URL that no longer passes the guard) is recorded as a failed check; the raw error text is not stored.
- Add an optional `webhook_url` to be told when the endpoint goes down or recovers. A **down** alert needs 2 consecutive failed checks; there is one down alert per outage and one recovered alert after it. A failed delivery is retried on later checks up to 3 times, then dropped; alerts never queue up.
- The webhook gets a fixed JSON body (event, endpoint name and URL **without its query string**, time, failure count, last error), as a POST with no redirects followed. The webhook URL passes the SSRF guard when saved and again, address-pinned, every time it is called, so **local and private webhook receivers are refused by design**. The API never returns the webhook URL (it often holds a secret token): only its host.
- Alert history: `GET /api/endpoints/{id}/alerts`.

What this cannot do: it is a single-process scheduler with no persistence of "next run" across restarts (due times come from the last recorded check), no clustering, and no guarantee that an alert arrives (delivery is best effort). A recovered alert is sent even if the matching down alert never got through. It has not been run against a real chat or paging service.

## Statistics, and exactly what they mean

`GET /api/endpoints/{id}/stats` returns availability and latency percentiles for the last 1 hour, 24 hours and 7 days, plus the recent incidents. Everything is computed from checks APIWatch recorded, with these definitions so any number can be reproduced by hand:

- **Availability** is successful checks divided by all checks in the window. It describes the checks APIWatch made, not the service's true uptime: an outage between two checks is not seen. With no checks in a window the value is `null`, never 100.
- **p50 / p95 latency** use the nearest-rank method over the *successful* checks in the window (no interpolation; p95 of 20 values is the 19th smallest). Failed checks are counted but left out of latency, because a timeout's elapsed time says nothing about how fast the service answers.
- **Incident** is a run of consecutive failed checks, from the first failure to the next success (or ongoing). Its duration is limited by how often checks run; it is not a measured outage length.
- **Retention:** set `APIWATCH_RETENTION_DAYS` to delete checks older than that many days each time a check is recorded. Unset keeps everything.

The definitions are in `backend/app/stats.py` and tested with fixed data in `backend/tests/test_stats.py`. Nothing here is a reliability claim about any service.

## Run

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\uvicorn app.main:app --reload --port 8000
```

```powershell
cd frontend
pnpm install
pnpm dev
```

Open `http://localhost:5173`; API docs are on `http://127.0.0.1:8000/docs`.

## Testing

```powershell
cd backend; .\.venv\Scripts\python -m pytest -q
cd frontend; pnpm run build
```

Backend tests use a temporary database per test and replace DNS and the network, so they run offline and in any order. CI runs lint, the backend tests (Python 3.11 and 3.13) and the frontend type-check and build.

## More documentation

[Security notes and the SSRF corpus](docs/SECURITY.md) · [Failure drills](docs/FAILURE_DRILLS.md) · [Backup and restore](docs/BACKUP.md) · [Performance, with the machine and what is not measured](docs/PERFORMANCE.md). Optional access control: set `APIWATCH_API_KEY` (see the security notes). Prometheus metrics at `/api/metrics`.

## Limitations

This is a local monitor with an optional small scheduler, not a production scheduler or uptime SLA service. It makes no uptime or reliability claim. The SSRF guard's limits are listed above. Screenshots are not committed yet: a CI job renders the real UI against labelled DEMO data and uploads them as a build artifact; they will be added to the repository from that artifact, not drawn by hand.

## Alert and scheduler checks added later

`backend/tests/test_alert_simulation.py` runs 40 seeded random check histories (with random webhook failures) through the real alert logic and asserts: alerts alternate down/recovered starting with down; a DOWN alert only follows at least 2 failures in a row; no alert is tried more than 3 times; a delivered alert is never also abandoned; every webhook call belongs to a recorded attempt (no hidden or duplicate sends). Probing the scheduler for the same work found one real bug, now fixed with a test: a corrupt `last_checked` value raised inside the scheduler, so every tick failed and no endpoint was checked; it is now treated as never checked. This is evidence for those sequences, not a proof for all.
