# ApexVoice pricing reconciliation and margin model (DRAFT, prices not approved)

Prepared 2026-11-28. Currency: CAD unless labelled USD. Exchange rate assumption stated once and used throughout: **1 USD = 1.36 CAD** (same rate as the existing repo model in `docs/commercial/PRICING_AND_PROFITABILITY.md`). Do not quote any price in this document to a customer until Josh approves a final price list.

## What this adds to the existing model

The repo's existing pricing document models variable cost at $0.135 CAD/min (ElevenLabs-driven, using a $0.18 USD per 1,000 character estimate) and shows gross margin before payment fees. This reconciliation:

- separates the two real voice tracks, because the voice choice is the single largest margin decision
- adds Stripe fees (2.9% + $0.30 CAD per monthly charge, published Stripe Canada pricing) to every package
- adds the support-cost allowance from the existing model ($40 CAD/hour internal rate: Starter $10/mo, Professional $20/mo, Business $40/mo, Enterprise $80/mo)
- tests the proposed 40% margin on the **fully loaded** figure (after Stripe, fixed costs and support), at 70% and 100% of included minutes
- treats unverified Gather speech billing as an explicit sensitivity case, not a footnote

## Per-minute variable cost build-up (CAD)

| Component | Basis | CAD/min |
|---|---|---|
| SignalWire Canada inbound | $0.0066 USD/min, published list, verified 2026-11-28 | 0.0090 |
| LLM (Llama 3.1 8B via HF) | $0.015 USD per call allowance, spread over a 3-minute average call. Allowance, not a published per-token rate for this model | 0.0068 |
| Speech recognition allowance | Modelled allowance only. SignalWire publishes STT at $0.015 USD per 15 s per use, but does not publish how Gather maps to that unit. UNVERIFIED | 0.0136 |
| Redis, logging, misc variable | Estimate carried from the existing model | 0.0014 |
| Voice, Track S: SignalWire Say Economy+ | About $0.0495 CAD/min at typical spoken lengths | 0.0495 |
| Voice, Track P: ElevenLabs premium | About $0.135 CAD/min; the main cost driver on this track | 0.1350 |
| **Track S total variable** | Standard voice | **0.0803** |
| **Track P total variable** | Premium voice | **0.1658** |
| Gather worst case sensitivity | If Gather is billed per use at transcription-like rates, add about this much per minute (brief figure; may partly overlap the STT allowance, treated additively to stay conservative) | +0.0750 |

Fixed direct cost per tenant per month (from the existing model, unchanged): Starter and Professional $7.00 (one DID at $0.68, hosting, Redis, storage, monitoring shares), Business $10.00, Enterprise $25.00 minimum allocation.

Note on the earlier $0.135 CAD/min figure: it is a blended total that assumed a lower effective ElevenLabs rate. Track P above ($0.1658) prices ElevenLabs at the brief's $0.135 CAD/min voice figure plus transport, LLM and allowances, so it is the more conservative premium number. Track S ($0.0803) is the standard-voice stack the Phase 3 voice work was built around.

## Results: does each package reach 40%?

Margin definitions: gross margin excludes support; fully loaded margin includes Stripe, fixed cost and the support allowance. The 40% test is applied to the fully loaded margin, because a tier that only works when support is free does not work.

### Track S, standard voice (Say Economy+), variable $0.0803/min

| Package | Price / minutes | 70% use, gross | 70% use, fully loaded | 100% use, gross | 100% use, fully loaded | Verdict |
|---|---|---|---|---|---|---|
| Starter | $49 / 120 | 68.4% | 48.0% | 62.5% | 42.1% | Passes at both levels |
| Professional | $99 / 350 | 69.9% | 49.7% | 61.3% | 41.1% | Passes at both levels |
| Business | $199 / 800 | 69.3% | 49.2% | 59.7% | 39.6% | Fails at 100% by 0.4 points |
| Enterprise (illustrative) | $499 / 1,800 pooled | 71.8% | 55.7% | 63.1% | 47.0% | Passes (illustrative only) |

### Track P, premium voice (ElevenLabs), variable $0.1658/min

| Package | Price / minutes | 70% use, fully loaded | 100% use, fully loaded | Verdict |
|---|---|---|---|---|
| Starter | $49 / 120 | 33.4% | 21.2% | Fails |
| Professional | $99 / 350 | 28.5% | 10.9% | Fails |
| Business | $199 / 800 | 25.2% | 5.2% | Fails |
| Enterprise (illustrative) | $499 / 1,800 pooled | 34.1% | 16.2% | Fails |

Premium voice cannot be the included voice at these prices. It only works as a paid add-on (below) or on custom contracts.

### Sensitivity: Gather billed at the worst case (+$0.075/min), 100% use, fully loaded

| Package | Track S | Track P |
|---|---|---|
| Starter | 23.8% | 2.8% |
| Professional | 14.6% | -15.6% (loses money) |
| Business ($199) | 9.4% | -25.0% (loses money) |
| Enterprise (illustrative) | 20.0% | -10.9% (loses money) |

No package survives the Gather worst case at 40%. This is not a pricing problem that can be solved by tweaking minutes; it is why the billing verification pilot (03-billing-verification-pilot.md) is a hard launch gate. If the pilot shows Gather billed near the worst case, prices must be rebuilt before any sale, and the product may need a different recognition path.

## Recommended adjustments

- **Business: raise to $209/month, keep 800 minutes.** At $209 the fully loaded margin at 100% use on Track S is 42.3% (51.5% at 70%). The alternative, $199 with 750 minutes, gives 41.6% at 100% and keeps the headline price; either works, but cutting minutes invites comparison complaints while $209 is a cleaner story. Starter and Professional stay at $49/120 and $99/350.
- **Standard voice is the included voice on every tier.** Say Economy+ is the track the margins are built on. Market it honestly as a clear, professional voice; do not promise a premium voice that is not included.
- **ElevenLabs premium voice becomes a paid add-on**, priced from the math, at 100% utilisation, to restore a 40% fully loaded margin on Track P: Starter +$20/month, Professional +$55/month. For Business the computed add-on is +$115/month, which is not a credible add-on price; premium voice on Business should be quoted per contract, or capped (for example the first 400 minutes on premium voice, standard voice after), with the cap modelled before it is offered. Do not sell the add-on until the pilot confirms the actual ElevenLabs billing track for this account (subscription credits vs direct API rates differ by more than 4x in the published research).
- **Overage stays $0.40 / $0.35 / $0.30 per minute.** Against Track S variable cost that is a 73 to 80% per-minute margin; against Track P, 45 to 59%. Overage is not the problem and should not be discounted.
- **Annual discount: cap at 10%, and do not offer it on Business yet.** At a 10% annual discount paid yearly, Business at $209 drops to 36.4% fully loaded at 100% use, below the floor, because the discount compounds the thinnest tier. Starter and Professional hold above 40% at 10% off. Revisit Business annual pricing after pilot usage data exists.
- **Setup fee:** keep the existing recommendation ($99 Starter, $149 Professional and Business), waivable only on annual plans where annual plans are offered.
- **FX guardrail:** re-run this model if USD/CAD moves beyond 1.42 for a full month. Almost all variable cost is USD-billed; revenue is CAD.

## Bottom line

On standard voice, with Business at $209, every tier clears a 40% fully loaded margin at both 70% and 100% utilisation under the modelled (not yet measured) recognition allowance. On premium voice, or under the Gather worst case, they do not. Pricing is therefore **conditionally ready**: the numbers work on stated assumptions, and two of those assumptions (Gather billing, ElevenLabs track) can only be settled by the approved pilot and a real invoice.
