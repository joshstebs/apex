# ApexVoice customer-facing documents (ALL DRAFTS, not for use until approved and legally reviewed)

Everything in this file is a **DRAFT**. Prices are recommendations pending Josh's approval. The service agreement and privacy note require professional legal review before use; fuller legal drafts already exist in the repo at `docs/legal-drafts/` and this file does not replace them.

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

**Plans and prices (CAD, plus applicable taxes).** Starter $49/month including 120 minutes; Professional $99/month including 350 minutes; Business $209/month including 800 minutes. Overage minutes are billed at $0.40 (Starter), $0.35 (Professional), $0.30 (Business) per minute. One-time setup fee: $99 (Starter) or $149 (Professional, Business), waivable only on an annual plan where offered. Prices are recommendations pending final approval and will be confirmed on your order form before you sign; the order form governs if it differs from this draft. [DRAFT NOTE: confirm final prices before use.]

**Billing.** Monthly in advance by card through Stripe. Usage is metered per call from carrier records; a minute is a billed minute of call time as recorded by the carrier, and your dashboard shows usage labelled as estimated until reconciled. Failed payment: we notify you, allow a 7-day grace period, and may suspend answering after the grace period until payment succeeds. Suspension and what happens to your data are described in the cancellation section.

**Term and cancellation.** Month-to-month unless you choose an annual plan. You may cancel at any time from your dashboard or by email to josh@harbourandmain.com; cancellation takes effect at the end of the current paid period, and we stop answering at that time. No refund for partial months. Annual plans: you may cancel for the next term at any time; early termination of an annual plan is subject to [DRAFT NOTE: Josh and legal review to set the annual early-termination term before annual plans are sold]. We may cancel with 30 days notice, or immediately if the service is used in breach of the acceptable use terms.

**Your number.** If we provide your ApexVoice number, it remains our carrier account's number; on cancellation it is released after a 30-day grace period during which you may arrange porting where the carrier permits. If you forward your own number to us, forwarding is your carrier relationship and its charges are yours.

**Your responsibilities.** Keep your business information accurate; review messages promptly; comply with Canadian law for your calls, including consent and telemarketing rules that apply to your business.

**Recordings and transcripts.** Calls are transcribed so messages are accurate. Audio recording is off by default and is only enabled at your written request, with disclosure wording updated first. Retention: transcripts and call records are kept for the period in your plan and then deleted; you may request deletion of your data at any time as described in the privacy note.

**Liability (summary, legal review required).** [DRAFT NOTE: limitation of liability, indemnities, and governing law (Ontario) to be settled in legal review. Do not sign customers on this draft.]

---

## C. Privacy considerations note (DRAFT)

- **AI disclosure.** Every greeting states that the caller is speaking with an AI receptionist and that the call is transcribed. This is a product behaviour, not an option a customer can switch off.
- **What is collected.** Caller name, callback number, reason for the call, appointment request details, and a transcript of the call. The system is configured not to request health card numbers, payment card numbers, or other sensitive identifiers, and prompts instruct it to redirect callers who offer them.
- **Recording.** Audio recording is off by default. Transcription is on because messages depend on it; the greeting discloses it.
- **Where data lives.** Call data is stored per tenant in the ApexVoice system (SQLite stores on the hosting server, Redis for short-lived session and transcript data). Tenants cannot access each other's data; this isolation has been tested over HTTP in staging.
- **Retention.** Redis transcripts expire within 24 hours by design [DRAFT NOTE: ageing at the configured limit is not yet proven in staging; see release gates]. Account records, messages and call history follow the plan retention period in the agreement, then are deleted. Deleting a tenant purges its configuration, records and cache entries, with the deletion kept in the audit trail.
- **Canadian law.** Harbour & Main is an Ontario business. PIPEDA applies to commercial activity; Quebec customers raise Law 25 questions and should not be onboarded until reviewed. CASL applies to any SMS or email follow-ups sent through the service; message delivery defaults to email and dashboard, with SMS off unless configured with consent.
- **Caller rights.** A caller who asks for a person is transferred or taken as a message; a caller may ask that their information not be kept, and the business must pass that request to us for deletion.
- **Open items for legal review:** the full privacy policy, recording and transcription consent wording, data retention schedule, and breach notification procedure in `docs/legal-drafts/` are drafts and have not been reviewed by a lawyer. That review is a launch gate, not a formality.

---

## D. Cancellation procedure (DRAFT, internal and customer-facing steps)

**Customer initiates:** dashboard cancel button, or email to josh@harbourandmain.com from the account email. No phone call required, no retention script.

**On receipt (same business day):**
- Confirm cancellation in writing with the effective date (end of current paid period) and what happens next.
- Confirm whether the customer wants their call data exported (messages and call history, CSV or JSON) before deletion. Export provided within 5 business days of the request.

**At the effective date:**
- Stop answering: disable the tenant's number routing and receptionist configuration.
- If the number was provided by us, start the 30-day porting grace period and tell the customer the deadline in writing.
- Cancel the Stripe subscription so no further charges occur; verify in Stripe that the subscription shows cancelled.

**Within 30 days after the effective date:**
- Delete the tenant through the lifecycle path (configuration, calls, messages, transcripts, cache entries). Confirm the audit trail shows the deletion.
- Retain only what accounting law requires (invoices and payment records), stored outside the product database.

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
