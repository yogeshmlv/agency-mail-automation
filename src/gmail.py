"""One-mailbox Gmail adapter. All OAuth access tokens stay in memory."""

import base64
import hashlib
import json
import secrets
import time
import webbrowser
from email import policy
from email.message import EmailMessage
from email.utils import getaddresses
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

SCOPES = (
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.metadata",
)
API = "https://gmail.googleapis.com/gmail/v1/users/me"


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def classify_thread(messages, sent_id, recipient):
    """Classify non-sent messages in a thread as replied, unsubscribed, or bounced."""
    def headers(message):
        return {item["name"].lower(): item["value"]
                for item in message.get("payload", {}).get("headers", [])}

    original = next((message for message in messages if message.get("id") == sent_id), None)
    original_id = headers(original).get("message-id") if original else None
    for message in messages:
        if message.get("id") == sent_id or "SENT" in message.get("labelIds", []):
            continue
        values = headers(message)
        sender_addrs = [addr.casefold() for _, addr in getaddresses([values.get("from", "")]) if addr]
        subject = values.get("subject", "")
        snippet = message.get("snippet", "")
        combined = f"{subject}\n{snippet}".casefold()
        failed = values.get("x-failed-recipients", "").casefold()

        is_daemon = any(
            addr.startswith("mailer-daemon@") or addr.startswith("postmaster@")
            for addr in sender_addrs
        )
        if is_daemon or recipient.casefold() in failed or any(
            phrase in combined for phrase in (
                "delivery status notification", "address not found", "undeliverable",
                "message not delivered", "550 5.1.1",
            )
        ):
            return "bounced"

        if values.get("auto-submitted", "no").lower() != "no":
            continue

        references = (values.get("in-reply-to", "") + " " + values.get("references", "")).split()
        from_recipient = len(sender_addrs) == 1 and sender_addrs[0] == recipient.casefold()
        if from_recipient and (not original_id or original_id in references):
            if any(word in combined for word in ("unsubscribe", "opt out", "opt-out", "remove me")):
                return "unsubscribed"
            return "replied"
    return None


def request_json(url, *, body=None, headers=None, timeout=20):
    request = Request(url, data=body, headers=headers or {})
    with build_opener(RejectRedirects()).open(request, timeout=timeout) as response:
        return json.loads(response.read(2_000_001))


