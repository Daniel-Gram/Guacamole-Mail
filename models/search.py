"""Search query parsing, structured filters (date, sender, unread, attachments, scope) and sorting."""

import re
import shlex
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import List, Optional, Sequence, Tuple

DATE_PRESETS = (
    ("any", "Any date"),
    ("today", "Today"),
    ("7d", "Last 7 days"),
    ("30d", "Last 30 days"),
    ("year", "This year"),
    ("custom", "Custom range…"),
)

SORT_OPTIONS = (
    ("newest", "Newest first"),
    ("oldest", "Oldest first"),
    ("sender", "Sender (A–Z)"),
    ("subject", "Subject (A–Z)"),
)

SCOPE_OPTIONS = (
    ("folder", "Current folder"),
    ("all", "All folders"),
)

# Maps lowercase user aliases in `in:<folder>` to internal DB folder keys
_FOLDER_ALIASES = {
    "inbox": "Inbox",
    "drafts": "Drafts",
    "draft": "Drafts",
    "sent": "Outbox",
    "outbox": "Outbox",
    "spam": "Spam",
    "junk": "Spam",
    "trash": "Trash",
    "bin": "Trash",
}


def parse_email_date(raw: str) -> Optional[date]:
    """Parses an Email.date string into a local date, or None if unparseable."""
    text = (raw or "").strip()
    if not text:
        return None
    if len(text) >= 10:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            pass
    try:
        return parsedate_to_datetime(text).date()
    except Exception:
        return None


def parse_date_bounds(token: str, today: Optional[date] = None) -> Optional[Tuple[date, date]]:
    """
    Parses a user date expression into an inclusive (start_date, end_date) pair:
      - 'today', 'yesterday'
      - '7d', '30d' (last N days including today)
      - 'YYYY-MM-DD', 'DD-MM-YYYY', 'DD/MM/YYYY', 'DD.MM.YYYY'
      - 'YYYY-MM' (whole month)
      - 'YYYY' (whole year)
    """
    today = today or date.today()
    text = (token or "").strip().casefold()
    if not text:
        return None
    if text == "today":
        return today, today
    if text == "yesterday":
        y = today - timedelta(days=1)
        return y, y

    rel = re.fullmatch(r"(\d+)d", text)
    if rel:
        days = int(rel.group(1))
        return today - timedelta(days=days), today

    # Exact ISO date: YYYY-MM-DD
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            d = date.fromisoformat(text)
            return d, d
        except ValueError:
            return None

    # European/Danish date: DD-MM-YYYY, DD/MM/YYYY or DD.MM.YYYY
    dmy = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", text)
    if dmy:
        try:
            d = date(int(dmy.group(3)), int(dmy.group(2)), int(dmy.group(1)))
            return d, d
        except ValueError:
            return None

    # Whole month: YYYY-MM
    ym = re.fullmatch(r"(\d{4})-(\d{2})", text)
    if ym:
        year, month = int(ym.group(1)), int(ym.group(2))
        if not 1 <= month <= 12:
            return None
        start = date(year, month, 1)
        next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
        return start, next_month - timedelta(days=1)

    # Whole year: YYYY
    if re.fullmatch(r"\d{4}", text):
        year = int(text)
        return date(year, 1, 1), date(year, 12, 31)

    return None


def _tokenize(query: str) -> List[str]:
    """Splits a search string while keeping quoted phrases together; tolerates unclosed quotes."""
    text = (query or "").strip()
    if not text:
        return []
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _date_preset_bounds(preset: str, date_from: Optional[date], date_to: Optional[date],
                        today: date) -> Tuple[Optional[date], Optional[date]]:
    if preset == "today":
        return today, today
    if preset == "7d":
        return today - timedelta(days=7), today
    if preset == "30d":
        return today - timedelta(days=30), today
    if preset == "year":
        return date(today.year, 1, 1), date(today.year, 12, 31)
    if preset == "custom":
        return date_from, date_to
    return None, None


@dataclass
class _ParsedToken:
    negated: bool
    key: str   # "" for free-text term, or operator name ("from", "to", "subject", ...)
    value: str
    value_cf: str = ""
    date_bounds: Optional[Tuple[date, date]] = None
    folder_target_cf: str = ""


