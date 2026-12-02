"""Sending account emails (verification and password-reset codes).

Configured by environment variables (or Streamlit secrets copied into the environment):

    CHEFNOVA_SMTP_HOST, CHEFNOVA_SMTP_PORT (default 587), CHEFNOVA_SMTP_USER, CHEFNOVA_SMTP_PASSWORD,
    CHEFNOVA_MAIL_FROM (default: the SMTP user)

For local development, CHEFNOVA_MAIL_BACKEND=console prints messages to the server log instead.
With neither, email is off: the app says so and never pretends a message was sent.
"""
from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

LOGGER = logging.getLogger(__name__)


def backend() -> str | None:
    if os.getenv("CHEFNOVA_MAIL_BACKEND", "").strip().lower() == "console":
        return "console"
    if os.getenv("CHEFNOVA_SMTP_HOST", "").strip():
        return "smtp"
    return None


def email_enabled() -> bool:
    return backend() is not None


def send(to: str, subject: str, body: str) -> None:
    """Send one plain-text email. Raises RuntimeError when email is off or the server refuses."""
    kind = backend()
    if kind is None:
        raise RuntimeError("Email is not set up on this server.")
    if kind == "console":
        # Development only: the code is visible to whoever reads the server log.
        print(f"[ChefNova mail] To: {to}\nSubject: {subject}\n\n{body}\n", flush=True)
        return
    message = EmailMessage()
    sender = os.getenv("CHEFNOVA_MAIL_FROM", "").strip() or os.getenv("CHEFNOVA_SMTP_USER", "").strip()
    message["From"], message["To"], message["Subject"] = sender, to, subject
    message.set_content(body)
    host = os.environ["CHEFNOVA_SMTP_HOST"].strip()
    port = int(os.getenv("CHEFNOVA_SMTP_PORT", "587") or 587)
    user = os.getenv("CHEFNOVA_SMTP_USER", "").strip()
    password = os.getenv("CHEFNOVA_SMTP_PASSWORD", "")
    try:
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=15)
        else:
            server = smtplib.SMTP(host, port, timeout=15)
            server.starttls(context=ssl.create_default_context())
        with server:
            if user:
                server.login(user, password)
            server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        # The server's reply may echo the address or credentials; keep only the error type.
        LOGGER.warning("Email to a user failed: %s", type(exc).__name__)
        raise RuntimeError(f"The email could not be sent ({type(exc).__name__}).") from exc


def send_code(to: str, purpose: str, code: str) -> None:
    if purpose == "verify_email":
        subject = "Your ChefNova verification code"
        body = (f"Your ChefNova verification code is {code}\n\nEnter it on the Account page within 24 hours. "
                "If you did not create a ChefNova account, ignore this email.")
    else:
        subject = "Reset your ChefNova password"
        body = (f"Your ChefNova password reset code is {code}\n\nEnter it on the sign-in page within 30 minutes. "
                "If you did not ask to reset your password, ignore this email; your password has not changed.")
    send(to, subject, body)
