"""Supabase PostgreSQL backend for Vercel serverless deployment."""

import base64
import csv
import hashlib
import io
import json
import os
import re
import time
import uuid
from contextlib import closing
from urllib.error import HTTPError, URLError

import psycopg
from cryptography.fernet import Fernet
from psycopg.rows import dict_row

from src import gemini_draft, gmail, outreach
from src.importer import COLUMNS, email_address, read_leads

PACE_SECONDS = 60


def _fernet():
    secret = os.environ.get("APP_ENCRYPTION_KEY", "")
    if len(secret) < 16:
        raise ValueError("Set APP_ENCRYPTION_KEY (at least 16 characters) in Vercel environment variables.")
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(payload):
    return _fernet().encrypt(json.dumps(payload).encode("utf-8")).decode("ascii")


def decrypt_secret(token):
    return json.loads(_fernet().decrypt(token.encode("ascii")).decode("utf-8"))


def connect():
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        raise ValueError("Set DATABASE_URL to your Supabase PostgreSQL connection string.")
    return psycopg.connect(url, row_factory=dict_row, connect_timeout=10)


def lookup(db, table, identifier):
    if table not in outreach.ALLOWED_TABLES:
        raise ValueError("Unsupported record type.")
    if type(identifier) is not int:
        raise ValueError("Choose a saved record.")
    row = db.execute(f"SELECT * FROM {table} WHERE id=%s", (identifier,)).fetchone()
    if row is None:
        raise ValueError("That record was not found.")
    return row


def mailbox_for(account):
    if not account["credential"]:
        raise ValueError("Connect this Gmail account to continue.")
    secret = decrypt_secret(account["credential"])
    mailbox = gmail.reconnect(secret)
    if mailbox.sender().casefold() != account["email"].casefold():
        raise ValueError("Google returned a different sending account. Reconnect the mailbox.")
    return mailbox


def state():
    with closing(connect()) as db:
        accounts = db.execute(
            "SELECT id,email,(credential IS NOT NULL) AS connected,test_status,test_recipient, "
            "COALESCE(settings.daily_limit,%s) AS daily_limit FROM account "
            "LEFT JOIN sender_delivery_settings AS settings ON settings.account_id=account.id ORDER BY id",
            (outreach.DAILY_LIMIT,),
        ).fetchall()
        campaigns = db.execute(
            "SELECT campaign.id,title,COALESCE(account.email,'Auto-rotate') AS sender,campaign.status, "
            "COUNT(campaign_message.id) AS recipients, "
            "COUNT(CASE WHEN campaign_message.status IN ('accepted','found_in_sent') THEN 1 END) AS accepted, "
            "COUNT(CASE WHEN campaign_message.status IN ('draft','approved') THEN 1 END) AS remaining, "
            "COUNT(CASE WHEN campaign_message.status IN ('queued','sending') THEN 1 END) AS queued, "
            "COUNT(CASE WHEN campaign_message.reply_status='replied' THEN 1 END) AS replied "
            "FROM campaign LEFT JOIN account ON account.id=campaign.sender_id "
            "LEFT JOIN campaign_message ON campaign.id=campaign_message.campaign_id "
            "GROUP BY campaign.id, account.email ORDER BY campaign.id DESC LIMIT 100"
        ).fetchall()
        suppressed = db.execute("SELECT email FROM suppressed ORDER BY created_at DESC,email").fetchall()
        sender_report = db.execute(
            "SELECT a.id,a.email,COALESCE(s.daily_limit,%s) AS daily_limit, "
            "COUNT(CASE WHEN m.status IN ('accepted','found_in_sent') THEN 1 END) AS sent, "
            "COUNT(CASE WHEN m.status IN ('queued','sending') THEN 1 END) AS queued, "
            "COUNT(CASE WHEN m.reply_status='replied' THEN 1 END) AS replied, "
            "COUNT(CASE WHEN m.reply_status='unsubscribed' THEN 1 END) AS unsubscribed, "
            "COUNT(CASE WHEN m.reply_status='bounced' THEN 1 END) AS bounced "
            "FROM account AS a "
            "LEFT JOIN sender_delivery_settings AS s ON s.account_id=a.id "
            "LEFT JOIN campaign_message AS m ON m.sender_id=a.id "
            "GROUP BY a.id, s.daily_limit ORDER BY a.id",
            (outreach.DAILY_LIMIT,),
        ).fetchall()
        return {
            "accounts": accounts,
            "campaigns": campaigns,
            "suppressed": [row["email"] for row in suppressed],
            "sender_report": sender_report,
            "limits": {
                "accounts": outreach.ACCOUNT_LIMIT,
                "campaign": outreach.CAMPAIGN_LIMIT,
                "daily": outreach.DAILY_LIMIT,
            },
        }


