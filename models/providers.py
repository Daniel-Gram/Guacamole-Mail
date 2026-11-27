"""Server settings guessed from an email address."""

from typing import Optional, Tuple

# Known providers: domain -> (IMAP host, SMTP host, SMTP SSL port)
PROVIDERS = {
    "gmail.com": ("imap.gmail.com", "smtp.gmail.com", 465),
    "googlemail.com": ("imap.gmail.com", "smtp.gmail.com", 465),
    "yahoo.com": ("imap.mail.yahoo.com", "smtp.mail.yahoo.com", 465),
}

DEFAULT_SMTP_PORT = 465


def suggest_servers(address: str) -> Optional[Tuple[str, str, int]]:
    """(imap, smtp, port) for the address's domain, or None if there is no domain yet."""
    if "@" not in address:
        return None
    domain = address.rsplit("@", 1)[1].strip().lower()
    if not domain:
        return None
    return PROVIDERS.get(domain, (f"imap.{domain}", f"smtp.{domain}", DEFAULT_SMTP_PORT))
