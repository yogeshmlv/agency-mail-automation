# Data model

```mermaid
erDiagram
  ORGANIZATION ||--o{ TEAM_MEMBER : grants
  ORGANIZATION ||--o{ IMPORT : receives
  ORGANIZATION ||--o{ LEAD : owns
  IMPORT ||--o{ LEAD : creates
  LEAD ||--o{ ELIGIBILITY : documents
  ORGANIZATION ||--o{ CAMPAIGN : owns
  ORGANIZATION ||--o{ EMAIL_ACCOUNT : authorizes
  CAMPAIGN ||--o{ CAMPAIGN_LEAD : includes
  LEAD ||--o{ CAMPAIGN_LEAD : participates
  CAMPAIGN_LEAD ||--o{ DRAFT : revisions
  DRAFT ||--o{ MESSAGE : approves
  EMAIL_ACCOUNT ||--o{ MESSAGE : sends
  MESSAGE ||--o{ EMAIL_EVENT : records
  ORGANIZATION ||--o{ SUPPRESSION : enforces
  CAMPAIGN ||--o{ JOB : schedules
  ORGANIZATION ||--o{ AUDIT_LOG : retains
```

Production design uses organization-scoped foreign keys, unique canonical lead/suppression keys, immutable draft revisions, a unique campaign/lead/step send intent, provider/account-scoped event deduplication, UTC timestamps and indexed job status/due time. Reply events reference known provider threads and preserve the original sender metadata. PostgreSQL roles and RLS enforce organization separation. Define documented retention and restore procedures before onboarding real leads.

The single-user pilot stores leads and their drafts and tracks send attempt state, provider IDs and matched reply metadata on the draft. The separate live and sandbox database files isolate test modes. A unique live slot guards against a second send from the same pilot database.
