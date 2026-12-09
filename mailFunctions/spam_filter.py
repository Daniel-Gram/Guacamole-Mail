"""
Decides whether an incoming mail is spam. The first check that decides wins:

  1. sender on the allow list (address or @domain), or one of your contacts  -> not spam
  2. someone you have written to, or a reply to a mail you sent            -> not spam
  3. sender on the block list                                               -> spam
  4. the word list (mailFunctions/spam_words.py) gives enough points        -> spam
  5. otherwise                                                              -> not spam

Only our own checks count: the mail server's verdict (its spam folder, X-Spam headers) is ignored.
"""

import re
from email.utils import parseaddr
from typing import Iterable

from SQL.database import (
    find_contact_by_email, get_credentials, get_setting, get_spam_rules, is_reply_to_our_mail,
    known_correspondents,
)
from mailFunctions import spam_words

WORD_FILTER_ENABLED_KEY = "word_filter_enabled"
WORD_FILTER_THRESHOLD_KEY = "word_filter_threshold"
DEFAULT_THRESHOLD = 5.0
MIN_THRESHOLD, MAX_THRESHOLD = 3.0, 10.0
MAX_BODY_CHARS = 20000  # Spam phrases sit near the top; this keeps huge mails fast


def sender_address(sender: str) -> str:
    """The bare, lowercased address of a "Name <addr>" sender."""
    return (parseaddr(sender or "")[1] or "").strip().lower()


def match_sender(sender: str, patterns: Iterable[str]) -> bool:
    """True if the sender's address equals a pattern, or its domain matches an "@domain" pattern."""
    addr = sender_address(sender)
    if not addr or "@" not in addr:
        return False
    domain = "@" + addr.rpartition("@")[2]
    for pattern in patterns:
        p = (pattern or "").strip().lower()
        if p == addr or (p.startswith("@") and p == domain):
            return True
    return False


def word_filter_enabled() -> bool:
    return get_setting(WORD_FILTER_ENABLED_KEY, "1") == "1"


def word_filter_threshold() -> float:
    try:
        value = float(get_setting(WORD_FILTER_THRESHOLD_KEY, str(DEFAULT_THRESHOLD)))
    except ValueError:
        return DEFAULT_THRESHOLD
    return min(max(value, MIN_THRESHOLD), MAX_THRESHOLD)


def _plain_text(mail: dict) -> str:
    body = mail.get("body") or ""
    if not body.strip():
        body = re.sub(r"<[^>]+>", " ", mail.get("body_html") or "")
    return body[:MAX_BODY_CHARS]


def is_known_sender(mail: dict) -> bool:
    """We wrote to this sender before, it is our own address, or the mail replies to one of our mails."""
    addr = sender_address(mail.get("from") or "")
    if addr:
        creds = get_credentials()
        if creds and sender_address(creds["mail_user"]) == addr:
            return True
        if addr in known_correspondents():
            return True
    return is_reply_to_our_mail(mail.get("in_reply_to") or "")


def classify(mail: dict) -> tuple[bool, str]:
    """
    mail: the dict from inbox._parse_message, or an emails row turned into the same keys
    (from, subject, body, body_html, in_reply_to).
    Returns (is_spam, reason). reason explains a spam verdict, e.g. "Spam words: free money, klik her".
    """
    sender = mail.get("from") or ""
    rules = get_spam_rules()
    allowed = [r["pattern"] for r in rules if r["list"] == "allow"]
    blocked = [r["pattern"] for r in rules if r["list"] == "block"]

    if match_sender(sender, allowed):
        return False, ""
    addr = sender_address(sender)
    if addr and find_contact_by_email(addr):
        return False, ""
    if is_known_sender(mail):
        return False, ""
    if match_sender(sender, blocked):
        return True, "Blocked sender"

    if not word_filter_enabled():
        return False, ""
    points, labels = spam_words.score(mail.get("subject") or "", _plain_text(mail))
    if points >= word_filter_threshold():
        return True, "Spam words: " + ", ".join(labels)
    return False, ""