def save_oauth_account(client, token):
    mailbox = gmail.Gmail(token["access_token"])
    email = email_address(mailbox.sender()).lower()
    credential = encrypt_secret({**client, "refresh_token": token["refresh_token"]})
    with closing(connect()) as db, db.transaction():
        existing = db.execute("SELECT id,credential FROM account WHERE LOWER(email)=LOWER(%s)", (email,)).fetchone()
        active = db.execute("SELECT COUNT(*) AS count FROM account WHERE credential IS NOT NULL").fetchone()["count"]
        if active >= outreach.ACCOUNT_LIMIT and (existing is None or existing["credential"] is None):
            raise ValueError("Disconnect a mailbox before connecting more than five.")
        db.execute(
            "INSERT INTO account(email,credential) VALUES (%s,%s) "
            "ON CONFLICT(email) DO UPDATE SET credential=EXCLUDED.credential",
            (email, credential),
        )
    return {"email": email}


def disconnect(account_id):
    with closing(connect()) as db, db.transaction():
        account = lookup(db, "account", account_id)
        db.execute("UPDATE account SET credential=NULL, test_status='not_tested' WHERE id=%s", (account["id"],))
    return {"email": account["email"]}


def test_send(account_id, recipient, confirmed):
    if confirmed is not True or not isinstance(recipient, str):
        raise ValueError("Confirm that your test recipient has agreed to receive and reply.")
    recipient = email_address(recipient)
    with closing(connect()) as db:
        account = lookup(db, "account", account_id)
        if account["email"].casefold() == recipient.casefold():
            raise ValueError("Choose a separate mailbox you can reply from.")
        mailbox = mailbox_for(account)
        with db.transaction():
            changed = db.execute(
                "UPDATE account SET test_status='sending',test_recipient=%s "
                "WHERE id=%s AND credential IS NOT NULL AND test_status='not_tested'",
                (recipient, account_id),
            ).rowcount
            if not changed:
                raise ValueError("This account already has a test attempt. Check the test result.")
        try:
            sent, thread = mailbox.send(
                account["email"], recipient, "Agency Mail setup test",
                "This is the internal email setup test we agreed to. Please reply to this email to confirm receipt.",
                outreach.message_id(account["email"]),
            )
            with db.transaction():
                db.execute(
                    "UPDATE account SET test_status='accepted',test_provider_id=%s,test_thread_id=%s "
                    "WHERE id=%s AND test_status='sending'",
                    (sent, thread, account_id),
                )
        except (OSError, ValueError, KeyError, psycopg.Error) as error:
            with db.transaction():
                db.execute(
                    "UPDATE account SET test_status='uncertain' WHERE id=%s AND test_status='sending'",
                    (account_id,),
                )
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
            with db.transaction():
                db.execute(
                    "UPDATE account SET test_status='verified' WHERE id=%s AND test_provider_id=%s "
                    "AND test_status='accepted'",
                    (account_id, account["test_provider_id"]),
                )
    return {"status": "verified" if reply else "waiting"}


