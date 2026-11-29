# PR #22 merge readiness assessment — 2026-11-28

Independent review by Command Code of PR #22 (`integration/phase2-apply`, head
`ead9955`) and the deployed staging build. Read-only: nothing was merged, deployed,
restarted, or configured. No live provider, no billing, no spend.

## Recommendation

**Recommend merge.** The remediation is sound, CI is green on every substantive
check, merge compatibility with `main` is clean, and the deployed build already
runs this code. Merging does not make ApexVoice production ready and clears no
commercial gate.

**Two corrections are included in this branch** because PR #22's own documentation
overstated two things. Neither is a code regression; both are claims that a
reviewer would otherwise inherit as fact.

**Do not promote beyond staging** until the blockers in §5 are closed.

## 1. PR state

| Item | Value |
| --- | --- |
| Head | `ead9955` |
| Base | `main` (`33800f1`) |
| Divergence | 3 ahead, **0 behind**, **0 merge conflicts** (`merge-tree` clean) |
| Size | +2011 / −96 across 25 files |
| GitHub mergeable | `MERGEABLE`; roll-up `UNSTABLE` only because of Vercel |

### CI

| Check | Result |
| --- | --- |
| ARM64 offline container | **pass** |
| Python and call simulation | **pass** |
| Commercial Chromium tests | **pass** |
| Security and dependency scans | **pass** |
| ApexVoice required checks | **pass** |
| ApexVoice main promotion check | skipped (by design on PRs) |
| Vercel | fail — **pre-existing account-level block**, unrelated to this repo |

`UNSTABLE` is therefore a Vercel artefact, not a failing test.

## 2. Deployed build is this code

The running container is not an approximation of the branch — it is the branch:

| File | Deployed sha256 | PR #22 head |
| --- | --- | --- |
| `app.py` | `7276683228b3…` | match |
| `config.py` | `fe5fa25b5745…` | match |
| `database.py` | `4e6a2eb18a53…` | match |
| `tenancy_bridge.py` | `ff17b917e0a8…` | match |
| `telephony.py` | `1b53ebf092b3…` | match |
| `voice_engine.py` | `73c6d1ab4bc5…` | match |

Image `apexvoice:phase2` carries
`org.opencontainers.image.revision=b9910a74f194…`. PR head `ead9955` is a
docs-only commit after it, so the label is one commit behind the deployed code by
design, not by staleness.

Container: healthy, **0 restarts**, 768 MB / 0.75 CPU, non-root, 38.7 MiB used.

## 3. Regression tests, run independently

The five new suites all pass. Verified with CI's exact invocations, in an isolated
worktree at `ead9955`:

| Invocation (as CI runs it) | Result |
| --- | --- |
| `test_phase2_remediation.py test_audit_tenant_settlement.py test_spending_caps.py` | **34 passed** |
| `test_tenancy_flag.py` | **4 passed** |
| `qa/test_tenant_contract.py --tenant-fixture-plugin` | **12 passed** |

Live staging drill inside the container: **8/8 steps pass**,
`providers_contacted=false`, `settlement_verified=false` (no Redis in staging — it
says so rather than claiming success).

### Test defect found (not a merge blocker)

A **combined** pytest run fails 4 tests in `test_tenancy_flag.py` with
`sqlite3.OperationalError: unable to open database file`. Cause: the test sets
`DB_PATH`/`TENANCY_DB_PATH` per boot then `importlib.reload(config)`, but if another
suite already imported `config`, the first import's defaults win. CI isolates that
file in its own process, so CI is unaffected. It is a latent fragility worth fixing
so a developer running `pytest` once does not see phantom failures — not a reason to
block.

## 4. Reconciliation of prior findings

| # | Finding (mine) | Phase 2 state | Verdict |
| --- | --- | --- | --- |
| 1 | Negative-edge selection / no forced picks | n/a (SportsEdge lineage) | not applicable here |
| 2 | `TENANCY_ENABLED=false` does not disable tenant API | Documented in `docs/TENANCY_FLAG.md`; behaviour unchanged by design; verified live 401s | **Documented, not changed** |
| 3 | Non-atomic platform concurrency ceiling | Now delegates to `db.try_acquire_call_slot`, one Lua script (budget + slot + state) | **Resolved** |
| 4 | Budget/reservation keys global vs per-tenant admission | Tenant caps persisted per tenant; plan minutes reserved for in-flight calls | **Resolved** |
| 5 | Image carries no commit identity | `org.opencontainers.image.revision` present on both images | **Resolved** |
| 6 | Stale rollback record skipping a generation | Rewritten to name generations by commit, and cites the finding | **Resolved** |
| 7 | Permanent hostname not live / URL rotates | Still no DNS; **additional** evidence: quick-tunnel URL rotated again this pass | **Outstanding** |
| 8 | Stale deployment evidence (`build.txt`, `health.json`) | New Phase 2 record is accurate; old files not refreshed | **Partially outstanding** |
| 9 | (new) Trusted proxy configuration | **Not implemented**, despite gate text claiming it | **Outstanding — claim corrected in this branch** |
| 10 | (new) `/api/health` has no `build` block, but rollback record depends on it | `KeyError: 'build'` reproduced against the live URL | **Outstanding** |

