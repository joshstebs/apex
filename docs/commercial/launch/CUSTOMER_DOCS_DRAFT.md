# ApexVoice customer-facing documents (ALL DRAFTS, not for use until approved and legally reviewed)

Everything in this file is a **DRAFT**. Prices shown are the owner-retained provisional prices (Josh, 2026-11-28), still conditional on pilot billing evidence. The service agreement and privacy note require professional legal review before use; fuller legal drafts already exist in the repo at `docs/legal-drafts/` and this file does not replace them.

**Canadian requirements pass (preparation batch, 2026-11-28).** This file was revised to address, explicitly, Canadian privacy law for call data (PIPEDA and applicable provincial law), call recording and transcription consent (including a two-party consent option for cross-border calls), data retention periods and deletion on cancellation, CASL-compliant communication terms, and cancellation and refund mechanics consistent between the agreement and the cancellation procedure. **Every legal statement in this file is a draft position recorded for legal review. Nothing here is legal advice, and no statement should be relied on, quoted to a customer, or treated as a settled legal conclusion until a lawyer has reviewed it.** Positions added or changed in this pass are marked [DRAFT POSITION] where they appear.

---

## A. Customer onboarding guide (DRAFT)

**Welcome to ApexVoice.** This guide takes your business from sign-up to a working AI receptionist. Plan on about one week from signed agreement to live answering, most of it waiting on phone carrier steps, not on us.

**Step 1, Business details (you, about 20 minutes).** We collect: business name, address, hours for each day, holidays, the services you want the receptionist to describe (in your words), prices only if you want them quoted, frequently asked questions and their answers, and the names and numbers for transfers. Anything you do not provide, the receptionist will not invent; it will take a message instead.

**Step 2, Configuration and review (us, then you).** We build your configuration from your details: greeting, AI disclosure wording, message fields (caller name, callback number, reason), appointment request rules, and transfer rules. You review a written copy of everything the receptionist can say about your business and approve it before anything goes live. Appointment handling is request-only at launch: the receptionist takes a request and you confirm by callback. It never tells a caller a booking is confirmed.

**Step 3, Your number (you and your carrier, with our instructions).** Two options. (a) A new local number we provide, which you publish where you like. (b) Keep your existing number and set up conditional call forwarding to your ApexVoice number, so ApexVoice answers when your line is busy or unanswered. Forwarding steps differ by carrier, and some carriers charge per forwarded minute or conflict with carrier voicemail; we give you written steps for your carrier and test with you on the line. Landline forwarding on some carriers is not yet verified for this service; if we cannot verify your carrier's forwarding, we will tell you before you commit, and option (a) remains available.

**Step 4, Test calls (together).** Before go-live we run a scripted set of test calls: a general question, a message, an appointment request, an after-hours call, a caller who asks for a person, and a caller who gives wrong information and corrects it. You review the messages and transcripts and confirm they read the way you want.

**Step 5, Go-live and first week.** Your number goes live at an agreed time. For the first week we recommend you review every message daily and tell us about anything the receptionist got wrong; corrections to your configuration are made within one business day during the launch period.

**What we need from you throughout:** one named contact who can approve configuration wording, and prompt replies on test-call reviews. Delays there are the usual reason go-live slips.

---

## B. Service agreement (DRAFT, plain language, requires legal review)

**Parties.** Harbour & Main ("we", "us") and the customer named on the order form ("you"). Service: ApexVoice AI receptionist.

**What the service is.** An automated system that answers calls to your ApexVoice number, identifies itself to callers as an AI receptionist, answers questions from the business information you approved, takes structured messages and appointment requests, and attempts transfers to numbers you provide. It is not a human receptionist and does not provide emergency services. Callers describing an emergency are told to hang up and call 911.

**What it is not.** The system does not confirm appointments, quote prices, or state policies beyond the information you approved in writing. It does not collect payment card numbers or health information, and you must not direct callers to provide them.

**Plans and prices (CAD, plus applicable taxes).** Starter $49/month including 120 minutes; Professional $99/month including 350 minutes; Business $209/month including 800 minutes. Overage minutes are billed at $0.40 (Starter), $0.35 (Professional), $0.30 (Business) per minute. Premium voice add-on, where offered: +$20/month (Starter), +$55/month (Professional), Business by contract (see the pricing model). One-time setup fee: $99 (Starter) or $149 (Professional, Business), waivable only on an annual plan where offered. Prices are the owner-retained provisional prices, conditional on pilot billing evidence, and will be confirmed on your order form before you sign; the order form governs if it differs from this draft. [DRAFT NOTE: confirm final prices before use.]

