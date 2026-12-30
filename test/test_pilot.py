import base64
import json
import tempfile
import threading
import unittest
from contextlib import closing
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen

from src import gmail, pilot

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
TESTER = "tester@example.com"


class PilotTests(unittest.TestCase):
    def setUp(self):
        workspace = self.enterContext(tempfile.TemporaryDirectory())
        self.filename = Path(workspace) / "test.sqlite"
        self.db = self.enterContext(closing(pilot.connect(self.filename)))

    def new_draft(self):
        pilot.import_file(self.db, EXAMPLES / "leads.csv")
        return pilot.create_draft(self.db, TESTER, False)["id"]

    def test_xlsx_and_csv_deduplicate_and_persist(self):
        self.assertEqual(pilot.import_file(self.db, EXAMPLES / "leads.xlsx")["imported"], 1)
        self.assertEqual(pilot.import_file(self.db, EXAMPLES / "leads.csv")["duplicates"], 1)
        draft = pilot.create_draft(self.db, TESTER, False)
        self.assertIn("Example Studio", draft["body"])
        self.assertIn("Hi Sam", draft["body"])
        with closing(pilot.connect(self.filename)) as reopened:
            self.assertEqual(pilot.get_draft(reopened, draft["id"]), draft)

    def test_import_handles_5000_rows_and_reports_invalid_addresses(self):
        source = Path(self.filename).with_suffix(".csv")
        source.write_text("email,first_name,company\nbad address,Sam,Studio\n" + "".join(
            f"tester{i}@example.com,Sam,Studio\n" for i in range(4999)), encoding="utf-8")
        result = pilot.import_file(self.db, source)
        self.assertEqual(result["imported"], 4999)
        self.assertEqual(result["errors"][0]["row"], 2)

    def test_sandbox_requires_approval_and_uses_no_network(self):
        draft_id = self.new_draft()
        with patch("src.pilot.gmail.request_json") as request:
            with self.assertRaisesRegex(ValueError, "approved"):
                pilot.send(self.db, draft_id, False, None)
            pilot.approve(self.db, draft_id)
            accepted = pilot.send(self.db, draft_id, False, None)
            self.assertEqual(accepted["status"], "accepted")
            with self.assertRaisesRegex(ValueError, "once"):
                pilot.send(self.db, draft_id, False, None)
            replied = pilot.sync(self.db, draft_id, False)
            self.assertEqual(replied["status"], "replied")
            self.assertEqual(pilot.sync(self.db, draft_id, False), replied)
            request.assert_not_called()

    def test_local_ai_validates_schema_and_falls_back(self):
        pilot.import_file(self.db, EXAMPLES / "leads.csv")
        response = {"message": {"content": json.dumps({"subject": "Please confirm", "body": "Reply to confirm."})}}
        with patch("src.pilot.gmail.request_json", return_value=response) as request:
            result = pilot.create_draft(self.db, TESTER, True)
            self.assertEqual(result["generator"], "ollama")
            self.assertNotIn(TESTER, request.call_args.kwargs["body"].decode())
        with patch("src.pilot.gmail.request_json", return_value={"message": {"content": "{}"}}):
            result = pilot.create_draft(self.db, TESTER, True)
            self.assertEqual(result["generator"], "template")
            self.assertIn("Used template", result["warning"])

    def test_live_acceptance_then_reply_and_recipient_gate(self):
        draft_id = self.new_draft()
        pilot.approve(self.db, draft_id)
        provider = Mock()
        provider.send.return_value = ("gmail-message", "gmail-thread")
        provider.reply.return_value = None
        with patch("src.pilot.live_account", return_value=(provider, "sender@example.com")) as auth:
            with self.assertRaisesRegex(ValueError, "confirm"):
                pilot.send(self.db, draft_id, True, "wrong@example.com")
            auth.assert_not_called()
            accepted = pilot.send(self.db, draft_id, True, TESTER)
            self.assertEqual((accepted["status"], accepted["thread_id"]), ("accepted", "gmail-thread"))
            self.assertEqual(pilot.sync(self.db, draft_id, True)["status"], "accepted")
            provider.reply.return_value = "matched"
            self.assertEqual(pilot.sync(self.db, draft_id, True)["reply_id"], "matched")
            provider.send.assert_called_once()

    def test_ambiguous_send_consumes_the_single_live_slot(self):
        draft_id = self.new_draft()
        pilot.approve(self.db, draft_id)
        provider = Mock()
        provider.send.side_effect = TimeoutError
        with patch("src.pilot.live_account", return_value=(provider, "sender@example.com")):
            with self.assertRaisesRegex(ValueError, "manual verification"):
                pilot.send(self.db, draft_id, True, TESTER)
            self.assertEqual(pilot.get_draft(self.db, draft_id)["status"], "uncertain")
            another = self.new_draft()
            pilot.approve(self.db, another)
            with self.assertRaisesRegex(ValueError, "already has a live send attempt"):
                pilot.send(self.db, another, True, TESTER)
            provider.send.assert_called_once()


