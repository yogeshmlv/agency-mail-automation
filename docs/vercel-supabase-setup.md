# Vercel + Supabase Free Deployment Guide

This guide deploys **Agency Mail** to **Vercel** (frontend + Python serverless API) and **Supabase Free** (PostgreSQL database) while keeping the local Windows app working unchanged.

> **Important:** Vercel Hobby (Free) is for **non-commercial use only** and limits Vercel Crons to once per day. To pace emails every 1–2 minutes on Vercel Free, either keep the **Campaigns** tab open in your browser (it ticks the queue every 15 seconds) or point a free external cron service (such as `cron-job.org` or GitHub Actions) at `/api/cron/tick`.

---

## 1. Create the Supabase Database (Free)

1. Create a new project in [Supabase](https://supabase.com/).
2. Open **SQL Editor → New query**, paste the contents of [supabase/schema.sql](../supabase/schema.sql), and click **Run**.
3. Go to **Project Settings → Database → Connection string (URI)** and copy the **Transaction pooler** (or Session pooler) PostgreSQL URI (e.g. `postgresql://postgres.[ref]:[password]@aws-0-[region].pooler.supabase.com:6543/postgres`).

---

## 2. Create a Google Cloud Web OAuth Client

1. In Google Cloud, enable the **Gmail API**.
2. Under **Google Auth Platform → Audience**, choose **External → Testing** and add your up-to-5 Gmail addresses under **Test users**.
3. Create an OAuth client of type **Web application** (not Desktop app).
4. Under **Authorized redirect URIs**, add:
   `https://<your-vercel-domain>.vercel.app/api/outreach/oauth/callback`
5. Copy the **Client ID** and **Client Secret**.

---

## 3. Deploy to Vercel

1. Push this repository to GitHub/GitLab/Bitbucket and import it into [Vercel](https://vercel.com/).
   Vercel automatically reads [vercel.json](../vercel.json) and [requirements.txt](../requirements.txt).
2. Add these **Environment Variables** in Vercel **Project Settings → Environment Variables**:

| Variable | Description |
|---|---|
| `DATABASE_URL` | Supabase PostgreSQL connection URI from Step 1 |
| `APP_ADMIN_PASSWORD` | Password used to sign in to your deployed dashboard |
| `APP_ENCRYPTION_KEY` | Random secret (16+ characters) used to encrypt stored Gmail tokens |
| `SESSION_SECRET` | Random secret (16+ characters) for signing login cookies (optional; defaults to `APP_ENCRYPTION_KEY`) |
| `GOOGLE_CLIENT_ID` | Google Web OAuth Client ID from Step 2 |
| `GOOGLE_CLIENT_SECRET` | Google Web OAuth Client Secret from Step 2 |
| `CRON_SECRET` | Random secret for `/api/cron/tick` if using an external cron scheduler |

3. Deploy (or redeploy after setting environment variables).

---

## 4. Background Queue Trigger (Optional Free Cron)

* **Option A (Browser tab):** Keep the **Campaigns** tab open while sending—the dashboard automatically calls `/api/outreach/tick` every 15 seconds when messages are queued.
* **Option B (External free cron):** Configure a free cron job (e.g., every 1–2 minutes) to call:
  `GET https://<your-vercel-domain>.vercel.app/api/cron/tick`
  with header `Authorization: Bearer <CRON_SECRET>`. Each call sends up to 1 ready message (respecting 60s pacing and daily limits) and syncs recent replies/bounces/unsubscribes.
