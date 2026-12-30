# Hosting and worker feasibility

Reviewed 2026-12-27.

| Environment | Advantage | Worker and pricing consideration |
|---|---|---|
| Existing agency computer | Zero incremental software and hosting subscription. Local data and AI. | Keep the machine powered and awake. Establish restart recovery and backups. |
| Vercel Hobby | Next.js deployment and managed TLS. | Non-commercial use only. Function limits also make a resident mail worker unsuitable. |
| Cloudflare Workers | Managed TLS, edge functions, and scheduled triggers. | Request/runtime quotas and API constraints. A persistent polling worker requires a different architecture. |
| Render Free | Simple TLS-enabled service hosting. | Free web services sleep and have ephemeral disks. Use a paid worker if selecting Render. |
| Railway | Volumes and deployment for services. | Free is usage-limited. Hobby starts at USD 5 and Pro for teams starts at USD 20, with metered resource use. |
| Oracle Always Free | VM may host both PostgreSQL and a worker if available. | Confirm region capacity, eligible shapes, idle reclamation and account terms before relying on it. |
| Commercial VPS | Runs a continuously available web process, worker and PostgreSQL with persistent disk. | Size from a load test. Backups, DNS, TLS and updates are operational responsibilities. |

Use an existing machine first. Plan USD 12–24/month as a VPS sizing budget before tax, storage/backups, mail seats or AI. Verify region, plan and backup pricing at order time. Do not make PostgreSQL or the worker publicly reachable. Run local inference on agency hardware during the pilot.

Sources: [Vercel](https://vercel.com/docs/plans/hobby), [Cloudflare limits](https://developers.cloudflare.com/workers/platform/limits/), [Render Free](https://render.com/docs/free), [Railway pricing](https://docs.railway.com/pricing), [Oracle Free](https://www.oracle.com/cloud/free/), [DigitalOcean pricing](https://www.digitalocean.com/pricing/droplets).