def create_campaign(filename, form):
    if form.get("permission_confirmed") is not True:
        raise ValueError("Confirm these contacts agreed to receive your marketing emails.")
    title = outreach.text_field(form.get("title"), "a campaign name", 100)
    subject = outreach.text_field(form.get("subject"), "a subject", 140)
    body = outreach.text_field(form.get("body"), "a message", 4000, multiline=True)
    business = outreach.text_field(form.get("business"), "a sender or business name", 150)
    address = outreach.text_field(form.get("address"), "a valid business postal address", 300)
    raw_sig = form.get("signature") or ""
    signature = outreach.text_field(raw_sig, "a signature", 1000, multiline=True) if isinstance(raw_sig, str) and raw_sig.strip() else ""
    use_html = form.get("use_html") is True
    use_ai = form.get("use_ai") is True
    gemini_key = (form.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY", "")).strip() if use_ai else ""
    if use_ai and not gemini_key:
        raise ValueError("Enter your Gemini API key (or set GEMINI_API_KEY) to use AI personalization.")
    try:
        records, errors = read_leads(filename, (*COLUMNS, "consent", "consent_source"), ("personal_note",))
    except ValueError as err:
        if "Required columns:" not in str(err):
            raise
        records, errors = read_leads(filename, COLUMNS, ("personal_note",))
        records = [(email, name, company, "opt_in", "Confirmed by sender in dashboard", note)
                   for email, name, company, note in records]
    if len(records) > outreach.CAMPAIGN_LIMIT:
        raise ValueError(f"Prepare up to {outreach.CAMPAIGN_LIMIT} valid contact rows per campaign.")
    sig_block = f"\n\n{signature}" if signature else ""
    footer = f"{sig_block}\n\n{business}\n{address}\n\n{outreach.UNSUBSCRIBE}"
    if any(tag not in {"first_name", "company", "email", "personal_note"}
           for tag in re.findall(r"\{\{(.*?)\}\}", subject + "\n" + body)):
        raise ValueError("Use {{first_name}}, {{company}}, {{email}} or {{personal_note}} as personalization fields.")
    account_choice = form.get("account_id")
    rotate = account_choice in (None, "", "rotate", 0)
    with closing(connect()) as db, db.transaction():
        if rotate:
            connected_accounts = db.execute("SELECT id,email FROM account WHERE credential IS NOT NULL").fetchall()
            if not connected_accounts:
                raise ValueError("Connect a Gmail sender first.")
            sender_id = None
            sender_emails = {row["email"].casefold() for row in connected_accounts}
        else:
            sender = lookup(db, "account", account_choice)
            if not sender["credential"]:
                raise ValueError("Connect a Gmail sender first.")
            sender_id = sender["id"]
            sender_emails = {sender["email"].casefold()}
        suppressed = {row["email"].casefold() for row in db.execute("SELECT email FROM suppressed").fetchall()}
        messages, seen = [], set()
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
                    return re.sub(r"\{\{(first_name|company|email|personal_note)\}\}", lambda m: fields[m[1]], template)
                rendered_subject = outreach.apply_spintax(render(subject))
                rendered_body = outreach.apply_spintax(render(body))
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
                html_content = outreach.render_html_email(rendered_body, business, address, signature) if use_html else None
                messages.append((email.lower(), outreach.text_field(rendered_subject, "the personalized subject", 200),
                                 rendered_body + footer, html_content, source))
        if not messages:
            raise ValueError("No eligible recipients. Each recipient needs opt_in and a consent_source, "
                             "and must be outside the suppression list.")
        identifier = db.execute(
            "INSERT INTO campaign(title,sender_id) VALUES (%s,%s) RETURNING id",
            (title, sender_id),
        ).fetchone()["id"]
        with db.cursor() as cur:
            cur.executemany(
                "INSERT INTO campaign_message(campaign_id,email,subject,body,html_body,consent_evidence) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                [(identifier, *msg) for msg in messages],
            )
    return {"id": identifier, "prepared": len(messages), "skipped": skipped, "invalid": len(errors), "ai": ai_stats}


def campaign_detail(identifier):
    with closing(connect()) as db:
        campaign = lookup(db, "campaign", identifier)
        rotate = campaign["sender_id"] is None
        if rotate:
            accounts = db.execute(
                "SELECT account.id,(account.credential IS NOT NULL) AS connected,"
                "(account.test_status='verified') AS verified, "
                "COALESCE(settings.daily_limit,%s) AS daily_limit FROM account "
                "LEFT JOIN sender_delivery_settings AS settings ON settings.account_id=account.id "
                "WHERE account.credential IS NOT NULL", (outreach.DAILY_LIMIT,),
            ).fetchall()
            verified_accounts = [row for row in accounts if row["verified"]]
            sender_label = f"Auto-rotate ({len(verified_accounts)} verified)"
            connected = len(accounts) > 0
            verified = len(verified_accounts) > 0
            daily_limit = sum(row["daily_limit"] for row in verified_accounts) or outreach.DAILY_LIMIT
        else:
            sender = lookup(db, "account", campaign["sender_id"])
            limit = db.execute("SELECT daily_limit FROM sender_delivery_settings WHERE account_id=%s",
                               (sender["id"],)).fetchone()
            sender_label = sender["email"]
            connected = bool(sender["credential"])
            verified = sender["test_status"] == "verified"
            daily_limit = limit["daily_limit"] if limit else outreach.DAILY_LIMIT
        rows = db.execute(
            "SELECT m.id,m.email,m.subject,m.body,m.html_body,m.consent_evidence,m.status,"
            "m.attempted_at,m.reply_status,m.replied_at,a.email AS sender_email "
            "FROM campaign_message AS m LEFT JOIN account AS a ON a.id=m.sender_id "
            "WHERE m.campaign_id=%s ORDER BY m.id", (identifier,),
        ).fetchall()
        messages = []
        for message in rows:
            body, footer = outreach.editable_parts(message["body"])
            messages.append({**message, "editable_body": body, "footer": footer, "is_html": bool(message["html_body"])})
        reason = db.execute("SELECT message FROM campaign_delivery_notice WHERE campaign_id=%s",
                            (identifier,)).fetchone()
        return {**campaign, "sender": sender_label, "rotate": rotate,
                "connected": connected, "verified": verified, "messages": messages,
                "daily_limit": daily_limit, "notice": reason["message"] if reason else None}


def edit_message(identifier, item_id, subject, text):
    if type(identifier) is not int or type(item_id) is not int:
        raise ValueError("Choose a draft to edit.")
    subject = outreach.text_field(subject, "a subject", 200)
    text = outreach.text_field(text, "a message", 5000, multiline=True)
    with closing(connect()) as db, db.transaction():
        message = lookup(db, "campaign_message", item_id)
        if message["campaign_id"] != identifier or message["status"] not in ("draft", "approved"):
            raise ValueError("Only an unqueued draft can be edited.")
        _, footer = outreach.editable_parts(message["body"])
        if not footer:
            raise ValueError("This draft has no sender footer. Prepare it again.")
        html_content = None
        if message["html_body"]:
            footer_lines = [line for line in footer.strip().splitlines() if line.strip() and line.strip() != outreach.UNSUBSCRIBE]
            business = footer_lines[0] if footer_lines else ""
            address = footer_lines[1] if len(footer_lines) > 1 else ""
            html_content = outreach.render_html_email(text, business, address)
        db.execute("UPDATE campaign_message SET subject=%s,body=%s,html_body=%s WHERE id=%s",
                   (subject, text + footer, html_content, item_id))
    return campaign_detail(identifier)


def approve_campaign(identifier):
    with closing(connect()) as db, db.transaction():
        if not db.execute("UPDATE campaign SET status='approved' WHERE id=%s AND status='draft'",
                          (identifier,)).rowcount:
            raise ValueError("Only a draft campaign can be approved.")
        db.execute("UPDATE campaign_message SET status='approved' WHERE campaign_id=%s AND status='draft'",
                   (identifier,))
    return campaign_detail(identifier)


def complete_if_finished(db, identifier):
    db.execute(
        "UPDATE campaign SET status='complete' WHERE id=%s AND NOT EXISTS "
        "(SELECT 1 FROM campaign_message WHERE campaign_id=%s AND status IN "
        "('draft','approved','queued','sending','uncertain'))",
        (identifier, identifier),
    )


def suppress_in_db(db, email):
    email = email.lower()
    db.execute("INSERT INTO suppressed(email) VALUES (%s) ON CONFLICT DO NOTHING", (email,))
    impacted = db.execute(
        "SELECT DISTINCT campaign_id FROM campaign_message WHERE LOWER(email)=LOWER(%s) "
        "AND status IN ('draft','approved','queued')", (email,),
    ).fetchall()
    db.execute(
        "UPDATE campaign_message SET status='suppressed' WHERE LOWER(email)=LOWER(%s) "
        "AND status IN ('draft','approved','queued')", (email,),
    )
    for row in impacted:
        complete_if_finished(db, row["campaign_id"])


def suppress(value):
    if not isinstance(value, str):
        raise ValueError("Enter the email address to suppress.")
    email = email_address(value).lower()
    with closing(connect()) as db, db.transaction():
        suppress_in_db(db, email)
    return {"email": email}


def reconcile(identifier, item_id, accepted):
    if type(accepted) is not bool or type(item_id) is not int or type(identifier) is not int:
        raise ValueError("Choose a message and confirm its Gmail Sent result.")
    now = int(time.time())
    with closing(connect()) as db, db.transaction():
        changed = db.execute(
            "UPDATE campaign_message SET status=%s WHERE id=%s AND campaign_id=%s AND "
            "(status='uncertain' OR (status='sending' AND attempted_at < %s))",
            ("found_in_sent" if accepted else "skipped", item_id, identifier, now - 120),
        ).rowcount
        if not changed:
            raise ValueError("This message does not need send review yet. Wait two minutes for an interrupted send.")
        complete_if_finished(db, identifier)
    return campaign_detail(identifier)


def set_limit(account_id, daily_limit):
    if type(daily_limit) is not int or not 1 <= daily_limit <= outreach.DAILY_LIMIT:
        raise ValueError(f"Set a daily limit from 1 to {outreach.DAILY_LIMIT}.")
    with closing(connect()) as db, db.transaction():
        lookup(db, "account", account_id)
        db.execute(
            "INSERT INTO sender_delivery_settings(account_id,daily_limit) VALUES (%s,%s) "
            "ON CONFLICT(account_id) DO UPDATE SET daily_limit=EXCLUDED.daily_limit",
            (account_id, daily_limit),
        )
    return {"daily_limit": daily_limit}


def queue(identifier, mode, count, item_id, confirmed, request_id):
    if confirmed is not True:
        raise ValueError("Confirm permission and opt-outs before authorizing these sends.")
    if mode not in ("one", "batch", "all"):
        raise ValueError("Choose one message, a batch, or all messages.")
    if mode == "batch" and (type(count) is not int or not 1 <= count <= outreach.CAMPAIGN_LIMIT):
        raise ValueError(f"Enter a batch size from 1 to {outreach.CAMPAIGN_LIMIT}.")
    if mode == "one" and type(item_id) is not int:
        raise ValueError("Select a message from the preview list first.")
    try:
        request_id = str(uuid.UUID(request_id))
    except (ValueError, TypeError, AttributeError) as error:
        raise ValueError("Reload the dashboard before queueing this campaign.") from error

    with closing(connect()) as db, db.transaction():
        receipt = db.execute("SELECT campaign_id,queued FROM queue_request WHERE request_id=%s",
                             (request_id,)).fetchone()
        if receipt:
            if receipt["campaign_id"] != identifier:
                raise ValueError("This send request belongs to a different campaign.")
            return {"queued": receipt["queued"]}
        campaign = lookup(db, "campaign", identifier)
        if campaign["status"] not in ("draft", "approved"):
            raise ValueError("Resume the paused campaign before adding messages to the queue.")
        if campaign["sender_id"] is None:
            if not db.execute("SELECT 1 FROM account WHERE credential IS NOT NULL AND test_status='verified' LIMIT 1").fetchone():
                raise ValueError("Connect Gmail and verify an internal test reply for at least one sender first.")
        else:
            account = lookup(db, "account", campaign["sender_id"])
            if not account["credential"] or account["test_status"] != "verified":
                raise ValueError("Connect Gmail and verify an internal test reply for this sender first.")

        max_count = 1 if mode == "one" else count if mode == "batch" else outreach.CAMPAIGN_LIMIT
        candidates = db.execute(
            "SELECT id FROM campaign_message AS m WHERE campaign_id=%s "
            "AND status IN ('draft','approved') AND (%s IS NULL OR id=%s) "
            "AND NOT EXISTS(SELECT 1 FROM suppressed WHERE LOWER(suppressed.email)=LOWER(m.email)) "
            "ORDER BY id LIMIT %s",
            (identifier, item_id if mode == "one" else None, item_id, max_count),
        ).fetchall()
        if not candidates:
            raise ValueError("No eligible unqueued messages match this choice.")
        with db.cursor() as cur:
            cur.executemany("UPDATE campaign_message SET status='queued' WHERE id=%s",
                            [(row["id"],) for row in candidates])
        db.execute("UPDATE campaign SET status='approved' WHERE id=%s", (identifier,))
        db.execute("INSERT INTO queue_request VALUES (%s,%s,%s)", (request_id, identifier, len(candidates)))
        return {"queued": len(candidates)}


def pause_or_resume(identifier, resume):
    if type(resume) is not bool:
        raise ValueError("Choose whether to pause or resume the queue.")
    with closing(connect()) as db, db.transaction():
        campaign = lookup(db, "campaign", identifier)
        expected = "paused" if resume else "approved"
        if campaign["status"] != expected:
            raise ValueError("This campaign is not in a state that can be changed.")
        if resume:
            if campaign["sender_id"] is None:
                if not db.execute("SELECT 1 FROM account WHERE credential IS NOT NULL AND test_status='verified' LIMIT 1").fetchone():
                    raise ValueError("Verify at least one Gmail sender before resuming.")
                if db.execute("SELECT 1 FROM campaign_message WHERE campaign_id=%s AND status IN ('sending','uncertain')",
                              (identifier,)).fetchone():
                    raise ValueError("Resolve the interrupted message before resuming.")
            else:
                sender = lookup(db, "account", campaign["sender_id"])
                if not sender["credential"] or sender["test_status"] != "verified":
                    raise ValueError("Verify the Gmail sender before resuming.")
                if db.execute(
                    "SELECT 1 FROM campaign_message JOIN campaign ON campaign.id=campaign_id "
                    "WHERE COALESCE(campaign_message.sender_id,campaign.sender_id)=%s "
                    "AND campaign_message.status IN ('sending','uncertain')", (sender["id"],)
                ).fetchone():
                    raise ValueError("Resolve the sender's interrupted message before resuming.")
            db.execute("DELETE FROM campaign_delivery_notice WHERE campaign_id=%s", (identifier,))
        db.execute("UPDATE campaign SET status=%s WHERE id=%s", ("approved" if resume else "paused", identifier))
    return campaign_detail(identifier)


def pause_for_review(db, identifier, reason):
    db.execute("UPDATE campaign SET status='paused' WHERE id=%s AND status='approved'", (identifier,))
    db.execute(
        "INSERT INTO campaign_delivery_notice VALUES (%s,%s) "
        "ON CONFLICT(campaign_id) DO UPDATE SET message=EXCLUDED.message",
        (identifier, reason),
    )


def dispatch_next():
    """Claim and send at most one ready message using FOR UPDATE SKIP LOCKED."""
    now = int(time.time())
    ready_sql = """
    SELECT m.id, m.campaign_id, a.id AS sender_id
    FROM campaign_message AS m
    JOIN campaign AS c ON c.id=m.campaign_id
    JOIN account AS a ON (c.sender_id=a.id OR c.sender_id IS NULL)
    LEFT JOIN sender_delivery_settings AS settings ON settings.account_id=a.id
    WHERE m.status='queued' AND c.status='approved'
      AND a.credential IS NOT NULL AND a.test_status='verified'
      AND NOT EXISTS (SELECT 1 FROM suppressed WHERE LOWER(email)=LOWER(m.email))
      AND NOT EXISTS (
        SELECT 1 FROM campaign_message AS previous
        JOIN campaign AS owner ON owner.id=previous.campaign_id
        WHERE COALESCE(previous.sender_id, owner.sender_id)=a.id AND
          (previous.status IN ('sending','uncertain') OR previous.attempted_at > %s)
      )
      AND (
        SELECT COUNT(*) FROM campaign_message AS previous
        JOIN campaign AS owner ON owner.id=previous.campaign_id
        WHERE COALESCE(previous.sender_id, owner.sender_id)=a.id AND previous.attempted_at > %s
      ) < COALESCE(settings.daily_limit,%s)
    ORDER BY COALESCE((
      SELECT MAX(p.attempted_at) FROM campaign_message AS p
      JOIN campaign AS o ON o.id=p.campaign_id
      WHERE COALESCE(p.sender_id, o.sender_id)=a.id
    ), 0) ASC, m.id ASC
    LIMIT 1
    FOR UPDATE OF m SKIP LOCKED
    """
    with closing(connect()) as db:
        with db.transaction():
            candidate = db.execute(ready_sql, (now - PACE_SECONDS, now - 86400, outreach.DAILY_LIMIT)).fetchone()
            if not candidate:
                return False
            identifier = candidate["campaign_id"]
            account = lookup(db, "account", candidate["sender_id"])
            item = lookup(db, "campaign_message", candidate["id"])
            header = outreach.message_id(account["email"])
            db.execute(
                "UPDATE campaign_message SET status='sending',attempted_at=%s,message_id=%s,sender_id=%s WHERE id=%s",
                (now, header, account["id"], item["id"]),
            )
        try:
            mailbox = mailbox_for(account)
        except (OSError, ValueError, KeyError, TypeError) as error:
            with db.transaction():
                db.execute("UPDATE campaign_message SET status='queued',attempted_at=NULL WHERE id=%s AND status='sending'",
                           (item["id"],))
                pause_for_review(db, identifier, outreach.api_error(error))
            return True

        try:
            kwargs = {"html_body": item["html_body"]} if item["html_body"] else {}
            sent, thread = mailbox.send(account["email"], item["email"], item["subject"], item["body"], header, **kwargs)
            with db.transaction():
                db.execute(
                    "UPDATE campaign_message SET status='accepted',provider_id=%s,thread_id=%s WHERE id=%s",
                    (sent, thread, item["id"]),
                )
                complete_if_finished(db, identifier)
        except (OSError, ValueError, KeyError, TypeError, psycopg.Error) as error:
            with db.transaction():
                db.execute(
                    "UPDATE campaign_message SET status='uncertain' WHERE id=%s AND status='sending'",
                    (item["id"],),
                )
                reason = f"HTTP {error.code}" if isinstance(error, HTTPError) else "connection or local error"
                pause_for_review(db, identifier, f"Gmail send was not confirmed ({reason}). Check Gmail Sent.")
        return True


def sync_campaign_replies(identifier):
    if type(identifier) is not int:
        raise ValueError("Choose a saved campaign.")
    now = int(time.time())
    with closing(connect()) as db:
        lookup(db, "campaign", identifier)
        rows = db.execute(
            "SELECT m.id,m.email,m.provider_id,m.thread_id,COALESCE(m.sender_id,c.sender_id) AS acct_id "
            "FROM campaign_message AS m JOIN campaign AS c ON c.id=m.campaign_id "
            "WHERE m.campaign_id=%s AND m.status IN ('accepted','found_in_sent') "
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
                mailboxes[acct_id] = None if not account["credential"] else mailbox_for(account)
            mailbox = mailboxes[acct_id]
            if mailbox is None:
                continue
            counts["checked"] += 1
            event = mailbox.thread_events(row["thread_id"], row["provider_id"], row["email"])
            if event in ("replied", "unsubscribed", "bounced"):
                counts[event] += 1
                with db.transaction():
                    db.execute(
                        "UPDATE campaign_message SET reply_status=%s,replied_at=%s WHERE id=%s",
                        (event, now, row["id"]),
                    )
                    if event in ("unsubscribed", "bounced"):
                        suppress_in_db(db, row["email"])
        return {**counts, "campaign": campaign_detail(identifier)}


def sync_background():
    now = int(time.time())
    checked = 0
    with closing(connect()) as db:
        campaign_ids = [
            row["campaign_id"] for row in db.execute(
                "SELECT DISTINCT campaign_id FROM campaign_message "
                "WHERE status IN ('accepted','found_in_sent') "
                "AND thread_id IS NOT NULL AND provider_id IS NOT NULL AND reply_status IS NULL "
                "AND attempted_at > %s ORDER BY campaign_id DESC LIMIT 5",
                (now - 1209600,),
            ).fetchall()
        ]
    for cid in campaign_ids:
        try:
            checked += sync_campaign_replies(cid)["checked"]
        except (OSError, ValueError, KeyError, TypeError, psycopg.Error, HTTPError, URLError):
            pass
    return checked


def export_campaign_csv(identifier, sender=None, status=None, reply_status=None):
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
            outreach.csv_cell(msg["email"]), outreach.csv_cell(msg["status"]),
            outreach.csv_cell(msg.get("reply_status") or ""),
            outreach.csv_cell(msg_sender), outreach.csv_cell(msg["subject"]),
            outreach.csv_cell(msg["consent_evidence"]),
            msg.get("attempted_at") or "", msg.get("replied_at") or "",
        ])
    return buffer.getvalue()


