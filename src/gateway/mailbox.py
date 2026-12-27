"""Read only DSA command headers via IMAPS. Run manually or as a supervised worker."""

from __future__ import annotations

import argparse
import hashlib
import imaplib
import logging
import re
import ssl
import time
from email import policy
from email.errors import MessageError
from email.parser import BytesParser
from email.utils import parsedate_to_datetime

from src.config import get_config, setup_env
from src.gateway.callbacks import Message, authorized, reply
from src.gateway.settings import GatewayError, GatewaySettings, load_settings

logger = logging.getLogger(__name__)
_FIELDS = "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID AUTO-SUBMITTED)]<0.8192>)"


def parse_headers(settings: GatewaySettings, raw: bytes) -> Message | None:
    """From is a routing hint. The configured mailbox alone receives the reply and approval code."""
    if not raw or len(raw) >= 8192:
        return None
    try:
        headers = BytesParser(policy=policy.default).parsebytes(raw, headersonly=True)
        if headers.defects or any(len(headers.get_all(k, [])) != 1 for k in ("From", "Subject", "Date", "Message-ID")):
            return None
        if any(str(value).lower() != "no" for value in headers.get_all("Auto-Submitted", [])):
            return None
        sender = headers["From"]
        if sender.defects or len(sender.addresses) != 1:
            return None
        address = sender.addresses[0].addr_spec
        subject = str(headers["Subject"]).strip()
        match = re.fullmatch(r"\[DSA\] (.+)", subject)
        if not match:
            return None
        identifier = str(headers["Message-ID"])
        if not re.fullmatch(r"<[^<>\s]{1,500}>", identifier):
            return None
        when = parsedate_to_datetime(str(headers["Date"]))
        if not when.tzinfo:
            return None
        key = hashlib.sha256(identifier.encode("utf-8")).hexdigest()
        return authorized(settings, "email", address, key, match[1], int(when.timestamp()))
    except (AttributeError, IndexError, ValueError, TypeError, OverflowError, OSError, MessageError):
        return None


def poll() -> int:
    settings = load_settings()
    config = get_config()
    source = settings.email
    if not source or not config.email_sender or not config.email_password:
        raise GatewayError("email_not_configured", 503)
    handled = 0
    with imaplib.IMAP4_SSL(
        source.imap_host, source.imap_port, timeout=10, ssl_context=ssl.create_default_context()
    ) as client:
        client.login(config.email_sender, config.email_password)
        status, _ = client.select(source.folder)
        if status != "OK":
            raise GatewayError("mailbox_unavailable", 503)
        status, data = client.uid("search", None, "UNSEEN", "SUBJECT", '"[DSA]"')
        if status != "OK":
            raise GatewayError("mailbox_unavailable", 503)
        for uid in (data[0] or b"").split()[-20:]:
            status, rows = client.uid("fetch", uid, _FIELDS)
            if status != "OK":
                continue
            raw = next((r[1] for r in rows if isinstance(r, tuple) and len(r) == 2), None)
            if not isinstance(raw, bytes):
                continue
            message = parse_headers(settings, raw)
            if message is None:
                continue
            # Processed commands are marked seen. No body, Reply-To, delete, close or expunge.
            if reply(message):
                client.uid("store", uid, "+FLAGS.SILENT", r"(\Seen)")
                handled += 1
    return handled


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true", help="Repeat every 30 seconds until stopped")
    args = parser.parse_args(argv)
    setup_env()
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            processed = poll()
            if processed:
                logger.info("Processed %s gateway emails", processed)
            if not args.watch:
                return 0
        except (OSError, imaplib.IMAP4.error, GatewayError) as exc:
            logger.error("Mailbox polling failed (%s)", type(exc).__name__)
            if not args.watch:
                return 1
        time.sleep(30)


if __name__ == "__main__":
    raise SystemExit(main())
