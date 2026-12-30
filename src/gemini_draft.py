"""Optional Gemini API personalization for campaign messages."""

import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = "gemini-2.5-flash"


def generate_personalized_message(
    *,
    api_key,
    base_subject,
    base_body,
    business,
    first_name,
    company,
    email,
    personal_note="",
    model=None,
):
    """Generate a personalized subject and body using Gemini, returning None on failure."""
    key = (api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
    if not key:
        raise ValueError("Enter a Gemini API key or set GEMINI_API_KEY.")

    model_name = (model or os.environ.get("GEMINI_MODEL", "")).strip() or DEFAULT_MODEL
    prompt = (
        "You write concise, natural, human-sounding business emails.\n"
        "Rewrite and personalize the email below for this specific recipient.\n"
        "Rules:\n"
        "- Keep the core offer and call-to-action from the base message.\n"
        "- Personalize naturally for the recipient's name, company, and note.\n"
        "- Do NOT include any signature, postal address, or unsubscribe footer (those are added automatically).\n"
        "- Do NOT invent fake facts or claims.\n"
        "- Return ONLY valid JSON with keys \"subject\" (<= 140 chars) and \"body\" (plain text, <= 2000 chars).\n\n"
        f"Sender business: {business}\n"
        f"Recipient first name: {first_name or 'there'}\n"
        f"Recipient company: {company or 'their team'}\n"
        f"Recipient email: {email}\n"
        f"Personal note: {personal_note or 'None'}\n\n"
        f"Base subject: {base_subject}\n"
        f"Base message:\n{base_body}\n"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.6,
            "maxOutputTokens": 600,
        },
    }
    req = Request(
        GEMINI_URL.format(model=model_name),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
    )
    try:
        with urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read(500_000).decode("utf-8"))
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(text)
        subject = parsed.get("subject", "").strip()
        body = parsed.get("body", "").strip()
        if not subject or not body or len(subject) > 200 or len(body) > 4000:
            return None
        return subject, body
    except (HTTPError, URLError, OSError, ValueError, KeyError, IndexError, TypeError):
        return None
