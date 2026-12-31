"""Local Gmail accounts, personalized campaign drafts, and consent records."""

import csv
import html
import io
import json
import os
import re
import secrets
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from threading import Lock
from urllib.error import HTTPError, URLError

from . import gemini_draft, gmail, win_credentials
from .importer import COLUMNS, email_address, fetch_google_sheet_csv, parse_google_sheet_url, read_leads, read_leads_bytes

DB = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Agency Mail" / "outreach.sqlite"
ACCOUNT_LIMIT = 5
CAMPAIGN_LIMIT = 5_000
DAILY_LIMIT = 25
SEND_LOCK = Lock()
UNSUBSCRIBE = "To stop receiving marketing emails from us, reply with Unsubscribe."

SCHEMA = """
CREATE TABLE IF NOT EXISTS account (
  id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  credential BLOB, test_recipient TEXT, test_provider_id TEXT, test_thread_id TEXT,
  test_status TEXT NOT NULL DEFAULT 'not_tested'
);
CREATE TABLE IF NOT EXISTS campaign (
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, sender_id INTEGER REFERENCES account,
  status TEXT NOT NULL DEFAULT 'draft',
  created_at INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE TABLE IF NOT EXISTS campaign_message (
  id INTEGER PRIMARY KEY, campaign_id INTEGER NOT NULL REFERENCES campaign,
  email TEXT NOT NULL COLLATE NOCASE, subject TEXT NOT NULL, body TEXT NOT NULL,
  consent_evidence TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft',
  attempted_at INTEGER, provider_id TEXT, thread_id TEXT, message_id TEXT,
  sender_id INTEGER REFERENCES account, html_body TEXT, reply_status TEXT, replied_at INTEGER,
  UNIQUE(campaign_id, email)
);
CREATE TABLE IF NOT EXISTS suppressed (
  email TEXT PRIMARY KEY COLLATE NOCASE,
  created_at INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE TABLE IF NOT EXISTS sender_delivery_settings (
  account_id INTEGER PRIMARY KEY REFERENCES account,
  daily_limit INTEGER NOT NULL CHECK(daily_limit BETWEEN 1 AND 25)
);
CREATE TABLE IF NOT EXISTS campaign_delivery_notice (
  campaign_id INTEGER PRIMARY KEY REFERENCES campaign, message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS queue_request (
  request_id TEXT PRIMARY KEY, campaign_id INTEGER NOT NULL REFERENCES campaign,
  queued INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS campaign_sheet_source (
  campaign_id INTEGER PRIMARY KEY REFERENCES campaign,
  sheet_url TEXT NOT NULL,
  subject TEXT NOT NULL,
  body TEXT NOT NULL,
  business TEXT NOT NULL,
  address TEXT NOT NULL,
  signature TEXT NOT NULL DEFAULT '',
  use_html INTEGER NOT NULL DEFAULT 0,
  auto_queue INTEGER NOT NULL DEFAULT 0,
  last_synced_at INTEGER,
  last_added INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS message_status ON campaign_message(campaign_id,status,id);
CREATE INDEX IF NOT EXISTS campaign_sender ON campaign(sender_id,id);
"""


def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    migrate_schema(db)
    return db


def migrate_schema(db):
    msg_cols = {row["name"] for row in db.execute("PRAGMA table_info(campaign_message)")}
    for name, col_def in (
        ("sender_id", "INTEGER REFERENCES account"),
        ("html_body", "TEXT"),
        ("reply_status", "TEXT"),
        ("replied_at", "INTEGER"),
    ):
        if name not in msg_cols:
            db.execute(f"ALTER TABLE campaign_message ADD COLUMN {name} {col_def}")
    sender_col = next((row for row in db.execute("PRAGMA table_info(campaign)") if row["name"] == "sender_id"), None)
    if sender_col and sender_col["notnull"]:
        db.execute("PRAGMA foreign_keys=OFF")
        db.executescript("""
            CREATE TABLE campaign_new (
              id INTEGER PRIMARY KEY, title TEXT NOT NULL, sender_id INTEGER REFERENCES account,
              status TEXT NOT NULL DEFAULT 'draft',
              created_at INTEGER NOT NULL DEFAULT (unixepoch())
            );
            INSERT INTO campaign_new(id,title,sender_id,status,created_at)
            SELECT id,title,sender_id,status,created_at FROM campaign;
            DROP TABLE campaign;
            ALTER TABLE campaign_new RENAME TO campaign;
            CREATE INDEX IF NOT EXISTS campaign_sender ON campaign(sender_id,id);
        """)
        db.execute("PRAGMA foreign_keys=ON")


ALLOWED_TABLES = frozenset({"account", "campaign", "campaign_message"})


