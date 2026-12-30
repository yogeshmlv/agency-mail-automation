# Email automation architecture

The first release target is an auditable email workflow on an agency computer. Start with one authorized Gmail test, preserve the imported lead and exact approved text, and record provider acceptance and a matched reply. Use a local CLI and SQLite for the technical pilot. The multi-user application is planned as Next.js and TypeScript with PostgreSQL, an independent worker, and provider adapters.

```mermaid
flowchart LR
  A[CSV and XLSX] --> B[Import and eligibility]
  B --> C[Template or local AI draft]
  C --> D[Human approval]
  D --> E[PostgreSQL jobs]
  E --> F[Mail adapter]
  F --> G[Authorized mailbox]
  G --> H[Thread and bounce sync]
  H --> I[Inbox and suppression]
  I --> E
```

Worker jobs use transactional claims and leases, with bounded retry for operations known to be safe to repeat. The send intent and deterministic message ID persist before contacting the provider. If an attempt might have been accepted, stop and reconcile before releasing any replacement send. Validate eligibility, campaign state, suppression, sender authorization, and quotas at dispatch. Serialize transitions that compete with dispatch and document the boundary for in-flight provider requests.

## Planned HTTP API

| Endpoint | Role and contract |
|---|---|
| POST /api/imports | Manager uploads file and column mapping. Returns 202 and job ID. |
| GET /api/imports/{id} | Team reads counts and paginated errors. |
| GET /api/leads | Team reads filtered, cursor-paginated leads. |
| PATCH /api/leads/{id}/eligibility | Manager records basis, evidence, expiry and decision. |
| POST /api/accounts/gmail/connect | Authorized account owner initiates OAuth. |
| GET /api/accounts/gmail/callback | Validates state and stores the grant. |
| POST /api/campaigns | Manager creates a draft campaign. |
| POST /api/campaigns/{id}/drafts | Manager queues scoped generation. |
| POST /api/drafts/{id}/approve | Manager approves an immutable revision. |
| POST /api/campaigns/{id}/activate | Manager confirms campaign policy and schedule. |
| POST /api/campaigns/{id}/pause | Manager blocks new sends for the campaign. |
| GET /api/inbox | Team reads campaign-related messages and threads with pagination. |
| POST /api/unsubscribe/{token} | Public recipient action using a scoped opaque token. |
| POST /api/settings/emergency-pause | Admin blocks new live sends. |
| GET /api/health | Minimal process health, with protected worker detail. |

Mutations use server-side permissions and transactional updates with explicit conflict responses. Queue operations accept idempotency keys. The listed routes are planned for the team web application. The pilot has a local React and Tailwind sandbox dashboard backed by the Python process, CLI commands and a transient OAuth callback listener.

## Project layout

The pilot uses `src/`, `test/`, `examples/`, and `docs/`. After the integration gate, the web app will add `src/app/`, `src/features/`, `src/providers/`, `src/jobs/`, and `db/migrations/`. Later integrations can consume an internal opportunity event after the email workflow is stable.
