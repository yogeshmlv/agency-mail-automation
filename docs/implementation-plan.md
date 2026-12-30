# Plan and feasibility gates

| Phase | Deliverable | Exit check |
|---|---|---|
| 0 | Provider research, architecture, schema, cost and security review | Identify mailbox and approved pilot recipient. |
| 1 | Local XLSX/CSV import, draft, approval, sandbox, one Gmail test and tracked reply | Real authorized send and matching reply verified. |
| 2–3 | Web app, PostgreSQL, auth, lead management and eligibility | Role checks, migrations and a 5,000-row import verified. |
| 4–6 | Draft generation, connected senders, durable jobs, campaign scheduling and emergency pause | Concurrent claims, retries, ambiguous sends and suppression tested. |
| 7–9 | Inbox, reply handling, reporting, backup and deployment | Run a restricted opt-in campaign and verify event handling and recovery. |

Estimate one to two engineering days for the proof of concept after credentials and tester availability, two to three weeks for foundation and lead workflow, two to four for drafting/accounts/campaigns, and two to four for inbox, reporting and release testing. Provider reviews may extend the elapsed timeline.

The pilot accepts CSV or XLSX with email, first_name and company. Generate a template draft or use local Ollama if available. Review the exact text, approve the draft, test send using the sandbox, and simulate a reply. Repeat the path against one approved Gmail test recipient after OAuth is available. Reply verification uses a tracked Gmail thread and identifiers. The operator must reply from the approved recipient mailbox and rerun synchronization. A dedicated Workspace test account, admin-approved Cloud OAuth desktop client and approved test recipient are the live dependencies. Open the pasted transcript before treating conversation-specific assumptions as confirmed.

WhatsApp, LinkedIn, HubSpot and calendar or chat integrations follow the email release.
