# CASL review of the ApexVoice outreach drafts (DRAFT review, nothing sent)

Prepared 2026-11-28 as part of the preparation batch. Scope: the 25 personalized drafts in `04-prospects-ranked.md`, reviewed against the basics of Canada's Anti-Spam Legislation (CASL) for commercial electronic messages (CEMs). This is a working compliance review by Edison, not legal advice; it belongs in the same legal review queue as the customer documents. **Conclusion up front: none of the 25 drafts may be sent as written.** Every draft fails the same two requirements (no unsubscribe mechanism, incomplete sender identification), and the consent basis needs a per-prospect verification step that has not been done yet. All three are fixable with the template language at the end of this document. Prospects are referred to by rank and business name only; no contact addresses are reproduced here.

## What CASL requires of each message (the checklist applied)

- **Consent** before sending, express or implied, with the onus of proof on the sender. The implied-consent basis these drafts would rely on is the conspicuous-publication provision: the address was conspicuously published, the publication is not accompanied by a statement that unsolicited messages are not wanted, and the message is relevant to the recipient's business or official role.
- **Identification** in the message: the name of the person sending, the name of the business on whose behalf it is sent, and contact information including a **mailing address** and at least one of a phone number, email address or web address, valid for at least 60 days after sending.
- **Unsubscribe mechanism** in the message: clearly and prominently presented, free or low-cost to use, functional for at least 60 days, and acted on within 10 business days. There is no general exemption that covers this outreach.
- **No false or misleading representations** in the subject line, sender information or body, including subject lines that misrepresent the content or a prior relationship.

## Findings, all 25 drafts

- **Unsubscribe mechanism: MISSING in 25 of 25.** No draft contains any way to opt out. This alone blocks sending. Remedy: the mandatory footer below, plus an operational suppression list in the master lead ledger that is checked before every send.
- **Sender identification: PARTIAL in 25 of 25.** Every draft signs off with a first name, the business name (Harbour & Main) and the business email address, and the body names the business and its town. Missing in every draft: a mailing address, and a phone number. CASL identification is not satisfied by a town name in prose. Remedy: the mandatory footer below. **Blocker:** the package does not contain Harbour & Main's mailing address, and none is invented here; Josh must supply the address to be used (a valid mailing address, street or postal box, that will stay valid for at least 60 days) before any send.
- **Subject lines: PASS, with one rule.** The first-touch subject ("A receptionist that answers when [business] cannot") describes the offer accurately, with no false urgency, no fake reply or forward markers, and no claims about results or price. The follow-up subject ("Following up: catching missed calls at [business]") is truthful only where a prior message was actually sent, which the ledger supports for the follow-up group; it must never be reused as a first touch. One caution, recorded rather than failed: both subjects presume the business misses calls. That is a generic framing of the problem the product addresses, not a factual claim about the recipient, and the body makes no stronger claim. The neutral alternative subjects below are available if Josh prefers to drop the presumption.
- **Body claims: PASS against the evidence tiers.** The drafts claim only what the product is designed to do (answers when staff cannot, takes a structured message or appointment request, identifies itself as an AI, never confirms a booking) and offer a pilot and a demo rather than a finished commercial service. That matches the commercially proven tier being empty. Readiness note, not a CASL defect: the drafts must not actually be sent until the pilot and demo offer in them can be delivered, per the go/no-go criteria.
- **Consent basis: NOT YET ESTABLISHED for any of the 25.** The drafts were written from the lead ledger. The ledger records that an address is on file; it does not record the conspicuous-publication facts CASL puts the onus on us to prove (where the address was published, when it was checked, that no "no unsolicited messages" statement accompanied it, and the role it was published for). A per-prospect consent record is required before sending, using the checklist below.

## Findings by group

