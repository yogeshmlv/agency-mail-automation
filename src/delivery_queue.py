"""Persistent campaign queue. One verified sender per campaign."""

import sqlite3
import time
import uuid
from contextlib import closing
from urllib.error import HTTPError, URLError

from . import outreach

PACE_SECONDS = 60
SYNC_INTERVAL = 120

READY = """
SELECT m.id, m.campaign_id, a.id AS sender_id
FROM campaign_message AS m
JOIN campaign AS c ON c.id=m.campaign_id
JOIN account AS a ON (c.sender_id=a.id OR c.sender_id IS NULL)
LEFT JOIN sender_delivery_settings AS settings ON settings.account_id=a.id
WHERE m.status='queued' AND c.status='approved'
  AND a.credential IS NOT NULL AND a.test_status='verified'
  AND NOT EXISTS (SELECT 1 FROM suppressed WHERE email=m.email)
  AND NOT EXISTS (
    SELECT 1 FROM campaign_message AS previous
    JOIN campaign AS owner ON owner.id=previous.campaign_id
    WHERE COALESCE(previous.sender_id, owner.sender_id)=a.id AND
      (previous.status IN ('sending','uncertain') OR previous.attempted_at > unixepoch()-?)
  )
  AND (
    SELECT COUNT(*) FROM campaign_message AS previous
    JOIN campaign AS owner ON owner.id=previous.campaign_id
    WHERE COALESCE(previous.sender_id, owner.sender_id)=a.id AND previous.attempted_at > unixepoch()-86400
  ) < COALESCE(settings.daily_limit,?)
"""

READY_ORDER = """
ORDER BY COALESCE((
  SELECT MAX(p.attempted_at) FROM campaign_message AS p
  JOIN campaign AS o ON o.id=p.campaign_id
  WHERE COALESCE(p.sender_id, o.sender_id)=a.id
), 0) ASC, m.id ASC LIMIT 1
"""


