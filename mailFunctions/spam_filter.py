"""
Decides whether an incoming mail is spam. The first check that decides wins:

  1. sender on the block list (address or @domain)                          -> spam (highest priority)
  2. sender on the allow list (address or @domain), or one of your contacts -> not spam
  3. someone you have written to, or a reply to a mail you sent             -> not spam
  4. the word list (mailFunctions/spam_words.py) gives enough points        -> spam
  5. otherwise                                                              -> not spam

Only our own checks count: the mail server's verdict (its spam folder, X-Spam headers) is ignored.
"""

from dataclasses import dataclass
import re
from email.utils import parseaddr
from typing import FrozenSet, Iterable, Optional

from SQL.database import (
    find_contact_by_email, get_contact_emails, get_credentials, get_setting, get_spam_rules,
    is_reply_to_our_mail, known_correspondents, sent_message_ids,
)
from mailFunctions import spam_words

WORD_FILTER_ENABLED_KEY = "word_filter_enabled"
WORD_FILTER_THRESHOLD_KEY = "word_filter_threshold"
DEFAULT_THRESHOLD = 5.0
MIN_THRESHOLD, MAX_THRESHOLD = 3.0, 10.0
MAX_BODY_CHARS = 20000  # Spam phrases sit near the top; this keeps huge mails fast


@dataclass(frozen=True)
class SpamContext:
    """Preloaded snapshot of spam rules, contacts and sent-mail metadata for fast batch classification."""
    allowed_addrs: FrozenSet[str]
    allowed_domains: FrozenSet[str]
    blocked_addrs: FrozenSet[str]
    blocked_domains: FrozenSet[str]
    contacts: FrozenSet[str]
    own_address: str
    correspondents: FrozenSet[str]
    sent_ids: FrozenSet[str]
    word_enabled: bool
    threshold: float


def load_context() -> SpamContext:
    """Loads all spam-filter lookup tables from SQLite once so classifying N mails does O(1) lookups."""
    rules = get_spam_rules()
    allowed_addrs, allowed_domains = set(), set()
    blocked_addrs, blocked_domains = set(), set()
    for r in rules:
        p = (r["pattern"] or "").strip().lower()
        if not p:
            continue
        if r["list"] == "allow":
            (allowed_domains if p.startswith("@") else allowed_addrs).add(p)
        elif r["list"] == "block":
            (blocked_domains if p.startswith("@") else blocked_addrs).add(p)
    creds = get_credentials()
    own_addr = sender_address(creds["mail_user"]) if creds else ""
    return SpamContext(
        allowed_addrs=frozenset(allowed_addrs),
        allowed_domains=frozenset(allowed_domains),
        blocked_addrs=frozenset(blocked_addrs),
        blocked_domains=frozenset(blocked_domains),
        contacts=frozenset(get_contact_emails()),
        own_address=own_addr,
        correspondents=frozenset(known_correspondents()),
        sent_ids=frozenset(sent_message_ids()),
        word_enabled=word_filter_enabled(),
        threshold=word_filter_threshold(),
    )


def _matches_sets(addr: str, addrs: FrozenSet[str], domains: FrozenSet[str]) -> bool:
    if not addr or "@" not in addr:
        return False
    if addr in addrs:
        return True
    if domains and ("@" + addr.rpartition("@")[2]) in domains:
        return True
    return False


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


def classify(mail: dict, context: Optional[SpamContext] = None) -> tuple[bool, str]:
    """
    mail: the dict from inbox._parse_message, or an emails row turned into the same keys
    (from, subject, body, body_html, in_reply_to).
    Pass a preloaded `context` from `load_context()` when classifying many mails at once.
    Returns (is_spam, reason). reason explains a spam verdict, e.g. "Spam words: free money, klik her".
    """
    sender = mail.get("from") or ""
    addr = sender_address(sender)

    if context is not None:
        if _matches_sets(addr, context.blocked_addrs, context.blocked_domains):
            return True, "Blocked sender"
        if _matches_sets(addr, context.allowed_addrs, context.allowed_domains):
            return False, ""
        if addr and addr in context.contacts:
            return False, ""
        if addr and (addr == context.own_address or addr in context.correspondents):
            return False, ""
        in_reply_to = (mail.get("in_reply_to") or "").strip().strip("<>")
        if in_reply_to and in_reply_to in context.sent_ids:
            return False, ""
        if not context.word_enabled:
            return False, ""
        points, labels = spam_words.score(mail.get("subject") or "", _plain_text(mail))
        if points >= context.threshold:
            return True, "Spam words: " + ", ".join(labels)
        return False, ""

    rules = get_spam_rules()
    allowed = [r["pattern"] for r in rules if r["list"] == "allow"]
    blocked = [r["pattern"] for r in rules if r["list"] == "block"]

    if match_sender(sender, blocked):
        return True, "Blocked sender"
    if match_sender(sender, allowed):
        return False, ""
    if addr and find_contact_by_email(addr):
        return False, ""
    if is_known_sender(mail):
        return False, ""

    if not word_filter_enabled():
        return False, ""
    points, labels = spam_words.score(mail.get("subject") or "", _plain_text(mail))
    if points >= word_filter_threshold():
        return True, "Spam words: " + ", ".join(labels)
    return False, ""
