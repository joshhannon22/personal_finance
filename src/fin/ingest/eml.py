"""Load a downloaded .eml (Gmail "Download message") into a RawEmail.

Used for parser fixtures (tests/fixtures/emails/) and for local samples in data/samples/emails/.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

from fin.ingest.gmail_sync import html_to_text
from fin.models import RawEmail


def _bodies(msg: EmailMessage) -> tuple[str | None, str | None]:
    plain = msg.get_body(preferencelist=("plain",))
    html = msg.get_body(preferencelist=("html",))
    body_html = html.get_content() if html is not None else None
    body_text = plain.get_content() if plain is not None else None
    if body_text is None and body_html:
        body_text = html_to_text(body_html)
    return body_text, body_html


def load_eml(path: Path, message_id: str | None = None) -> RawEmail:
    msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    assert isinstance(msg, EmailMessage)
    body_text, body_html = _bodies(msg)
    date_hdr = msg.get("Date")
    received = parsedate_to_datetime(str(date_hdr)) if date_hdr else datetime.now(UTC)
    if received.tzinfo is None:
        received = received.replace(tzinfo=UTC)
    digest = hashlib.sha256(f"{body_text or ''}\x00{body_html or ''}".encode()).hexdigest()
    return RawEmail(
        message_id=message_id or f"eml:{path.stem}",
        from_addr=parseaddr(str(msg.get("From", "")))[1].lower() or None,
        subject=str(msg.get("Subject")) if msg.get("Subject") else None,
        received_at=received.astimezone(UTC),
        body_text=body_text,
        body_html=body_html,
        label="eml",
        content_sha256=digest,
    )
