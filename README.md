# Agency Mail

Automated Gmail outreach, campaign management, and unified inbox platform. Connect up to **5 Gmail accounts**, import up to **5,000 leads** from CSV/Excel or a live **Google Sheet URL**, personalize every message with placeholders, **Spintax**, or optional **Gemini AI**, rotate sends safely, and track replies, bounces, and unsubscribes in one dashboard.

> **Beginner Guide:** Prefer a simple step-by-step PDF? Open [docs/Agency-Mail-User-Guide.pdf](docs/Agency-Mail-User-Guide.pdf) or [docs/USER-SETUP-GUIDE.md](docs/USER-SETUP-GUIDE.md).

---

## Features

* **Multi-Account Gmail Rotation:** Connect up to **5 Gmail accounts** via Google OAuth (stored encrypted with Windows DPAPI locally, or Fernet in cloud mode). Choose **Auto-rotate** to spread sends evenly across all verified accounts.
* **Smart Pacing & Daily Limits:** Sends 1 email every **60 seconds** per sender with configurable limits (**1–25/day** per account) and persistent pause/resume.
* **Personalization (Zero Manual Work):**
  * Supports `{{first_name}}`, `{{company}}`, `{{email}}`, and `{{personal_note}}`.
  * Built-in **Spintax** (`{Hi|Hello|Hey}`) for automatic wording variation per recipient.
  * Optional **Gemini API** AI rewriting (`GEMINI_API_KEY` or entered in the UI).
  * Optional **HTML email + Signature** formatting with plain-text fallback.
* **Flexible Contact Sources:**
  * Upload `.csv` or `.xlsx` (up to **5,000 rows**; simple `email, first_name, company` or full `opt_in` + `consent_source` format).
  * Paste a shared **Google Sheet URL** (`Anyone with the link can view`) with optional automatic incremental sync for newly added rows.
* **Background Reply, Bounce & Unsubscribe Sync:** Polls sent Gmail threads every 2 minutes (and on demand) to record replies and automatically add bounces and `"Unsubscribe"` responses to the suppression list.
* **Unified Dashboard & Inbox:**
  * **Dashboard tab:** Live totals, clickable per-sender summary, multi-filter message table, and filtered CSV export.
  * **Inbox tab:** Read recent inbox messages across all connected Gmail accounts and reply directly inside existing Gmail threads.

---

## Quick Start (Local Windows)

### Prerequisites
* **Windows 10/11**
* **Python 3.12+** (no extra `pip` packages needed for local mode)
* **Node.js 24+** *(only needed if you edit `frontend/src/` or if `frontend/dist` is missing)*

### 1. Clone the Repository
```powershell
git clone https://github.com/<your-username>/agency-mail-automation.git
cd agency-mail-automation
```

### 2. Create Your Free Google Cloud OAuth Client
1. Open [Google Cloud Console](https://console.cloud.google.com/) and create a project (e.g. `Agency Email`).
2. Go to **APIs & Services → + Enable APIs and Services** and enable **Gmail API**.
3. Open **Google Auth Platform → Get started**, set App name (`Agency Email`), Audience (**External**), and your contact email.
4. Go to **Audience → Test users → + Add users** and add the **1–5 Gmail addresses** you want to connect.
5. Go to **Clients → + Create client**, choose **Desktop app**, click **Create**, and **Download JSON**. Save it somewhere private **outside** this repository.

### 3. Launch the Dashboard
Double-click **`Open Email Dashboard.cmd`**, or run in PowerShell:
```powershell
python -m src.dashboard --open
```
Keep the terminal window open while using **`http://127.0.0.1:8765`** or sending queued campaigns.

### 4. Connect & Verify Your Gmail Accounts
1. Open **Gmail accounts**, select your downloaded OAuth JSON file, and click **Connect Gmail**.
2. Sign in with your 1st Gmail account *(if Google shows "App isn't verified", click **Advanced → Go to Agency Email (unsafe) → Continue**)*.
3. Repeat for up to 5 Gmail accounts (no need to disconnect previous accounts).
4. On each mailbox card, enter a separate test email you control, click **Send real test email**, reply from that second inbox, and click **Check for test reply** to unlock sending.
5. Set each account's **Daily send limit** (start with `5–10/day` for new accounts; max `25/day`).

### 5. Prepare & Send a Campaign
1. Open **Campaigns** and choose **Auto-rotate across all verified accounts** (or a single sender).
2. Enter your **Campaign name**, **Business name**, and **Business postal address**.
3. Write your Subject and Message using placeholders and Spintax:
   ```text
   Subject: {Quick idea|Short question} for {{company}}

   {Hi|Hello|Hey} {{first_name}},

   {I noticed|I saw} {{company}} and wanted to reach out about...
   ```
4. Upload a `.csv`/`.xlsx` file (`email, first_name, company`) **or** paste a shared **Google Sheet URL**.
5. Click **Prepare messages for review**, preview/edit if needed, confirm permissions, and click **Send all** or **Send batch**.

### 6. Track & Reply
* Use the **Dashboard** tab to filter by sender email, campaign, status, or reply outcome, and click **Download filtered CSV**.
* Use the **Inbox** tab to view recent messages across all connected Gmail accounts and reply directly.

---

## Cloud Deployment (Vercel + Supabase Free)

A serverless deployment layer is included in `api/`, `supabase/schema.sql`, `vercel.json`, and `requirements.txt`. See [docs/vercel-supabase-setup.md](docs/vercel-supabase-setup.md) and [.env.example](.env.example) for full setup instructions.

---

## Rebuild Frontend & Run Tests

To rebuild the React + Tailwind + Vite frontend after editing `frontend/src/`:
```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

Run the test suite and compile check:
```powershell
python -m unittest discover -s test -v
python -m compileall -q src api test
```

---

## CLI Sandbox (Optional)

A local CLI proof-of-concept sandbox (no real emails sent) is also available:
```powershell
python -m src.pilot import examples/leads.xlsx
python -m src.pilot draft tester@example.com
python -m src.pilot show 1
python -m src.pilot approve 1
python -m src.pilot send 1
python -m src.pilot sync 1
```

---

## Compliance & Deliverability Notes
* Only email contacts who have consented/opted in, include an accurate business name and postal address, and honor opt-outs promptly.
* For custom domains, configure **SPF, DKIM, and DMARC** and follow [Google's email sender guidelines](https://support.google.com/mail/answer/81126).
* In Google Cloud **External / Testing** mode, OAuth grants expire every **7 days**—simply reconnect in **Gmail accounts** to refresh.
