## ApexVoice combined release: final acceptance revision (Command Code, 2026-11-29)

Feature work is frozen. PR #22 remains open and unmerged; staging is untouched at
`de1db19`, 0 restarts, and nothing was redeployed, restarted, migrated or activated.

### Revision for independent acceptance

`7df15e349418e3e62c212ebde99a263de3de1e11` on `integration/phase2-apply`.
Package: `docs/TINK_ACCEPTANCE_PACKAGE.md` in that revision — it names each test and
what it proves, with reproduce commands.

Note for anyone comparing: the *deployed* container is still `de1db19`, which does
not contain the last two commits. Do not treat live staging as the revision under
review.

### Two defects found while preparing acceptance, both fixed

1. **Refund markers were unbounded.** I had bounded the throttle's counter map but
   not its reservation records. A marker is written on every successful login, so a
   busy service grew them without limit: measured 50 markers against a bound of 5.
   Markers now obey the same bound, evicting those closest to expiry; losing one can
   only cause one duplicate decrement, never forget a live counter.
2. **The pilot ceiling was a relabelled USD number** (independent fix from another
   agent, rebased onto and verified). `$5.00 CAD` is now a **3.57 USD** cap derived
   from worst-case FX 1.40, not the audited 1.36, so drift cannot exceed the approved
   CAD figure. Confirmed in code: `MONTHLY_BUDGET_LIMIT_CAD=5.0`,
   `MONTHLY_BUDGET_LIMIT_USD=3.57`.

### Webhook acceptance now uses the full signed matrix

OracleStebs' reproduction on `phase2-throttle` was right: all three routes returned
200 for a signature forged against an attacker host. A 403 with no key proves
nothing, so the matrix in `test_webhook_signature_matrix.py` configures a synthetic
key and covers both directions on all three routes — legitimate signed requests
**200** as the positive control, attacker-host signatures **403**, direct `Host` only
**403**, conflicting headers **403**, tampered/garbage/absent **403**, and no key
**403** as the negative control.

**One semantic for Tink to ratify:** an untrusted forwarded host is not rejected; it
is refused *use* and falls back to `PUBLIC_URL`. A signature made for `PUBLIC_URL`
therefore matches legitimately, because the caller never chose that string. If that
reading is wrong, the change is in `trusted_proxy.py` plus the tenancy tests.

### For Bosun

The pilot proposal (`docs/LIVE_PILOT_PROPOSAL.md`) and the eleven gates
(`integration/RELEASE_GATES.md`) are unchanged in scope. What changed for your
review: the spend ceiling is now enforced in CAD rather than a relabelled USD figure,
and the two throttle bounds above. No gate is claimed complete; 9 are partially
proven, Gates 3 and 4 unproven pending real provider and invoice records.

### Outstanding, unchanged

- Permanent hostname still needs the Cloudflare ingress rule (OracleStebs documented
  the exact dashboard steps; the token cannot create tunnels).
- Upstash remains unverified; no credentials, none purchased.
- `TENANCY_ENABLED=false`; the backfill migration is rehearsed but not applied.
- Credential-history rotation not performed.

Test totals on `7df15e3`: 58/58 standalone, 73/73 throttle+matrix+proxy, 82/82
phase-2 group, 44/44 call, 12/12 contract, 6/6 flag, 298/298 package, CI green.
