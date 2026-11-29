# ApexVoice pricing reconciliation and margin model

**Status: owner-retained provisional pricing (Josh, 2026-11-28).** The standard-voice prices in this document ($49 Starter, $99 Professional, $209 Business, CAD) are no longer a recommendation awaiting a decision; Josh has retained them as the provisional price list. Provisional means: these are the prices the launch package, the draft service agreement and the pilot are built around, and they stay **conditional on pilot billing evidence**. If the billing verification pilot measures Gather recognition or the ElevenLabs track materially worse than modelled, the prices return to Josh for a rebuild before any customer is quoted. Do not quote any price to a customer until the pilot closes and Josh confirms the final list in writing (go/no-go criterion B5).

Prepared 2026-11-28; status updated and premium add-on economics finalized in the preparation batch, 2026-11-28. Currency: CAD unless labelled USD. Exchange rate assumption stated once and used throughout: **1 USD = 1.36 CAD** (same rate as the existing repo model in `docs/commercial/PRICING_AND_PROFITABILITY.md`).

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

## Recommended adjustments (Business item adopted as owner-retained provisional pricing, 2026-11-28)

- **Business: raise to $209/month, keep 800 minutes. (Adopted: this is the retained provisional Business price.)** At $209 the fully loaded margin at 100% use on Track S is 42.3% (51.5% at 70%). The alternative, $199 with 750 minutes, gives 41.6% at 100% and keeps the headline price; either works, but cutting minutes invites comparison complaints while $209 is a cleaner story. Starter and Professional stay at $49/120 and $99/350.
- **Standard voice is the included voice on every tier.** Say Economy+ is the track the margins are built on. Market it honestly as a clear, professional voice; do not promise a premium voice that is not included.
- **ElevenLabs premium voice becomes a paid add-on.** The proposed prices (+$20 Starter, +$55 Professional, Business per contract) were validated against the full cost model in the preparation batch; the final add-on table, the math and the break-even usage levels are in the "Premium voice add-on economics (finalized)" section below. Do not sell the add-on until the pilot confirms the actual ElevenLabs billing track for this account (subscription credits vs direct API rates differ by more than 4x in the published research).
- **Overage stays $0.40 / $0.35 / $0.30 per minute.** Against Track S variable cost that is a 73 to 80% per-minute margin; against Track P, 45 to 59%. Overage is not the problem and should not be discounted.
- **Annual discount: cap at 10%, and do not offer it on Business yet.** At a 10% annual discount paid yearly, Business at $209 drops to 36.4% fully loaded at 100% use, below the floor, because the discount compounds the thinnest tier. Starter and Professional hold above 40% at 10% off. Revisit Business annual pricing after pilot usage data exists.
- **Setup fee:** keep the existing recommendation ($99 Starter, $149 Professional and Business), waivable only on annual plans where annual plans are offered.
- **FX guardrail:** re-run this model if USD/CAD moves beyond 1.42 for a full month. Almost all variable cost is USD-billed; revenue is CAD.

## Premium voice add-on economics (finalized, preparation batch 2026-11-28)

The proposed add-on prices were re-run against the same model used above (Track S variable $0.0803/min, Track P variable $0.1658/min, premium delta **$0.0855/min**, FX 1.36, Stripe 2.9% + $0.30, the same fixed costs and support allowances). The replication reproduces this document's published tier margins exactly (Starter 42.1%, Professional 41.1%, Business 42.3% on Track S at 100%), so the add-on figures below are on the identical basis.

**Assumptions, stated once.** "Add-on usage" means the share of a tier's included minutes actually spoken in premium voice; the rest are standard voice. The add-on is billed on the same monthly invoice as the plan, so its marginal Stripe cost is 2.9% with no second $0.30; the separate-charge case (add-on invoiced on its own, an extra 2.9% + $0.30) is also shown because it is the worse case and the add-ons still pass. The test is the fully loaded margin of the whole subscription (plan + add-on) staying at or above 40%.

**Minimum add-on that holds exactly 40% at 100% premium usage** (solved from the model): Starter $16.14, Professional $50.44, Business $111.39.

**Final add-on table (owner-retained provisional, same status as the base prices):**

| Tier | Add-on | Fully loaded margin at 70% premium usage | At 100% premium usage | At 100%, if billed as a separate charge | Margin-floor break-even usage |
|---|---|---|---|---|---|
| Starter (120 min) | **+$20/month** | 47.7% | 43.2% | 41.9% | 121% of included minutes |
| Professional (350 min) | **+$55/month** | 47.5% | 41.7% | 40.5% | 109% of included minutes |
| Business (800 min), full premium | **Per contract, floor +$112/month** | n/a (contract) | 40.1% at the floor price | about 39.9% at the floor price if invoiced separately; quote $115 or fold into the plan invoice | 100% of included minutes at the floor price (no cushion) |
| Business (800 min), Premium-400 option | **+$55/month** for the first 400 minutes on premium voice, standard voice after | 40.8% with all 400 premium minutes used | same (the cap is the usage) | about 40.3% | Cap binds before the floor does |

**How to read the break-even column.** It is the premium-usage share of included minutes at which the fully loaded margin falls to exactly the 40% floor. Above 100% means the floor holds across every included minute and the cushion runs into overage territory: Starter's +$20 holds the floor until premium usage reaches about 121% of the 120 included minutes, Professional's +$55 until about 109% of 350 minutes. A second, simpler check gives the same conclusion: the add-on's net revenue after Stripe covers the incremental premium cost ($0.0855/min) up to about 189% of included minutes on Starter and 178% on Professional. The Business floor price has no cushion by construction, which is exactly why Business premium stays per contract: the contract price starts at $112 and the salesperson (Josh) prices the customer's expected premium share, or sells the Premium-400 option instead.

**Verdict on the proposed prices.** +$20 Starter and +$55 Professional are validated, not adjusted: both clear 40% at 70% and 100% premium usage under both Stripe treatments. Business per contract is validated with a hard floor of +$112/month for full premium, and the Premium-400 capped option at +$55/month is added as the credible self-serve alternative (minimum viable price $51.49).

**The standing caveat applies to add-ons too.** Under the Gather worst-case sensitivity (+$0.075/min), the add-on subscriptions score 30.1% (Starter) and 24.6% (Professional) at 100% premium usage: the add-ons do not rescue the tiers if Gather bills at transcription-like rates. Add-on prices are therefore provisional on the same pilot evidence as the base prices, and the ElevenLabs track question (B3) applies with full force, because the entire premium delta rests on the $0.135 CAD/min voice figure.

## Bottom line

On standard voice, with Business at $209, every tier clears a 40% fully loaded margin at both 70% and 100% utilisation under the modelled (not yet measured) recognition allowance. On premium voice, or under the Gather worst case, they do not. Pricing is therefore **conditionally ready**: the numbers work on stated assumptions, and two of those assumptions (Gather billing, ElevenLabs track) can only be settled by the approved pilot and a real invoice.
