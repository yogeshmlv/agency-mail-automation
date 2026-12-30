# Email validation

Reviewed 2026-12-27. Syntax checks, DNS queries and database lookups require no verification subscription.

| Check | Value | Limitation |
|---|---|---|
| Normalize and check syntax | Catches whitespace, malformed addresses and unsupported address forms. Normalize domain and retain entered mailbox spelling. | A practical ASCII syntax subset can exclude valid international or quoted addresses. |
| MX and DNS | Positive MX indicates configured routing. Null MX explicitly declines mail. Missing MX can allow A/AAAA fallback under SMTP. | Temporary failures should remain unknown. DNS gives no evidence about mailbox existence or consent. |
| Disposable and role addresses | Locally curated lists and role prefixes can flag records for review. | Lists age and classification can be wrong. |
| Duplicate and suppression | Organization-unique canonical keys, checked again before sends. Keep prior hard bounces and opt-outs in suppression. | Avoid universally removing dots or plus tags. Providers interpret addresses differently. |
| Document eligibility | Save permission basis, evidence, channel, scope and expiry. | A deliverable address alone cannot authorize outreach. |

Pilot scope is basic syntax, deduplication and a fixed test recipient. Add cached DNS and operator review in the lead-management phase. No mailbox probes. DNS resolver behavior and lists need a regional test sample before rollout.

Sources: [SMTP routing](https://www.rfc-editor.org/rfc/rfc5321), [Null MX](https://www.rfc-editor.org/rfc/rfc7505).
