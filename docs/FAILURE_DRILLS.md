# Failure drills

Each row is something that goes wrong, what APIWatch does, and the test that shows it.

| What goes wrong | What happens | Test |
|---|---|---|
| Target refuses the connection | The check is recorded as failed with the error name; nothing raises | `test_ssrf.py::test_refused_connection_is_reported_not_raised` |
| Target answers too slowly | The check stops within its time budget and is recorded as failed | `test_ssrf.py::test_slow_server_times_out_within_the_budget` |
| Target sends a huge body | Reading stops at 1 MB; the check fails with a clear message | `test_ssrf.py::test_response_over_the_cap_is_an_error` |
| Target has a bad or untrusted TLS certificate | The check fails; the connection is not used | `test_ssrf.py::test_https_rejects_a_certificate_for_a_different_name`, `..._an_untrusted_certificate` |
| Target redirects forever, or to a private address | Stops after 4 hops; every hop is vetted again | `test_ssrf.py::test_redirect_loop_stops`, `test_every_redirect_hop_is_resolved_checked_and_pinned_again` |
| DNS changes between the check and the connection | The connection uses the address that was vetted | `test_ssrf.py::test_connection_uses_the_vetted_address_and_never_resolves_again` |
| A stored URL no longer passes the guard | The scheduled check is recorded as failed; other endpoints continue | `test_scheduler.py` |
| A last-check time in the database is unreadable | That endpoint is treated as never checked; others are unaffected | `test_scheduler.py` (corrupt `last_checked`) |
| APIWatch is stopped or restarted while a check runs | The endpoint is released and is checked again on the next run | `test_scheduler.py::test_cancelling_a_run_mid_check_releases_the_endpoint_so_the_next_run_checks_it_again` |
| The alert webhook fails | Attempts are counted and the alert is abandoned after the limit; checks continue | `test_alerts.py`, `test_alert_simulation.py` |
| The database file comes from a newer APIWatch | It is refused and left untouched | `test_dbtool.py::test_a_database_from_a_newer_version_is_refused_not_modified` |
| A backup is corrupt or not an APIWatch database | Restore refuses before touching the live file | `test_dbtool.py::test_restore_rejects_files_that_are_not_valid_backups` |
| Too many requests, an oversized body, or too many endpoints | 429, 413, 409 | `test_guard.py` |

Not drilled: disk full, a host clock that jumps, and a process killed with `kill -9` mid-write (SQLite's own journal is relied on).