**Billing.** Monthly in advance by card through Stripe. Usage is metered per call from carrier records; a minute is a billed minute of call time as recorded by the carrier, and your dashboard shows usage labelled as estimated until reconciled. Failed payment: we notify you, allow a 7-day grace period, and may suspend answering after the grace period until payment succeeds. Suspension and what happens to your data are described in the cancellation section.

**Term and cancellation.** Month-to-month unless you choose an annual plan. You may cancel at any time from your dashboard or by email to josh@harbourandmain.com; cancellation takes effect at the end of the current paid period, and we stop answering at that time. No refund for partial months. Annual plans: you may cancel for the next term at any time; early termination of an annual plan is subject to [DRAFT NOTE: Josh and legal review to set the annual early-termination term before annual plans are sold]. We may cancel with 30 days notice, or immediately if the service is used in breach of the acceptable use terms.

**Your number.** If we provide your ApexVoice number, it remains our carrier account's number; on cancellation it is released after a 30-day grace period during which you may arrange porting where the carrier permits. If you forward your own number to us, forwarding is your carrier relationship and its charges are yours.

**Your responsibilities.** Keep your business information accurate; review messages promptly; comply with Canadian law for your calls, including consent and telemarketing rules that apply to your business.

**Recordings and transcripts.** Calls are transcribed so messages are accurate. Audio recording is off by default and is only enabled at your written request, with disclosure wording updated first. Retention follows the schedule in the privacy note; you may request deletion of your data at any time as described there.

**Privacy and call data.** [DRAFT POSITION] We process callers' personal information (names, callback numbers, call reasons, transcripts) on your behalf and on your documented instructions, to provide the service. You are the organization accountable to your callers for that information, including your own privacy notice to callers and any consent your business requires; we are your service provider for this processing. We apply safeguards appropriate to the sensitivity of the information, use it only to provide and support the service, and disclose it only to the subprocessors named in the privacy note (telephony, voice and language-model providers), some of which process data in the United States. If we become aware of a breach of security safeguards involving your callers' personal information, we will notify you without unreasonable delay and cooperate with your own notification obligations. [DRAFT POSITION, legal review required: processor/service-provider wording, cross-border disclosure and breach-notification commitments to be settled in review.]

**Recording consent.** [DRAFT POSITION] The greeting discloses transcription on every call and, where recording is enabled at your request, discloses recording before the conversation proceeds. The draft consent wording, the Canadian one-party consent basis it rests on, and the two-party consent script option for calls that may involve callers in two-party consent jurisdictions are set out in the privacy note. You are responsible for telling us if your business needs the two-party option or any industry-specific consent rule; we configure the greeting you approve.

**Communications and CASL.** [DRAFT POSITION] Messages we send you about your account and your calls (message alerts, billing notices, service notices) are transactional messages about your service. We do not send marketing messages through the service on your behalf. If you direct follow-up messages to your callers or customers through any feature of the service, you are responsible for having the consent Canadian anti-spam law requires for those messages, and message delivery defaults to email and dashboard with SMS off unless you configure it with consent.

**Liability (summary, legal review required).** [DRAFT NOTE: limitation of liability, indemnities, and governing law (Ontario) to be settled in legal review. Do not sign customers on this draft.]

---

## C. Privacy considerations note (DRAFT, all legal statements are draft positions for legal review)

