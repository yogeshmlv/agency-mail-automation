# Agency Mail

Automated Gmail outreach, campaign management, and unified inbox platform. Connect up to **5 Gmail accounts**, import up to **5,000 leads** from CSV/Excel or a live **Google Sheet URL**, personalize every message with placeholders, **Spintax**, or optional **Gemini AI**, rotate sends safely, and track replies, bounces, and unsubscribes in one dashboard.

> **Beginner Guide:** Prefer a simple step-by-step PDF? Open [docs/Agency-Mail-User-Guide.pdf](docs/Agency-Mail-User-Guide.pdf) or [docs/USER-SETUP-GUIDE.md](docs/USER-SETUP-GUIDE.md).

---

## UI Preview

### Live Dashboard & Analytics
Track total sent, queued, replied, unsubscribed, and bounced messages, filter by sender/campaign/status/outcome, and export filtered CSV reports.

![Agency Mail Dashboard UI](docs/images/dashboard-ui.png)

### Campaign Builder & Sender Rotation
Prepare campaigns with `{{first_name}}`, `{{company}}`, `{{email}}`, `{{personal_note}}`, Spintax, optional Gemini AI rewriting, HTML formatting, and CSV/Excel or Google Sheet import.

![Agency Mail Campaigns UI](docs/images/campaigns-ui.png)

---

## How It Works (End-to-End Process)

```mermaid
flowchart TD
    A["1. Connect Gmail (OAuth 2.0 + PKCE)"] --> B["2. Encrypt Token (Windows DPAPI / Fernet)"]
    B --> C["3. Verify Mailbox (Send Test Email + Detect Reply)"]
    C --> D["4. Import Leads (CSV / XLSX / Google Sheet URL)"]
    D --> E["5. Filter Consent & Suppression List"]
    E --> F["6. Personalize (Placeholders + Spintax + Optional Gemini AI)"]
    F --> G["7. Review, Edit & Approve Campaign"]
    G --> H["8. Queue Sends (One / Batch / All)"]
    H --> I["9. Paced Worker (60s/sender cooldown, 1-25/day limit, Auto-Rotate)"]
    I --> J{"Send Confirmed?"}
    J -- "Yes" --> K["Mark accepted & Save Thread ID"]
    J -- "Uncertain / Error" --> L["Pause Campaign for Manual Reconcile"]
    K --> M["10. Background Sync (Every 2 min)"]
    M --> N["Classify Reply / Bounce / Unsubscribe"]
    N -- "Bounce or Unsubscribe" --> O["Auto-Add to Suppression List"]
```

### Step-by-Step Lifecycle

1. **OAuth & Encrypted Storage:**
   - **Local mode (`src/gmail.py`, `src/win_credentials.py`):** Uses Google OAuth 2.0 Desktop flow with `state` + PKCE (`S256`) on a loopback `127.0.0.1` callback. Refresh tokens are encrypted with Windows CurrentUser DPAPI (`CryptProtectData`) and stored in `%LOCALAPPDATA%\Agency Mail\outreach.sqlite`. Access tokens stay in memory only.
   - **Cloud mode (`api/index.py`, `api/cloud_outreach.py`):** Uses Google Web OAuth with PKCE and encrypts refresh tokens using Fernet (`APP_ENCRYPTION_KEY`) in Supabase PostgreSQL.
2. **Mandatory Test-Reply Verification:**
   - Before any connected Gmail account can send campaign emails, you must send a real test email to a separate inbox you control and verify the reply (`test_status = 'verified'`).
3. **Lead Import & Filtering:**
   - Accepts `.csv`, `.xlsx` (XML parsed safely without formula evaluation or DTDs), or a shared `https://docs.google.com/spreadsheets/d/...` URL (up to **5,000 rows**, **5 MB** max).
   - Automatically skips duplicates, rows without `opt_in` + `consent_source` (when those columns are present), connected sender addresses, and anyone on the **Suppression list**.
4. **Personalization & Formatting:**
   - Replaces `{{first_name}}`, `{{company}}`, `{{email}}`, and `{{personal_note}}`.
   - Expands nested **Spintax** (`{Hi|Hello|Hey}`) randomly per recipient.
   - Optionally calls **Gemini API** (`gemini-2.5-flash` by default) to rewrite each email naturally, falling back to the rendered template on API/network error.
   - Appends your signature, business name, postal address, and unsubscribe notice, with optional HTML (`multipart/alternative`) rendering.
