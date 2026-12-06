# Security notes

## What the SSRF guard does
Every URL APIWatch fetches, including webhooks, is parsed, resolved once, vetted, and then connected to **by the vetted address**. Redirects are followed by hand and vetted again at every hop. Details are in `backend/app/ssrf.py`.

## The corpus
`backend/tests/data/ssrf_corpus.json` lists 63 known bypass classes, one row each, with the expected outcome (allowed, or a stable error code): decimal, hex, octal and short IPv4 spellings; IPv4-mapped, NAT64, 6to4 and Teredo IPv6 forms; cloud metadata addresses; userinfo and backslash confusion; `localhost` variants; non-HTTP schemes; control characters; full-width digits and ideographic dots; and DNS answers that are private, mixed, empty or malformed. A row that is dangerous but allowed fails the test.

**What it found:** `168.63.129.16`, the Azure host-agent (WireServer) address, is a *public* address by the standard definition, so the guard allowed it. It is now blocked by name (`PLATFORM_ADDRESSES` in `ssrf.py`). Other platform metadata addresses (169.254.169.254, Oracle's 192.0.0.192, Alibaba's 100.100.100.200, AWS's fd00:ec2::254) were already blocked by being link-local, reserved, carrier-grade NAT or unique-local.

## Access control and abuse limits
Set `APIWATCH_API_KEY` and every `/api` request except `/api/health` must send it as `X-API-Key` (compared in constant time). Changing requests are limited per client address (`APIWATCH_RATE_LIMIT`, default 600 a minute), request bodies over 64 KB are refused, and endpoints are capped (`APIWATCH_MAX_ENDPOINTS`, default 500). **Without a key the API is open to anyone who can reach it**: keep it on localhost or behind a proxy that authenticates. The rate limit is in memory and per process, and behind a reverse proxy all requests share the proxy's address, so enforce limits at the proxy there. Request size is judged from `Content-Length`; chunked uploads get 411. Only `localhost`, `127.0.0.1` and `[::1]` are accepted as the Host header (blocks DNS rebinding); set `APIWATCH_ALLOWED_HOSTS` for a real domain, or `*` to turn the check off. The built UI ships a strict Content-Security-Policy meta tag. Runtime pins are in `requirements.txt`, test tools in `requirements-dev.txt`; Dependabot and `pip-audit` run in CI.

## Logs and metrics
Scheduler logs carry endpoint ids and exception names, never URLs; a test feeds an exception that contains a secret URL and checks that neither the logs nor the stored error message contain it. `/api/metrics` exposes counts and endpoint ids only, never names or URLs.

## Not covered
A vetted public server that is itself malicious; destination ports are not restricted; a network egress policy is still advised. No dependency vulnerability scan was run in this environment.
