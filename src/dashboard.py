"""Browser interface for the local email dashboard."""

import argparse
import hmac
import json
import re
import secrets
import tempfile
import webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.parse import parse_qs, unquote, urlsplit
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile
from csv import Error as CsvError
import sqlite3

from . import delivery_queue, outreach, pilot
from .importer import MAX_INPUT, email_address

FRONTEND = pilot.ROOT / "frontend" / "dist"
DB = pilot.ROOT / ".pilot" / "sandbox.sqlite"
CSRF = secrets.token_urlsafe(32)


class Dashboard(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, code, body, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(body)

    def json(self, code, data):
        self.respond(code, json.dumps(data).encode(), "application/json; charset=utf-8")

    def valid_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self.valid_host():
            return self.json(403, {"error": "Use the local 127.0.0.1 dashboard address."})
        path = urlsplit(self.path).path
        asset = re.fullmatch(r"/assets/([a-zA-Z0-9_.-]+\.(js|css))", path)
        if path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            return
        if path == "/" or asset:
            file = FRONTEND / path.lstrip("/") if asset else FRONTEND / "index.html"
            if not file.is_file():
                return self.json(404, {"error": "Dashboard build file is missing."})
            mime = {"js": "text/javascript", "css": "text/css"}[asset[2]] if asset else "text/html"
            return self.respond(200, file.read_bytes(), mime + "; charset=utf-8")
        sample_types = {
            "/campaign-contacts.csv": "text/csv; charset=utf-8",
            "/campaign-contacts.xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }
        if path in sample_types:
            sample = pilot.ROOT / "examples" / path.lstrip("/")
            return self.respond(200, sample.read_bytes(), sample_types[path])
        if path == "/api/outreach/inbox":
            try:
                return self.json(200, outreach.unified_inbox())
            except (ValueError, OSError, sqlite3.Error) as error:
                return self.json(400, {"error": outreach.api_error(error)})
        if re.fullmatch(r"/api/outreach/campaign/[0-9]+/thread/[0-9]+", path):
            try:
                parts = path.split("/")
                return self.json(200, outreach.campaign_thread(int(parts[4]), int(parts[6])))
            except (ValueError, OSError, sqlite3.Error) as error:
                return self.json(400, {"error": outreach.api_error(error)})
        if path == "/api/outreach/dashboard":
            try:
                return self.json(200, outreach.live_dashboard())
            except (ValueError, OSError, sqlite3.Error) as error:
                return self.json(400, {"error": outreach.api_error(error)})
        if path == "/api/outreach/report.csv":
            try:
                args = parse_qs(urlsplit(self.path).query)
                csv_data = outreach.export_sender_report_csv(
                    sender=args.get("sender", [""])[0] or None,
                    campaign_id=args.get("campaign_id", [""])[0] or None,
                    status=args.get("status", [""])[0] or None,
                    reply_status=args.get("reply_status", [""])[0] or None,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="sender-report.csv"')
                self.send_header("Content-Length", str(len(csv_data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(csv_data)
                return
            except (ValueError, OSError, sqlite3.Error) as error:
                return self.json(400, {"error": outreach.api_error(error)})
        if re.fullmatch(r"/api/outreach/campaign/[0-9]+/export\.csv", path):
            try:
                cid = int(path.rsplit("/", 2)[1])
                args = parse_qs(urlsplit(self.path).query)
                csv_data = outreach.export_campaign_csv(
                    cid,
                    sender=args.get("sender", [""])[0] or None,
                    status=args.get("status", [""])[0] or None,
                    reply_status=args.get("reply_status", [""])[0] or None,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="campaign-{cid}.csv"')
                self.send_header("Content-Length", str(len(csv_data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(csv_data)
                return
            except (ValueError, OSError, sqlite3.Error) as error:
                return self.json(400, {"error": outreach.api_error(error)})
        if path == "/api/outreach" or re.fullmatch(r"/api/outreach/campaign/[0-9]+", path):
            try:
                data = (outreach.state() if path == "/api/outreach"
                        else outreach.campaign_detail(int(path.rsplit("/", 1)[1])))
                return self.json(200, data)
            except (ValueError, OSError, sqlite3.Error) as error:
                return self.json(400, {"error": outreach.api_error(error)})
        if path != "/api/state":
            return self.json(404, {"error": "Page not found."})
        try:
            with closing(pilot.connect(DB)) as db:
                leads = db.execute("SELECT email,first_name,company FROM lead ORDER BY email").fetchall()
                drafts = db.execute(
                    "SELECT draft.id,lead.email,draft.subject,draft.body,draft.status,draft.generator "
                    "FROM draft JOIN lead USING(email_key) ORDER BY id DESC LIMIT 100"
                ).fetchall()
                statuses = db.execute("SELECT status, COUNT(*) FROM draft GROUP BY status").fetchall()
            self.json(200, {
                "token": CSRF,
                "leads": list(map(dict, leads)),
                "drafts": list(map(dict, drafts)),
                "counts": {"contacts": len(leads), "drafts": dict(statuses)},
            })
        except sqlite3.Error:
            self.json(503, {"error": "The sandbox database is unavailable. Try again."})

    def do_POST(self):
        token = self.headers.get("X-Sandbox-Token", "").encode()
        if not self.valid_host() or not hmac.compare_digest(token, CSRF.encode()):
            return self.json(403, {"error": "Refresh the local dashboard and try again."})
        path = urlsplit(self.path).path
        try:
            count = int(self.headers.get("Content-Length", "0"))
            if path in {"/api/import", "/api/outreach/prepare"}:
                limit = MAX_INPUT
            else:
                limit = 16384
            if not 0 <= count <= limit:
                return self.json(413, {"error": "The request exceeds the upload size limit."})
            body = self.rfile.read(count)
            if len(body) != count:
                raise ValueError("Upload ended before the file was received.")
            if path.startswith("/api/outreach/"):
                result = self.mutate_outreach(path, body)
            else:
                with closing(pilot.connect(DB)) as db:
                    result = self.mutate(db, path, body)
            self.json(200, result)
        except (ValueError, OSError, ParseError, BadZipFile, CsvError, KeyError) as error:
            self.json(400, {"error": outreach.api_error(error)})
        except sqlite3.Error:
            self.json(503, {"error": "The sandbox database is unavailable. Try again."})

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
                path = Path(directory) / ("contacts" + extension)
                path.write_bytes(body)
                return outreach.create_campaign(path, form)
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError("Invalid request.")
        identifier = payload.get("id")
        operations = {
            "connect": lambda: outreach.connect_account(payload.get("client")),
            "disconnect": lambda: outreach.disconnect(identifier),
            "test": lambda: outreach.test_send(identifier, payload.get("recipient"), payload.get("confirmed")),
            "check-reply": lambda: outreach.test_reply(identifier),
            "suppress": lambda: outreach.suppress(payload.get("email")),
            "prepare-sheet": lambda: outreach.create_campaign(None, payload),
            "sync-sheet": lambda: outreach.sync_campaign_sheet(identifier),
            "approve": lambda: outreach.approve_campaign(identifier),
            "edit": lambda: outreach.edit_message(identifier, payload.get("message_id"),
                                                   payload.get("subject"), payload.get("body")),
            "queue": lambda: delivery_queue.queue(identifier, payload.get("mode"), payload.get("count"),
                                                   payload.get("message_id"), payload.get("confirmed"),
                                                   payload.get("request_id")),
            "pause": lambda: delivery_queue.pause_or_resume(identifier, payload.get("resume")),
            "sender-limit": lambda: delivery_queue.set_limit(identifier, payload.get("daily_limit")),
            "reconcile": lambda: outreach.reconcile(identifier, payload.get("message_id"), payload.get("accepted")),
            "sync-replies": lambda: outreach.sync_campaign_replies(identifier),
            "reply": lambda: outreach.reply_to_email(
                identifier, payload.get("recipient"), payload.get("subject"),
                payload.get("body"), payload.get("thread_id", ""), payload.get("in_reply_to", ""),
            ),
        }
        if action not in operations:
            raise ValueError("Unknown outreach action.")
        return operations[action]()

    def mutate(self, db, path, body):
        if path == "/api/sample":
            return pilot.import_file(db, pilot.ROOT / "examples" / "leads.xlsx")
        if path == "/api/import":
            extension = Path(unquote(self.headers.get("X-Filename", ""))).suffix.lower()
            if extension not in {".csv", ".xlsx"}:
                raise ValueError("Choose a CSV or XLSX file.")
            with tempfile.TemporaryDirectory() as directory:
                upload = Path(directory) / ("upload" + extension)
                upload.write_bytes(body)
                return pilot.import_file(db, upload)
        data = json.loads(body) if body else {}
        if not isinstance(data, dict):
            raise ValueError("Invalid request.")
        if path == "/api/draft":
            if not isinstance(data.get("recipient"), str):
                raise ValueError("Choose an imported contact.")
            return pilot.create_draft(db, email_address(data["recipient"]), False)
        if type(data.get("id")) is not int:
            raise ValueError("Choose a draft first.")
        draft_id = data["id"]
        if path == "/api/approve":
            return pilot.approve(db, draft_id)
        if path == "/api/send":
            return pilot.send(db, draft_id, False, None)
        if path == "/api/reply":
            return pilot.sync(db, draft_id, False)
        raise ValueError("Unknown sandbox action.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="Open the dashboard in the default browser")
    args = parser.parse_args()
    if not (FRONTEND / "index.html").is_file():
        parser.exit(1, "Build the React dashboard with npm --prefix frontend run build first.\n")
    DB.parent.mkdir(exist_ok=True)
    with ThreadingHTTPServer(("127.0.0.1", args.port), Dashboard) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        print(f"Agency Mail at {url}", flush=True)
        stop = Event()
        Thread(target=delivery_queue.run, args=(stop,), daemon=True).start()
        if args.open:
            Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()


if __name__ == "__main__":
    main()