def export_sender_report_csv(sender=None, campaign_id=None, status=None, reply_status=None):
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
            outreach.csv_cell(row["campaign"]), outreach.csv_cell(row["email"]),
            outreach.csv_cell(row["status"]), outreach.csv_cell(row["reply_status"]),
            outreach.csv_cell(row["sender"]), outreach.csv_cell(row["subject"]),
            row["attempted_at"] or "", row["replied_at"] or "",
        ])
    return buffer.getvalue()


def live_dashboard():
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
    return {"summary": totals, "messages": rows}


def unified_inbox(limit=12):
    with closing(connect()) as db:
        accounts = db.execute("SELECT * FROM account WHERE credential IS NOT NULL ORDER BY id").fetchall()
    messages, errors = [], []
    for account in accounts:
        try:
            mailbox = mailbox_for(account)
            for item in mailbox.inbox(limit=limit):
                messages.append({**item, "account_id": account["id"], "account_email": account["email"]})
        except (OSError, ValueError, KeyError, HTTPError, URLError) as error:
            errors.append({"account": account["email"], "error": outreach.api_error(error)})
    return {"messages": messages, "errors": errors}


def reply_to_email(account_id, recipient, subject, body, thread_id="", in_reply_to=""):
    if type(account_id) is not int:
        raise ValueError("Choose a connected Gmail account.")
    recipient_email = gmail.getaddresses([str(recipient or "")])
    if len(recipient_email) != 1 or not recipient_email[0][1]:
        raise ValueError("Invalid recipient email address.")
    to_addr = email_address(recipient_email[0][1])
    subj = outreach.text_field(subject or "Re:", "a subject", 200)
    if not subj.lower().startswith("re:"):
        subj = "Re: " + subj
    text = outreach.text_field(body, "a reply message", 5000, multiline=True)
    with closing(connect()) as db:
        account = lookup(db, "account", account_id)
        mailbox = mailbox_for(account)
    sent_id, out_thread = mailbox.send(
        account["email"], to_addr, subj, text, outreach.message_id(account["email"]),
        thread_id=thread_id or None, in_reply_to=in_reply_to or "",
    )
    return {"id": sent_id, "thread_id": out_thread, "from": account["email"], "to": to_addr}


def campaign_thread(identifier, item_id):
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
