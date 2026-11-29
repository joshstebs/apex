# Independent security acceptance package

**Revision under review:** `7df15e349418e3e62c212ebde99a263de3de1e11`
(branch `integration/phase2-apply`, PR #22, open and unmerged)
**Verified at:** branch head, on ARM64 in the built image and via `qa.run_legacy`
**Not deployed:** the running container is `de1db19`; do not treat live staging as
this revision. Redeployment is withheld pending Josh's approval.

Every test named below passes on this exact revision. Run each command in a fresh
process where noted; three modules reload configuration and must not share one.

---

## 1. Streaming request limits

`test_throttle_review_findings.py` — 3 tests

| Test | Proves |
| --- | --- |
| `test_body_limit_stops_reading_mid_stream` | The reader stops at the limit; offered 58 chunks, it pulls far fewer and never finishes the body |
| `test_oversized_login_is_refused_without_reading_the_whole_body` | A 40 KB sign-in body returns 413 |
| `test_declared_content_length_over_the_limit_is_refused` | An oversized declared `Content-Length` is refused up front |

Implementation: `tenant_api.py` consumes `request.stream()` rather than
`await request.body()`, discards what it collected on overflow, and checks the
declared length before reading. Limits: 8 KiB document, 254-char email,
1024-char password.

```sh
python -m pytest -q test_throttle_review_findings.py -k "stream or oversized or declared"
```

## 2. Window-scoped, idempotent authentication refunds

`test_throttle_review_findings.py` — 3 tests, plus `test_login_throttle_hardening.py`

| Test | Proves |
| --- | --- |
| `test_refund_cannot_touch_a_newer_window` | A stale refund leaves the new window's count unchanged (1 stays 1) |
| `test_refund_is_idempotent` | A duplicated release refunds 0 |
| `test_refund_releases_the_ip_counter_it_reserved` | Both counters a reservation took are released |

The flaw this closes: with window-agnostic keys a stale refund took a new window
from 1 to 0, granting an attacker an attempt. Counter keys now embed the window
index, so a refund can only name its own window, and a reservation id makes the
refund idempotent. Redis implements both in single Lua scripts.

## 3. Bounded throttle storage, including reservation records

`test_throttle_review_findings.py` — 5 tests

| Test | Proves |
| --- | --- |
| `test_memory_store_refuses_to_evict_an_active_protection` | Full of live entries, it raises `ThrottleCapacityError`; active counters survive |
| `test_memory_store_prunes_expired_entries_to_make_room` | Expired entries are pruned to make room |
| `test_capacity_exhaustion_fails_closed_over_http` | Over HTTP the route returns 503, never an unprotected credential check |
| `test_refund_markers_are_bounded_too` | **Reservation records** obey the same bound (50 releases against a bound of 5 leave 5 markers) |
| `test_evicting_a_refund_marker_never_forgets_a_live_counter` | Marker eviction cannot drop a live counter |

Both maps are bounded. Losing a marker costs at most one extra decrement on a
duplicate refund; losing a counter would silently re-admit an attacker, so that
raises instead.

## 4. Webhook hostname validation — complete signed-request matrix

`test_webhook_signature_matrix.py` — 22 tests, synthetic signing key configured

A 403 with no key proves nothing: verification fails closed for every request. This
matrix configures a synthetic key and exercises both directions.

| Case | Routes | Expected |
| --- | --- | --- |
| Legitimate forwarded host, valid signature | voice, gather, status | **200** (positive control) |
| Attacker forwarded host, signature valid *for that host* | all three | **403** |
| Untrusted host falls back to `PUBLIC_URL`; signature for the real host | all three | 200, then a signature for the attacker host is **403** |
| Direct `Host` header only, signature for it | all three | **403** |
| Conflicting `Host` + untrusted forwarded host | all three | **403** |
| Tampered body, garbage / empty / absent signature | all three | **403** |
| No signing key at all, valid signature | voice | **403** (negative control) |

The decisive case is row 2: the signature is *correct for the attacker URL*, so only
host validation can reject it.

**Semantics Tink should ratify:** the design does not reject an untrusted forwarded
host; it declines to *use* it and falls back to `PUBLIC_URL`. A signature made for
`PUBLIC_URL` therefore legitimately matches, because the caller never chose that
string. The security property is that an attacker host cannot become the signed
string. If that reading is wrong, the change belongs in `trusted_proxy.py` and the
tenancy tests would need a forwarded host added.

```sh
python -m pytest -q test_webhook_signature_matrix.py tests/test_trusted_proxy.py
```

## 5. Tenant isolation and spending protections

| Suite | Result |
| --- | --- |
| `qa/test_tenant_contract.py --tenant-fixture-plugin` | **12/12** over real HTTP: 401 no token, 403 forged path, identical 404 for absent and foreign ids |
| `test_spending_caps.py` | **8/8**: caps persist across restart, cannot be raised by the tenant, purged with the tenant, fail closed when unreadable, enforced at admission, and concurrent calls cannot overspend the plan |
| `test_tenant_backfill.py` | **8/8**: two businesses with separate greetings, config, messages, usage, logins; rollback affects only the migrated tenant |
| `test_tenancy_flag.py` | **6/6**: `TENANCY_ENABLED=false` cannot surface a tenant's greeting |

**Currency correction in this revision:** the pilot ceiling was a relabelled USD
number. `$5.00 CAD` is now enforced as a **3.57 USD** cap, derived from the worst-case
FX of 1.40 rather than the audited 1.36, so drift cannot push real spend past the
approved CAD figure. Confirmed: `MONTHLY_BUDGET_LIMIT_USD=3.57`,
`MONTHLY_BUDGET_LIMIT_CAD=5.0`.

## 6. Queue settlement and crash recovery

`test_phase2_concurrency.py` — 7 tests

| Test | Proves |
| --- | --- |
| `test_crash_between_settlement_and_queue_write_loses_nothing` | The durable intent is written before the usage write; recovery records it once |
| `test_simultaneous_reconciliation_cannot_clobber_a_newer_carrier_figure` | Two reconcilers racing a carrier update leave the carrier figure intact |
| `test_failed_writes_do_not_block_the_tenant_from_calling_again` | A metering failure still releases the tenant slot |
| `test_duplicate_and_late_callbacks_settle_exactly_once` | Replays are no-ops; a later carrier figure corrects rather than adds |
| `test_ceiling_is_never_exceeded_under_parallel_admission` | Eight parallel callers at a ceiling of 3 admit exactly 3 |
| `test_budget_reservation_cannot_be_oversold_under_contention` | Twelve parallel callers against a $5 budget admit exactly 5 |
| `test_watchdog_takes_the_soonest_deadline_across_slots` | The watchdog acts on the nearest deadline |

---

## Full totals on `7df15e3`

| Suite | Result |
| --- | --- |
| Standalone scripts | **58/58** |
| Throttle + matrix + proxy | **73/73** |
| Phase 2, settlement, caps, reconciliation, concurrency, backfill, dashboard, upstash | **82/82** |
| QA call + runner | **44/44** |
| Tenant contract | **12/12** |
| Tenancy flag | **6/6** |
| Package suites | **298/298** |
| Chromium (CI) | 19/19 |
| Benchmark gate | pass |
| GitHub CI | all green |

## How to run this independently

```sh
git fetch origin integration/phase2-apply
git checkout 7df15e3
python -m compileall -q app.py config.py database.py telephony.py voice_engine.py api qa tenancy billing trusted_proxy.py
for f in test_*.py; do python "$f"; done                    # 58/58
python -m pytest -q test_login_throttle_hardening.py test_throttle_review_findings.py \
  test_webhook_signature_matrix.py tests/test_trusted_proxy.py     # 73/73
python -m pytest -q test_phase2_remediation.py test_audit_tenant_settlement.py \
  test_spending_caps.py test_phase2_patch_reconciliation.py test_phase2_concurrency.py \
  test_tenant_backfill.py test_dashboard_regressions.py test_upstash_contract.py  # 82/82
python -m pytest -q qa/test_tenant_contract.py --tenant-fixture-plugin             # 12/12
python -m pytest -q test_tenancy_flag.py                                            # 6/6, own process
```

Three modules reload configuration and must not share a process:
`test_tenancy_flag.py`, `test_login_throttle_hardening.py`, and
`test_webhook_signature_matrix.py` when combined with modules that boot the app
first. CI runs each as its own step for this reason.

## Deliberately out of scope

Not merged, not deployed, no live calls, no billing, no migration applied. Gates 3
(live telephony) and 4 (billing) remain unproven because they need real provider and
invoice records; 9 of 11 gates are partially proven and none is claimed complete.