class _EmailSearchCache:
    """Lazy per-email cache of casefolded search strings and parsed date (reused across keystrokes)."""

    __slots__ = ("_email", "sender_cf", "subject_cf", "to_cf", "haystack_cf", "parsed_date", "_date_ready")

    def __init__(self, email):
        self._email = email
        self.sender_cf: Optional[str] = None
        self.subject_cf: Optional[str] = None
        self.to_cf: Optional[str] = None
        self.haystack_cf: Optional[str] = None
        self.parsed_date: Optional[date] = None
        self._date_ready = False

    def sender(self) -> str:
        if self.sender_cf is None:
            self.sender_cf = (self._email.sender or "").casefold()
        return self.sender_cf

    def subject(self) -> str:
        if self.subject_cf is None:
            self.subject_cf = (self._email.subject or "").casefold()
        return self.subject_cf

    def recipients(self) -> str:
        if self.to_cf is None:
            e = self._email
            self.to_cf = f"{e.recipient}\n{e.cc}\n{e.bcc}".casefold()
        return self.to_cf

    def haystack(self) -> str:
        if self.haystack_cf is None:
            e = self._email
            self.haystack_cf = "\n".join((
                e.sender,
                e.recipient,
                e.cc,
                e.bcc,
                e.subject,
                e.date,
                e.body,
                getattr(e, "attachment_names", ""),
            )).casefold()
        return self.haystack_cf

    def date_value(self) -> Optional[date]:
        if not self._date_ready:
            self.parsed_date = parse_email_date(self._email.date)
            self._date_ready = True
        return self.parsed_date


def _cache_for(email) -> _EmailSearchCache:
    cache = getattr(email, "_search_cache", None)
    if cache is None:
        cache = _EmailSearchCache(email)
        try:
            email._search_cache = cache
        except Exception:
            pass
    return cache


def _parse_tokens(query: str, today: Optional[date] = None) -> List[_ParsedToken]:
    result = []
    for raw in _tokenize(query):
        negated = raw.startswith("-") and len(raw) > 1
        token = raw[1:] if negated else raw
        key, sep, value = token.partition(":")
        key_cf = key.casefold()
        if sep and value and key_cf in (
            "from", "to", "subject", "has", "is", "after", "since", "before", "until", "date", "in", "folder",
        ):
            val_cf = value.casefold()
            bounds = None
            folder_cf = ""
            if key_cf in ("after", "since", "before", "until", "date"):
                bounds = parse_date_bounds(value, today)
            elif key_cf in ("in", "folder") and val_cf not in ("all", "anywhere"):
                folder_cf = _FOLDER_ALIASES.get(val_cf, value).casefold()
            result.append(_ParsedToken(
                negated=negated,
                key=key_cf,
                value=value,
                value_cf=val_cf,
                date_bounds=bounds,
                folder_target_cf=folder_cf,
            ))
        elif token:
            result.append(_ParsedToken(negated=negated, key="", value=token, value_cf=token.casefold()))
    return result


def _match_token(email, tok: _ParsedToken, cache: _EmailSearchCache) -> bool:
    val = tok.value_cf
    key = tok.key
    if key == "":
        matched = val in cache.haystack()
    elif key == "from":
        matched = val in cache.sender()
    elif key == "to":
        matched = val in cache.recipients()
    elif key == "subject":
        matched = val in cache.subject()
    elif key == "has":
        if val in ("attachment", "attachments", "file", "files"):
            matched = email.attachment_count > 0
        else:
            matched = val in cache.haystack()
    elif key == "is":
        if val == "unread":
            matched = email.is_unread
        elif val == "read":
            matched = not email.is_unread
        elif val == "draft":
            matched = email.is_draft
        elif val == "spam":
            matched = email.is_spam
        else:
            matched = val in cache.haystack()
    elif key in ("after", "since"):
        bounds = tok.date_bounds
        ed = cache.date_value()
        matched = bool(bounds and ed and ed >= bounds[0])
    elif key in ("before", "until"):
        bounds = tok.date_bounds
        ed = cache.date_value()
        matched = bool(bounds and ed and ed <= bounds[1])
    elif key == "date":
        bounds = tok.date_bounds
        ed = cache.date_value()
        matched = bool(bounds and ed and bounds[0] <= ed <= bounds[1])
    elif key in ("in", "folder"):
        if val in ("all", "anywhere"):
            matched = True
        else:
            matched = email.folder.casefold() == tok.folder_target_cf
    else:
        matched = val in cache.haystack()
    return (not matched) if tok.negated else matched


def match_query(email, query: str, today: Optional[date] = None) -> bool:
    """Evaluates a free-text + operator search query against one Email."""
    today = today or date.today()
    tokens = _parse_tokens(query, today)
    if not tokens:
        return True
    cache = _cache_for(email)
    return all(_match_token(email, tok, cache) for tok in tokens)


