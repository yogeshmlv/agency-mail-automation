"""Vercel serverless entrypoint backed by Supabase PostgreSQL."""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import tempfile
import time
from csv import Error as CsvError
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api import cloud_outreach
from src import gmail, outreach
from src.importer import MAX_INPUT


def _signing_key():
    key = os.environ.get("SESSION_SECRET") or os.environ.get("APP_ENCRYPTION_KEY") or ""
    if len(key) < 16:
        raise ValueError("Set APP_ENCRYPTION_KEY (at least 16 characters) in Vercel environment variables.")
    return key.encode("utf-8")


def _sign(payload_dict):
    raw = base64.urlsafe_b64encode(json.dumps(payload_dict).encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(_signing_key(), raw.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def _verify(token):
    if not token or "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    expected = hmac.new(_signing_key(), raw.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    padded = raw + "=" * (-len(raw) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if data.get("exp", 0) < time.time():
        return None
    return data


def _cookies(headers):
    cookie = SimpleCookie()
    raw = headers.get("Cookie", "")
    if raw:
        cookie.load(raw)
    return {k: v.value for k, v in cookie.items()}


def _session(headers):
    data = _verify(_cookies(headers).get("ag_session", ""))
    return data if data and data.get("auth") is True else None


def _base_url(headers):
    configured = os.environ.get("APP_BASE_URL", "").strip().rstrip("/")
    if configured:
        return configured
    proto = headers.get("X-Forwarded-Proto", "https").split(",")[0].strip()
    if proto not in ("http", "https"):
        proto = "https"
    host = (headers.get("X-Forwarded-Host") or headers.get("Host") or "localhost").split(",")[0].strip()
    if not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]{1,5})?", host):
        raise ValueError("Invalid request host header.")
    return f"{proto}://{host}"


def _google_client():
    cid = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    csec = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    if not cid or not csec:
        raise ValueError("Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in Vercel environment variables.")
    return {"client_id": cid, "client_secret": csec}


class handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, code, body, content_type, extra_headers=None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def json(self, code, data, extra_headers=None):
        self.respond(code, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8", extra_headers)

    def do_GET(self):
        parsed = urlsplit(self.path)
        path = parsed.path

        sample_types = {
            "/campaign-contacts.csv": "text/csv; charset=utf-8",
            "/campaign-contacts.xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }
        if path in sample_types:
            sample = ROOT / "examples" / path.lstrip("/")
            return self.respond(200, sample.read_bytes(), sample_types[path])

        if path == "/api/cron/tick":
            expected = os.environ.get("CRON_SECRET", "")
            auth = self.headers.get("Authorization", "")
            provided = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""
            if not expected or not hmac.compare_digest(provided, expected):
                return self.json(401, {"error": "Unauthorized cron request."})
            try:
                sent = cloud_outreach.dispatch_next()
                synced = cloud_outreach.sync_background()
                return self.json(200, {"sent": sent, "synced": synced})
            except Exception as error:
                return self.json(500, {"error": outreach.api_error(error)})

        if path == "/api/outreach/oauth/callback":
            return self._oauth_callback(parsed.query)

        if path == "/api/state":
            sess = _session(self.headers)
            if not sess:
                return self.json(200, {"cloud": True, "authenticated": False})
            return self.json(200, {
                "cloud": True,
                "authenticated": True,
                "token": sess["csrf"],
                "leads": [],
                "drafts": [],
                "counts": {"contacts": 0, "drafts": {}},
            })

        sess = _session(self.headers)
        if not sess:
            return self.json(401, {"error": "Sign in to access the dashboard."})

        if path == "/api/outreach/oauth/start":
            try:
                client = _google_client()
                state = secrets.token_urlsafe(32)
                verifier = secrets.token_urlsafe(64)
                redirect = _base_url(self.headers) + "/api/outreach/oauth/callback"
                params = {
                    "client_id": client["client_id"],
                    "redirect_uri": redirect,
                    "response_type": "code",
                    "scope": " ".join(gmail.SCOPES),
                    "state": state,
                    "code_challenge": gmail.unpadded(hashlib.sha256(verifier.encode()).digest()),
                    "code_challenge_method": "S256",
                    "access_type": "offline",
                    "prompt": "consent select_account",
                }
                cookie_val = _sign({"state": state, "verifier": verifier, "exp": time.time() + 600})
                url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)
                return self.json(
                    200,
                    {"url": url},
                    [("Set-Cookie", f"ag_oauth={cookie_val}; Path=/api/outreach/oauth; HttpOnly; SameSite=Lax; Secure")],
                )
            except Exception as error:
                return self.json(400, {"error": outreach.api_error(error)})

        if path == "/api/outreach/inbox":
            try:
                return self.json(200, cloud_outreach.unified_inbox())
            except Exception as error:
                return self.json(400, {"error": outreach.api_error(error)})

        if re.fullmatch(r"/api/outreach/campaign/[0-9]+/thread/[0-9]+", path):
            try:
                parts = path.split("/")
                return self.json(200, cloud_outreach.campaign_thread(int(parts[4]), int(parts[6])))
            except Exception as error:
                return self.json(400, {"error": outreach.api_error(error)})

        if path == "/api/outreach/dashboard":
            try:
                return self.json(200, cloud_outreach.live_dashboard())
            except Exception as error:
                return self.json(400, {"error": outreach.api_error(error)})

        if path == "/api/outreach/report.csv":
            try:
                args = parse_qs(parsed.query)
                csv_data = cloud_outreach.export_sender_report_csv(
                    sender=args.get("sender", [""])[0] or None,
                    campaign_id=args.get("campaign_id", [""])[0] or None,
                    status=args.get("status", [""])[0] or None,
                    reply_status=args.get("reply_status", [""])[0] or None,
                ).encode("utf-8")
                return self.respond(
                    200, csv_data, "text/csv; charset=utf-8",
                    [("Content-Disposition", 'attachment; filename="sender-report.csv"')],
                )
            except Exception as error:
                return self.json(400, {"error": outreach.api_error(error)})

        if re.fullmatch(r"/api/outreach/campaign/[0-9]+/export\.csv", path):
            try:
                cid = int(path.rsplit("/", 2)[1])
                args = parse_qs(parsed.query)
                csv_data = cloud_outreach.export_campaign_csv(
                    cid,
                    sender=args.get("sender", [""])[0] or None,
                    status=args.get("status", [""])[0] or None,
                    reply_status=args.get("reply_status", [""])[0] or None,
                ).encode("utf-8")
                return self.respond(
                    200, csv_data, "text/csv; charset=utf-8",
                    [("Content-Disposition", f'attachment; filename="campaign-{cid}.csv"')],
                )
            except Exception as error:
                return self.json(400, {"error": outreach.api_error(error)})

        if path == "/api/outreach" or re.fullmatch(r"/api/outreach/campaign/[0-9]+", path):
            try:
                data = (cloud_outreach.state() if path == "/api/outreach"
                        else cloud_outreach.campaign_detail(int(path.rsplit("/", 1)[1])))
                return self.json(200, data)
            except Exception as error:
                return self.json(400, {"error": outreach.api_error(error)})

        return self.json(404, {"error": "Not found."})

    def _oauth_callback(self, query):
        args = parse_qs(query)
        code = args.get("code", [""])[0]
        returned_state = args.get("state", [""])[0]
        oauth_cookie = _verify(_cookies(self.headers).get("ag_oauth", ""))
        if not oauth_cookie or not code or not hmac.compare_digest(returned_state, oauth_cookie.get("state", "")):
            return self.respond(400, b"Invalid or expired OAuth state. Close this tab and try again.", "text/plain; charset=utf-8")
        try:
            client = _google_client()
            redirect = _base_url(self.headers) + "/api/outreach/oauth/callback"
            token = gmail.token_request({
                "client_id": client["client_id"],
                "client_secret": client["client_secret"],
                "redirect_uri": redirect,
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": oauth_cookie["verifier"],
            })
            if not set(gmail.SCOPES).issubset(token.get("scope", "").split()):
                raise ValueError("Grant both Gmail send and Gmail metadata permissions.")
            if not token.get("refresh_token"):
                raise ValueError("Google did not return a reusable grant. Reconnect and approve Gmail access.")
            cloud_outreach.save_oauth_account(client, token)
            self.send_response(302)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", "ag_oauth=; Path=/api/outreach/oauth; Max-Age=0; HttpOnly; SameSite=Lax; Secure")
            self.end_headers()
        except Exception as error:
            msg = outreach.api_error(error).encode("utf-8")
            self.respond(400, msg, "text/plain; charset=utf-8")

    def do_POST(self):
        path = urlsplit(self.path).path
        try:
            count = int(self.headers.get("Content-Length", "0"))
            limit = MAX_INPUT if path == "/api/outreach/prepare" else 16384
            if not 0 <= count <= limit:
                return self.json(413, {"error": "The request exceeds the upload size limit."})
            body = self.rfile.read(count)
            if len(body) != count:
                raise ValueError("Upload ended before the file was received.")

            if path == "/api/login":
                payload = json.loads(body or b"{}")
                expected = os.environ.get("APP_ADMIN_PASSWORD", "")
                if not expected or not hmac.compare_digest(str(payload.get("password", "")), expected):
                    return self.json(401, {"error": "Incorrect dashboard password."})
                csrf = secrets.token_urlsafe(24)
                cookie_val = _sign({"auth": True, "csrf": csrf, "exp": time.time() + 86400 * 7})
                return self.json(
                    200,
                    {"authenticated": True, "token": csrf},
                    [("Set-Cookie", f"ag_session={cookie_val}; Path=/; Max-Age=604800; HttpOnly; SameSite=Lax; Secure")],
                )

            if path == "/api/logout":
                return self.json(
                    200,
                    {"authenticated": False},
                    [("Set-Cookie", "ag_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax; Secure")],
                )

            sess = _session(self.headers)
            if not sess:
                return self.json(401, {"error": "Sign in to continue."})
            token = self.headers.get("X-Sandbox-Token", "")
            if not hmac.compare_digest(token, sess["csrf"]):
                return self.json(403, {"error": "Refresh the dashboard and try again."})

            if path.startswith("/api/outreach/"):
                return self.json(200, self.mutate_outreach(path, body))
            return self.json(404, {"error": "Sandbox endpoints are disabled in cloud mode."})
        except (ValueError, OSError, ParseError, BadZipFile, CsvError, KeyError) as error:
            return self.json(400, {"error": outreach.api_error(error)})
        except Exception as error:
            return self.json(500, {"error": outreach.api_error(error)})

    def mutate_outreach(self, path, body):
        action = path.removeprefix("/api/outreach/")
        if action == "prepare":
            form = json.loads(unquote(self.headers.get("X-Campaign-Form", "")))
            if not isinstance(form, dict):
                raise ValueError("Provide valid campaign details.")
            extension = Path(unquote(self.headers.get("X-Filename", ""))).suffix.lower()
            if extension not in {".csv", ".xlsx"}:
                raise ValueError("Choose a CSV or XLSX permission list.")
            with tempfile.TemporaryDirectory() as directory:
                temp = Path(directory) / ("contacts" + extension)
                temp.write_bytes(body)
                return cloud_outreach.create_campaign(temp, form)
        payload = json.loads(body or b"{}")
        if not isinstance(payload, dict):
            raise ValueError("Invalid request.")
        identifier = payload.get("id")
        operations = {
            "disconnect": lambda: cloud_outreach.disconnect(identifier),
            "test": lambda: cloud_outreach.test_send(identifier, payload.get("recipient"), payload.get("confirmed")),
            "check-reply": lambda: cloud_outreach.test_reply(identifier),
            "suppress": lambda: cloud_outreach.suppress(payload.get("email")),
            "approve": lambda: cloud_outreach.approve_campaign(identifier),
            "edit": lambda: cloud_outreach.edit_message(identifier, payload.get("message_id"),
                                                         payload.get("subject"), payload.get("body")),
            "queue": lambda: cloud_outreach.queue(identifier, payload.get("mode"), payload.get("count"),
                                                   payload.get("message_id"), payload.get("confirmed"),
                                                   payload.get("request_id")),
            "pause": lambda: cloud_outreach.pause_or_resume(identifier, payload.get("resume")),
            "sender-limit": lambda: cloud_outreach.set_limit(identifier, payload.get("daily_limit")),
            "reconcile": lambda: cloud_outreach.reconcile(identifier, payload.get("message_id"), payload.get("accepted")),
            "sync-replies": lambda: cloud_outreach.sync_campaign_replies(identifier),
            "tick": lambda: {"sent": cloud_outreach.dispatch_next()},
            "reply": lambda: cloud_outreach.reply_to_email(
                identifier, payload.get("recipient"), payload.get("subject"),
                payload.get("body"), payload.get("thread_id", ""), payload.get("in_reply_to", ""),
            ),
        }
        if action not in operations:
            raise ValueError("Unknown outreach action.")
        return operations[action]()