5. **Paced Queue & Auto-Rotation:**
   - The background worker (`src/delivery_queue.py`) polls every 4 seconds and dispatches at most **1 email every 60 seconds per sender**, respecting each sender's daily limit (**1–25/day**).
   - When **Auto-rotate** is selected, it picks the verified sender with the oldest `attempted_at` timestamp so sends are spread evenly.
   - If a send fails mid-flight, the message is marked `uncertain` and the campaign pauses until you confirm whether it appeared in Gmail Sent.
6. **Reply, Bounce & Unsubscribe Sync:**
   - Every **120 seconds** (and on demand via **Sync replies**), the app inspects sent Gmail threads:
     - `mailer-daemon@` / `postmaster@` / `550 5.1.1` / `X-Failed-Recipients` -> marked **`bounced`** and auto-suppressed.
     - Replies containing `"unsubscribe"`, `"opt out"`, `"opt-out"`, or `"remove me"` -> marked **`unsubscribed`** and auto-suppressed across all campaigns.
     - Genuine human replies (excluding `Auto-Submitted` out-of-office messages) -> marked **`replied`**.

---

## Features

* **Multi-Account Gmail Rotation:** Connect up to **5 Gmail accounts** via Google OAuth. Choose **Auto-rotate** to spread sends evenly across all verified accounts.
* **Smart Pacing & Daily Limits:** Sends 1 email every **60 seconds** per sender with configurable limits (**1–25/day** per account) and persistent pause/resume.
* **Personalization (Zero Manual Work):**
  * Placeholders: `{{first_name}}`, `{{company}}`, `{{email}}`, `{{personal_note}}`.
  * Built-in **Spintax** (`{Hi|Hello|Hey}`).
  * Optional **Gemini API** AI rewriting (`GEMINI_API_KEY` or entered in the UI).
  * Optional **HTML email + Signature** formatting with plain-text fallback.
* **Flexible Contact Sources:**
  * Upload `.csv` or `.xlsx` (up to **5,000 rows**).
  * Paste a shared **Google Sheet URL** (`Anyone with the link can view`) with automatic incremental sync for newly added rows *(local mode)*.
* **Unified Dashboard & Inbox:**
  * **Dashboard tab:** Live totals, clickable per-sender summary, multi-filter message table, and filtered CSV export.
  * **Inbox tab:** Read recent inbox messages across all connected Gmail accounts and reply directly inside existing Gmail threads.

---

## Contact File Formats

Download ready-to-use templates from `examples/` or directly from the **Campaigns** tab:

### Simple Format (3–4 columns)
```csv
email,first_name,company,personal_note
alex@acme.com,Alex,Acme Corp,Loved your recent product launch
```

### Full Consent Format (5–6 columns)
```csv
email,first_name,company,consent,consent_source,personal_note
alex@acme.com,Alex,Acme Corp,opt_in,Website signup 2026-03-01,Loved your recent product launch
```
* `email`, `first_name`, `company` are required.
* `personal_note` is optional.
* If `consent` and `consent_source` are included, only rows with `consent = opt_in` and a non-empty `consent_source` are imported.

---

## Quick Start (Local Windows)

### Prerequisites
* **Windows 10/11**
* **Python 3.12+** (standard library only for local mode; no `pip install` required)
* **Node.js 24+** *(only needed if you edit `frontend/src/` or if `frontend/dist/` is missing)*

### 1. Clone the Repository
```powershell
git clone https://github.com/<your-username>/agency-mail-automation.git
cd agency-mail-automation
```