def set_limit(account_id, daily_limit):
    if type(daily_limit) is not int or not 1 <= daily_limit <= outreach.DAILY_LIMIT:
        raise ValueError(f"Set a daily limit from 1 to {outreach.DAILY_LIMIT}.")
    with closing(outreach.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        outreach.lookup(db, "account", account_id)
        db.execute("INSERT INTO sender_delivery_settings(account_id,daily_limit) VALUES (?,?) "
                   "ON CONFLICT(account_id) DO UPDATE SET daily_limit=excluded.daily_limit",
                   (account_id, daily_limit))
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

    with closing(outreach.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        receipt = db.execute("SELECT campaign_id,queued FROM queue_request WHERE request_id=?",
                             (request_id,)).fetchone()
        if receipt:
            if receipt["campaign_id"] != identifier:
                raise ValueError("This send request belongs to a different campaign.")
            return {"queued": receipt["queued"]}
        campaign = outreach.lookup(db, "campaign", identifier)
        if campaign["status"] not in ("draft", "approved"):
            raise ValueError("Resume the paused campaign before adding messages to the queue.")
        if campaign["sender_id"] is None:
            verified = db.execute(
                "SELECT 1 FROM account WHERE credential IS NOT NULL AND test_status='verified' LIMIT 1"
            ).fetchone()
            if not verified:
                raise ValueError("Connect Gmail and verify an internal test reply for at least one sender first.")
        else:
            account = outreach.lookup(db, "account", campaign["sender_id"])
            if not account["credential"] or account["test_status"] != "verified":
                raise ValueError("Connect Gmail and verify an internal test reply for this sender first.")

        max_count = 1 if mode == "one" else count if mode == "batch" else outreach.CAMPAIGN_LIMIT
        candidates = db.execute(
            "SELECT id FROM campaign_message AS m WHERE campaign_id=? "
            "AND status IN ('draft','approved') AND (? IS NULL OR id=?) "
            "AND NOT EXISTS(SELECT 1 FROM suppressed WHERE suppressed.email=m.email) ORDER BY id LIMIT ?",
            (identifier, item_id if mode == "one" else None, item_id, max_count),
        ).fetchall()
        if not candidates:
            raise ValueError("No eligible unqueued messages match this choice.")
        db.executemany("UPDATE campaign_message SET status='queued' WHERE id=?",
                       ((row["id"],) for row in candidates))
        db.execute("UPDATE campaign SET status='approved' WHERE id=?", (identifier,))
        db.execute("INSERT INTO queue_request VALUES (?,?,?)", (request_id, identifier, len(candidates)))
        return {"queued": len(candidates)}


def pause_or_resume(identifier, resume):
    if type(resume) is not bool:
        raise ValueError("Choose whether to pause or resume the queue.")
    with closing(outreach.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        campaign = outreach.lookup(db, "campaign", identifier)
        expected = "paused" if resume else "approved"
        if campaign["status"] != expected:
            raise ValueError("This campaign is not in a state that can be changed.")
        if resume:
            if campaign["sender_id"] is None:
                if not db.execute(
                    "SELECT 1 FROM account WHERE credential IS NOT NULL AND test_status='verified' LIMIT 1"
                ).fetchone():
                    raise ValueError("Verify at least one Gmail sender before resuming.")
                if db.execute(
                    "SELECT 1 FROM campaign_message WHERE campaign_id=? AND status IN ('sending','uncertain')",
                    (identifier,),
                ).fetchone():
                    raise ValueError("Resolve the interrupted message before resuming.")
            else:
                sender = outreach.lookup(db, "account", campaign["sender_id"])
                if not sender["credential"] or sender["test_status"] != "verified":
                    raise ValueError("Verify the Gmail sender before resuming.")
                if db.execute("SELECT 1 FROM campaign_message JOIN campaign ON campaign.id=campaign_id "
                              "WHERE COALESCE(campaign_message.sender_id,campaign.sender_id)=? "
                              "AND campaign_message.status IN ('sending','uncertain')",
                              (sender["id"],)).fetchone():
                    raise ValueError("Resolve the sender's interrupted message before resuming.")
            db.execute("DELETE FROM campaign_delivery_notice WHERE campaign_id=?", (identifier,))
        db.execute("UPDATE campaign SET status=? WHERE id=?", ("approved" if resume else "paused", identifier))
    return outreach.campaign_detail(identifier)


def pause_for_review(db, identifier, reason):
    db.execute("UPDATE campaign SET status='paused' WHERE id=? AND status='approved'", (identifier,))
    db.execute("INSERT INTO campaign_delivery_notice VALUES (?,?) "
               "ON CONFLICT(campaign_id) DO UPDATE SET message=excluded.message", (identifier, reason))


def dispatch_next():
    """Send at most one available message. A reservation survives crashes."""
    if not outreach.DB.is_file() or not outreach.SEND_LOCK.acquire(blocking=False):
        return False
    try:
        return dispatch_locked()
    finally:
        outreach.SEND_LOCK.release()


def dispatch_locked():
    with closing(outreach.connect()) as db:
        candidate = db.execute(READY + READY_ORDER,
                               (PACE_SECONDS, outreach.DAILY_LIMIT)).fetchone()
        if not candidate:
            return False
        identifier = candidate["campaign_id"]
        account = outreach.lookup(db, "account", candidate["sender_id"])
        try:
            mailbox = outreach.mailbox_for(account)
        except (OSError, ValueError, KeyError, TypeError) as error:
            with db:
                pause_for_review(db, identifier, outreach.api_error(error))
            return True

        with db:
            db.execute("BEGIN IMMEDIATE")
            ready = db.execute(READY + " AND m.id=? AND a.id=?",
                               (PACE_SECONDS, outreach.DAILY_LIMIT, candidate["id"], account["id"])).fetchone()
            current_account = outreach.lookup(db, "account", account["id"])
            if not ready or current_account["credential"] != account["credential"]:
                return False
            item = outreach.lookup(db, "campaign_message", ready["id"])
            header = outreach.message_id(account["email"])
            db.execute("UPDATE campaign_message SET status='sending',attempted_at=unixepoch(),message_id=?,sender_id=? "
                       "WHERE id=?", (header, account["id"], item["id"]))

        try:
            kwargs = {"html_body": item["html_body"]} if item["html_body"] else {}
            sent, thread = mailbox.send(account["email"], item["email"], item["subject"], item["body"], header, **kwargs)
            with db:
                db.execute("UPDATE campaign_message SET status='accepted',provider_id=?,thread_id=? "
                           "WHERE id=?", (sent, thread, item["id"]))
                outreach.complete_if_finished(db, identifier)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
            with db:
                db.execute("UPDATE campaign_message SET status='uncertain' WHERE id=? AND status='sending'",
                           (item["id"],))
                reason = f"HTTP {error.code}" if isinstance(error, HTTPError) else "connection or local error"
                pause_for_review(db, identifier, f"Gmail send was not confirmed ({reason}). Check Gmail Sent.")
        return True


def sync_background():
    """Check recent sent campaign threads in the background for replies, bounces, and opt-outs."""
    if not outreach.DB.is_file():
        return 0
    checked = 0
    with closing(outreach.connect()) as db:
        campaign_ids = [
            row[0] for row in db.execute(
                "SELECT DISTINCT campaign_id FROM campaign_message "
                "WHERE status IN ('accepted','found_in_sent') "
                "AND thread_id IS NOT NULL AND provider_id IS NOT NULL AND reply_status IS NULL "
                "AND attempted_at > unixepoch()-1209600 ORDER BY campaign_id DESC LIMIT 10"
            )
        ]
    for cid in campaign_ids:
        try:
            checked += outreach.sync_campaign_replies(cid)["checked"]
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, HTTPError, URLError):
            pass
    with closing(outreach.connect()) as db:
        sheet_ids = [
            row[0] for row in db.execute(
                "SELECT campaign_id FROM campaign_sheet_source ORDER BY campaign_id DESC LIMIT 10"
            )
        ]
    for cid in sheet_ids:
        try:
            outreach.sync_campaign_sheet(cid)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, HTTPError, URLError):
            pass
    return checked


def run(stop):
    last_sync = 0.0
    while not stop.is_set():
        try:
            dispatch_next()
        except sqlite3.Error as error:
            print(f"Campaign queue could not access its database ({type(error).__name__}).", flush=True)
        now = time.monotonic()
        if now - last_sync >= SYNC_INTERVAL:
            last_sync = now
            sync_background()
        stop.wait(4)
