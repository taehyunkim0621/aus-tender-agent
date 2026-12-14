"""Send email through the Gmail API to the configured recipient."""

import base64
import logging
import tomllib
from email.message import EmailMessage
from pathlib import Path

from googleapiclient.discovery import build

from gmail_auth import CONFIG_DIR, get_credentials

CONFIG_PATH = CONFIG_DIR / "config.toml"
LOG_PATH = Path.home() / ".local" / "state" / "aus-tender-agent" / "email.log"


def load_recipient() -> str:
    """Read the only allowed recipient from the config file."""
    with open(CONFIG_PATH, "rb") as config_file:
        recipient = tomllib.load(config_file)["email"]["recipient"]
    if not isinstance(recipient, str) or recipient.count("@") != 1 or "," in recipient:
        raise ValueError("email.recipient must be a single email address")
    return recipient


def build_message(recipient: str, subject: str, body: str) -> dict[str, str]:
    """Output: {"raw": encoded email}, the format the Gmail API expects."""
    message = EmailMessage()
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)
    encoded_message = base64.urlsafe_b64encode(message.as_bytes()).decode()
    return {"raw": encoded_message}


def send_email(subject: str, body: str) -> str:
    """Send an email to the configured recipient and return its message ID.

    Failures are written to the local log and then raised to the caller.
    """
    try:
        message = build_message(load_recipient(), subject, body)
        gmail_service = build("gmail", "v1", credentials=get_credentials())
        sent_message = gmail_service.users().messages().send(userId="me", body=message).execute()
    except Exception:
        LOG_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        logging.basicConfig(filename=LOG_PATH, format="%(asctime)s %(message)s")
        logging.exception("Email delivery failed")
        raise
    return sent_message["id"]


def main() -> None:
    """Send one test email."""
    message_id = send_email(
        "aus-tender-agent test",
        "This is a test email from aus-tender-agent.",
    )
    print(f"Sent. Message ID: {message_id}")


if __name__ == "__main__":
    main()