- **AI disclosure.** Every greeting states that the caller is speaking with an AI receptionist and that the call is transcribed. This is a product behaviour, not an option a customer can switch off.
- **What is collected.** Caller name, callback number, reason for the call, appointment request details, and a transcript of the call. The system is configured not to request health card numbers, payment card numbers, or other sensitive identifiers, and prompts instruct it to redirect callers who offer them.
- **Recording.** Audio recording is off by default. Transcription is on because messages depend on it; the greeting discloses it. A transcript is itself a record of the call, and the consent and disclosure wording below covers transcription and recording together.
- **Where data lives.** Call data is stored per tenant in the ApexVoice system (SQLite stores on the hosting server, Redis for short-lived session and transcript data). Tenants cannot access each other's data; this isolation has been tested over HTTP in staging. [DRAFT POSITION] Processing also involves subprocessors: the telephony carrier (SignalWire), the voice provider where premium voice is used (ElevenLabs), and the language-model provider. Some subprocessors process data in the United States. That cross-border processing is disclosed to customers in the agreement, and customers should reflect it in their own privacy notices to callers.
- **Applicable privacy law.** [DRAFT POSITION] Harbour & Main is an Ontario business. PIPEDA applies to the collection, use and disclosure of personal information in commercial activity in Ontario, and Ontario has no general private-sector privacy statute of its own. Alberta and British Columbia have provincial private-sector laws (PIPA) that are substantially similar to PIPEDA; Quebec's Law 25 is not, and Quebec customers should not be onboarded until it is specifically reviewed. Health-sector callers need a specific note: Ontario's PHIPA governs health information custodians, and several prospective customer types (dental, medical, veterinary-adjacent clinics) may have callers volunteer health details. The system is configured not to solicit health information, but the customer's own PHIPA or professional obligations remain the customer's, and clinic configurations get an individual review before go-live. [All of this paragraph is a draft position for legal review, not advice.]
- **Call recording and transcription consent.** [DRAFT POSITION] The draft consent model rests on three layers, all for legal review:
  - **Criminal Code (Canada).** Interception of a private communication is an offence unless one of the parties consents (the one-party consent rule, s. 184). On an ApexVoice call, the business side of the conversation is the receptionist acting for the customer business, and the greeting discloses transcription (and recording, when enabled) at the start of the call. The draft position is that disclosure at the greeting, with the caller free to hang up or ask for a person, plus the business party's own consent to the recording of its line, satisfies the criminal-law baseline in Canada. This is the standard industry posture in Canada and it is still a draft position until a lawyer confirms it for this configuration.
  - **Privacy statutes and the CRTC.** Separately from the Criminal Code, PIPEDA's consent and openness principles, provincial privacy law, and the CRTC's telemarketing and unsolicited telecommunications framework can attach obligations to recording and transcribing calls, particularly around notice, purpose and retention. The draft position is that the greeting disclosure states the purpose (an accurate message for the business) and that retention follows the schedule below. Industry-specific rules (for example, for regulated professions) are the customer's to flag.
  - **Two-party consent option (cross-border).** Some US states (for example California) require all parties to consent to recording. A Canadian business near the border can receive US callers, and the customer's carrier forwarding can route calls either way. For customers who want it, or whose caller base makes it prudent, the greeting switches to the two-party script: "This call is transcribed, and may be recorded, so [Business] gets an accurate message. By continuing with this call you agree to that. If you would rather not, say 'agent' at any time and we will take your message details without recording, or connect you during business hours." [DRAFT POSITION: the "continuing equals consent" mechanism and the no-recording fallback path both require legal review, and the fallback path requires a configuration that genuinely suppresses recording and transcript retention beyond the message fields.]
- **Retention schedule.** [DRAFT POSITION, every period below is a draft for legal review and for confirmation against what the system demonstrably does; transcript ageing at the configured limit is not yet proven in staging, see release gates.]

| Data | Draft retention | Then |
|---|---|---|
| Session and transcript data in Redis | Expires within 24 hours by design | Automatic expiry |
| Call records, messages and transcripts in the tenant store | Life of the subscription, plus 90 days after cancellation takes effect | Deleted through the tenant deletion path (Section D) |
| Audio recordings (only where the customer enabled recording in writing) | 30 days from the call, then deleted, unless the customer exports them first | Automatic deletion |
| Caller-requested deletion | On request passed to us by the customer, deleted within 30 days, sooner where the request is a caller's own | Deletion confirmed to the customer |
| Invoices and payment records | Retained outside the product database for the period Canadian tax record-keeping requires (draft position: six years from the end of the relevant tax year, per CRA business record rules) | Secure destruction |

