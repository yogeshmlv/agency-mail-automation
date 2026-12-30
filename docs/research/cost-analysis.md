# Incremental operating cost

Reviewed 2026-12-27. Local pilot target ₹0 incremental software subscription with an existing computer and authorized mailbox. Power, operator time, existing seats, domain and backups are outside that figure.

| Deployment | Estimated monthly increment | Qualification |
|---|---|---|
| Local | ₹0 software | Computer and existing mailbox must remain available. |
| Hybrid | ₹0 software within free allocations | Local worker with hosted PostgreSQL. Verify terms, account availability and backup policies. |
| VPS | USD 12–24 planning range | VM budget before tax, backups, AI and any additional seat. Size with load testing. |

Illustrative usage at 900 input and 250 billable output tokens per draft, using a Flash-Lite benchmark of USD 0.10 and USD 0.40 per million tokens respectively.

| Drafts | Template / Ollama software charge | Model token estimate (USD) |
|---:|---:|---:|
| 50 | 0 | 0.0095 |
| 100 | 0 | 0.019 |
| 500 | 0 | 0.095 |
| 1000 | 0 | 0.19 |
| 5000 | 0 | 0.95 |
| 10000 | 0 | 1.90 |

These are generation-only estimates. Retries, output reasoning tokens, grounding, exchange rates, taxes and model availability affect actual billing. No paid services are needed to run the sandbox. Recheck current pricing before spending.

Sources: [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing), [DigitalOcean pricing](https://www.digitalocean.com/pricing/droplets), [Supabase pricing](https://supabase.com/pricing), [Gmail API billing and quotas](https://developers.google.com/workspace/gmail/api/guides/quotas).
