# Staging acceptance procedure — ApexVoice combined release

**Status: PREPARED, NOT EXECUTED.** No live call, deployment, migration, billing change
or spend is authorized by this document. The $5 CAD pilot remains unauthorized.

Prepared 2026-11-29 for the combined PR #22 / #27 candidate. Run each stage in order and
stop at the first failure; a failed gate is not a "try again later", it is a re-open of
the fix.

Candidate revision under test: record the exact SHA here before starting.

```
BASE_SHA=8a2b1a1   # PR #22 head this was prepared against
CAND_SHA=<fill in when the branch is accepted>
```

---

## Stage 0 — Preconditions (no calls, no spend)

Do not begin Stage 1 until every line here is true.

| Check | Command | Pass condition |
|---|---|---|
| Backup covers both databases | `./scripts/restore_staging.sh --verify <backup>` | `voice_agents.db` **and** `tenancy.db` both hash-verified, `PRAGMA integrity_check` ok |
| Container healthy | `curl -s localhost:8000/api/health` | 200, `receptionist_enabled=false`, `outbound_calling_enabled=false` |
| Staging budget forced to zero | health JSON | `budget == 0.0` |
| Live calling impossible | health JSON | `inbound_live_calls_possible=false` |
| Signing key configured | container env | **non-empty** — Stage 2 is meaningless without it |
| Permanent hostname resolves | `curl -sI https://apex-staging.harbourandmain.com` | 200 (still no ingress; a quick tunnel is acceptable but record which) |

**If the signing key is absent, stop.** Webhook signature verification fails closed
without one, so Stage 2 would pass vacuously and prove nothing.

---

## Stage 1 — Hostname validation (no call placed)

Run against the **public hostname**, not loopback, so the proxy path is exercised.

| Case | Expected |
|---|---|
| Valid signature, real host, `/voice`, `/gather`, `/status` | 200/200/200 |
| Attacker `X-Forwarded-Host` + forged signature, all three | **403** each |
| Attacker host, **direct `Host` header** (no forwarded header), all three | **403** each |
| Malformed signature, all three | 403 each |
| Empty signature, all three | 403 |
| Valid signature over a tampered body | 403 |
| Suffix attack `apex-staging.harbourandmain.com.attacker.example` | 403 |
| Comma list `attacker.example,apex-staging.harbourandmain.com` | 403 |

Offline equivalents already exist in `tests/test_trusted_proxy.py` and
`tests/test_webhook_signature_matrix.py`. This stage is the live confirmation.

**Record:** status code per case, and the `cf-ray` so the path is provable.

---

## Stage 2 — Duration enforcement (one call, capped at 180 s)

The pilot proposal specifies 180 s. The watchdog is a ~5 s poll with no carrier-native
cutoff, so worst-case overshoot is one active interval.

1. Set `MAX_CALL_DURATION_SECONDS=180` for staging.
2. Place **one** call from a named tester.
3. Keep the caller silent after the greeting; it will prompt twice, then should end.
4. Observe the watchdog terminating at or just after 180 s.

**Pass:** terminated within 180 s + the active interval (~185 s), caller hears a polite
close, and the call is marked settled (not `stale_unsettled`).

**Record:** start timestamp, termination timestamp, overshoot in seconds, and the
`outcome_status` from the dashboard.

---

## Stage 3 — Reserve exhaustion and settlement (synthetic traffic, no calls)

There is no safe way to prove these against a live carrier without spending, so run them
as synthetic traffic against **staging's own** Redis, then verify the provider-side total.

1. Confirm the ceiling reserve: `db._call_reserve_usd()` should equal
   `calculate_call_cost_ceiling(MAX_CALL_DURATION_SECONDS)`, clamped to the budget.
2. Drive admissions until refusal. `floor(cap/reserve)` must be admitted and the next
   refused. Spend must never go negative.
3. Settle a short call. Confirm the refund: booked spend equals the **measured** cost,
   not the reservation.
4. Replay the same callback. Spend must not change.
5. Simulate a lost callback: sweep settles once, a second sweep does not re-charge.

Offline equivalents: `tests/test_financial_acceptance.py` (10 tests) and
`tests/test_reserve_ceiling.py` (13 tests).

---

## Stage 4 — Cross-check against the provider (the only real proof)

Everything above proves the *logic*. This stage proves the *arithmetic against reality*,
and it is the one that cannot be simulated.

1. Note the USD figure in `apex:spend:{month}` before the pilot call.
2. Place the single Stage 2 call.
3. Note the USD figure after.
4. Compare against the SignalWire/ElevenLabs invoice line once it issues.

**Pass condition:** the billed amount is within the ceiling, and the booked figure is
within 10% of the invoiced figure. If the invoice exceeds the ceiling, the rate model is
still wrong and Stage 3's ceiling must be raised before any further call.

**This is the acceptance item most likely to fail**, because the character rate is an
assumption (425 avg / 900 max) until an invoice confirms it.

---

## Stage 5 — Pilot go/no-go

Do not proceed without written approval from Josh for each item:

- [ ] Stage 1 all cases pass
- [ ] Stage 2 overshoot within one interval
- [ ] Stage 3 reservations and settlement exact
- [ ] Stage 4 invoice within the ceiling
- [ ] `MAX_CALL_DURATION_SECONDS` set to the pilot value, and the ceiling for that
      duration fits under $5 CAD (verified: 180 s → 0.5543 USD, 300 s → 0.9239 USD)
- [ ] Named test callers confirmed
- [ ] Business hours confirmed (currently a placeholder in the pilot config)

---

## Known blockers to record before starting

1. **Signing key** — required for Stage 1 to mean anything.
2. **No permanent ingress** — `apex-staging.harbourandmain.com` resolves but has no
   ingress rule; the quick tunnel URL rotates.
3. **Invoice unavailable at call time** — Stage 4 cannot complete until the billing
   period closes.
4. **One pre-existing test failure** — `test_body_limit_stops_reading_mid_stream` fails
   tree-wide on upstream `8a2b1a1` with `asyncio.run() cannot be called from a running
   event loop`. Pre-existing, not caused by this branch, but it means "the whole suite is
   green" is not yet a true statement.
