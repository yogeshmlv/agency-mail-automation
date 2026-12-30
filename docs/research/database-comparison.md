# Database and storage

Reviewed 2026-12-27.

| Database | Advantage | Cost or operational limit |
|---|---|---|
| SQLite | Bundled with Node 24. WAL for local reads and transactional writes. Ideal for a single-user pilot. | One writer at a time. Use a local disk and a consistent backup. |
| Local PostgreSQL | No license fee. Supports indexes, transactions, row locks and tenant policies. | Requires monitoring, updates, authentication and tested backups. |
| Supabase Free | Includes PostgreSQL plus auth, with 500 MB database allocation and up to two active projects. | Check project pause policy, pooler connections and downloadable backup entitlement. Size by message and event retention. |
| Neon Free | Managed PostgreSQL with scale-to-zero and a published allocation. | Verify per-project storage, compute, restore window and concurrency in the account. Keep the worker elsewhere. |
| Self-hosted Supabase | Bundled auth and backend tooling under your operational control. | Larger resource and maintenance footprint than PostgreSQL alone. |

Use SQLite for the localhost pilot and local PostgreSQL for 5,000–100,000 leads and multiple users/workers. Benchmark representative rows, queries and indexes. A working budget of 3 KB per indexed lead is about 300 MB at 100,000 leads before drafts, replies, events and backups. Free plans are capacity candidates. Verify commercial terms and data location before using managed services.

Sources: [SQLite WAL](https://sqlite.org/wal.html), [PostgreSQL license](https://www.postgresql.org/about/licence/), [Supabase pricing](https://supabase.com/pricing), [Supabase self-hosting](https://supabase.com/docs/guides/self-hosting), [Neon pricing](https://neon.com/pricing).
