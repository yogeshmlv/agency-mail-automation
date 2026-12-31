"""Read bounded pilot inputs without evaluating spreadsheet formulas."""

import csv
import io
import re
import zipfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree as ET

MAX_ROWS = 5_000
MAX_INPUT = 5_000_000
MAX_UNPACKED = 25_000_000
COLUMNS = ("email", "first_name", "company")
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
ADDRESS = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+@[A-Za-z0-9.-]+\Z")
SHEET_URL = re.compile(r"^/spreadsheets/d/([A-Za-z0-9_-]{10,128})(?:/|$)")


def email_address(value):
    value = value.strip()
    if len(value) > 254 or not ADDRESS.fullmatch(value):
        raise ValueError("Invalid or unsupported email address")
    local, domain = value.rsplit("@", 1)
    labels = domain.split(".")
    if (len(local) > 64 or ".." in local or local.startswith(".") or local.endswith(".")
        or len(labels) < 2
        or any(not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
               for label in labels)):
        raise ValueError("Invalid or unsupported email address")
    return local + "@" + domain.lower()


def xml_file(book, name):
    data = book.read(name)
    # Standard Excel OOXML is UTF-8. Reject DTDs before parsing any XML.
    decoded = data.decode("utf-8-sig")
    if "<!DOCTYPE" in decoded or "<!ENTITY" in decoded:
        raise ValueError("XML document declarations are unsupported")
    return ET.fromstring(decoded)


def sheet_text(node):
    return "".join(text.text or "" for text in node.iter(NS + "t"))


def xlsx_rows(data):
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        if sum(entry.file_size for entry in book.infolist()) > MAX_UNPACKED:
            raise ValueError("Excel file exceeds the expanded size limit")
        workbook = xml_file(book, "xl/workbook.xml")
        sheets = workbook.find(NS + "sheets")
        if sheets is None or not len(sheets):
            raise ValueError("Excel file has no worksheets")
        relationship = sheets[0].get(
            "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
        links = xml_file(book, "xl/_rels/workbook.xml.rels")
        target = next((link.get("Target", "") for link in links
                       if link.get("Id") == relationship and link.get("TargetMode") != "External"), "")
        match = re.fullmatch(r"(?:/xl/)?worksheets/([A-Za-z0-9_.-]+\.xml)", target)
        if not match:
            raise ValueError("Unsupported worksheet location")
        strings = []
        if "xl/sharedStrings.xml" in book.namelist():
            strings = [sheet_text(item) for item in xml_file(book, "xl/sharedStrings.xml")
                       if item.tag == NS + "si"]
        sheet = xml_file(book, "xl/worksheets/" + match[1])
        for row in sheet.iter(NS + "row"):
            cells = {}
            for cell in row.findall(NS + "c"):
                ref = re.fullmatch(r"([A-Z]{1,3})[1-9][0-9]*", cell.get("r", ""))
                if not ref:
                    raise ValueError("Unsupported cell reference")
                index = 0
                for letter in ref[1]:
                    index = index * 26 + ord(letter) - ord("A") + 1
                value = cell.findtext(NS + "v") or ""
                kind = cell.get("t")
                if cell.find(NS + "f") is not None:
                    value = ""
                elif kind == "inlineStr":
                    value = sheet_text(cell)
                elif kind == "s":
                    if not value.isdecimal() or int(value) >= len(strings):
                        raise ValueError("Invalid Excel shared string index")
                    value = strings[int(value)]
                cells[index - 1] = value
            yield [cells.get(i, "") for i in range(max(cells, default=-1) + 1)]


def parse_google_sheet_url(url):
    """Validate a Google Sheets URL and return its CSV export URL."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Enter a Google Sheet URL.")
    parsed = urlsplit(url.strip())
    if parsed.scheme != "https" or parsed.netloc.lower() != "docs.google.com":
        raise ValueError("Use a https://docs.google.com/spreadsheets/d/... Google Sheet URL.")
    match = SHEET_URL.match(parsed.path)
    if not match:
        raise ValueError("Enter a valid Google Sheet URL (https://docs.google.com/spreadsheets/d/...).")
    sheet_id = match.group(1)
    gid = None
    for part in (parsed.query, parsed.fragment):
        params = parse_qs(part)
        if "gid" in params and re.fullmatch(r"[0-9]{1,20}", params["gid"][0]):
            gid = params["gid"][0]
            break
    export_url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv"
    if gid is not None:
        export_url += f"&gid={gid}"
    return export_url


class GoogleSheetRedirects(HTTPRedirectHandler):
    """Allow HTTPS redirects only to Google Docs / Googleusercontent export hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not (
            host == "docs.google.com" or host.endswith(".googleusercontent.com")
        ):
            raise ValueError("Google Sheet redirected to an unsupported host.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_google_sheet_csv(url):
    """Fetch CSV bytes from a shared Google Sheet URL."""
    export_url = parse_google_sheet_url(url)
    request = Request(export_url, headers={"User-Agent": "AgencyMail/1.0"})
    try:
        with build_opener(GoogleSheetRedirects()).open(request, timeout=20) as response:
            ctype = (response.headers.get("Content-Type") or "").lower()
            data = response.read(MAX_INPUT + 1)
    except HTTPError as error:
        if error.code in (401, 403):
            raise ValueError("Google Sheet is private. Set Share access to 'Anyone with the link can view'.") from error
        if error.code == 404:
            raise ValueError("Google Sheet not found. Check the URL and tab gid.") from error
        raise ValueError(f"Could not load Google Sheet (HTTP {error.code}).") from error
    except (URLError, OSError) as error:
        raise ValueError("Could not reach Google Sheets. Check your internet connection.") from error
    if len(data) > MAX_INPUT:
        raise ValueError("Google Sheet exceeds 5 MB")
    if "text/html" in ctype or data.lstrip().startswith((b"<!doctype", b"<!DOCTYPE", b"<html")):
        raise ValueError("Google Sheet requires sign-in. Set Share access to 'Anyone with the link can view'.")
    return data


def read_leads(filename, columns=COLUMNS, optional=()):
    path = Path(filename)
    with path.open("rb") as handle:
        data = handle.read(MAX_INPUT + 1)
    if len(data) > MAX_INPUT:
        raise ValueError("Input exceeds 5 MB")
    return read_leads_bytes(data, path.suffix.lower(), columns, optional)


def read_leads_bytes(data, suffix, columns=COLUMNS, optional=()):
    if suffix == ".csv":
        rows = iter(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True))
    elif suffix == ".xlsx":
        rows = iter(xlsx_rows(data))
    else:
        raise ValueError("Use a CSV or XLSX input file")

    header = [value.strip().lower() for value in next(rows, [])]
    if (any(header.count(column) != 1 for column in columns)
        or any(header.count(column) > 1 for column in optional)):
        raise ValueError("Required columns: " + ", ".join(columns))
    positions = [header.index(column) if column in header else None for column in (*columns, *optional)]
    records, errors = [], []
    for row_number, row in enumerate(rows, 2):
        if row_number > MAX_ROWS + 1:
            raise ValueError("A pilot import supports up to 5,000 rows")
        if not any(row):
            continue
        values = [row[i].strip() if i is not None and i < len(row) else "" for i in positions]
        try:
            values[0] = email_address(values[0])
            if any(len(value) > limit or any(ord(c) < 32 for c in value)
                   for value, limit in zip(values[1:], (150, 150, 40, 500, 500))):
                raise ValueError("A field exceeds its length limit or contains control characters")
        except ValueError as error:
            errors.append({"row": row_number, "reason": str(error)})
            continue
        records.append(values)
    return records, errors