### 2. Create Your Free Google Cloud OAuth Client
1. Open [Google Cloud Console](https://console.cloud.google.com/) and create a project (e.g. `Agency Email`).
2. Go to **APIs & Services -> + Enable APIs and Services** and enable **Gmail API**.
3. Open **Google Auth Platform -> Get started**, set App name (`Agency Email`), Audience (**External**), and your contact email.
4. Go to **Audience -> Test users -> + Add users** and add the **1–5 Gmail addresses** you want to connect.
5. Go to **Clients -> + Create client**, choose **Desktop app**, click **Create**, and **Download JSON**. Save it somewhere private **outside** this repository.

### 3. Launch the Dashboard
Double-click **`Open Email Dashboard.cmd`**, or run in PowerShell:
```powershell
python -m src.dashboard --open
```
Keep the terminal window open while using **`http://127.0.0.1:8765`** or sending queued campaigns.

### 4. Connect & Verify Your Gmail Accounts
1. Open **Gmail accounts**, select your downloaded OAuth JSON file, and click **Connect Gmail**.
2. Sign in with your 1st Gmail account *(if Google shows "App isn't verified", click **Advanced -> Go to Agency Email (unsafe) -> Continue**)*.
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
4. Upload a `.csv`/`.xlsx` file **or** paste a shared **Google Sheet URL**.
5. Click **Prepare messages for review**, preview/edit if needed, confirm permissions, and click **Send all** or **Send batch**.

### 6. Track & Reply
* Use the **Dashboard** tab to filter by sender email, campaign, status, or reply outcome, and click **Download filtered CSV**.
* Use the **Inbox** tab to view recent messages across all connected Gmail accounts and reply directly.

---

## Project Structure

```text
├── api/
│   ├── index.py              # Vercel serverless HTTP handler + session/OAuth endpoints
│   └── cloud_outreach.py     # Supabase PostgreSQL backend + Fernet token encryption
├── docs/
│   ├── images/               # UI screenshots for documentation
│   ├── architecture.md       # System architecture notes
│   ├── security.md           # Security model & checklist
│   ├── USER-SETUP-GUIDE.md   # Step-by-step user guide
│   └── vercel-supabase-setup.md # Cloud deployment guide
├── examples/                 # Sample CSV and XLSX contact templates
├── frontend/
│   ├── src/
│   │   ├── App.jsx           # Sidebar navigation, auth gate, layout
│   │   └── Outreach.jsx      # Dashboard, Accounts, Campaigns, Inbox views
│   └── dist/                 # Pre-built static bundle served by dashboard.py / Vercel
├── src/
│   ├── dashboard.py          # Local 127.0.0.1 HTTP server + CSRF protection
│   ├── delivery_queue.py     # Background paced sender & reply/sheet sync worker
│   ├── gemini_draft.py       # Optional Gemini API personalization client
│   ├── gmail.py              # Gmail API adapter (OAuth PKCE, MIME send, thread classifier)
│   ├── importer.py           # Safe CSV/XLSX/Google Sheet parser (no formula/DTD eval)
│   ├── outreach.py           # Local SQLite store, campaign builder, reply & inbox sync
│   ├── pilot.py              # Optional CLI sandbox
│   └── win_credentials.py    # Windows DPAPI credential protection
├── supabase/schema.sql       # PostgreSQL schema for cloud deployment
└── test/                     # Unit tests (test_outreach.py, test_pilot.py)
```

---

## Environment Variables

Copy [.env.example](.env.example) to `.env` if needed (never commit real keys):

| Variable | Mode | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | Both | Optional Gemini API key for AI message personalization |
| `GEMINI_MODEL` | Both | Gemini model name (default: `gemini-2.5-flash`) |
| `DATABASE_URL` | Cloud | Supabase PostgreSQL connection string |
| `APP_ADMIN_PASSWORD` | Cloud | Password for the cloud dashboard login |
| `APP_ENCRYPTION_KEY` | Cloud | 16+ char secret used to encrypt stored OAuth refresh tokens |
| `SESSION_SECRET` | Cloud | Optional 16+ char secret for signing session cookies |
| `GOOGLE_CLIENT_ID` | Cloud | Google Web OAuth Client ID |
| `GOOGLE_CLIENT_SECRET` | Cloud | Google Web OAuth Client Secret |
| `CRON_SECRET` | Cloud | Bearer secret for `/api/cron/tick` |

---

## Cloud Deployment (Vercel + Supabase Free)

A serverless deployment layer is included in `api/`, `supabase/schema.sql`, `vercel.json`, and `requirements.txt`. See [docs/vercel-supabase-setup.md](docs/vercel-supabase-setup.md) for full setup instructions.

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