class GmailAdapterTests(unittest.TestCase):
    def test_desktop_oauth_uses_loopback_state_and_pkce(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "oauth.json"
            config.write_text(json.dumps({"installed": {
                "client_id": "fake-client", "client_secret": "fake-secret",
            }}), encoding="utf-8")
            browser_result = []

            def open_browser(url):
                query = parse_qs(urlsplit(url).query)
                self.assertEqual(urlsplit(url).hostname, "accounts.google.com")
                self.assertEqual(query["code_challenge_method"], ["S256"])
                redirect = query["redirect_uri"][0]
                self.assertEqual(urlsplit(redirect).hostname, "127.0.0.1")

                def callback():
                    params = urlencode({"code": "test-code", "state": query["state"][0]})
                    with urlopen(redirect + "?" + params, timeout=5) as response:
                        browser_result.append(response.status)

                nonlocal browser
                browser = threading.Thread(target=callback)
                browser.start()
                return True

            browser = None
            with patch.object(gmail.webbrowser, "open", side_effect=open_browser), patch.object(
                gmail, "request_json",
                return_value={"access_token": "test-token", "scope": " ".join(gmail.SCOPES)},
            ) as exchange:
                result = gmail.authorize(config)
            browser.join(timeout=5)
            data = parse_qs(exchange.call_args.kwargs["body"].decode())
            self.assertEqual(browser_result, [200])
            self.assertEqual(exchange.call_args.args[0], "https://oauth2.googleapis.com/token")
            self.assertEqual(data["code"], ["test-code"])
            self.assertGreaterEqual(len(data["code_verifier"][0]), 43)
            self.assertEqual(result.token, "test-token")

    def test_builds_plain_text_mime(self):
        client = gmail.Gmail("test-token")
        with patch.object(client, "_request", return_value={"id": "message", "threadId": "thread"}) as request:
            ids = client.send("sender@example.com", TESTER, "A test", "Hello", "<one@example.com>")
        path, body = request.call_args.args
        self.assertEqual(path, "/messages/send")
        raw = base64.urlsafe_b64decode(body["raw"] + "=" * (-len(body["raw"]) % 4))
        mime = BytesParser(policy=policy.default).parsebytes(raw)
        self.assertEqual(mime["To"], TESTER)
        self.assertEqual(mime["Message-ID"], "<one@example.com>")
        self.assertEqual(mime.get_content().strip(), "Hello")
        self.assertEqual(ids, ("message", "thread"))

    def test_requires_same_thread_reference_and_recipient(self):
        def message(identifier, **headers):
            return {"id": identifier, "payload": {"headers": [
                {"name": key, "value": value} for key, value in headers.items()
            ]}}
        original_id = "<one@example.com>"
        original = message("original", **{"Message-ID": original_id})
        wrong_sender = message("wrong", From="other@example.com", References=original_id)
        wrong_reference = message("other", From=TESTER, References="<other@example.com>")
        automatic = message("automatic", From=TESTER, References=original_id,
                            **{"Auto-Submitted": "auto-replied"})
        reply = message("right", From=f"Tester <{TESTER}>", **{"In-Reply-To": original_id})
        unrelated = [original, wrong_sender, wrong_reference, automatic]
        self.assertIsNone(gmail.matching_reply(unrelated, "original", TESTER))
        self.assertEqual(gmail.matching_reply(unrelated + [reply], "original", TESTER), "right")