def unpadded(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def authorize(client_file):
    client = desktop_client(json.loads(Path(client_file).read_text(encoding="utf-8-sig")))
    return Gmail(authorize_client(client)["access_token"])


def desktop_client(config):
    client = config.get("installed") if isinstance(config, dict) else None
    keys = ("client_id", "client_secret")
    if not isinstance(client, dict) or any(
        not isinstance(client.get(key), str) or not client[key] or len(client[key]) > 1024
        for key in keys
    ):
        raise ValueError("Choose the JSON file for a Google OAuth Desktop app.")
    return {key: client[key] for key in keys}


def token_request(data):
    return request_json("https://oauth2.googleapis.com/token", body=urlencode(data).encode(),
                        headers={"Content-Type": "application/x-www-form-urlencoded"})


def authorize_client(client, offline=False):
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            parsed = urlsplit(self.path)
            args = parse_qs(parsed.query)
            returned_state = args.get("state", [""])[0]
            if (parsed.path != "/oauth/callback"
                or self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
                or not secrets.compare_digest(returned_state.encode(), state.encode())):
                self.send_error(400, "Invalid callback")
                return
            result["code"] = args.get("code", [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b"Return to Agency Mail.")

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        server.timeout = 1
        redirect = f"http://127.0.0.1:{server.server_port}/oauth/callback"
        parameters = {
            "client_id": client["client_id"], "redirect_uri": redirect,
            "response_type": "code", "scope": " ".join(SCOPES), "state": state,
            "code_challenge": unpadded(hashlib.sha256(verifier.encode()).digest()),
            "code_challenge_method": "S256", "prompt": "select_account",
        }
        if offline:
            parameters.update(access_type="offline", prompt="consent select_account")
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(parameters)
        if not webbrowser.open(url):
            print("Open this Google authorization URL in your browser:", url, flush=True)
        deadline = time.monotonic() + 180
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if not result.get("code"):
        raise ValueError("Google authorization was denied or timed out")
    token = token_request({
        "client_id": client["client_id"], "client_secret": client["client_secret"],
        "redirect_uri": redirect, "grant_type": "authorization_code",
        "code": result["code"], "code_verifier": verifier,
    })
    if not set(SCOPES).issubset(token.get("scope", "").split()):
        raise ValueError("Grant both Gmail send and Gmail metadata permissions")
    if offline and not token.get("refresh_token"):
        raise ValueError("Google did not return a reusable grant. Reconnect and approve Gmail access.")
    return token


def reconnect(credentials):
    token = token_request({**credentials, "grant_type": "refresh_token"})
    return Gmail(token["access_token"])


class Gmail:
    def __init__(self, token):
        self.token = token

    def _request(self, path, payload=None):
        headers = {"Authorization": "Bearer " + self.token}
        if payload is None:
            return request_json(API + path, headers=headers)
        headers["Content-Type"] = "application/json"
        return request_json(API + path, body=json.dumps(payload).encode(), headers=headers)

    def sender(self):
        return self._request("/profile")["emailAddress"]

    def send(self, sender, recipient, subject, body, message_id, html_body=None, thread_id=None, in_reply_to=""):
        message = EmailMessage(policy=policy.SMTP)
        message["From"] = sender
        message["To"] = recipient
        message["Subject"] = subject
        message["Message-ID"] = message_id
        if in_reply_to:
            message["In-Reply-To"] = in_reply_to
            message["References"] = in_reply_to
        message.set_content(body)
        if html_body:
            message.add_alternative(html_body, subtype="html")
        payload = {"raw": unpadded(message.as_bytes())}
        if thread_id:
            payload["threadId"] = thread_id
        response = self._request("/messages/send", payload)
        return response["id"], response["threadId"]

    def inbox(self, limit=12):
        listing = self._request(f"/messages?labelIds=INBOX&maxResults={int(limit)}")
        query = urlencode([("format", "metadata"), *[
            ("metadataHeaders", header)
            for header in ("From", "Subject", "Date", "Message-ID")
        ]])
        items = []
        for entry in listing.get("messages", []):
            detail = self._request(f"/messages/{quote(entry['id'], safe='')}?{query}")
            hdrs = {item["name"].lower(): item["value"]
                    for item in detail.get("payload", {}).get("headers", [])}
            items.append({
                "id": detail["id"],
                "thread_id": detail.get("threadId", ""),
                "from": hdrs.get("from", ""),
                "subject": hdrs.get("subject", "(No subject)"),
                "date": hdrs.get("date", ""),
                "message_id": hdrs.get("message-id", ""),
                "snippet": detail.get("snippet", ""),
            })
        return items

    def thread_messages(self, thread_id):
        query = urlencode([("format", "metadata"), *[
            ("metadataHeaders", header)
            for header in ("From", "Subject", "Date", "Message-ID")
        ]])
        thread = self._request("/threads/" + quote(thread_id, safe="") + "?" + query)
        items = []
        for msg in thread.get("messages", []):
            hdrs = {item["name"].lower(): item["value"]
                    for item in msg.get("payload", {}).get("headers", [])}
            items.append({
                "id": msg["id"],
                "from": hdrs.get("from", ""),
                "subject": hdrs.get("subject", ""),
                "date": hdrs.get("date", ""),
                "message_id": hdrs.get("message-id", ""),
                "snippet": msg.get("snippet", ""),
                "is_sent": "SENT" in msg.get("labelIds", []),
            })
        return items

    def reply(self, thread_id, sent_id, recipient):
        query = urlencode([("format", "metadata"), *[
            ("metadataHeaders", header)
            for header in ("From", "Message-ID", "In-Reply-To", "References", "Auto-Submitted")
        ]])
        thread = self._request("/threads/" + quote(thread_id, safe="") + "?" + query)
        return matching_reply(thread["messages"], sent_id, recipient)

    def thread_events(self, thread_id, sent_id, recipient):
        query = urlencode([("format", "metadata"), *[
            ("metadataHeaders", header)
            for header in ("From", "Subject", "Message-ID", "In-Reply-To", "References",
                           "Auto-Submitted", "X-Failed-Recipients")
        ]])
        thread = self._request("/threads/" + quote(thread_id, safe="") + "?" + query)
        return classify_thread(thread.get("messages", []), sent_id, recipient)


def matching_reply(messages, sent_id, recipient):
    def headers(message):
        return {item["name"].lower(): item["value"]
                for item in message.get("payload", {}).get("headers", [])}

    original = next((message for message in messages if message["id"] == sent_id), None)
    original_id = headers(original).get("message-id") if original else None
    if not original_id:
        return None
    for message in messages:
        if message["id"] == sent_id or "SENT" in message.get("labelIds", []):
            continue
        values = headers(message)
        if values.get("auto-submitted", "no").lower() != "no":
            continue
        senders = getaddresses([values.get("from", "")])
        references = (values.get("in-reply-to", "") + " " + values.get("references", "")).split()
        if (len(senders) == 1 and senders[0][1].casefold() == recipient.casefold()
            and original_id in references):
            return message["id"]
    return None


def classify_thread(messages, sent_id, recipient):
    """Classify non-sent messages in a thread as replied, unsubscribed, or bounced."""
    def headers(message):
        return {item["name"].lower(): item["value"]
                for item in message.get("payload", {}).get("headers", [])}

    original = next((message for message in messages if message.get("id") == sent_id), None)
    original_id = headers(original).get("message-id") if original else None
    for message in messages:
        if message.get("id") == sent_id or "SENT" in message.get("labelIds", []):
            continue
        values = headers(message)
        sender_addrs = [addr.casefold() for _, addr in getaddresses([values.get("from", "")]) if addr]
        subject = values.get("subject", "")
        snippet = message.get("snippet", "")
        combined = f"{subject}\n{snippet}".casefold()
        failed = values.get("x-failed-recipients", "").casefold()

        is_daemon = any(
            addr.startswith("mailer-daemon@") or addr.startswith("postmaster@")
            for addr in sender_addrs
        )
        if is_daemon or recipient.casefold() in failed or any(
            phrase in combined for phrase in (
                "delivery status notification", "address not found", "undeliverable",
                "message not delivered", "550 5.1.1",
            )
        ):
            return "bounced"

        if values.get("auto-submitted", "no").lower() != "no":
            continue

        references = (values.get("in-reply-to", "") + " " + values.get("references", "")).split()
        from_recipient = len(sender_addrs) == 1 and sender_addrs[0] == recipient.casefold()
        if from_recipient and (not original_id or original_id in references):
            if any(word in combined for word in ("unsubscribe", "opt out", "opt-out", "remove me")):
                return "unsubscribed"
            return "replied"
    return None
