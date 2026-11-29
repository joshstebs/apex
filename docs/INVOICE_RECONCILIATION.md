# Invoice reconciliation — commercial release blocker

**Status: BLOCKER, unresolved.** No live calls are authorized. This procedure is prepared
for the point at which a real invoice exists; until then the character rates are
assumptions and the ceiling is a model, not a measurement.

The character rate is the single largest uncertainty in the cost model:

| rate | value | source | confidence |
| --- | --- | --- | --- |
| average chars/call-minute | 425 | audit assumption | **unverified** |
| maximum chars/call-minute | 900 | conservative bound | assumption |
| ElevenLabs USD/1000 chars | 0.18 | subscription-credit effective rate | depends on plan tier |
| SignalWire inbound USD/min | 0.0066 | confirmed list price | good |

If 425 is wrong, the *expected* charge is wrong. If 900 is wrong, the *ceiling* is wrong
and the reservation stops being a ceiling. Only an invoice settles it.

---

## Part A — Synthetic reconciliation tests (offline, runnable now)

These do not need an invoice. They prove the arithmetic reconciles when a known bill is
fed in. Implemented in `tests/test_invoice_reconciliation.py`:

1. **Booked == modelled** for a synthetic call at a known character count.
2. **Billed <= ceiling** for every synthetic bill up to the maximum character usage.
3. **Drift detection**: a bill 15% above model raises a mismatch, one within 5% does not.
4. **Per-line reconciliation**: telephony, TTS, LLM and STT reconcile independently, so a
   single wrong rate is identifiable rather than hidden in a total.
5. **Rounding**: vendor rounding to whole cents cannot push a reconciled total above the
   ceiling.

---

## Part B — Real invoice reconciliation (blocked)

Run after the first pilot call, once the vendor invoice issues.

### Step 1 — Capture the model's view before the call

```sh
# Record the booked spend for the month (USD)
python3 -c "from app import db; print(db.get_month_spend())"
```

### Step 2 — Record the call's own figures

From the dashboard or DB, for the pilot CallSid:

| Field | Where |
| --- | --- |
| `duration_seconds` | call record |
| `cost_telephony`, `cost_tts`, `cost_llm`, `cost_total` | call record |
| actual characters synthesised | `tts` clip records for the call, summed `len(text)` |

### Step 3 — Capture the invoice line

From the SignalWire invoice: inbound minutes, and from ElevenLabs: characters billed.

### Step 4 — Reconcile

| Comparison | Tolerance | Action if breached |
| --- | --- | --- |
| booked USD vs invoice USD (total) | **±10%** | If invoice is higher, the rate model understates and the ceiling must be raised before any further call |
| booked vs invoice (telephony line) | ±5% | Confirmed list price, so drift means the plan or region differs |
| booked vs invoice (TTS line) | ±10% | Re-derive `CHARS_PER_CALL_MINUTE` from the invoice |
| invoice total vs reservation | **must not exceed** | Hard failure: the ceiling did not hold |

### Step 5 — Update the model, or the ceiling is not a ceiling

If TTS bills above model, then:

1. raise `ELEVENLABS_USD_PER_1000_CHARS` to the invoiced effective rate,
2. re-derive `CHARS_PER_CALL_MINUTE` from invoiced characters / billed minutes,
3. re-run `_resolve_effective_duration` — the effective duration will **drop**, because
   the ceiling rises with the rate,
4. re-run `tests/test_exposure_ceiling.py` and confirm exposure still fits.

**This is the loop that makes the ceiling real.** Until it runs once, the ceiling bounds
an *assumed* rate, not a measured one.

---

## Why this must stay a blocker

The offline tests prove the *logic* is self-consistent. They cannot prove the *inputs* are
right. A ceiling built on a wrong character rate is a precise bound on the wrong number,
which is more dangerous than a loose bound because it looks rigorous.

**Do not treat this as resolved by passing synthetic tests.** The synthetic tests prove the
reconciliation machinery works; they do not supply the invoice.
