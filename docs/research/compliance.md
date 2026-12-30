# Outreach eligibility and deliverability

Reviewed 2026-12-27.

| Market or control | Application treatment |
|---|---|
| Canada | Record consent or a reviewed basis, identify the sender and provide unsubscribe. For conspicuous publication, require case-specific evidence of who published it, no stated bar on marketing and a message relevant to the recipient's role. Monitor expiry for time-limited bases. |
| United States | FTC guidance covers business-to-business commercial email. Use accurate headers and subjects, identify promotional content where applicable, include a valid physical mailing address and offer opt-out. Honor opt-outs within 10 business days and keep the mechanism available for at least 30 days. Also satisfy provider rules. |
| India | DPDP Act and 2025 Rules have staged commencements. Confirm current provisions, lawful processing and sector/jurisdiction for the agency's actual campaign. Verify channel scope before applying telecom rules to email. |
| Gmail and Microsoft | Authorize the account and confirm provider acceptable use. Use a real sender identity. Validate SPF, DKIM and DMARC alignment for the sending domain. Watch provider rejections and complaints. |
| Opt-outs and bounces | Apply suppression immediately in the app. Link opt-outs to the organization and channel. Review matched hard bounces and provider complaints. Provide a visible opt-out for commercial email and implement RFC 8058 for applicable bulk traffic. |

Recommendation: an internal test addressed to a consenting tester. For commercial sends, start with documented opt-ins who expect the message, use a workflow reviewed for each market and keep an audit trail. The compliance review cost is unpriced. Account-specific domain configuration and India applicability are open.

Sources: [CRTC guidance](https://web.crtc.gc.ca/eng/com500/guide.htm), [CRTC FAQ](https://crtc.gc.ca/eng/com500/faq500.htm/), [FTC CAN-SPAM guide](https://www.ftc.gov/business-guidance/resources/can-spam-act-compliance-guide-business), [DPDP commencement notice](https://www.meity.gov.in/static/uploads/2025/11/c56ceae6c383460ca69577428d36828b.pdf#page=2), [DPDP Rules](https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf), [Gmail sender requirements](https://support.google.com/mail/answer/81126), [Microsoft sending controls](https://learn.microsoft.com/en-us/defender-office-365/outbound-spam-sending-limits-troubleshoot), [RFC 8058](https://www.rfc-editor.org/rfc/rfc8058).