Additionally verified as genuinely fixed by Phase 2, which the audit did not reach:
durable usage writes (`apex:usage_pending` + idempotent `record_call_once`), the
false-success capture path, voicemail landing in the tenant message store, and
failed-login throttling with uniform responses (429 after 8 on one email; a distinct
email still succeeded).

## 5. Remaining blockers

Ordered by what would bite first.

1. **Throttle/IP trust boundary (new, material).** The app sees `172.17.0.1` for
   every external caller behind the tunnel, so the 30/900 s per-IP limit is one
   shared bucket: 30 failed logins from anywhere lock out everyone. Reproduced.
   Because it also affects webhook URL reconstruction, it becomes a signature
   weakness the moment a signing key is configured (today it fails closed).*This is
   the only finding that is a security regression risk rather than an incompleteness.*
2. **No stable staging address.** `apex-staging.harbourandmain.com` has no DNS
   record; quick-tunnel hostnames rotate (`underwear-association-containing-adjusted`
   is dead; `important-berkeley-trip-practice` and `languages-dsc-sides-protein` both
   answered this pass). Pending the Cloudflare ingress rule — OracleStebs, manual.
3. **Live provider validation never executed** (Gate 3, Gate 4). No SignalWire /
   ElevenLabs / Hugging Face call has ever run; no credentials exist on the host.
   Requires Josh's explicit approval.
4. **Billing reconciliation unproven.** Estimates, not invoices;
   `settlement_verified=false` without Redis; no Stripe webhook has been delivered to
   a running app.
5. **Rollback verify command is broken.** `VERIFY_AFTER_ROLLBACK` in
   `apexvoice-rollback.txt` calls `d["build"]["commit_short"]`; `/api/health` has no
   `build` key, so it raises `KeyError` exactly when someone needs it. Also
   `CURRENT_COMMIT=41d7a94` predates the phase2 deploy.
6. **Retention/privacy.** Transcripts in Redis up to 24 h unencrypted; no per-call
   operator deletion; legal review outstanding.
7. **Handoff/booking incomplete.** Records a request; does not transfer, confirm,
   notify staff, or book. `TENANCY_ENABLED` stays false until the backfill migration
   is applied and reviewed.
8. **Credential history** — scan found nothing, but no rotation performed.

## 6. Eleven commercial release gates

Status as assessed against the deployed build `b9910a7`/`ead9955`. No gate is proven.

| Gate | Status | Why |
| --- | --- | --- |
| 1 Backend reliability | **Partially proven** | Drill 8/8, atomic admission, durable usage. No sustained soak; no zero-duplicate-clip evidence at volume. |
| 2 Multi-tenant isolation | **Partially proven** | 12/12 HTTP contract unskipped, six package suites, uniform 401/404. Concurrent telephony with `TENANCY_ENABLED=true` untested (flag stays false). |
| 3 Live telephone | **Unproven** | No live call, ever. Blocked on Josh. |
| 4 Accurate billing | **Unproven** | No invoice reconciliation, no webhook delivery, `settlement_verified=false`. |
| 5 Secure authentication | **Partially proven** | Sessions/RBAC/throttle verified live; credential rotation not done. **IP trust boundary now weakens the throttle** — see blocker 1. |
| 6 Customer onboarding | **Partially proven** | Endpoints exist and pages serve; no end-to-end onboarding run against staging with a real config save. |
| 7 Mobile usability | **Partially proven** | Browser checks pass in CI and real 390×844 renders exist; not re-run by me on this build (Playwright cannot run on Android). |
| 8 Privacy compliance | **Partially proven** | Cache refusal rules and disclosure shaping tested; no staging call transcript showing the disclosure greeting; legal review outstanding. |
| 9 Data retention | **Partially proven** | Tenant delete purges and audit survives; transcript ageing at limit and per-call deletion not demonstrated. |
| 10 Incident recovery | **Partially proven** | Restart, Redis-503, unsigned-webhook and deletion drills recorded. `TENANCY_ENABLED` rollback against live traffic not exercised; **the proxy claim in this gate was false and is now corrected**. |
| 11 Spending controls | **Partially proven** | Caps enforced at admission, fail closed, persist; in-flight minutes reserved. Over-limit not demonstrated through staging traffic; transfer metering absent. |

**Summary: 0 proven, 9 partially proven, 2 unproven (Gates 3, 4).**

## 7. What merging does and does not do

Merging is correct: the code is already what staging runs, CI is green, and leaving
it unmerged means `main` no longer describes the deployed system.

Merging does **not**: enable live calling, activate billing, prove any gate, make the
staging URL stable, or make the throttle boundary safe. Those are tracked above.