- **Deletion on cancellation** follows the procedure in Section D: export offered first, answering stops at the effective date, tenant data deleted within 30 days after the effective date, and only the accounting records above are retained. A customer may request earlier deletion of call data at any time while subscribed.
- **Breach handling.** [DRAFT POSITION] If we become aware of a breach of security safeguards involving a customer's call data, we notify the affected customer without unreasonable delay, preserve the records the customer needs for its own assessment, and cooperate with the customer's obligations (which may include reporting to the Privacy Commissioner of Canada and notifying individuals where there is a real risk of significant harm). Our own record of any breach is kept for at least 24 months, mirroring PIPEDA's breach-record rule. Draft position, legal review required.
- **CASL and service communications.** [DRAFT POSITION] Account and call-related messages from us to the customer are transactional. We send no marketing messages through the service on a customer's behalf. Follow-ups a customer directs to its own callers or customers through any service feature are the customer's responsibility for consent under CASL; defaults are email and dashboard delivery, SMS off unless configured with consent.
- **Caller rights.** A caller who asks for a person is transferred or taken as a message; a caller may ask that their information not be kept, and the business must pass that request to us for deletion.
- **Open items for legal review:** the full privacy policy, recording and transcription consent wording (including the two-party script), data retention schedule, cross-border processing disclosure, and breach notification procedure in `docs/legal-drafts/` are drafts and have not been reviewed by a lawyer. That review is a launch gate, not a formality.

---

## D. Cancellation procedure (DRAFT, internal and customer-facing steps)

**Customer initiates:** dashboard cancel button, or email to josh@harbourandmain.com from the account email. No phone call required, no retention script.

**Money mechanics (consistent with the agreement, Section B; all draft positions for legal review):**
- Cancellation takes effect at the end of the current paid period. There is no refund for a partial month, and the setup fee is not refunded once configuration work has begun. [DRAFT POSITION]
- Overage minutes used in the final period are still billed for that period; the final invoice is issued after the effective date and is the last charge.
- Annual plans: the customer may cancel for the next term at any time. Early termination of an annual plan mid-term follows the annual early-termination term in the agreement, which is an open draft item and must be settled before any annual plan is sold; until it is settled, this procedure promises nothing about annual refunds beyond what the signed agreement says.
- Failed payment is not cancellation: after the 7-day grace period in the agreement, answering is suspended; after 30 days unpaid the account is treated as cancelled and this procedure applies. Data export remains available during suspension and those 30 days.

**On receipt (same business day):**
- Confirm cancellation in writing with the effective date (end of current paid period), the money mechanics above as they apply to this customer, and what happens next.
- Confirm whether the customer wants their call data exported (messages, call history and any recordings, CSV or JSON) before deletion. Export provided within 5 business days of the request.

**At the effective date:**
- Stop answering: disable the tenant's number routing and receptionist configuration.
- If the number was provided by us, start the 30-day porting grace period and tell the customer the deadline in writing.
- Cancel the Stripe subscription so no further charges occur; verify in Stripe that the subscription shows cancelled.

**Within 30 days after the effective date:**
- Delete the tenant through the lifecycle path (configuration, calls, messages, transcripts, audio recordings, cache entries), matching the retention schedule in the privacy note. Confirm the audit trail shows the deletion.
- Retain only what accounting law requires (invoices and payment records), stored outside the product database, for the retention period in the privacy note.

**Failed-payment cancellation:** after the 7-day grace period, suspend answering and notify the customer; after 30 days unpaid, treat as cancelled and follow the steps above. Data export remains available during those 30 days.

**Win-back:** none during the first year. One feedback question in the confirmation email, optional to answer.

---

## E. Support process (DRAFT)

- **Channels:** email josh@harbourandmain.com (primary), dashboard message view for call-related issues, phone (548) 561-0651 for urgent issues during support hours.
- **Hours:** Monday to Friday, 9 am to 5 pm Eastern, matching the operator's availability. ApexVoice is a one-operator business at launch; this document does not promise 24/7 support, and customers must be told that at sale.
- **Response targets (targets, not guarantees, until measured):** urgent (receptionist not answering, wrong business information being given) acknowledged within 4 business hours; standard requests (configuration changes, billing questions) within 1 business day; configuration corrections live within 1 business day of approval.
- **Escalation:** all support lands with Josh (Harbour & Main) first. Technical defects go to the engineering queue with the call SID and timestamp attached; carrier issues go to SignalWire support with the same identifiers. The customer gets one point of contact (Josh) regardless of where the fault sits.
- **Incident communication:** if answering is down for all customers, a notice goes to every active customer's contact email within 2 business hours of confirmation, with updates daily until resolved and a short post-incident summary.
- **Usage and billing questions:** answered from the tenant's usage records; if a customer disputes a minute count, we reconcile against carrier records for that period before responding, and credit any unexplained variance above 5 percent.
- **Support load tracking:** support minutes per tenant are logged from the first pilot customer. The pricing model assumes $10 to $40 per customer per month of support time; if real load exceeds the Business allowance for two consecutive months, pricing and support terms return to Josh for review.
