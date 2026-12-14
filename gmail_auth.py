"""Authenticate with Gmail using OAuth 2.0 (send-only access)."""

import os
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/gmail.send"]

# Secrets live outside the repository so they cannot be committed.
CONFIG_DIR = Path.home() / ".config" / "aus-tender-agent"
CREDENTIALS_PATH = CONFIG_DIR / "credentials.json"
TOKEN_PATH = CONFIG_DIR / "token.json"


def load_token() -> Credentials | None:
    """Return the saved credentials, or None if we have never logged in."""
    if not TOKEN_PATH.exists():
        return None
    return Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)


def save_token(credentials: Credentials) -> None:
    """Write the credentials to a file only the current user can access."""
    file_descriptor = os.open(TOKEN_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(file_descriptor, "w") as token_file:
        os.fchmod(file_descriptor, 0o600)  # also tighten a file that already existed
        token_file.write(credentials.to_json())


def log_in() -> Credentials:
    """Run the browser consent flow and return new credentials."""
    flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_PATH, SCOPES)
    return flow.run_local_server(port=0)


def get_credentials(interactive: bool = False) -> Credentials:
    """Return valid credentials, refreshing them if needed.

    A browser login happens only when interactive is True, so that scheduled
    runs fail with an error instead of waiting for a person.
    """
    credentials = load_token()

    if credentials and credentials.valid:
        return credentials

    if credentials and credentials.refresh_token:
        try:
            credentials.refresh(Request())
        except RefreshError:
            # The refresh token expired or was revoked.
            pass
        else:
            save_token(credentials)
            return credentials

    if not interactive:
        raise RuntimeError("Gmail login required. Run: python gmail_auth.py")

    credentials = log_in()
    save_token(credentials)
    return credentials


def main() -> None:
    """Log in once, by hand."""
    get_credentials(interactive=True)
    print("Gmail authentication succeeded.")


if __name__ == "__main__":
    main()
