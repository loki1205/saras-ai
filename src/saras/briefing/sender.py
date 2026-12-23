"""Send a briefing from Saras's Gmail account over SMTP with an app password, with retries."""

from __future__ import annotations

import asyncio
import smtplib

# Named outright: otherwise smtplib looks up this computer's full network name before every
# connection, which can stall for many seconds on macOS. Mail servers accept any name here.
EHLO_NAME = "localhost"
import ssl
import time
from collections.abc import Awaitable, Callable
from email.message import EmailMessage

from ..logs import log, redact
from ..settings import ConfigError, Settings
from .outbox import Saved, update_status

BACKOFF_S = (10, 30, 60, 120, 300, 600, 600)  # then 600 again; stops once retry_minutes have passed


class SendError(Exception):
    pass


def make_message(settings: Settings, saved: Saved) -> EmailMessage:
    m = EmailMessage()
    m["Subject"] = saved.subject
    m["From"] = f"Saras ({settings.owner.name}'s AI assistant) <{settings.gmail_address}>"
    m["To"] = settings.briefing_recipient
    m.set_content(saved.text)
    m.add_alternative(saved.html, subtype="html")
    m.add_attachment(saved.transcript, subtype="plain", charset="utf-8",
                     filename=f"transcript-{saved.id}.txt")
    return m


def make_notice(settings: Settings, subject: str, body: str) -> EmailMessage:
    """A short plain-text note to the owner (a skipped meeting, a failed join)."""
    m = EmailMessage()
    m["Subject"] = subject
    m["From"] = f"Saras ({settings.owner.name}'s AI assistant) <{settings.gmail_address}>"
    m["To"] = settings.briefing_recipient
    m.set_content(body)
    return m


def send_once(settings: Settings, saved: Saved) -> None:
    """One blocking attempt. Errors are scrubbed of the password before they leave."""
    deliver_message(settings, make_message(settings, saved))


def deliver_message(settings: Settings, msg: EmailMessage) -> None:
    try:
        if settings.smtp_port == 465:
            smtp = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, local_hostname=EHLO_NAME, timeout=30, context=ssl.create_default_context())
        else:
            smtp = smtplib.SMTP(settings.smtp_host, settings.smtp_port, local_hostname=EHLO_NAME, timeout=30)
        with smtp:
            if settings.smtp_port == 587:
                smtp.starttls(context=ssl.create_default_context())
            smtp.login(settings.gmail_address, settings.gmail_app_password)
            smtp.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        raise SendError(redact(f"{type(e).__name__}: {e}", settings.secrets)) from None


Sleep = Callable[[float], Awaitable[None]]


async def send_with_retries(settings: Settings, saved: Saved, sleep: Sleep = asyncio.sleep,
                            clock: Callable[[], float] = time.monotonic,
                            attempt: Callable[[Settings, Saved], None] = send_once) -> bool:
    """Try now, then with backoff for up to `briefing_retry_minutes`. True once sent; the outcome is kept in status.json."""
    settings.require_mail()
    start, n = clock(), 0
    while True:
        n += 1
        try:
            await asyncio.to_thread(attempt, settings, saved)
        except SendError as e:
            update_status(saved, attempts=saved.status.get("attempts", 0) + 1, last_error=str(e))
            delay = BACKOFF_S[min(n - 1, len(BACKOFF_S) - 1)]
            elapsed = clock() - start
            if elapsed + delay > settings.briefing_retry_minutes * 60:
                log.error("briefing not sent after %d attempts (%s); it is saved in %s. Retry with: saras briefing resend %s",
                          n, e, saved.dir, saved.id)
                return False
            log.warning("sending the briefing failed (%s); trying again in %ds", e, delay)
            await sleep(delay)
            continue
        update_status(saved, sent_at=time.time(), attempts=saved.status.get("attempts", 0) + 1, last_error="")
        log.info("briefing sent to %s", settings.briefing_recipient)
        return True


async def send_notice(settings: Settings, subject: str, body: str, attempt: Callable[[Settings, EmailMessage], None] = deliver_message) -> bool:
    """One try at emailing a short notice. False (never an exception) when it could not be sent, so the caller can try again later."""
    try:
        settings.require_mail()
        await asyncio.to_thread(attempt, settings, make_notice(settings, subject, body))
    except (ConfigError, SendError) as e:
        log.warning("could not send the notice %r: %s", subject, e)
        return False
    return True