- **Ranks 1 to 4 (first touch, demo-ready):** Dragon's Inn Restaurant, Bacchus Ristorante, Wineology Bar & Restaurant, The Goose Kitchen + Bar. Consent basis would be conspicuous publication only. Rank 2's address is a webmail address rather than a business-domain address; see the individual-address caution below.
- **Ranks 5 to 25 (follow-ups to October 2026 outreach):** Mailloux Mechanical, Pro Trades Mechanical, Campus Dental Centre, Sandwich West Dental Centre, Fort Malden Animal Hospital, Lubdub Clinic, Milestone Physiotherapy, Embrace Dental Hygiene, Lavish Hair Concepts, Entice Salon, Salon Defined, Farr Better Plumbing, Case Plumbing Chatham Inc, Neu-Temp Hvac Services Inc., Comber Plumbing Heating Air Conditioning & Refrigeration, Plumb Tech, Evolved Plumbing & Mechanical, Gillanders Heating, The Gentleman's Reserve Barber Co., House of Mario Barber Shop, Heritage Tire Sales. **A previous message from us does not create implied consent.** The ledger statuses (contacted, followed-up) record our outbound messages, not replies. An existing-business-relationship basis would need a transaction within the last 2 years or an inquiry within the last 6 months; unless a specific prospect replied with an inquiry, these drafts stand on the same conspicuous-publication basis as the cold group, and any inquiry-based window from October 2026 expires around April 2027. If any prospect replied asking not to be contacted, or opted out of the earlier campaign, they are excluded regardless of basis; the send-time suppression check is mandatory.
- **Individual and webmail addresses, individual check required:** ranks 2 (Bacchus Ristorante), 7 (Campus Dental Centre), 9 (Fort Malden Animal Hospital), 13 (Lavish Hair Concepts), 14 (Entice Salon), 16 (Farr Better Plumbing), 17 (Case Plumbing Chatham Inc), 18 (Neu-Temp Hvac Services Inc.), 23 (The Gentleman's Reserve Barber Co.), 24 (House of Mario Barber Shop) and 25 (Heritage Tire Sales) use webmail-style addresses, and rank 12 (Embrace Dental Hygiene) uses a named individual's address at the business domain. The conspicuous-publication basis covers an individual address only if that address was published in the person's business capacity and the message is relevant to that business role. For each of these, the consent record must name the business publication the address came from (for example, the address published on the business's own website or directory listing in a business capacity). An address that came from anywhere else does not qualify, and that prospect needs express consent or is not emailed.

## Per-prospect consent record (complete one line per prospect before sending)

- Business and rank; address used (kept in the ledger, not in this document)
- Publication source: the page or listing where the address is conspicuously published, and the date it was checked
- No-prohibition check: the publication carries no statement that unsolicited messages are not wanted
- Role relevance: the business role the address is published for, and why this message is relevant to it
- Prior-contact facts: dates of earlier messages, any reply, any inquiry (with its 6-month expiry), any opt-out or complaint (any opt-out ends the record: do not send)
- Suppression check: ledger suppression and off-limits flags re-checked on the day of sending

## Revised template language (mandatory for every draft)

**Subject lines, approved set:**

- First touch: "A receptionist that answers when [Business] cannot" (retained), or the neutral alternative "ApexVoice demo offer for [Business]"
- Follow-up (only where a prior message was actually sent): "Following up: catching missed calls at [Business]" (retained)
- Prohibited: any subject implying a reply chain that does not exist, any claim of results, savings or price, any urgency or deadline that is not real.

**Mandatory footer, appended to every draft, replacing the current three-line sign-off:**

> Josh Stebelski
> Harbour & Main, Amherstburg, Ontario
> [MAILING ADDRESS TO BE SUPPLIED BY JOSH BEFORE ANY SEND]
> Phone: (548) 561-0651 | Email: josh@harbourandmain.com
>
> You are receiving this message because your business email address is published for business contact. If you would rather not receive messages from Harbour & Main, reply to this email with "unsubscribe" in the subject line and we will remove you from our list within 10 business days. There is no cost to unsubscribe.

Notes on the footer: the sender's full name replaces the first-name-only sign-off (the drafts' standing style elsewhere uses first name only; CASL identification is the reason for the exception here, and Josh should confirm he accepts it for outreach). The phone number is the published Harbour & Main promo contact number already used in the business's materials. The mailing address line is a hard blocker, not a formatting detail: CASL identification requires it, and the address used must remain valid for at least 60 days after each send. The consent-basis sentence in the footer is a transparency statement; it does not substitute for the per-prospect consent record above.

**Unsubscribe operations:** replies with "unsubscribe" are actioned within 10 business days (target: same week), the address is added to the ledger suppression list with the date, and no further CEMs go to it from any Harbour & Main campaign. The mechanism stays functional for at least 60 days after each send, which in practice means the inbox stays monitored.

## What remains blocked

- Mailing address to be supplied by Josh (identification blocker for all 25).
- Per-prospect consent records to be completed (consent blocker for all 25; individual publication checks for the 12 ranks listed).
- Legal review of this checklist with the rest of the legal queue (go/no-go L1) before the first send.
- The go/no-go criteria themselves: outreach stays unsent until Josh approves sending, which is a separate decision from approving these drafts.
