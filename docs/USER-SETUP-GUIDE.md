# Agency Mail — Step-by-Step Setup & User Guide (Simple Terms)

This guide explains how anyone can set up and use **Agency Mail** on a Windows computer from scratch—no coding knowledge needed.

---

## What You Need Before Starting
1. **A Windows PC**
2. **Python 3.12 or newer** installed (download from [python.org](https://www.python.org/downloads/) — during installation, tick **"Add python.exe to PATH"**).
3. **1 to 5 Gmail accounts** you want to send emails from.
4. **About 5 minutes** for a one-time free Google setup.

---

## Step 1: One-Time Free Google Setup (Get Your Gmail Key)
To let this app send emails from your Gmail safely, Google asks you to create a free app key once:

1. Open [Google Cloud Console](https://console.cloud.google.com/) and sign in with your Google account.
2. Click the project dropdown at the top-left → **New Project** → name it `Agency Email` → click **Create**, then select it.
3. Click **APIs & Services** → **+ Enable APIs and Services** → search for **Gmail API** → click **Enable**.
4. In the top search bar, search **Google Auth Platform** and open it → click **Get started**:
   * **App name:** `Agency Email`
   * **User support email:** choose your Gmail
   * **Audience:** select **External**
   * **Contact email:** enter your Gmail → click **Create**.
5. In the left menu, click **Audience** → scroll to **Test users** → click **+ Add users** → type all **1 to 5 Gmail addresses** you plan to connect → click **Save**.
6. In the left menu, click **Clients** → **+ Create client**:
   * **Application type:** choose **Desktop app**
   * Click **Create** → click **Download JSON**.
   * Save this `.json` file somewhere safe on your PC (like your `Documents` folder), **not** inside the project folder.

---

## Step 2: Open the App on Your Computer
1. Open the project folder and double-click **`Open Email Dashboard.cmd`**.
2. A black command window will open and your browser will automatically open **`http://127.0.0.1:8765`**.
3. **Important:** Keep that black window open while using the app or sending emails. Closing it stops sending.

---

## Step 3: Connect & Verify Your Gmail Accounts
1. In the app's left menu, click **Gmail accounts**.
2. On the right under **Connect Gmail**, choose the `.json` file you downloaded in Step 1 and click **Connect Gmail**.
3. A Google sign-in window will pop up:
   * Pick your 1st Gmail account.
   * If you see *"Google hasn't verified this app"*, click **Advanced** → **Go to Agency Email (unsafe)** → **Continue** → **Allow**.
4. Repeat this for up to **5 Gmail accounts** using the same `.json` file (you do **not** need to log out of previous accounts).
5. **Verify each account (required once per Gmail):**
   * On each Gmail card, enter a **second email address** you own (for example, another one of your Gmail accounts).
   * Tick the checkbox and click **Send real test email**.
   * Open that second inbox, **Reply** to the test email, then come back to the dashboard and click **Check for test reply**.
   * Once it turns green (**Test reply verified**), that account is ready!
6. **Set Daily Send Limit:** For brand-new or unused Gmail accounts, set the limit to **5 or 10** per day for the first few days (maximum allowed is **25/day** per account).

---

## Step 4: Prepare Your Customer List (2 Easy Options)
Your list needs at least these 3 columns: **`email`**, **`first_name`**, **`company`** (and an optional **`personal_note`** column).

* **Option A — Upload Excel / CSV:** Prepare a `.csv` or `.xlsx` file (up to 5,000 rows).
* **Option B — Paste a Google Sheet Link:**
  1. Open your Google Sheet → click **Share** → change General Access to **Anyone with the link** (**Viewer**).
  2. Copy the Google Sheet URL.
  3. In **Campaigns**, click **Google Sheet URL** and paste the link. *(Optional: tick auto-queue so any new rows you add to the Google Sheet later get picked up automatically.)*

---

## Step 5: Write Once & Send Personalized Emails
1. Click **Campaigns** in the left menu.
2. **From Gmail account:** Keep **Auto-rotate across all verified accounts** selected so emails spread automatically across your connected Gmail accounts.
3. Fill in your **Campaign name**, **Business name**, and **Business postal address** (added to the footer).
4. Write **one** Subject and Message using placeholders and Spintax:
   * `{{first_name}}` → replaced with each customer's first name
   * `{{company}}` → replaced with each customer's company name
   * `{Hi|Hello|Hey}` (**Spintax**) → automatically picks a different word for each person so every email looks unique!
   * **Example:**
     * Subject: `{Quick idea|Short question} for {{company}}`
     * Message: `{Hi|Hello|Hey} {{first_name}}, {I noticed|I saw} {{company}} and wanted to share...`
5. Upload your CSV/Excel (or paste your Google Sheet URL), tick the permission box, and click **Prepare messages for review**.
6. Preview a few generated emails, tick the send authorization box at the bottom, and click **Send all** (or **Send batch**).
7. **Leave the black command window open**—emails send automatically 1 minute apart per Gmail account, and replies/unsubscribes/bounces sync automatically in the background.

---

## Step 6: Track Everything & Reply in One Place
* **Dashboard tab:** Shows total **Sent**, **Queued**, **Replied**, and **Unsub / Bounced**. Click any Gmail account card to filter by that sender, or use the dropdown filters and click **Download filtered CSV**.
* **Inbox tab:** Shows recent inbox emails across all your connected Gmail accounts in one place. Click **Reply** on any email to reply directly from the dashboard.

---

## Quick Do's & Don'ts
* **Do** start with 5–10 emails/day per Gmail account and use clean, valid email addresses.
* **Do** reconnect your Gmail accounts every 7 days if Google's Testing mode expires your login.
* **Don't** close the black command window while a campaign is sending.
