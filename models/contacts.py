"""Contacts: the record, validation, ranking for the compose dropdown and recipient-field helpers."""

import re
from dataclasses import dataclass
from email.utils import formataddr
from typing import Any, Iterable, List, Mapping, Optional, Tuple

MAX_SUGGESTIONS = 8

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^[0-9 +()\-./]+$")


@dataclass
class Contact:
    id: int
    name: str
    email: str
    phone: str
    notes: str

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Contact":
        return cls(id=row["id"], name=row.get("name") or "", email=row.get("email") or "",
                   phone=row.get("phone") or "", notes=row.get("notes") or "")

    @property
    def display_name(self) -> str:
        return self.name or self.email or self.phone or "(no name)"

    @property
    def address(self) -> str:
        """'Name <email>' with correct quoting (e.g. '"Berg, Anna" <a@x.dk>'), or just the email."""
        return formataddr((self.name, self.email)) if self.name else self.email

    def matches(self, query: str) -> bool:
        """Search on the contacts page: name, email, phone (digits) or notes."""
        q = query.strip().casefold()
        if not q:
            return True
        if q in "\n".join((self.name, self.email, self.phone, self.notes)).casefold():
            return True
        digits = _digits(q)
        return len(digits) >= 2 and digits in _digits(self.phone)


def validate(name: str, email: str, phone: str) -> Optional[str]:
    """An error message for the contact form, or None if it is fine."""
    name, email, phone = (name or "").strip(), (email or "").strip(), (phone or "").strip()
    if not name and not email:
        return "Enter a name or an email address."
    if email and not _EMAIL_RE.match(email):
        return f'"{email}" doesn\'t look like an email address.'
    if phone and not _PHONE_RE.match(phone):
        return "The phone number may only contain digits, spaces and + ( ) - . /"
    return None


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text or "")


def rank(contacts: Iterable[Contact], query: str, exclude: Iterable[str] = (),
         limit: int = MAX_SUGGESTIONS) -> List[Tuple[Contact, bool]]:
    """
    Contacts for the compose dropdown, best matches first. Returns (contact, matched_on_phone).
    Only contacts with an email (you can't mail a phone number), and not those already in the field.
    Tier 0: name, a word of the name, or the email starts with the query.
    Tier 1: name or email contains it.  Tier 2: the phone's digits contain the query's digits.
    """
    q = (query or "").strip().casefold()
    excluded = {e.strip().casefold() for e in exclude if e and e.strip()}
    digits = _digits(q)
    scored = []
    for c in contacts:
        if not c.email or c.email.casefold() in excluded:
            continue
        name, email = c.name.casefold(), c.email.casefold()
        if not q:
            tier = 0
        elif name.startswith(q) or email.startswith(q) or any(w.startswith(q) for w in name.split()):
            tier = 0
        elif q in name or q in email:
            tier = 1
        elif len(digits) >= 2 and digits in _digits(c.phone):
            tier = 2
        else:
            continue
        scored.append((tier, c.display_name.casefold(), email, c))
    scored.sort(key=lambda item: item[:3])
    return [(c, tier == 2) for tier, _n, _e, c in scored[:limit]]


# --- Recipient fields ("a@x.dk, "Berg, Anna" <b@x.dk>, …") -------------------------
def _separators(text: str) -> List[int]:
    """Positions of the commas/semicolons that separate addresses (not those inside quotes or <>)."""
    result, in_quotes, in_angle = [], False, False
    for i, ch in enumerate(text):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == "<" and not in_quotes:
            in_angle = True
        elif ch == ">" and not in_quotes:
            in_angle = False
        elif ch in ",;" and not in_quotes and not in_angle:
            result.append(i)
    return result


def _token_bounds(text: str, cursor: int) -> Tuple[int, int]:
    seps = _separators(text)
    start = max((s + 1 for s in seps if s < cursor), default=0)
    end = min((s for s in seps if s >= cursor), default=len(text))
    return start, end


def current_token(text: str, cursor: int) -> str:
    """The address being typed at the cursor (between the surrounding separators), trimmed."""
    start, end = _token_bounds(text, cursor)
    return text[start:end].strip()


def other_addresses(text: str, cursor: int) -> List[str]:
    """Email addresses already in the field, apart from the one being typed (so they aren't suggested)."""
    from email.utils import getaddresses
    current = _token_bounds(text, cursor)
    bounds = [-1] + _separators(text) + [len(text)]
    result = []
    for left, right in zip(bounds, bounds[1:]):
        start, end = left + 1, right
        if (start, end) == current:
            continue
        # One address at a time: a stray separator would make strict parsing reject the whole field
        result += [addr for _name, addr in getaddresses([text[start:end].strip()]) if addr]
    return result


def replace_current_token(text: str, cursor: int, address: str) -> Tuple[str, int]:
    """Puts address in place of the token at the cursor. Returns (new text, new cursor position)."""
    start, end = _token_bounds(text, cursor)
    before = text[:start].rstrip()
    after = text[end:].lstrip(",; ").strip()
    prefix = f"{before} " if before else ""
    inserted = f"{prefix}{address}, "
    new_text = inserted + (after if after else "")
    return new_text, len(inserted)