def lookup(db, table, identifier):
    if table not in ALLOWED_TABLES:
        raise ValueError("Unsupported record type.")
    if type(identifier) is not int:
        raise ValueError("Choose a saved record.")
    row = db.execute(f"SELECT * FROM {table} WHERE id=?", (identifier,)).fetchone()
    if row is None:
        raise ValueError("That record was not found.")
    return row


def csv_cell(value):
    """Neutralize spreadsheet formula prefixes when exporting CSV cells."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def state():
    with closing(connect()) as db:
        accounts = db.execute(
            "SELECT id,email,credential IS NOT NULL AS connected,test_status,test_recipient, "
            "COALESCE(settings.daily_limit,?) AS daily_limit FROM account "
            "LEFT JOIN sender_delivery_settings AS settings ON settings.account_id=account.id ORDER BY id",
            (DAILY_LIMIT,)
        )
        campaigns = db.execute(
            "SELECT campaign.id,title,COALESCE(account.email,'Auto-rotate') AS sender,campaign.status, "
            "COUNT(campaign_message.id) AS recipients, "
            "COUNT(CASE WHEN campaign_message.status IN ('accepted','found_in_sent') THEN 1 END) AS accepted, "
            "COUNT(CASE WHEN campaign_message.status IN ('draft','approved') THEN 1 END) AS remaining, "
            "COUNT(CASE WHEN campaign_message.status IN ('queued','sending') THEN 1 END) AS queued, "
            "COUNT(CASE WHEN campaign_message.reply_status='replied' THEN 1 END) AS replied "
            "FROM campaign LEFT JOIN account ON account.id=campaign.sender_id "
            "LEFT JOIN campaign_message ON campaign.id=campaign_message.campaign_id "
            "GROUP BY campaign.id ORDER BY campaign.id DESC LIMIT 100"
        )
        suppressed = db.execute("SELECT email FROM suppressed ORDER BY created_at DESC,email")
        sender_report = db.execute(
            "SELECT a.id,a.email,COALESCE(s.daily_limit,?) AS daily_limit, "
            "COUNT(CASE WHEN m.status IN ('accepted','found_in_sent') THEN 1 END) AS sent, "
            "COUNT(CASE WHEN m.status IN ('queued','sending') THEN 1 END) AS queued, "
            "COUNT(CASE WHEN m.reply_status='replied' THEN 1 END) AS replied, "
            "COUNT(CASE WHEN m.reply_status='unsubscribed' THEN 1 END) AS unsubscribed, "
            "COUNT(CASE WHEN m.reply_status='bounced' THEN 1 END) AS bounced "
            "FROM account AS a "
            "LEFT JOIN sender_delivery_settings AS s ON s.account_id=a.id "
            "LEFT JOIN campaign_message AS m ON m.sender_id=a.id "
            "GROUP BY a.id ORDER BY a.id",
            (DAILY_LIMIT,),
        )
        return {
            "accounts": list(map(dict, accounts)),
            "campaigns": list(map(dict, campaigns)),
            "suppressed": [row["email"] for row in suppressed],
            "sender_report": list(map(dict, sender_report)),
            "limits": {"accounts": ACCOUNT_LIMIT, "campaign": CAMPAIGN_LIMIT, "daily": DAILY_LIMIT},
        }


def connect_account(config):
    client = gmail.desktop_client(config)
    token = gmail.authorize_client(client, offline=True)
    mailbox = gmail.Gmail(token["access_token"])
    email = email_address(mailbox.sender())
    credential = win_credentials.transform(
        json.dumps({**client, "refresh_token": token["refresh_token"]}).encode(), protect=True)
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT id,credential FROM account WHERE email=?", (email,)).fetchone()
        active = db.execute("SELECT count(*) FROM account WHERE credential IS NOT NULL").fetchone()[0]
        if active >= ACCOUNT_LIMIT and (existing is None or existing["credential"] is None):
            raise ValueError("Disconnect a mailbox before connecting more than five.")
        db.execute("INSERT INTO account(email,credential) VALUES (?,?) "
                   "ON CONFLICT(email) DO UPDATE SET credential=excluded.credential", (email, credential))
    return {"email": email}


def disconnect(account_id):
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        account = lookup(db, "account", account_id)
        db.execute("UPDATE account SET credential=NULL, test_status='not_tested' WHERE id=?", (account["id"],))
    return {"email": account["email"]}


def mailbox_for(account):
    if account["credential"] is None:
        raise ValueError("Connect this Gmail account to continue.")
    secret = json.loads(win_credentials.transform(account["credential"], protect=False))
    mailbox = gmail.reconnect(secret)
    if mailbox.sender().casefold() != account["email"].casefold():
        raise ValueError("Google returned a different sending account. Reconnect the mailbox.")
    return mailbox


def message_id(sender):
    return f"<{uuid.uuid4().hex}@{sender.split('@', 1)[1]}>"


def test_send(account_id, recipient, confirmed):
    if confirmed is not True or not isinstance(recipient, str):
        raise ValueError("Confirm that your test recipient has agreed to receive and reply.")
    recipient = email_address(recipient)
    with closing(connect()) as db:
        account = lookup(db, "account", account_id)
        if account["email"].casefold() == recipient.casefold():
            raise ValueError("Choose a separate mailbox you can reply from.")
        mailbox = mailbox_for(account)
        with db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(
                "UPDATE account SET test_status='sending',test_recipient=? "
                "WHERE id=? AND credential IS NOT NULL AND test_status='not_tested'",
                (recipient, account_id)).rowcount
            if not changed:
                raise ValueError("This account already has a test attempt. Check the test result.")
        try:
            sent, thread = mailbox.send(
                account["email"], recipient, "Agency Mail setup test",
                "This is the internal email setup test we agreed to. Please reply to this email to confirm receipt.",
                message_id(account["email"]),
            )
            with db:
                db.execute("UPDATE account SET test_status='accepted',test_provider_id=?,test_thread_id=? "
                           "WHERE id=? AND test_status='sending'", (sent, thread, account_id))
        except (OSError, ValueError, KeyError, sqlite3.Error) as error:
            with db:
                db.execute("UPDATE account SET test_status='uncertain' WHERE id=? AND test_status='sending'",
                           (account_id,))
            raise ValueError("The test send could not be confirmed. Check the Gmail Sent folder.") from error
    return {"status": "accepted"}


def test_reply(account_id):
    with closing(connect()) as db:
        account = lookup(db, "account", account_id)
        if account["test_status"] == "verified":
            return {"status": "verified"}
        if account["test_status"] != "accepted":
            raise ValueError("Send the internal test email first.")
        mailbox = mailbox_for(account)
        reply = mailbox.reply(account["test_thread_id"], account["test_provider_id"], account["test_recipient"])
        if reply:
            with db:
                db.execute("UPDATE account SET test_status='verified' WHERE id=? AND test_provider_id=? "
                           "AND test_status='accepted'", (account_id, account["test_provider_id"]))
    return {"status": "verified" if reply else "waiting"}


def text_field(value, label, max_length, multiline=False):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= max_length:
        raise ValueError(f"Enter {label} using at most {max_length} characters.")
    if any((ord(c) < 32 and not (multiline and c in "\n\t")) or ord(c) == 127 for c in value):
        raise ValueError(f"{label.capitalize()} contains an unsupported character.")
    return value.strip()


def apply_spintax(text):
    """Expand {option1|option2} spintax variations randomly per message."""
    pattern = re.compile(r"\{([^{}]+?\|[^{}]+?)\}")
    for _ in range(5):
        updated, count = pattern.subn(lambda match: secrets.choice(match[1].split("|")), text)
        text = updated
        if not count:
            break
    return text


def render_html_email(text, business="", address="", signature=""):
    """Build a clean, readable HTML email matching the plain-text message."""
    def paragraphs(block):
        return "".join(
            f"<p style=\"margin:0 0 12px 0;\">{'<br>'.join(html.escape(line) for line in part.splitlines())}</p>"
            for part in block.strip().split("\n\n") if part.strip()
        )

    parts = [paragraphs(text)]
    if signature:
        parts.append(f"<div style=\"margin-top:16px;\">{paragraphs(signature)}</div>")
    footer_lines = [line for line in (business, address) if line]
    footer_html = "<br>".join(html.escape(line) for line in footer_lines)
    if footer_html:
        parts.append(f"<p style=\"margin:16px 0 6px 0;color:#555;font-size:12px;\">{footer_html}</p>")
    parts.append(f"<p style=\"margin:0;color:#555;font-size:12px;\">{html.escape(UNSUBSCRIBE)}</p>")
    return (
        "<!doctype html><html><body style=\"font-family:Arial,sans-serif;font-size:14px;line-height:1.5;color:#1a1a1a;\">"
        + "".join(parts)
        + "</body></html>"
    )


def parse_campaign_records(source, *, from_bytes=False):
    reader = (lambda cols, opt: read_leads_bytes(source, ".csv", cols, opt)) if from_bytes else (
        lambda cols, opt: read_leads(source, cols, opt))
    try:
        return reader((*COLUMNS, "consent", "consent_source"), ("personal_note",))
    except ValueError as err:
        if "Required columns:" not in str(err):
            raise
        records, errors = reader(COLUMNS, ("personal_note",))
        return [(email, name, company, "opt_in", "Confirmed by sender in dashboard", note)
                for email, name, company, note in records], errors


def build_campaign_messages(records, *, subject, body, business, address, signature,
                            use_html, use_ai, gemini_key, suppressed, sender_emails,
                            existing_emails=None):
    sig_block = f"\n\n{signature}" if signature else ""
    footer = f"{sig_block}\n\n{business}\n{address}\n\n{UNSUBSCRIBE}"
    messages, seen = [], set(existing_emails or ())
    skipped = {"without_consent": 0, "suppressed": 0, "duplicate": 0}
    ai_stats = {"generated": 0, "fallback": 0}
    for email, name, company, consent, source, note in records:
        key = email.casefold()
        if consent.casefold() != "opt_in" or not source:
            skipped["without_consent"] += 1
        elif key in suppressed or key in sender_emails:
            skipped["suppressed"] += 1
        elif key in seen:
            skipped["duplicate"] += 1
        else:
            seen.add(key)
            fields = {"first_name": name or "there", "company": company or "your team",
                      "email": email, "personal_note": note}
            def render(template):
                return re.sub(r"\{\{(first_name|company|email|personal_note)\}\}", lambda match: fields[match[1]], template)
            rendered_subject = apply_spintax(render(subject))
            rendered_body = apply_spintax(render(body))
            if use_ai:
                ai_result = gemini_draft.generate_personalized_message(
                    api_key=gemini_key,
                    base_subject=rendered_subject,
                    base_body=rendered_body,
                    business=business,
                    first_name=name,
                    company=company,
                    email=email,
                    personal_note=note,
                )
                if ai_result:
                    rendered_subject, rendered_body = ai_result
                    ai_stats["generated"] += 1
                else:
                    ai_stats["fallback"] += 1
            html_content = render_html_email(rendered_body, business, address, signature) if use_html else None
            messages.append((email, text_field(rendered_subject, "the personalized subject", 200),
                             rendered_body + footer, html_content, source))
    return messages, skipped, ai_stats


def create_campaign(filename, form):
    if form.get("permission_confirmed") is not True:
        raise ValueError("Confirm these contacts agreed to receive your marketing emails.")
    title = text_field(form.get("title"), "a campaign name", 100)
    subject = text_field(form.get("subject"), "a subject", 140)
    body = text_field(form.get("body"), "a message", 4000, multiline=True)
    business = text_field(form.get("business"), "a sender or business name", 150)
    address = text_field(form.get("address"), "a valid business postal address", 300)
    raw_sig = form.get("signature") or ""
    signature = text_field(raw_sig, "a signature", 1000, multiline=True) if isinstance(raw_sig, str) and raw_sig.strip() else ""
    use_html = form.get("use_html") is True
    use_ai = form.get("use_ai") is True
    gemini_key = (form.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY", "")).strip() if use_ai else ""
    if use_ai and not gemini_key:
        raise ValueError("Enter your Gemini API key (or set GEMINI_API_KEY) to use AI personalization.")
    sheet_url = (form.get("sheet_url") or "").strip() if filename is None else ""
    auto_queue = form.get("auto_queue") is True
    if filename is None:
        parse_google_sheet_url(sheet_url)
        records, errors = parse_campaign_records(fetch_google_sheet_csv(sheet_url), from_bytes=True)
    else:
        records, errors = parse_campaign_records(filename)
    if len(records) > CAMPAIGN_LIMIT:
        raise ValueError(f"Prepare up to {CAMPAIGN_LIMIT} valid contact rows per campaign.")
    if any(tag not in {"first_name", "company", "email", "personal_note"}
           for tag in re.findall(r"\{\{(.*?)\}\}", subject + "\n" + body)):
        raise ValueError("Use {{first_name}}, {{company}}, {{email}} or {{personal_note}} as personalization fields.")
    account_choice = form.get("account_id")
    rotate = account_choice in (None, "", "rotate", 0)
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if rotate:
            connected_accounts = db.execute("SELECT id,email FROM account WHERE credential IS NOT NULL").fetchall()
            if not connected_accounts:
                raise ValueError("Connect a Gmail sender first.")
            sender_id = None
            sender_emails = {row["email"].casefold() for row in connected_accounts}
        else:
            sender = lookup(db, "account", account_choice)
            if sender["credential"] is None:
                raise ValueError("Connect a Gmail sender first.")
            sender_id = sender["id"]
            sender_emails = {sender["email"].casefold()}
        suppressed = {row[0].casefold() for row in db.execute("SELECT email FROM suppressed")}
        messages, skipped, ai_stats = build_campaign_messages(
            records, subject=subject, body=body, business=business, address=address,
            signature=signature, use_html=use_html, use_ai=use_ai, gemini_key=gemini_key,
            suppressed=suppressed, sender_emails=sender_emails,
        )
        if not messages:
            raise ValueError("No eligible recipients. Each recipient needs opt_in and a consent_source, "
                             "and must be outside the suppression list.")
        identifier = db.execute("INSERT INTO campaign(title,sender_id) VALUES (?,?)",
                                (title, sender_id)).lastrowid
        db.executemany("INSERT INTO campaign_message(campaign_id,email,subject,body,html_body,consent_evidence) "
                       "VALUES (?,?,?,?,?,?)", ((identifier, *message) for message in messages))
        if sheet_url:
            db.execute(
                "INSERT INTO campaign_sheet_source(campaign_id,sheet_url,subject,body,business,address,"
                "signature,use_html,auto_queue,last_synced_at,last_added) VALUES (?,?,?,?,?,?,?,?,?,unixepoch(),?)",
                (identifier, sheet_url, subject, body, business, address, signature,
                 int(use_html), int(auto_queue), len(messages)),
            )
    return {"id": identifier, "prepared": len(messages), "skipped": skipped, "invalid": len(errors), "ai": ai_stats}


def sync_campaign_sheet(identifier):
    """Fetch the linked Google Sheet and import any newly added leads for this campaign."""
    with closing(connect()) as db:
        campaign = lookup(db, "campaign", identifier)
        source = db.execute("SELECT * FROM campaign_sheet_source WHERE campaign_id=?", (identifier,)).fetchone()
        if source is None:
            raise ValueError("This campaign is not linked to a Google Sheet.")
    records, errors = parse_campaign_records(fetch_google_sheet_csv(source["sheet_url"]), from_bytes=True)
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        campaign = lookup(db, "campaign", identifier)
        if campaign["sender_id"] is None:
            sender_emails = {row["email"].casefold()
                             for row in db.execute("SELECT email FROM account WHERE credential IS NOT NULL")}
        else:
            sender = lookup(db, "account", campaign["sender_id"])
            sender_emails = {sender["email"].casefold()}
        suppressed = {row[0].casefold() for row in db.execute("SELECT email FROM suppressed")}
        existing = {row[0].casefold()
                    for row in db.execute("SELECT email FROM campaign_message WHERE campaign_id=?", (identifier,))}
        if len(existing) >= CAMPAIGN_LIMIT:
            raise ValueError(f"This campaign already reached the {CAMPAIGN_LIMIT}-recipient limit.")
        messages, skipped, ai_stats = build_campaign_messages(
            records, subject=source["subject"], body=source["body"], business=source["business"],
            address=source["address"], signature=source["signature"], use_html=bool(source["use_html"]),
            use_ai=False, gemini_key="", suppressed=suppressed, sender_emails=sender_emails,
            existing_emails=existing,
        )
        remaining_room = CAMPAIGN_LIMIT - len(existing)
        messages = messages[:remaining_room]
        should_queue = bool(source["auto_queue"]) and campaign["status"] in ("approved", "completed")
        new_status = "queued" if should_queue else "draft"
        if messages:
            db.executemany(
                "INSERT INTO campaign_message(campaign_id,email,subject,body,html_body,consent_evidence,status) "
                "VALUES (?,?,?,?,?,?,?)",
                ((identifier, *message, new_status) for message in messages),
            )
            if should_queue and campaign["status"] == "completed":
                db.execute("UPDATE campaign SET status='approved' WHERE id=?", (identifier,))
        db.execute("UPDATE campaign_sheet_source SET last_synced_at=unixepoch(), last_added=? WHERE campaign_id=?",
                   (len(messages), identifier))
    return {"added": len(messages), "skipped": skipped, "invalid": len(errors), "campaign": campaign_detail(identifier)}


def campaign_detail(identifier):
    with closing(connect()) as db:
        campaign = lookup(db, "campaign", identifier)
        rotate = campaign["sender_id"] is None
        if rotate:
            accounts = db.execute(
                "SELECT account.id,account.credential IS NOT NULL AS connected,account.test_status='verified' AS verified, "
                "COALESCE(settings.daily_limit,?) AS daily_limit FROM account "
                "LEFT JOIN sender_delivery_settings AS settings ON settings.account_id=account.id "
                "WHERE account.credential IS NOT NULL", (DAILY_LIMIT,)
            ).fetchall()
            verified_accounts = [row for row in accounts if row["verified"]]
            sender_label = f"Auto-rotate ({len(verified_accounts)} verified)"
            connected = len(accounts) > 0
            verified = len(verified_accounts) > 0
            daily_limit = sum(row["daily_limit"] for row in verified_accounts) or DAILY_LIMIT
        else:
            sender = lookup(db, "account", campaign["sender_id"])
            limit = db.execute("SELECT daily_limit FROM sender_delivery_settings WHERE account_id=?",
                               (sender["id"],)).fetchone()
            sender_label = sender["email"]
            connected = bool(sender["credential"])
            verified = sender["test_status"] == "verified"
            daily_limit = limit[0] if limit else DAILY_LIMIT
        messages = []
        for message in db.execute(
            "SELECT m.id,m.email,m.subject,m.body,m.html_body,m.consent_evidence,m.status,"
            "m.attempted_at,m.reply_status,m.replied_at,a.email AS sender_email "
            "FROM campaign_message AS m LEFT JOIN account AS a ON a.id=m.sender_id "
            "WHERE m.campaign_id=? ORDER BY m.id", (identifier,)
        ):
            body, footer = editable_parts(message["body"])
            messages.append({**dict(message), "editable_body": body, "footer": footer,
                             "is_html": bool(message["html_body"])})
        reason = db.execute("SELECT message FROM campaign_delivery_notice WHERE campaign_id=?",
                            (identifier,)).fetchone()
        sheet = db.execute(
            "SELECT sheet_url,auto_queue,last_synced_at,last_added FROM campaign_sheet_source WHERE campaign_id=?",
            (identifier,),
        ).fetchone()
        return {**dict(campaign), "sender": sender_label, "rotate": rotate,
                "connected": connected, "verified": verified, "messages": messages,
                "daily_limit": daily_limit, "notice": reason[0] if reason else None,
                "sheet_source": dict(sheet) if sheet else None}


def editable_parts(body):
    parts = body.rsplit("\n\n", 2)
    if len(parts) == 3 and parts[-1] == UNSUBSCRIBE:
        return parts[0], "\n\n" + "\n\n".join(parts[1:])
    return body, ""


def edit_message(identifier, item_id, subject, text):
    if type(identifier) is not int or type(item_id) is not int:
        raise ValueError("Choose a draft to edit.")
    subject = text_field(subject, "a subject", 200)
    text = text_field(text, "a message", 5000, multiline=True)
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        message = lookup(db, "campaign_message", item_id)
        if message["campaign_id"] != identifier or message["status"] not in ("draft", "approved"):
            raise ValueError("Only an unqueued draft can be edited.")
        _, footer = editable_parts(message["body"])
        if not footer:
            raise ValueError("This draft has no sender footer. Prepare it again.")
        html_content = None
        if message["html_body"]:
            footer_lines = [line for line in footer.strip().splitlines() if line.strip() and line.strip() != UNSUBSCRIBE]
            business = footer_lines[-2] if len(footer_lines) >= 2 else (footer_lines[0] if footer_lines else "")
            address = footer_lines[-1] if len(footer_lines) >= 2 else ""
            sig_text = "\n".join(footer_lines[:-2]) if len(footer_lines) > 2 else ""
            html_content = render_html_email(text, business, address, sig_text)
        db.execute("UPDATE campaign_message SET subject=?,body=?,html_body=? WHERE id=?",
                   (subject, text + footer, html_content, item_id))
    return campaign_detail(identifier)


def approve_campaign(identifier):
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("UPDATE campaign SET status='approved' WHERE id=? AND status='draft'",
                          (identifier,)).rowcount:
            raise ValueError("Only a draft campaign can be approved.")
        db.execute("UPDATE campaign_message SET status='approved' WHERE campaign_id=? AND status='draft'",
                   (identifier,))
    return campaign_detail(identifier)


def suppress_in_db(db, email):
    db.execute("INSERT INTO suppressed(email) VALUES (?) ON CONFLICT DO NOTHING", (email,))
    impacted = db.execute("SELECT DISTINCT campaign_id FROM campaign_message WHERE email=? "
                          "AND status IN ('draft','approved','queued')", (email,)).fetchall()
    db.execute("UPDATE campaign_message SET status='suppressed' WHERE email=? AND "
               "status IN ('draft','approved','queued')", (email,))
    for row in impacted:
        complete_if_finished(db, row["campaign_id"])


def suppress(value):
    if not isinstance(value, str):
        raise ValueError("Enter the email address to suppress.")
    email = email_address(value)
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        suppress_in_db(db, email)
    return {"email": email}


def sync_campaign_replies(identifier):
    """Check Gmail threads for replies, bounces, and unsubscribe requests."""
    if type(identifier) is not int:
        raise ValueError("Choose a saved campaign.")
    with closing(connect()) as db:
        campaign = lookup(db, "campaign", identifier)
        rows = db.execute(
            "SELECT m.id,m.email,m.provider_id,m.thread_id,COALESCE(m.sender_id,c.sender_id) AS acct_id "
            "FROM campaign_message AS m JOIN campaign AS c ON c.id=m.campaign_id "
            "WHERE m.campaign_id=? AND m.status IN ('accepted','found_in_sent') "
            "AND m.thread_id IS NOT NULL AND m.provider_id IS NOT NULL AND m.reply_status IS NULL",
            (identifier,),
        ).fetchall()
        mailboxes = {}
        counts = {"checked": 0, "replied": 0, "unsubscribed": 0, "bounced": 0}
        for row in rows:
            acct_id = row["acct_id"]
            if acct_id is None:
                continue
            if acct_id not in mailboxes:
                account = lookup(db, "account", acct_id)
                if account["credential"] is None:
                    mailboxes[acct_id] = None
                else:
                    mailboxes[acct_id] = mailbox_for(account)
            mailbox = mailboxes[acct_id]
            if mailbox is None:
                continue
            counts["checked"] += 1
            event = mailbox.thread_events(row["thread_id"], row["provider_id"], row["email"])
            if event in ("replied", "unsubscribed", "bounced"):
                counts[event] += 1
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute(
                        "UPDATE campaign_message SET reply_status=?,replied_at=unixepoch() WHERE id=?",
                        (event, row["id"]),
                    )
                    if event in ("unsubscribed", "bounced"):
                        suppress_in_db(db, row["email"])
        return {**counts, "campaign": campaign_detail(identifier)}


def export_campaign_csv(identifier, sender=None, status=None, reply_status=None):
    """Export campaign message statuses and reply outcomes as CSV with optional filters."""
    detail = campaign_detail(identifier)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["email", "status", "reply_status", "sender", "subject",
                     "consent_evidence", "attempted_at", "replied_at"])
    for msg in detail["messages"]:
        msg_sender = msg.get("sender_email") or detail["sender"]
        if sender and msg_sender.casefold() != sender.casefold():
            continue
        if status and msg["status"] != status:
            continue
        if reply_status:
            if reply_status == "none" and msg.get("reply_status"):
                continue
            if reply_status != "none" and msg.get("reply_status") != reply_status:
                continue
        writer.writerow([
            csv_cell(msg["email"]),
            csv_cell(msg["status"]),
            csv_cell(msg.get("reply_status") or ""),
            csv_cell(msg_sender),
            csv_cell(msg["subject"]),
            csv_cell(msg["consent_evidence"]),
            msg.get("attempted_at") or "",
            msg.get("replied_at") or "",
        ])
    return buffer.getvalue()


def export_sender_report_csv(sender=None, campaign_id=None, status=None, reply_status=None):
    """Export all campaign messages across campaigns with optional filters."""
    with closing(connect()) as db:
        rows = db.execute(
            "SELECT m.campaign_id, c.title AS campaign, m.email, m.status, COALESCE(m.reply_status,'') AS reply_status, "
            "COALESCE(a.email, ca.email, '') AS sender, m.subject, m.attempted_at, m.replied_at "
            "FROM campaign_message AS m "
            "JOIN campaign AS c ON c.id=m.campaign_id "
            "LEFT JOIN account AS a ON a.id=m.sender_id "
            "LEFT JOIN account AS ca ON ca.id=c.sender_id "
            "ORDER BY m.id DESC"
        ).fetchall()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["campaign", "email", "status", "reply_status", "sender", "subject", "attempted_at", "replied_at"])
    for row in rows:
        if sender and row["sender"].casefold() != sender.casefold():
            continue
        if campaign_id and str(row["campaign_id"]) != str(campaign_id):
            continue
        if status and row["status"] != status:
            continue
        if reply_status:
            if reply_status == "none" and row["reply_status"]:
                continue
            if reply_status != "none" and row["reply_status"] != reply_status:
                continue
        writer.writerow([
            csv_cell(row["campaign"]), csv_cell(row["email"]), csv_cell(row["status"]),
            csv_cell(row["reply_status"]), csv_cell(row["sender"]), csv_cell(row["subject"]),
            row["attempted_at"] or "", row["replied_at"] or "",
        ])
    return buffer.getvalue()


def live_dashboard():
    """Return aggregated live stats, sender breakdown, and recent messages across all campaigns."""
    with closing(connect()) as db:
        totals = db.execute(
            "SELECT "
            "COUNT(CASE WHEN status IN ('accepted','found_in_sent') THEN 1 END) AS sent, "
            "COUNT(CASE WHEN status IN ('queued','sending') THEN 1 END) AS queued, "
            "COUNT(CASE WHEN status IN ('draft','approved') THEN 1 END) AS ready, "
            "COUNT(CASE WHEN reply_status='replied' THEN 1 END) AS replied, "
            "COUNT(CASE WHEN reply_status='unsubscribed' THEN 1 END) AS unsubscribed, "
            "COUNT(CASE WHEN reply_status='bounced' THEN 1 END) AS bounced "
            "FROM campaign_message"
        ).fetchone()
        rows = db.execute(
            "SELECT m.id, m.campaign_id, c.title AS campaign_title, m.email, m.subject, m.status, "
            "COALESCE(m.reply_status,'') AS reply_status, "
            "COALESCE(a.email, ca.email, '') AS sender_email, m.attempted_at, m.replied_at "
            "FROM campaign_message AS m "
            "JOIN campaign AS c ON c.id=m.campaign_id "
            "LEFT JOIN account AS a ON a.id=m.sender_id "
            "LEFT JOIN account AS ca ON ca.id=c.sender_id "
            "ORDER BY m.id DESC LIMIT 500"
        ).fetchall()
    return {"summary": dict(totals), "messages": list(map(dict, rows))}


def unified_inbox(limit=12):
    """Fetch recent inbox messages across all connected Gmail accounts."""
    with closing(connect()) as db:
        accounts = db.execute("SELECT * FROM account WHERE credential IS NOT NULL ORDER BY id").fetchall()
    messages, errors = [], []
    for account in accounts:
        try:
            mailbox = mailbox_for(account)
            for item in mailbox.inbox(limit=limit):
                messages.append({**item, "account_id": account["id"], "account_email": account["email"]})
        except (OSError, ValueError, KeyError, HTTPError, URLError) as error:
            errors.append({"account": account["email"], "error": api_error(error)})
    return {"messages": messages, "errors": errors}


def reply_to_email(account_id, recipient, subject, body, thread_id="", in_reply_to=""):
    """Send a reply from a connected Gmail account inside an existing thread."""
    if type(account_id) is not int:
        raise ValueError("Choose a connected Gmail account.")
    recipient_email = gmail.getaddresses([str(recipient or "")])
    if len(recipient_email) != 1 or not recipient_email[0][1]:
        raise ValueError("Invalid recipient email address.")
    to_addr = email_address(recipient_email[0][1])
    subj = text_field(subject or "Re:", "a subject", 200)
    if not subj.lower().startswith("re:"):
        subj = "Re: " + subj
    text = text_field(body, "a reply message", 5000, multiline=True)
    with closing(connect()) as db:
        account = lookup(db, "account", account_id)
        mailbox = mailbox_for(account)
    sent_id, out_thread = mailbox.send(
        account["email"], to_addr, subj, text, message_id(account["email"]),
        thread_id=thread_id or None, in_reply_to=in_reply_to or "",
    )
    return {"id": sent_id, "thread_id": out_thread, "from": account["email"], "to": to_addr}


def campaign_thread(identifier, item_id):
    """Fetch Gmail thread messages for a sent campaign email."""
    if type(identifier) is not int or type(item_id) is not int:
        raise ValueError("Choose a sent campaign message.")
    with closing(connect()) as db:
        campaign = lookup(db, "campaign", identifier)
        msg = lookup(db, "campaign_message", item_id)
        if msg["campaign_id"] != identifier or not msg["thread_id"]:
            raise ValueError("This message has no Gmail thread yet.")
        acct_id = msg["sender_id"] or campaign["sender_id"]
        account = lookup(db, "account", acct_id)
        mailbox = mailbox_for(account)
    return {
        "account_id": account["id"],
        "account_email": account["email"],
        "recipient": msg["email"],
        "subject": msg["subject"],
        "thread_id": msg["thread_id"],
        "messages": mailbox.thread_messages(msg["thread_id"]),
    }


def reconcile(identifier, item_id, accepted):
    if type(accepted) is not bool or type(item_id) is not int or type(identifier) is not int:
        raise ValueError("Choose a message and confirm its Gmail Sent result.")
    if not SEND_LOCK.acquire(blocking=False):
        raise ValueError("Wait for the current batch to finish before resolving a message.")
    try:
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(
                "UPDATE campaign_message SET status=? WHERE id=? AND campaign_id=? AND "
                "(status='uncertain' OR (status='sending' AND attempted_at < unixepoch()-120))",
                ("found_in_sent" if accepted else "skipped", item_id, identifier),
            ).rowcount
            if not changed:
                raise ValueError("This message does not need send review yet. Wait two minutes for an interrupted send.")
            complete_if_finished(db, identifier)
        return campaign_detail(identifier)
    finally:
        SEND_LOCK.release()


def complete_if_finished(db, identifier):
    db.execute("UPDATE campaign SET status='complete' WHERE id=? AND NOT EXISTS "
               "(SELECT 1 FROM campaign_message WHERE campaign_id=? AND status IN "
               "('draft','approved','queued','sending','uncertain'))", (identifier, identifier))


def api_error(error):
    if isinstance(error, HTTPError):
        return f"Google returned HTTP {error.code}. Check Gmail API access or reconnect the account."
    if isinstance(error, URLError):
        return "Could not reach Google. Check your internet connection and try again."
    return str(error)
