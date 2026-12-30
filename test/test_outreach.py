import json
import os
import tempfile
import unittest
import uuid
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from src import delivery_queue, outreach, win_credentials
from src.importer import NS


class OutreachTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(outreach, "DB", directory / "accounts.sqlite"))
        self.addCleanup(self.assert_no_open_batch)
        self.source = directory / "contacts.csv"
        self.form = {
            "title": "Example contacts", "business": "Example Studio", "address": "Example postal address",
            "account_id": 1, "subject": "A message for {{company}}",
            "body": "Hi {{first_name}},\n\n{{personal_note}}", "permission_confirmed": True,
        }

    def assert_no_open_batch(self):
        self.assertFalse(outreach.SEND_LOCK.locked())

    def create_sender(self, status="verified"):
        with closing(outreach.connect()) as db, db:
            db.execute("INSERT INTO account(email,credential,test_status) VALUES (?,?,?)",
                       ("sender@example.com", b"test-only", status))

    def source_rows(self, *rows):
        self.source.write_text("email,first_name,company,consent,consent_source,personal_note\n"
                               + "\n".join(rows) + "\n", encoding="utf-8")

    def make_campaign(self, count=2):
        self.source_rows(*(f"person{i}@example.com,Sam,Example Studio,opt_in,signup 2026-10-01," for i in range(count)))
        return outreach.create_campaign(self.source, self.form)["id"]

    def enqueue(self, identifier, mode="all", count=None, message_id=None, request_id=None):
        return delivery_queue.queue(identifier, mode, count, message_id, True, request_id or str(uuid.uuid4()))

    def move_attempts_past_spacing(self):
        with closing(outreach.connect()) as db, db:
            db.execute("UPDATE campaign_message SET attempted_at=unixepoch()-61 WHERE attempted_at IS NOT NULL")

    def test_100_excel_rows_prepare_unique_personalized_messages_and_queue_all(self):
        source = Path(__file__).resolve().parents[1] / "examples" / "leads.xlsx"
        workbook = self.source.with_suffix(".xlsx")
        with ZipFile(source) as original, ZipFile(workbook, "w") as output:
            worksheet_name = "xl/worksheets/sheet1.xml"
            root = ET.fromstring(original.read(worksheet_name))
            data = root.find(NS + "sheetData")
            original_row = deepcopy(data[0])
            data.clear()
            rows = [("email", "first_name", "company", "consent", "consent_source", "personal_note")]
            rows.extend((f"buyer{i}@example.com", f"Customer {i}", f"Company {i}", "opt_in",
                         "Website signup", f"Personal detail {i}") for i in range(100))
            for number, values in enumerate(rows, 1):
                row = deepcopy(original_row)
                row.clear()
                row.set("r", str(number))
                for column, value in zip("ABCDEF", values):
                    cell = ET.SubElement(row, NS + "c", {"r": f"{column}{number}", "t": "inlineStr"})
                    ET.SubElement(ET.SubElement(cell, NS + "is"), NS + "t").text = value
                data.append(row)
            for name in original.namelist():
                output.writestr(name, ET.tostring(root) if name == worksheet_name else original.read(name))
        self.create_sender()
        self.form["body"] += "\nContact on file: {{email}}"
        result = outreach.create_campaign(workbook, self.form)
        self.assertEqual(result["prepared"], 100)
        messages = outreach.campaign_detail(result["id"])["messages"]
        self.assertEqual(messages[-1]["subject"], "A message for Company 99")
        self.assertIn("Customer 99", messages[-1]["body"])
        self.assertIn("buyer99@example.com", messages[-1]["body"])
        self.assertIn("Personal detail 99", messages[-1]["body"])
        self.assertEqual(self.enqueue(result["id"]), {"queued": 100})
        self.assertTrue(all(item["status"] == "queued" for item in outreach.campaign_detail(result["id"])["messages"]))

    def test_stores_five_credentials_without_returning_them(self):
        config = {"installed": {"client_id": "test-id", "client_secret": "test-secret"}}
        with patch("src.outreach.gmail.authorize_client",
                   return_value={"access_token": "access", "refresh_token": "refresh"}) as authorize, patch(
            "src.outreach.gmail.Gmail"
        ) as gmail_api, patch("src.outreach.win_credentials.transform", return_value=b"protected") as protect:
            for index in range(5):
                gmail_api.return_value.sender.return_value = f"sender{index}@example.com"
                outreach.connect_account(config)
            gmail_api.return_value.sender.return_value = "six@example.com"
            with self.assertRaisesRegex(ValueError, "more than five"):
                outreach.connect_account(config)
            accounts = outreach.state()["accounts"]
            self.assertEqual(len(accounts), 5)
            self.assertNotIn("credential", accounts[0])
            self.assertNotIn("refresh", json.dumps(accounts))
            authorize.assert_called_with(config["installed"], offline=True)
            self.assertEqual(protect.call_args.kwargs, {"protect": True})
            outreach.disconnect(accounts[0]["id"])
            outreach.connect_account(config)
            self.assertEqual(sum(account["connected"] for account in outreach.state()["accounts"]), 5)

    def test_real_batch_requires_separate_verified_test_reply(self):
        self.create_sender(status="not_tested")
        identifier = self.make_campaign()
        outreach.approve_campaign(identifier)
        mailbox = Mock()
        mailbox.send.return_value = ("message", "thread")
        with patch("src.outreach.mailbox_for", return_value=mailbox):
            with self.assertRaisesRegex(ValueError, "verify an internal test reply"):
                self.enqueue(identifier)
            mailbox.send.assert_not_called()
            outreach.test_send(1, "tester@example.com", True)
            mailbox.reply.return_value = None
            self.assertEqual(outreach.test_reply(1)["status"], "waiting")
            mailbox.reply.return_value = "reply-id"
            self.assertEqual(outreach.test_reply(1)["status"], "verified")
            self.assertEqual(self.enqueue(identifier)["queued"], 2)
            self.assertTrue(delivery_queue.dispatch_next())
            self.move_attempts_past_spacing()
            self.assertTrue(delivery_queue.dispatch_next())

    def test_personalizes_opt_in_rows_and_applies_suppression_at_send(self):
        self.create_sender()
        self.source_rows(
            "a@example.com,Ava,Acme,opt_in,web signup,You asked for our SEO checklist.",
            "a@example.com,Ava,Acme,opt_in,web signup,Duplicate.",
            "b@example.com,Bo,Brick,opt_in,,",
            "c@example.com,Chi,Church,opt_in,web signup,",
        )
        result = outreach.create_campaign(self.source, self.form)
        self.assertEqual(result["prepared"], 2)
        self.assertEqual(result["skipped"], {"without_consent": 1, "suppressed": 0, "duplicate": 1})
        detail = outreach.approve_campaign(result["id"])
        self.assertEqual(detail["messages"][0]["subject"], "A message for Acme")
        self.assertIn("Hi Ava", detail["messages"][0]["body"])
        self.assertIn("You asked for our SEO checklist.", detail["messages"][0]["body"])
        self.assertIn("reply with Unsubscribe", detail["messages"][0]["body"])
        self.assertEqual(self.enqueue(result["id"]), {"queued": 2})
        outreach.suppress("C@example.com")
        mailbox = Mock()
        mailbox.send.return_value = ("message", "thread")
        with patch("src.outreach.mailbox_for", return_value=mailbox):
            self.assertTrue(delivery_queue.dispatch_next())
            self.assertFalse(delivery_queue.dispatch_next())
            self.assertEqual(mailbox.send.call_args.args[1], "a@example.com")
        self.assertEqual([row["status"] for row in outreach.campaign_detail(result["id"])["messages"]],
                         ["accepted", "suppressed"])

    def test_user_batch_size_pacing_and_sender_daily_limit(self):
        self.create_sender()
        identifier = self.make_campaign(30)
        delivery_queue.set_limit(1, 2)
        request = str(uuid.uuid4())
        self.assertEqual(self.enqueue(identifier, "batch", 3, request_id=request)["queued"], 3)
        self.assertEqual(self.enqueue(identifier, "batch", 3, request_id=request)["queued"], 3)
        mailbox = Mock()
        mailbox.send.return_value = ("message", "thread")
        with patch("src.outreach.mailbox_for", return_value=mailbox):
            self.assertTrue(delivery_queue.dispatch_next())
            self.assertFalse(delivery_queue.dispatch_next())
            self.move_attempts_past_spacing()
            self.assertTrue(delivery_queue.dispatch_next())
            self.move_attempts_past_spacing()
            self.assertFalse(delivery_queue.dispatch_next())
        self.assertEqual(mailbox.send.call_count, 2)
        self.assertEqual(sum(row["status"] == "queued" for row in outreach.campaign_detail(identifier)["messages"]), 1)

    def test_edit_and_queue_only_selected_message_then_pause_and_resume(self):
        self.create_sender()
        identifier = self.make_campaign()
        item = outreach.campaign_detail(identifier)["messages"][-1]
        saved = outreach.edit_message(identifier, item["id"], "An edited subject", "Hi Sam, here is the guide.")
        self.assertIn(outreach.UNSUBSCRIBE, saved["messages"][-1]["body"])
        self.assertEqual(self.enqueue(identifier, "one", message_id=item["id"])["queued"], 1)
        with self.assertRaisesRegex(ValueError, "unqueued"):
            outreach.edit_message(identifier, item["id"], "Another subject", "Another message")
        delivery_queue.pause_or_resume(identifier, False)
        mailbox = Mock()
        mailbox.send.return_value = ("message", "thread")
        with patch("src.outreach.mailbox_for", return_value=mailbox):
            self.assertFalse(delivery_queue.dispatch_next())
            delivery_queue.pause_or_resume(identifier, True)
            self.assertTrue(delivery_queue.dispatch_next())
        self.assertEqual(mailbox.send.call_args.args[1:3], ("person1@example.com", "An edited subject"))
        self.assertEqual(outreach.campaign_detail(identifier)["messages"][0]["status"], "draft")

    def test_stops_after_ambiguous_result_until_manually_reviewed(self):
        self.create_sender()
        identifier = self.make_campaign()
        self.enqueue(identifier)
        mailbox = Mock()
        mailbox.send.side_effect = [TimeoutError(), ("message", "thread")]
        with patch("src.outreach.mailbox_for", return_value=mailbox):
            self.assertTrue(delivery_queue.dispatch_next())
            self.assertIn("not confirmed", outreach.campaign_detail(identifier)["notice"])
            self.assertFalse(delivery_queue.dispatch_next())
            mailbox.send.assert_called_once()
            first = outreach.campaign_detail(identifier)["messages"][0]
            self.assertEqual(first["status"], "uncertain")
            outreach.reconcile(identifier, first["id"], False)
            delivery_queue.pause_or_resume(identifier, True)
            self.move_attempts_past_spacing()
            self.assertTrue(delivery_queue.dispatch_next())
        self.assertEqual([row["status"] for row in outreach.campaign_detail(identifier)["messages"]],
                         ["skipped", "accepted"])

    @unittest.skipUnless(os.name == "nt", "Windows credential protection")
    def test_windows_credential_roundtrip(self):
        value = b"oauth-credential-roundtrip-test"
        encrypted = win_credentials.transform(value, protect=True)
        self.assertNotIn(value, encrypted)
        self.assertEqual(win_credentials.transform(encrypted, protect=False), value)

    def test_auto_rotate_across_verified_senders(self):
        with closing(outreach.connect()) as db, db:
            db.execute("INSERT INTO account(email,credential,test_status) VALUES (?,?,?)",
                       ("one@example.com", b"cred1", "verified"))
            db.execute("INSERT INTO account(email,credential,test_status) VALUES (?,?,?)",
                       ("two@example.com", b"cred2", "verified"))
        self.source_rows(
            "a@example.com,Ava,Acme,opt_in,web,",
            "b@example.com,Bo,Beta,opt_in,web,",
        )
        form = {**self.form, "account_id": "rotate"}
        cid = outreach.create_campaign(self.source, form)["id"]
        self.enqueue(cid)
        mailbox = Mock()
        mailbox.send.side_effect = [("m1", "t1"), ("m2", "t2")]
        with patch("src.outreach.mailbox_for", return_value=mailbox):
            self.assertTrue(delivery_queue.dispatch_next())
            self.assertTrue(delivery_queue.dispatch_next())
        sent_from = [call.args[0] for call in mailbox.send.call_args_list]
        self.assertEqual(set(sent_from), {"one@example.com", "two@example.com"})
        detail = outreach.campaign_detail(cid)
        self.assertTrue(detail["rotate"])
        self.assertEqual({m["sender_email"] for m in detail["messages"]}, {"one@example.com", "two@example.com"})

    def test_html_signature_sync_replies_and_csv_export(self):
        self.create_sender()
        self.source_rows(
            "r1@example.com,Ava,Acme,opt_in,web,Note 1",
            "r2@example.com,Bo,Beta,opt_in,web,Note 2",
            "r3@example.com,Chi,Gamma,opt_in,web,Note 3",
        )
        form = {**self.form, "use_html": True, "signature": "Best,\nTeam"}
        cid = outreach.create_campaign(self.source, form)["id"]
        detail = outreach.campaign_detail(cid)
        self.assertTrue(detail["messages"][0]["is_html"])
        self.assertIn("Best,\nTeam", detail["messages"][0]["body"])
        self.assertIn("<!doctype html>", detail["messages"][0]["html_body"])

        self.enqueue(cid)
        mailbox = Mock()
        mailbox.send.side_effect = [("m1", "t1"), ("m2", "t2"), ("m3", "t3")]
        with patch("src.outreach.mailbox_for", return_value=mailbox):
            for _ in range(3):
                self.assertTrue(delivery_queue.dispatch_next())
                self.move_attempts_past_spacing()

        mailbox.thread_events.side_effect = ["replied", "unsubscribed", "bounced"]
        with patch("src.outreach.mailbox_for", return_value=mailbox):
            synced = outreach.sync_campaign_replies(cid)
        self.assertEqual(synced["checked"], 3)
        self.assertEqual(synced["replied"], 1)
        self.assertEqual(synced["unsubscribed"], 1)
        self.assertEqual(synced["bounced"], 1)
        suppressed = set(outreach.state()["suppressed"])
        self.assertEqual(suppressed, {"r2@example.com", "r3@example.com"})

        csv_text = outreach.export_campaign_csv(cid)
        self.assertIn("email,status,reply_status,sender", csv_text)
        self.assertIn("r1@example.com,accepted,replied", csv_text)
        self.assertIn("r2@example.com,accepted,unsubscribed", csv_text)
        self.assertIn("r3@example.com,accepted,bounced", csv_text)

    def test_background_sync_suppresses_unsubscribed_automatically(self):
        self.create_sender()
        self.source_rows("bg@example.com,Sam,Acme,opt_in,web,")
        cid = outreach.create_campaign(self.source, self.form)["id"]
        self.enqueue(cid)
        mailbox = Mock()
        mailbox.send.return_value = ("m1", "t1")
        mailbox.thread_events.return_value = "unsubscribed"
        with patch("src.outreach.mailbox_for", return_value=mailbox):
            self.assertTrue(delivery_queue.dispatch_next())
            self.assertEqual(delivery_queue.sync_background(), 1)
        self.assertIn("bg@example.com", outreach.state()["suppressed"])

    def test_gemini_ai_personalization_and_fallback(self):
        self.create_sender()
        self.source_rows(
            "y@example.com,Yogesh,Yogesh Digital,opt_in,web,Agency owner",
            "s@example.com,Suresh,Gorakhpur Web,opt_in,web,Local websites",
        )
        form = {**self.form, "use_ai": True, "gemini_api_key": "test-gemini-key"}
        with patch("src.gemini_draft.generate_personalized_message", side_effect=[
            ("Yogesh, quick idea", "Hi Yogesh, loved Yogesh Digital's agency work."),
            None,
        ]):
            result = outreach.create_campaign(self.source, form)
        self.assertEqual(result["ai"], {"generated": 1, "fallback": 1})
        msgs = outreach.campaign_detail(result["id"])["messages"]
        self.assertEqual(msgs[0]["subject"], "Yogesh, quick idea")
        self.assertIn("loved Yogesh Digital", msgs[0]["body"])
        self.assertEqual(msgs[1]["subject"], "A message for Gorakhpur Web")

    def test_simple_three_column_csv_without_consent_columns(self):
        self.create_sender()
        self.source.write_text(
            "email,first_name,company\nyogesh@example.com,Yogesh,Yogesh Digital\n",
            encoding="utf-8",
        )
        result = outreach.create_campaign(self.source, self.form)
        self.assertEqual(result["prepared"], 1)
        msg = outreach.campaign_detail(result["id"])["messages"][0]
        self.assertEqual(msg["subject"], "A message for Yogesh Digital")
        self.assertEqual(msg["consent_evidence"], "Confirmed by sender in dashboard")

    def test_spintax_expands_variants_per_message(self):
        self.create_sender()
        self.source.write_text(
            "email,first_name,company\na@example.com,Ava,Acme\nb@example.com,Bo,Beta\n",
            encoding="utf-8",
        )
        form = {
            **self.form,
            "subject": "{Quick idea|Short question} for {{company}}",
            "body": "{Hi|Hello|Hey} {{first_name}}, {nice to meet you|hope you are well}.",
        }
        cid = outreach.create_campaign(self.source, form)["id"]
        msgs = outreach.campaign_detail(cid)["messages"]
        self.assertRegex(msgs[0]["subject"], r"^(Quick idea|Short question) for Acme$")
        self.assertRegex(msgs[1]["body"], r"^(Hi|Hello|Hey) Bo, (nice to meet you|hope you are well)\.")

    def test_unified_inbox_and_reply_from_dashboard(self):
        self.create_sender()
        mailbox = Mock()
        mailbox.inbox.return_value = [{
            "id": "msg1", "thread_id": "t1", "from": "Client <client@example.com>",
            "subject": "Pricing question", "date": "Sun, 27 Dec 2026",
            "message_id": "<orig@example.com>", "snippet": "Can you share pricing?",
        }]
        mailbox.send.return_value = ("reply1", "t1")
        with patch("src.outreach.mailbox_for", return_value=mailbox):
            inbox = outreach.unified_inbox()
            self.assertEqual(len(inbox["messages"]), 1)
            self.assertEqual(inbox["messages"][0]["account_email"], "sender@example.com")
            sent = outreach.reply_to_email(
                1, inbox["messages"][0]["from"], inbox["messages"][0]["subject"],
                "Sure, sending our pricing now.",
                thread_id=inbox["messages"][0]["thread_id"],
                in_reply_to=inbox["messages"][0]["message_id"],
            )
        self.assertEqual(sent["to"], "client@example.com")
        self.assertEqual(mailbox.send.call_args.args[2], "Re: Pricing question")
        self.assertEqual(mailbox.send.call_args.kwargs["thread_id"], "t1")
        self.assertEqual(mailbox.send.call_args.kwargs["in_reply_to"], "<orig@example.com>")

    def test_sender_report_and_filtered_csv_exports(self):
        with closing(outreach.connect()) as db, db:
            db.execute("INSERT INTO account(email,credential,test_status) VALUES (?,?,?)",
                       ("one@example.com", b"c1", "verified"))
            db.execute("INSERT INTO account(email,credential,test_status) VALUES (?,?,?)",
                       ("two@example.com", b"c2", "verified"))
        self.source_rows("a@example.com,Ava,Acme,opt_in,web,", "b@example.com,Bo,Beta,opt_in,web,")
        cid = outreach.create_campaign(self.source, {**self.form, "account_id": "rotate"})["id"]
        self.enqueue(cid)
        mailbox = Mock()
        mailbox.send.side_effect = [("m1", "t1"), ("m2", "t2")]
        with patch("src.outreach.mailbox_for", return_value=mailbox):
            self.assertTrue(delivery_queue.dispatch_next())
            self.assertTrue(delivery_queue.dispatch_next())
        report = outreach.state()["sender_report"]
        self.assertEqual(len(report), 2)
        self.assertEqual(sum(r["sent"] for r in report), 2)

        only_one = outreach.export_campaign_csv(cid, sender="one@example.com")
        self.assertIn("one@example.com", only_one)
        self.assertNotIn("two@example.com", only_one)

        global_two = outreach.export_sender_report_csv(sender="two@example.com")
        self.assertIn("two@example.com", global_two)
        self.assertNotIn("one@example.com", global_two)

        dash = outreach.live_dashboard()
        self.assertEqual(dash["summary"]["sent"], 2)
        self.assertEqual(len(dash["messages"]), 2)
        filtered_csv = outreach.export_sender_report_csv(campaign_id=cid, status="accepted", reply_status="none")
        self.assertIn("a@example.com", filtered_csv)
        self.assertIn("b@example.com", filtered_csv)

    def test_google_sheet_import_and_incremental_sync(self):
        self.create_sender()
        sheet_url = "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit#gid=12345"
        initial_csv = b"email,first_name,company\nlead1@example.com,Ava,Acme\n"
        updated_csv = b"email,first_name,company\nlead1@example.com,Ava,Acme\nlead2@example.com,Bo,Beta\n"
        form = {**self.form, "sheet_url": sheet_url, "auto_queue": True}
        with patch("src.outreach.fetch_google_sheet_csv", return_value=initial_csv):
            created = outreach.create_campaign(None, form)
        self.assertEqual(created["prepared"], 1)
        cid = created["id"]
        self.enqueue(cid)

        with patch("src.outreach.fetch_google_sheet_csv", return_value=updated_csv):
            synced = outreach.sync_campaign_sheet(cid)
        self.assertEqual(synced["added"], 1)
        msgs = synced["campaign"]["messages"]
        self.assertEqual([m["email"] for m in msgs], ["lead1@example.com", "lead2@example.com"])
        self.assertEqual(msgs[1]["status"], "queued")
        self.assertEqual(synced["campaign"]["sheet_source"]["last_added"], 1)