@dataclass
class SearchFilter:
    query: str = ""
    sender: str = ""
    subject: str = ""
    unread_only: bool = False
    has_attachment: bool = False
    date_preset: str = "any"
    date_from: Optional[date] = None
    date_to: Optional[date] = None
    scope: str = "folder"
    sort: str = "newest"

    def active_filter_count(self) -> int:
        """How many structured filters (excluding the search bar text) are active."""
        count = 0
        if self.sender.strip():
            count += 1
        if self.subject.strip():
            count += 1
        if self.unread_only:
            count += 1
        if self.has_attachment:
            count += 1
        if self.date_preset != "any":
            count += 1
        if self.scope != "folder":
            count += 1
        if self.sort != "newest":
            count += 1
        return count

    def has_filtering(self) -> bool:
        """True if the list is narrowed by a search query or any filter (excluding sort-only)."""
        return bool(
            self.query.strip()
            or self.sender.strip()
            or self.subject.strip()
            or self.unread_only
            or self.has_attachment
            or self.date_preset != "any"
        )

    def summary_parts(self) -> List[str]:
        """Short labels describing the active panel filters (for the compact filter strip)."""
        parts = []
        if self.scope == "all":
            parts.append("All folders")
        if self.unread_only:
            parts.append("Unread")
        if self.has_attachment:
            parts.append("Attachments")
        if self.date_preset != "any":
            if self.date_preset == "custom":
                start = self.date_from.isoformat() if self.date_from else "…"
                end = self.date_to.isoformat() if self.date_to else "…"
                parts.append(f"{start} → {end}")
            else:
                labels = dict(DATE_PRESETS)
                parts.append(labels.get(self.date_preset, self.date_preset))
        if self.sender.strip():
            parts.append(f"From: {self.sender.strip()}")
        if self.subject.strip():
            parts.append(f"Subject: {self.subject.strip()}")
        if self.sort != "newest":
            labels = dict(SORT_OPTIONS)
            parts.append(labels.get(self.sort, self.sort))
        return parts

    def _query_overrides_folder(self, tokens: List[_ParsedToken]) -> bool:
        return any(not tok.negated and tok.key in ("in", "folder") for tok in tokens)

    def _compile(self, current_folder: str, today: date):
        """Pre-parses tokens, date bounds and casefolded terms once per filter run."""
        tokens = _parse_tokens(self.query, today)
        check_folder = self.scope != "all" and not self._query_overrides_folder(tokens)
        sender_q = self.sender.strip().casefold()
        subject_q = self.subject.strip().casefold()
        start, end = _date_preset_bounds(self.date_preset, self.date_from, self.date_to, today)
        # Check cheap operator tokens before full-body haystack tokens
        tokens.sort(key=lambda t: 1 if t.key == "" else 0)
        return tokens, check_folder, current_folder, sender_q, subject_q, start, end

    def _matches_compiled(self, email, plan) -> bool:
        tokens, check_folder, current_folder, sender_q, subject_q, start, end = plan

        if check_folder and email.folder != current_folder:
            return False

        if self.unread_only and not email.is_unread:
            return False

        if self.has_attachment and email.attachment_count <= 0:
            return False

        cache = None
        if sender_q:
            cache = _cache_for(email)
            if email.is_outgoing:
                if sender_q not in cache.sender() and sender_q not in (email.recipient or "").casefold():
                    return False
            elif sender_q not in cache.sender():
                return False

        if subject_q:
            cache = cache or _cache_for(email)
            if subject_q not in cache.subject():
                return False

        if start is not None or end is not None:
            cache = cache or _cache_for(email)
            ed = cache.date_value()
            if ed is None:
                return False
            if start is not None and ed < start:
                return False
            if end is not None and ed > end:
                return False

        if tokens:
            cache = cache or _cache_for(email)
            for tok in tokens:
                if not _match_token(email, tok, cache):
                    return False
        return True

    def matches(self, email, current_folder: str, today: Optional[date] = None) -> bool:
        today = today or date.today()
        return self._matches_compiled(email, self._compile(current_folder, today))

    def apply(self, emails: Sequence, current_folder: str, today: Optional[date] = None) -> list:
        """Filters emails and orders them according to `self.sort`."""
        today = today or date.today()
        plan = self._compile(current_folder, today)
        matches = self._matches_compiled
        matched = [e for e in emails if matches(e, plan)]
        if self.sort == "oldest":
            matched.sort(key=lambda e: e.date or "")
        elif self.sort == "sender":
            matched.sort(key=lambda e: (e.display_name.casefold(), e.date or ""))
        elif self.sort == "subject":
            matched.sort(key=lambda e: (e.subject.casefold(), e.date or ""))
        else:
            # Default: newest first (preserves DB DESC order even for equal dates)
            matched.sort(key=lambda e: e.date or "", reverse=True)
        return matched
