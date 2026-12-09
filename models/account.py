"""Signing in and out: checks the login against the server and stores or clears it."""

import imaplib
import socket
import ssl
from typing import Optional

from mailFunctions.inbox import verify_login
from SQL.database import (
    clear_contacts, clear_credentials, clear_emails, clear_spam_rules, get_credentials, save_credentials,
)


class LoginError(Exception):
    """Sign-in failed; the message is meant to be shown to the user."""


def sign_in(user: str, password: str, host_imap: str, host_smtp: str, port_smtp: int):
    """Tests the login and saves it. Raises LoginError with a friendly message if it fails."""
    try:
        verify_login(user, password, host_imap)
    except ssl.SSLCertVerificationError:
        raise LoginError("The server's security certificate could not be verified. Check the IMAP server name.")
    except imaplib.IMAP4.error:
        raise LoginError("Wrong email or password.")
    except (socket.gaierror, socket.timeout, ConnectionError, OSError):
        raise LoginError(f"Could not reach {host_imap}. Check the server name and your internet connection.")
    except Exception as exc:
        raise LoginError(f"Sign-in failed: {exc}")

    save_credentials(user, password, host_imap, host_smtp, port_smtp)


def is_signed_in() -> bool:
    return get_credentials() is not None


def current_user() -> Optional[str]:
    creds = get_credentials()
    return creds["mail_user"] if creds else None


def sign_out():
    """Removes the saved login and all mail, folders, contacts and spam lists stored on this computer."""
    clear_credentials()
    clear_emails()
    clear_contacts()
    clear_spam_rules()
